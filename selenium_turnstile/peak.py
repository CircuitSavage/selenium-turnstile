"""Peak API client for solving Cloudflare Turnstile.

Kept free of any Selenium dependency so it can be unit tested and reused
on its own. The HTTP call uses the standard library only.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

DEFAULT_API_URL = "https://api.peak.fo/solve"

# task_type sent to Peak for a Turnstile solve through the caller's proxy.
TASK_TURNSTILE = "turnstiletask"
# task_type for a Turnstile solve with no proxy. Peak's API refuses
# "turnstiletask" when the proxy field is absent, so this is the no-proxy task.
TASK_TURNSTILE_PROXYLESS = "turnstiletaskproxyless"
# Peak also supports the 5s interstitial via this task_type.
TASK_CLOUDFLARE_5S = "cloudflare5stask"


# Where Peak posts outages. Named in the error for a failed proxyless solve.
STATUS_URL = "https://t.me/peakfostatus"


class PeakError(RuntimeError):
    """Raised when Peak cannot solve the challenge or the call fails.

    ``error_code`` is the API's code (``"timeout"``, ``"proxy_error"``,
    ``"missing_fields"`` ...), ``status_code`` the HTTP status and
    ``task_id`` the id Peak gave the task. Each is ``None`` when Peak sent
    none, or when the error was raised before any request went out.
    """

    def __init__(self, message, error_code=None, status_code=None, task_id=None):
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code
        self.task_id = task_id


class PeakProxyError(PeakError):
    """Peak answered ``proxy_error``: it could not connect through a proxy.

    ``proxy_sent`` says whether this call passed a proxy. With one, swap the
    proxy and retry. Without one the proxy that failed is Peak's own, so
    swapping yours changes nothing.
    """

    def __init__(self, message, proxy_sent=False, **kwargs):
        super().__init__(message, **kwargs)
        self.proxy_sent = proxy_sent


def _proxy_host(proxy):
    """Return ``host:port`` of a proxy URL with the credentials left out."""
    try:
        parts = urllib.parse.urlsplit(proxy if "://" in proxy else "//" + proxy)
        host, port = parts.hostname, parts.port
    except (ValueError, AttributeError, TypeError):
        return None
    if not host:
        return None
    return f"{host}:{port}" if port else host


def _error_from_reply(result, status, proxy):
    """Turn a ``success: false`` reply into the matching exception."""
    text = result.get("error") or "Peak solve failed"
    fields = {
        "error_code": result.get("error_code"),
        "status_code": status,
        "task_id": result.get("task_id"),
    }
    if fields["error_code"] != "proxy_error":
        return PeakError(text, **fields)
    if proxy:
        host = _proxy_host(proxy)
        which = f"the proxy you passed ({host})" if host else "the proxy you passed"
        hint = (
            f"Peak could not connect through {which}. Test it with "
            "curl -x from your own machine, then retry with one that answers."
        )
    else:
        hint = (
            "This call sent no proxy, so the proxy that failed is Peak's own. "
            f"A different proxy of yours will not help. Check {STATUS_URL} "
            "and retry later."
        )
    return PeakProxyError(f"{text}. {hint}", proxy_sent=bool(proxy), **fields)


def build_solve_payload(
    sitekey: str,
    url: str,
    proxy: Optional[str] = None,
    task_type: Optional[str] = None,
    app_id: Optional[str] = None,
) -> dict:
    """Build the JSON body for POST https://api.peak.fo/solve.

    With ``task_type`` left as ``None`` the task follows the proxy: the
    proxied Turnstile task when ``proxy`` is set, the proxyless one when it
    is not. Asking for the proxied task without a proxy also falls back to
    the proxyless one, because Peak answers that combination with HTTP 400.
    ``proxy`` is omitted entirely when not provided.
    ``app_id`` is sent as ``appId`` when set, earning you a share of the solve.
    """
    if task_type is None or (task_type == TASK_TURNSTILE and not proxy):
        task_type = TASK_TURNSTILE if proxy else TASK_TURNSTILE_PROXYLESS
    payload = {
        "task_type": task_type,
        "sitekey": sitekey,
        "url": url,
    }
    if proxy:
        payload["proxy"] = proxy
    if app_id:
        payload["appId"] = app_id
    return payload


class PeakClient:
    """Thin client around the Peak solve endpoint."""

    def __init__(
        self,
        api_key: str,
        api_url: str = DEFAULT_API_URL,
        proxy: Optional[str] = None,
        timeout: float = 180.0,
        app_id: Optional[str] = None,
    ) -> None:
        if not api_key:
            raise PeakError(
                "No Peak API key. Set PEAK_API_KEY (get a free key at "
                "https://peak.fo)."
            )
        self.api_key = api_key
        self.api_url = api_url
        self.proxy = proxy
        self.timeout = timeout
        # Your Peak app ID. Falls back to PEAK_APP_ID so you can earn a
        # revenue share without any code change. See "Earn with your app ID".
        self.app_id = app_id or os.getenv("PEAK_APP_ID") or None
        # HTTP status of the last reply ``_post`` read, for the error fields.
        self._last_status: Optional[int] = None

    def _post(self, payload: dict) -> dict:
        """Send the payload to Peak and return the parsed JSON response.

        Isolated so tests can monkeypatch a single method instead of the
        network. Uses only the standard library.
        """
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.api_url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-API-Key": self.api_key,
                "User-Agent": "selenium-turnstile/0.2.5 (+https://github.com/CircuitSavage/selenium-turnstile)",
            },
        )
        self._last_status = None
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                self._last_status = getattr(resp, "status", None)
                body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            self._last_status = exc.code
            body = exc.read().decode("utf-8", "replace")
        except urllib.error.URLError as exc:  # pragma: no cover - network path
            raise PeakError(f"Peak request failed: {exc}") from exc
        try:
            result = json.loads(body)
        except ValueError as exc:
            raise PeakError(
                f"Peak returned non-JSON response: {body!r}",
                status_code=self._last_status,
            ) from exc
        if not isinstance(result, dict):
            raise PeakError(
                f"Peak returned non-JSON response: {body!r}",
                status_code=self._last_status,
            )
        return result

    def solve(
        self,
        sitekey: str,
        url: str,
        proxy: Optional[str] = None,
        task_type: Optional[str] = None,
        app_id: Optional[str] = None,
    ) -> str:
        """Solve a Turnstile challenge and return the token string.

        Raises :class:`PeakError` on failure, and its subclass
        :class:`PeakProxyError` when Peak reports ``proxy_error``.
        """
        proxy = proxy or self.proxy
        payload = build_solve_payload(
            sitekey,
            url,
            proxy=proxy,
            task_type=task_type,
            app_id=app_id or self.app_id,
        )
        self._last_status = None
        result = self._post(payload)
        status = self._last_status
        if not result.get("success"):
            raise _error_from_reply(result, status, proxy)
        token = (result.get("data") or {}).get("token")
        if not token:
            raise PeakError(
                "Peak response missing data.token",
                status_code=status,
                task_id=result.get("task_id"),
            )
        return token
