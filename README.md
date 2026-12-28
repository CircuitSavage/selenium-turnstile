<a href="https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=selenium-turnstile">
  <img src="https://raw.githubusercontent.com/CircuitSavage/selenium-turnstile/main/assets/peak-banner.png" alt="Peak: solve Cloudflare Turnstile and the 5-second challenge" width="100%">
</a>

# selenium-turnstile

**selenium-turnstile** is a Selenium helper that solves Cloudflare Turnstile by injecting a Peak-solved token, so a protected form or navigation proceeds without a real mouse click.

## Why

SeleniumBase's UC-mode click-solve (`uc_gui_click_captcha`) drives a physical click on the widget, which needs a real display and fails headless on datacenter IPs. undetected-chromedriver has no click-solve at all and gets stuck in the "Just a moment" loop, reloading the interstitial again and again.

This helper skips the click. It reads the sitekey from the page, gets a token from Peak, and injects that token as the `cf-turnstile-response` value and calls the widget's success callback. You need a Peak API key and one function call.

## Powered by Peak

This package uses [Peak](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=selenium-turnstile) to solve Turnstile.
- Solves Cloudflare Turnstile and the 5-second challenge
- $0.90 per 1,000 successful Turnstile solves, down to $0.35 at volume
- You pay only for solves that land. 1,000 free solves to start, no card.
→ [Get your free API key](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=selenium-turnstile) · [Docs](https://peak.fo/docs/turnstile?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=selenium-turnstile) · [Pricing](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=selenium-turnstile#pricing)

## Install

```bash
pip install selenium-turnstile selenium
```

## Quickstart

```python
import os
from selenium import webdriver
from selenium_turnstile import solve_turnstile

os.environ["PEAK_API_KEY"] = "pk_your_api_key"

driver = webdriver.Chrome()
driver.get("https://protected.example/login")

# Reads the sitekey from the page, solves via Peak, injects the token.
token = solve_turnstile(driver)

driver.find_element("css selector", "form").submit()
```

The same call works on an undetected-chromedriver `Chrome` and a SeleniumBase `Driver`. SeleniumBase's UC Mode and CDP Mode need one extra step; see [undetected-chromedriver and SeleniumBase](#undetected-chromedriver-and-seleniumbase).

## Widgets drawn with `turnstile.render()`

Many sites build the widget from JavaScript. The page then has no `data-sitekey` and no `data-callback` attribute, the iframe sits in a closed shadow root, and the success callback is a closure only the site's script can reach. React and Next.js forms are the usual case.

Version 0.2.3 reads the sitekey on these pages with no extra code. To run the site's callback too, call `watch_turnstile(driver)` once before `driver.get()`:

```python
import os, time
from selenium import webdriver
from selenium_turnstile import solve_turnstile, watch_turnstile

os.environ["PEAK_API_KEY"] = "pk_your_api_key"

driver = webdriver.Chrome()
watch_turnstile(driver)                      # before the first get()
driver.get("https://peak.fo/demo/cloudflare-turnstile")

solve_turnstile(driver)                      # sitekey and callback come from the recorded render() call

submit = [b for b in driver.find_elements("css selector", "button") if b.text.strip() == "Submit"][0]
submit.click()
time.sleep(3)
print("Verified valid" in driver.find_element("css selector", "body").text)   # True
```

That snippet runs as written against Peak's public [Turnstile demo page](https://peak.fo/demo/cloudflare-turnstile), which renders its widget this way. Skip the watch there and the hidden field still gets the token, but the page's own token box stays empty and Submit answers "That is not a valid token".

The watch adds a script that wraps `turnstile.render` and keeps each call's `sitekey` and `callback` on the page. Chrome, Edge, undetected-chromedriver and SeleniumBase register it through the DevTools command `Page.addScriptToEvaluateOnNewDocument`. Firefox registers it as a WebDriver BiDi preload script, so launch Firefox with `options.enable_bidi = True`.

## undetected-chromedriver and SeleniumBase

Checked on undetected-chromedriver 3.5.5 and SeleniumBase 4.60.5, both with headless Chrome 158, against the demo page above.

**undetected-chromedriver.** `uc.Chrome()` behaves like plain Selenium: `watch_turnstile(driver)`, `driver.get(url)`, `solve_turnstile(driver)`.

**SeleniumBase.** `Driver()` and `Driver(uc=True)` behave the same way as long as you open the page with `driver.get(url)`. The stealth opens differ:

| How you opened the page | What happens | What to do |
| --- | --- | --- |
| `driver.uc_open(url)` or `driver.uc_open_with_reconnect(url)` | SeleniumBase loads the URL in a new tab. The script `watch_turnstile` registered stays with the old tab, so a `render()` callback does not run. The sitekey is read and the hidden field is filled as usual. | Call `watch_turnstile(driver)` after the open, then `driver.refresh()`. |
| `sb.open(url)` inside `with SB(uc=True)`, or `sb.activate_cdp_mode(url)` | chromedriver is detached from Chrome, and every WebDriver call fails. 0.2.4 raises a `PeakError` that says so. Older versions let urllib3's "connection refused" error through. | Call `sb.connect()`, then `watch_turnstile(sb.driver)` and `sb.driver.refresh()`. |

```python
import os
from seleniumbase import SB
from selenium_turnstile import solve_turnstile, watch_turnstile

os.environ["PEAK_API_KEY"] = "pk_your_api_key"

with SB(uc=True, headless=True) as sb:
    sb.open("https://peak.fo/demo/cloudflare-turnstile")
    sb.connect()                     # UC Mode left chromedriver detached
    watch_turnstile(sb.driver)
    sb.driver.refresh()              # the watch starts with this load
    solve_turnstile(sb.driver)
```

A form that only reads the hidden `cf-turnstile-response` field needs no watch and no reload: connect, then call `solve_turnstile`.

## How it works

1. **Read the sitekey.** `find_element` looks for the `data-sitekey` attribute on the `.cf-turnstile` widget. A widget drawn with `turnstile.render()` has no such attribute, so an `execute_script` lookup checks the calls `watch_turnstile` recorded and then the browser's resource timing list, where the widget iframe's URL carries the sitekey as a path segment. The helper keeps looking for up to `sitekey_wait` seconds (10 by default) so a late widget is not missed.
2. **Solve via Peak.** `POST https://api.peak.fo/solve` with the sitekey and `url=driver.current_url`. With `proxy=` the helper sends `task_type: "turnstiletask"` and Peak mints the token from your browser's egress IP. With no proxy it sends `task_type: "turnstiletaskproxyless"` and Peak solves from its own IPs. Both cost the same.
3. **Inject the token.** `execute_script` sets every `cf-turnstile-response` field, fires `input`/`change` events, and calls the widget's `data-callback` success handler, plus any callback `watch_turnstile` recorded from a `render()` call, so the form or navigation continues.

## API

```python
solve_turnstile(
    driver,               # any Selenium-like WebDriver
    api_key=None,         # defaults to env PEAK_API_KEY
    proxy=None,           # optional http://user:pass@ip:port, forwarded to Peak
    sitekey=None,         # override auto-detection
    sitekey_wait=10.0,    # seconds to wait for a widget that loads late
    url=None,             # defaults to driver.current_url
    task_type=None,       # picked for you: proxied task with proxy=, proxyless without
    timeout=180.0,
    app_id=None,          # optional; earns you a share of each solve
) -> str                  # the injected token
```

```python
watch_turnstile(driver)   # call once before driver.get(); records turnstile.render() calls
```

Helpers `read_sitekey(driver, wait=0)`, `inject_token(driver, token)` and `sitekey_from_src(url)` are exposed for finer control. `inject_token` returns `True` if a success callback ran.

The API key is read from the `PEAK_API_KEY` environment variable by default; you can also pass `api_key=`. Never hardcode a real key.

## Earn with your app ID

Pass `app_id="app_your_id"` (or set the `PEAK_APP_ID` environment variable) to earn 5% of every solve routed through this package, paid as Peak solve credit. It is optional and does not change whether a solve succeeds or how fast it returns.

```python
solve_turnstile(driver, app_id="app_your_id")   # or: export PEAK_APP_ID=app_your_id
```

Create an app id at [peak.fo/dashboard/developer](https://peak.fo/dashboard/developer); details at [peak.fo/earn](https://peak.fo/earn).

## Troubleshooting

Every failure raises `PeakError`. The message tells you which step broke. From 0.2.5 the error also carries three fields copied from Peak's reply: `error_code` (such as `timeout`, `proxy_error` or `missing_fields`), `status_code` (the HTTP status) and `task_id`. A field is `None` if Peak sent no value for it, and on errors raised before any request went out, such as a missing sitekey.

`PeakProxyError` is a subclass raised for `proxy_error`. Its `proxy_sent` field is `True` if the call passed a `proxy`.

```python
from selenium_turnstile import PeakError, PeakProxyError, solve_turnstile

try:
    solve_turnstile(driver, proxy=proxy)
except PeakProxyError as exc:
    if not exc.proxy_sent:
        raise                      # Peak's own proxy failed, yours is not the cause
    proxy = next_proxy()           # your code: pick another proxy, then call again
except PeakError as exc:
    print(exc.error_code, exc.status_code, exc.task_id)
    raise
```

- **`PeakError: Missing required fields: sitekey, url, proxy`.** You are on 0.2.1 or older and called `solve_turnstile` with no `proxy=`. Those versions sent the proxied task every time, and Peak's API refuses that task when the proxy is absent. Run `pip install -U selenium-turnstile`: 0.2.2 sends the proxyless task when you pass no proxy.
- **`PeakError: No Turnstile sitekey found on the page.`** On 0.2.2 and older this error came up on every page that draws the widget with `turnstile.render()`: those versions looked for a `data-sitekey` attribute or a `sitekey:` literal in the markup, and a bundled script leaves neither. They also looked once, with no wait. Upgrade with `pip install -U selenium-turnstile`. On 0.2.3 the error means no widget loaded within `sitekey_wait` seconds. Raise that value for a slow page, or pass `sitekey=` yourself. [How to find a Cloudflare Turnstile sitekey](https://blog.peak.fo/how-to-find-a-cloudflare-turnstile-sitekey/) shows where sites hide it.
- **`PeakError: No Peak API key.`** Neither `api_key=` nor `PEAK_API_KEY` held a key. Keys start with `pk_`; the free one comes from the [dashboard](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=selenium-turnstile).
- **`PeakError: Peak request failed: ...`** The request never reached Peak. Check DNS, the firewall, and any `HTTPS_PROXY` variable in the environment, since `urllib` honours it.
- **`PeakProxyError: Proxy connection failed - verify proxy format (http://user:pass@ip:port) and availability`.** Peak could not open a connection through a proxy, and the rest of the message says which one. If you passed `proxy=`, the message names its host and port: test that proxy with `curl -x` from your own machine and retry with one that answers. In our tests in December 2026 a proxy host name that did not resolve got this reply in 0.1 seconds, and an address that dropped every packet got it after 4 to 22 seconds on some calls and a `timeout` after about 50 seconds on others. If you passed no proxy, the proxy that failed belongs to Peak and no change on your side fixes it: check the [status channel](https://t.me/peakfostatus) and retry later. On 0.2.4 and older the same reply surfaces as a plain `PeakError` with the first sentence only. The `proxy_error` reply cost nothing in our billing check on 2026-12-24.
- **`PeakError` with Peak's own reason, or `Peak solve failed`.** Peak answered with `success: false`. Common causes: an empty balance, or a sitekey that does not belong to the URL. Read `error_code` on the exception to tell them apart in code. Peak does not bill a failed solve. The [Cloudflare Turnstile error codes](https://blog.peak.fo/cloudflare-turnstile-error-codes/) post covers the widget-side codes (110200, 300030, 600010 and the rest).
- **The token is in the field and the page ignores it.** The site passed a closure to `turnstile.render({callback: ...})`, so there is no `data-callback` name to call and the page's own state never learns about the token. Call `watch_turnstile(driver)` before `driver.get()` and the helper runs that closure with the token (see [Widgets drawn with `turnstile.render()`](#widgets-drawn-with-turnstilerender)). [cf-turnstile-response is empty](https://blog.peak.fo/cf-turnstile-response-empty/) and [the cf-turnstile-response token explained](https://blog.peak.fo/the-cf-turnstile-response-token-explained/) cover the field.
- **`PeakError: The driver is disconnected from Chrome`**, or on 0.2.3 and older a urllib3 `MaxRetryError` with "connection refused" on `localhost`. SeleniumBase's UC Mode or CDP Mode detached chromedriver. Call `sb.connect()` (or `driver.connect()`) and run the helper again. The [SeleniumBase section](#undetected-chromedriver-and-seleniumbase) has the full order of calls.
- **`PeakError: watch_turnstile could not register its script.`** The driver offered no way to add a script before page load. Chromium drivers work as launched. Firefox needs `options.enable_bidi = True` on its `FirefoxOptions`.
- **The submit returns 403 or the form page again.** The site refused the token. A token is single-use and expires 300 seconds after Cloudflare issues it, so submit right away. Pass `proxy=` with the browser's own egress so Peak mints the token from the address that submits it. [Cloudflare Turnstile 403](https://blog.peak.fo/cloudflare-turnstile-403-scraper-fix/) covers the refusal.
- **`driver.get()` lands on "Just a moment..." and never leaves.** That page is the managed 5-second challenge, a separate check from the Turnstile widget. It wants a `cf_clearance` cookie, and this helper injects widget tokens. [Turnstile token vs cookie](https://blog.peak.fo/cloudflare-turnstile-token-vs-cookie/) explains the difference, and [the Cloudflare 5-second challenge explained](https://blog.peak.fo/the-cloudflare-5-second-challenge-explained/) covers the interstitial.

Two longer reads for this stack: [How to solve Cloudflare Turnstile in Selenium (Python)](https://blog.peak.fo/solve-cloudflare-turnstile-in-selenium-python/) and the [2026 Turnstile developer guide](https://blog.peak.fo/how-to-solve-cloudflare-turnstile-in-2026-dev-guide/).

## Related

Same pattern for other stacks: [playwright-turnstile](https://github.com/CircuitSavage/playwright-turnstile) · [patchright-turnstile](https://github.com/CircuitSavage/patchright-turnstile) · [nodriver-turnstile](https://github.com/CircuitSavage/nodriver-turnstile) · [camoufox-turnstile](https://github.com/CircuitSavage/camoufox-turnstile) · [pydoll-turnstile](https://github.com/CircuitSavage/pydoll-turnstile) · [drissionpage-turnstile](https://github.com/CircuitSavage/drissionpage-turnstile) · [botasaurus-turnstile](https://github.com/CircuitSavage/botasaurus-turnstile) · [scrapling-turnstile](https://github.com/CircuitSavage/scrapling-turnstile) · [scrapy-turnstile](https://github.com/CircuitSavage/scrapy-turnstile) · [cloudscraper-turnstile](https://github.com/CircuitSavage/cloudscraper-turnstile) (a `requests.Session` drop-in, no browser) · [turnstile-curl](https://github.com/CircuitSavage/turnstile-curl) · [crawlee-turnstile](https://github.com/CircuitSavage/crawlee-turnstile) · [puppeteer-extra-plugin-turnstile](https://github.com/CircuitSavage/puppeteer-extra-plugin-turnstile) · [browser-use-turnstile](https://github.com/CircuitSavage/browser-use-turnstile) · [crawl4ai-turnstile](https://github.com/CircuitSavage/crawl4ai-turnstile). Full list in [awesome-turnstile-solvers](https://github.com/CircuitSavage/awesome-turnstile-solvers).

[cloudflare-turnstile-reversed](https://github.com/CircuitSavage/cloudflare-turnstile-reversed) documents the challenge flow, the widget parameters and the fingerprinting the widget runs before it hands out a token.

## Legitimate use

For automation, QA, and scraping public data you are allowed to access. Respect each target's Terms of Service and robots directives, and do not use this for credential-stuffing or other abuse.

## License

MIT. See [LICENSE](./LICENSE).
