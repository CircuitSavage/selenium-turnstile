"""Peak API client for solving Cloudflare Turnstile.

Kept free of any Selenium dependency so it can be unit tested and reused
on its own. The HTTP call uses the standard library only.
"""

from __future__ import annotations

import json
import os
import urllib.error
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


class PeakError(RuntimeError):
    """Raised when Peak cannot solve the challenge or the call fails."""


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
                "User-Agent": "selenium-turnstile/0.2.2 (+https://github.com/CircuitSavage/selenium-turnstile)",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:  # pragma: no cover - network path
            body = exc.read().decode("utf-8", "replace")
        except urllib.error.URLError as exc:  # pragma: no cover - network path
            raise PeakError(f"Peak request failed: {exc}") from exc
        try:
            return json.loads(body)
        except ValueError as exc:  # pragma: no cover - defensive
            raise PeakError(f"Peak returned non-JSON response: {body!r}") from exc

    def solve(
        self,
        sitekey: str,
        url: str,
        proxy: Optional[str] = None,
        task_type: Optional[str] = None,
        app_id: Optional[str] = None,
    ) -> str:
        """Solve a Turnstile challenge and return the token string.

        Raises :class:`PeakError` on failure.
        """
        payload = build_solve_payload(
            sitekey,
            url,
            proxy=proxy or self.proxy,
            task_type=task_type,
            app_id=app_id or self.app_id,
        )
        result = self._post(payload)
        if not result.get("success"):
            raise PeakError(result.get("error") or "Peak solve failed")
        token = (result.get("data") or {}).get("token")
        if not token:
            raise PeakError("Peak response missing data.token")
        return token
