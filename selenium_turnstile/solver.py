"""Solve Cloudflare Turnstile on a live Selenium page via the Peak API.

The flow is: read the Turnstile sitekey from the page, ask Peak for a
token, then inject that token back into the page (hidden input + widget
success callback) so the form or navigation proceeds.

Selenium itself is an optional import. The functions accept any object
that quacks like a Selenium ``WebDriver`` (``current_url``,
``find_element``, ``execute_script``), which keeps them unit testable
without a real browser.
"""

from __future__ import annotations

import os
import re
import time
from typing import Optional
from urllib.parse import unquote

from .peak import DEFAULT_API_URL, PeakClient, PeakError

# CSS selectors that carry the Turnstile sitekey as a data attribute.
_SITEKEY_SELECTORS = (
    ".cf-turnstile[data-sitekey]",
    "[data-sitekey]",
    "div.cf-turnstile",
)

# JS that looks for a Turnstile sitekey. Order: a turnstile.render() call
# recorded by watch_turnstile(), a data-sitekey attribute, an iframe the DOM
# can see, the widget iframe's entry in the resource timing list, then a
# sitekey literal in the markup. turnstile.render() puts the iframe in a
# closed shadow root where selectors can't reach it, but the browser still
# lists the frame's URL as a resource, and that URL holds the sitekey.
_READ_SITEKEY_JS = r"""
var seen = window.__stWidgets || [];
for (var i = seen.length - 1; i >= 0; i--) {
    if (seen[i] && seen[i].sitekey) { return String(seen[i].sitekey); }
}
var el = document.querySelector('[data-sitekey]');
if (el && el.getAttribute('data-sitekey')) { return el.getAttribute('data-sitekey'); }
var frame = document.querySelector("iframe[src*='challenges.cloudflare.com']");
if (frame && frame.getAttribute('src')) { return frame.getAttribute('src'); }
try {
    var entries = performance.getEntriesByType('resource');
    for (var k = entries.length - 1; k >= 0; k--) {
        var e = entries[k];
        if (e.initiatorType === 'iframe' &&
                e.name.indexOf('challenges.cloudflare.com') !== -1) {
            return e.name;
        }
    }
} catch (err) {}
var m = (document.documentElement.outerHTML || '').match(
    /(?:sitekey|render)\s*[:=]\s*["']((?:0x|1x)[^"']+)["']/i);
return m ? m[1] : null;
"""

# Script for watch_turnstile(). Runs before the page's own scripts and wraps
# turnstile.render so the sitekey and the success callback of an explicitly
# rendered widget are kept on the page. Those widgets carry no data-sitekey
# and no data-callback attribute.
_WATCH_RENDER_JS = r"""(function () {
  if (window.top !== window || window.__stWatching) { return; }
  window.__stWatching = true;
  window.__stWidgets = [];
  var wrap = function (ts) {
    try {
      if (!ts || ts.__stWrapped || typeof ts.render !== 'function') { return; }
      var render = ts.render;
      ts.render = function (container, params) {
        try {
          var p = params || {};
          window.__stWidgets.push({ sitekey: p.sitekey, callback: p.callback });
        } catch (e) {}
        return render.apply(this, arguments);
      };
      ts.__stWrapped = true;
    } catch (e) {}
  };
  // api.js refuses to start when "turnstile" is already a property of window,
  // so no setter trap. A script's load event fires before api.js runs the
  // site's onload callback, which is early enough to wrap render.
  var check = function () { try { wrap(window.turnstile); } catch (e) {} };
  document.addEventListener('load', check, true);
  document.addEventListener('readystatechange', check, true);
})();"""

_SRC_QUERY_RE = re.compile(r"[?&]sitekey=([^&#]+)")
_SRC_PATH_RE = re.compile(r"/([0-9]x[0-9A-Za-z_-]{16,})(?=[/?#]|$)")
_POLL_SECONDS = 0.25

# JS that injects a solved token. Sets every cf-turnstile-response field,
# fires input/change events so listeners react, and calls the widget's
# success callback: the data-callback global, plus any callback passed to
# turnstile.render() that watch_turnstile() recorded.
_INJECT_TOKEN_JS = r"""
var token = arguments[0];
var fields = document.querySelectorAll(
    'input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"], ' +
    'input#cf-turnstile-response, [name="cf-turnstile-response"]');
if (!fields.length) {
    var holder = document.querySelector('.cf-turnstile') || document.body;
    var inp = document.createElement('input');
    inp.type = 'hidden';
    inp.name = 'cf-turnstile-response';
    holder.appendChild(inp);
    fields = [inp];
}
fields.forEach(function (f) {
    f.value = token;
    f.dispatchEvent(new Event('input', { bubbles: true }));
    f.dispatchEvent(new Event('change', { bubbles: true }));
});
var called = false;
document.querySelectorAll('[data-callback]').forEach(function (w) {
    var name = w.getAttribute('data-callback');
    if (name && typeof window[name] === 'function') {
        window[name](token);
        called = true;
    }
});
(window.__stWidgets || []).forEach(function (w) {
    if (w && typeof w.callback === 'function') {
        try { w.callback(token); called = true; } catch (e) {}
    }
});
return called;
"""


def sitekey_from_src(src: Optional[str]) -> Optional[str]:
    """Pull the sitekey out of a Turnstile iframe URL.

    Cloudflare puts it in the path today
    (``.../turnstile/f/av0/rch/abcde/0x4AAAAAAA.../auto/...``). Older widgets
    used a ``?sitekey=`` parameter. Both forms are read.
    """
    if not src or "challenges.cloudflare.com" not in src:
        return None
    match = _SRC_QUERY_RE.search(src)
    if match:
        return unquote(match.group(1))
    match = _SRC_PATH_RE.search(src)
    return match.group(1) if match else None


def _clean_sitekey(value) -> Optional[str]:
    """Accept a bare sitekey or an iframe URL that holds one."""
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    if "challenges.cloudflare.com" in value:
        return sitekey_from_src(value)
    return value or None


def _read_sitekey_once(driver) -> Optional[str]:
    try:
        from selenium.webdriver.common.by import By

        css = By.CSS_SELECTOR
    except Exception:  # selenium not installed; use the raw locator string
        css = "css selector"

    for selector in _SITEKEY_SELECTORS:
        try:
            element = driver.find_element(css, selector)
        except Exception:
            continue
        if element is None:
            continue
        sitekey = element.get_attribute("data-sitekey")
        if sitekey:
            return sitekey.strip()

    try:
        found = driver.execute_script(_READ_SITEKEY_JS)
    except Exception:
        found = None
    return _clean_sitekey(found)


def _require_connected(driver) -> None:
    """Raise a clear error when a SeleniumBase driver is detached from Chrome.

    SeleniumBase's UC Mode and CDP Mode stop chromedriver to stay hidden
    (``sb.open()`` in UC Mode, ``uc_open_with_disconnect()``,
    ``activate_cdp_mode()``). Every WebDriver call then fails with a
    connection error from urllib3 that names neither cause nor fix.
    """
    probe = getattr(driver, "is_connected", None)
    try:
        connected = probe() if callable(probe) else getattr(driver, "_is_connected", True)
    except Exception:
        return
    if connected is False:
        raise PeakError(
            "The driver is disconnected from Chrome (SeleniumBase UC Mode or "
            "CDP Mode does that). Call sb.connect() or driver.connect() "
            "first, then run this again."
        )


def read_sitekey(driver, wait: float = 0.0) -> Optional[str]:
    """Return the Turnstile sitekey on the current page, or None.

    Tries ``find_element`` against the widget's ``data-sitekey`` attribute
    first, then an ``execute_script`` lookup that also covers widgets drawn
    with ``turnstile.render()``. ``wait`` is how many seconds to keep
    looking for a widget that loads late; the default checks once.
    """
    _require_connected(driver)
    deadline = time.monotonic() + max(wait or 0.0, 0.0)
    while True:
        sitekey = _read_sitekey_once(driver)
        if sitekey or time.monotonic() >= deadline:
            return sitekey
        time.sleep(_POLL_SECONDS)


def watch_turnstile(driver) -> None:
    """Record ``turnstile.render()`` calls on every page ``driver`` loads.

    Call it once, before ``driver.get()``. Sites that draw the widget from
    JavaScript pass the sitekey and the success callback as arguments, so
    neither shows up as an attribute. With the watch in place
    ``solve_turnstile`` reads the sitekey from the recorded call and runs
    the recorded callback with the token.

    Chromium drivers (Chrome, Edge, undetected-chromedriver, SeleniumBase)
    register the script through the DevTools command
    ``Page.addScriptToEvaluateOnNewDocument``. Firefox registers it as a
    WebDriver BiDi preload script, which needs ``options.enable_bidi = True``
    at launch.

    Raises :class:`~selenium_turnstile.peak.PeakError` when the driver
    offers neither route.
    """
    _require_connected(driver)
    run_cdp = getattr(driver, "execute_cdp_cmd", None)
    if callable(run_cdp):
        try:
            run_cdp(
                "Page.addScriptToEvaluateOnNewDocument",
                {"source": _WATCH_RENDER_JS},
            )
            return
        except Exception:
            pass  # Firefox has the method and raises; try BiDi next.

    preload = "() => {" + _WATCH_RENDER_JS + "}"
    try:
        script = driver.script
        add = getattr(script, "pin", None) or getattr(script, "add_preload_script")
        add(preload)
        return
    except Exception as exc:
        raise PeakError(
            "watch_turnstile could not register its script. It needs a "
            "Chromium driver, or Firefox launched with "
            "options.enable_bidi = True. Reason: %s" % (exc,)
        )


def inject_token(driver, token: str) -> bool:
    """Inject a solved token into the page's Turnstile widget.

    Returns True when a success callback ran, False when only the
    ``cf-turnstile-response`` fields were filled.
    """
    _require_connected(driver)
    return bool(driver.execute_script(_INJECT_TOKEN_JS, token))


def solve_turnstile(
    driver,
    api_key: Optional[str] = None,
    proxy: Optional[str] = None,
    sitekey: Optional[str] = None,
    url: Optional[str] = None,
    task_type: Optional[str] = None,
    api_url: Optional[str] = None,
    timeout: float = 180.0,
    app_id: Optional[str] = None,
    sitekey_wait: float = 10.0,
) -> str:
    """Solve the Turnstile challenge on ``driver``'s current page.

    Reads the sitekey from the page (unless ``sitekey`` is given), asks Peak
    for a token, injects it, and returns the token. ``sitekey_wait`` is how
    many seconds to wait for a widget that has not loaded yet.

    ``api_key`` defaults to the ``PEAK_API_KEY`` environment variable.
    ``url`` defaults to ``driver.current_url``. ``proxy`` is forwarded to
    Peak so the token is minted from the same egress IP as the browser;
    omit it and Peak solves from its own IPs. ``task_type`` is picked from
    that: the proxied Turnstile task with a proxy, the proxyless one without.

    Raises :class:`~selenium_turnstile.peak.PeakError` if no sitekey is
    found or Peak cannot solve the challenge.
    """
    api_key = api_key or os.environ.get("PEAK_API_KEY")
    _require_connected(driver)

    if sitekey is None:
        sitekey = read_sitekey(driver, wait=sitekey_wait)
    if not sitekey:
        raise PeakError(
            "No Turnstile sitekey found on the page. Raise sitekey_wait= "
            "if the widget loads late, or pass sitekey= explicitly."
        )

    if url is None:
        url = driver.current_url

    client = PeakClient(
        api_key,
        api_url=api_url or DEFAULT_API_URL,
        proxy=proxy,
        timeout=timeout,
        app_id=app_id,
    )
    token = client.solve(sitekey, url, proxy=proxy, task_type=task_type)
    inject_token(driver, token)
    return token
