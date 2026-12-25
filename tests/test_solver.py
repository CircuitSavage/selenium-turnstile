"""Unit tests for selenium-turnstile.

These mock Peak's HTTP response and use a fake WebDriver, so they need
neither a live Peak key nor a real browser. Run with::

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

# Make the package importable when run from the repo root or tests/ dir.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from selenium_turnstile import PeakError, solve_turnstile  # noqa: E402
from selenium_turnstile.peak import PeakClient  # noqa: E402

SAMPLE_SITEKEY = "0x4AAAAAAADnPIDROzbs0Aaj"
SAMPLE_URL = "https://protected.example/login"
TEST_TOKEN = "XXXX.TEST"


class FakeElement:
    """Stands in for a Selenium WebElement carrying data-sitekey."""

    def __init__(self, sitekey):
        self._sitekey = sitekey

    def get_attribute(self, name):
        if name == "data-sitekey":
            return self._sitekey
        return None


class FakeDriver:
    """Minimal WebDriver double.

    Records every execute_script call so tests can assert the injection,
    and returns a sitekey-bearing element from find_element.
    """

    def __init__(self, sitekey=SAMPLE_SITEKEY, url=SAMPLE_URL):
        self.current_url = url
        self._sitekey = sitekey
        self.find_element_calls = []
        self.execute_script_calls = []

    def find_element(self, by, value):
        self.find_element_calls.append((by, value))
        if self._sitekey is None:
            raise RuntimeError("no such element")
        return FakeElement(self._sitekey)

    def execute_script(self, script, *args):
        self.execute_script_calls.append((script, args))
        # The sitekey-scan fallback expects a return value; injection ignores it.
        if "querySelector('[data-sitekey]')" in script:
            return self._sitekey
        return True


def _peak_success(*_args, **_kwargs):
    return {"success": True, "data": {"token": TEST_TOKEN}, "cost": 0.001}


class SolveTurnstileTests(unittest.TestCase):
    def test_reads_sitekey_calls_peak_and_injects(self):
        driver = FakeDriver()
        with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
            token = solve_turnstile(driver, api_key="pk_test_key")

        # Token returned unchanged from the mocked Peak response.
        self.assertEqual(token, TEST_TOKEN)

        # Sitekey was read from the DOM via find_element.
        self.assertTrue(driver.find_element_calls)

        # Peak was called exactly once with the correct body.
        self.assertEqual(post.call_count, 1)
        payload = post.call_args.args[0]
        # No proxy: the proxyless task, the only one Peak accepts without one.
        self.assertEqual(payload["task_type"], "turnstiletaskproxyless")
        self.assertEqual(payload["sitekey"], SAMPLE_SITEKEY)
        self.assertEqual(payload["url"], SAMPLE_URL)
        self.assertNotIn("proxy", payload)  # omitted when not provided

        # Token was injected via execute_script, passed as the script arg.
        inject_calls = [
            c for c in driver.execute_script_calls if TEST_TOKEN in c[1]
        ]
        self.assertEqual(len(inject_calls), 1)
        script, args = inject_calls[0]
        self.assertIn("cf-turnstile-response", script)
        self.assertEqual(args, (TEST_TOKEN,))

    def test_proxy_forwarded_to_peak(self):
        driver = FakeDriver()
        proxy = "http://user:pass@1.2.3.4:8080"
        with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
            solve_turnstile(driver, api_key="pk_test_key", proxy=proxy)
        payload = post.call_args.args[0]
        self.assertEqual(payload["proxy"], proxy)

    def test_api_key_from_env(self):
        driver = FakeDriver()
        with mock.patch.dict(os.environ, {"PEAK_API_KEY": "pk_env_key"}):
            with mock.patch.object(PeakClient, "_post", side_effect=_peak_success):
                token = solve_turnstile(driver)
        self.assertEqual(token, TEST_TOKEN)

    def test_app_id_omitted_by_default(self):
        driver = FakeDriver()
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
                solve_turnstile(driver, api_key="pk_test_key")
        self.assertNotIn("appId", post.call_args.args[0])

    def test_app_id_forwarded_when_passed(self):
        driver = FakeDriver()
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
                solve_turnstile(driver, api_key="pk_test_key", app_id="app_abc123")
        self.assertEqual(post.call_args.args[0]["appId"], "app_abc123")

    def test_app_id_from_env(self):
        driver = FakeDriver()
        env = {"PEAK_API_KEY": "pk_env_key", "PEAK_APP_ID": "app_env"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
                solve_turnstile(driver)
        self.assertEqual(post.call_args.args[0]["appId"], "app_env")

    def test_sitekey_fallback_via_execute_script(self):
        # find_element finds nothing; the JS DOM scan supplies the sitekey.
        driver = FakeDriver(sitekey=None)
        driver._sitekey = None

        def exec_script(script, *args):
            driver.execute_script_calls.append((script, args))
            if "querySelector('[data-sitekey]')" in script:
                return SAMPLE_SITEKEY
            return True

        driver.execute_script = exec_script
        with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
            token = solve_turnstile(driver, api_key="pk_test_key")
        self.assertEqual(token, TEST_TOKEN)
        self.assertEqual(post.call_args.args[0]["sitekey"], SAMPLE_SITEKEY)

    def test_missing_sitekey_raises(self):
        driver = FakeDriver(sitekey=None)
        driver.execute_script = lambda script, *args: None
        with self.assertRaises(PeakError):
            solve_turnstile(driver, api_key="pk_test_key", sitekey_wait=0)

    def test_peak_failure_raises(self):
        driver = FakeDriver()
        fail = {"success": False, "error": "insufficient balance"}
        with mock.patch.object(PeakClient, "_post", return_value=fail):
            with self.assertRaises(PeakError):
                solve_turnstile(driver, api_key="pk_test_key")

    def test_no_api_key_raises(self):
        driver = FakeDriver()
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(PeakError):
                solve_turnstile(driver)


class TaskTypeSelectionTests(unittest.TestCase):
    """Peak rejects ``turnstiletask`` without a proxy (HTTP 400)."""

    def test_no_proxy_sends_proxyless_task(self):
        from selenium_turnstile.peak import build_solve_payload

        payload = build_solve_payload("0xKEY", "https://example.com/")
        self.assertEqual(payload["task_type"], "turnstiletaskproxyless")
        self.assertNotIn("proxy", payload)

    def test_proxy_sends_proxied_task(self):
        from selenium_turnstile.peak import build_solve_payload

        payload = build_solve_payload(
            "0xKEY", "https://example.com/", proxy="http://u:p@1.2.3.4:8080"
        )
        self.assertEqual(payload["task_type"], "turnstiletask")
        self.assertEqual(payload["proxy"], "http://u:p@1.2.3.4:8080")

    def test_explicit_proxied_task_without_proxy_falls_back(self):
        from selenium_turnstile.peak import build_solve_payload

        payload = build_solve_payload(
            "0xKEY", "https://example.com/", task_type="turnstiletask"
        )
        self.assertEqual(payload["task_type"], "turnstiletaskproxyless")

    def test_client_level_proxy_selects_proxied_task(self):
        client = PeakClient("pk_test_key", proxy="http://u:p@1.2.3.4:8080")
        with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
            client.solve("0xKEY", "https://example.com/")
        self.assertEqual(post.call_args.args[0]["task_type"], "turnstiletask")


FRAME_SRC = (
    "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/"
    "turnstile/f/av0/rch/u19bg/" + SAMPLE_SITEKEY + "/auto/fbE/new/normal"
)


class ScriptedDriver:
    """Driver whose sitekey lookup returns a scripted series of values."""

    current_url = SAMPLE_URL

    def __init__(self, lookups):
        self._lookups = list(lookups)
        self.inject_calls = []
        self.lookup_count = 0

    def find_element(self, by, value):
        raise RuntimeError("no such element")

    def execute_script(self, script, *args):
        if args:
            self.inject_calls.append((script, args))
            return True
        self.lookup_count += 1
        if len(self._lookups) > 1:
            return self._lookups.pop(0)
        return self._lookups[0]


class SitekeyFromSrcTests(unittest.TestCase):
    def test_path_form(self):
        from selenium_turnstile import sitekey_from_src

        self.assertEqual(sitekey_from_src(FRAME_SRC), SAMPLE_SITEKEY)

    def test_path_form_at_end_of_url(self):
        from selenium_turnstile import sitekey_from_src

        src = "https://challenges.cloudflare.com/x/rch/abcde/" + SAMPLE_SITEKEY
        self.assertEqual(sitekey_from_src(src), SAMPLE_SITEKEY)

    def test_query_form(self):
        from selenium_turnstile import sitekey_from_src

        src = "https://challenges.cloudflare.com/turnstile/if?sitekey=0x4AAA%5Fbb&x=1"
        self.assertEqual(sitekey_from_src(src), "0x4AAA_bb")

    def test_other_hosts_and_empty_values(self):
        from selenium_turnstile import sitekey_from_src

        self.assertIsNone(sitekey_from_src(None))
        self.assertIsNone(sitekey_from_src(""))
        self.assertIsNone(sitekey_from_src("https://example.com/" + SAMPLE_SITEKEY))
        self.assertIsNone(
            sitekey_from_src("https://challenges.cloudflare.com/turnstile/v0/api.js")
        )


class ExplicitRenderTests(unittest.TestCase):
    """Widgets drawn with turnstile.render() carry no data-sitekey."""

    def test_frame_url_from_lookup_is_parsed(self):
        from selenium_turnstile import read_sitekey

        self.assertEqual(read_sitekey(ScriptedDriver([FRAME_SRC])), SAMPLE_SITEKEY)

    def test_solve_sends_parsed_sitekey(self):
        driver = ScriptedDriver([FRAME_SRC])
        with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
            solve_turnstile(driver, api_key="pk_test_key")
        self.assertEqual(post.call_args.args[0]["sitekey"], SAMPLE_SITEKEY)
        self.assertEqual(len(driver.inject_calls), 1)

    def test_lookup_script_covers_every_source(self):
        from selenium_turnstile.solver import _READ_SITEKEY_JS

        self.assertIn("__stWidgets", _READ_SITEKEY_JS)
        self.assertIn("getEntriesByType('resource')", _READ_SITEKEY_JS)
        self.assertIn("initiatorType === 'iframe'", _READ_SITEKEY_JS)

    def test_waits_for_a_late_widget(self):
        from selenium_turnstile import read_sitekey

        driver = ScriptedDriver([None, None, FRAME_SRC])
        with mock.patch("selenium_turnstile.solver.time.sleep") as sleep:
            self.assertEqual(read_sitekey(driver, wait=5), SAMPLE_SITEKEY)
        self.assertEqual(driver.lookup_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_single_check_by_default(self):
        from selenium_turnstile import read_sitekey

        driver = ScriptedDriver([None, FRAME_SRC])
        self.assertIsNone(read_sitekey(driver))
        self.assertEqual(driver.lookup_count, 1)

    def test_lookup_error_is_not_fatal(self):
        from selenium_turnstile import read_sitekey

        driver = ScriptedDriver([None])

        def boom(script, *args):
            raise RuntimeError("javascript error")

        driver.execute_script = boom
        self.assertIsNone(read_sitekey(driver))

    def test_inject_script_runs_recorded_callbacks(self):
        from selenium_turnstile.solver import _INJECT_TOKEN_JS

        self.assertIn("__stWidgets", _INJECT_TOKEN_JS)
        self.assertIn("w.callback(token)", _INJECT_TOKEN_JS)

    def test_inject_token_reports_callback(self):
        from selenium_turnstile import inject_token

        class D:
            def __init__(self, result):
                self.result = result

            def execute_script(self, script, *args):
                return self.result

        self.assertTrue(inject_token(D(True), TEST_TOKEN))
        self.assertFalse(inject_token(D(False), TEST_TOKEN))
        self.assertFalse(inject_token(D(None), TEST_TOKEN))


class WatchTurnstileTests(unittest.TestCase):
    def test_chromium_registers_through_cdp(self):
        from selenium_turnstile import watch_turnstile
        from selenium_turnstile.solver import _WATCH_RENDER_JS

        calls = []

        class Chromium:
            def execute_cdp_cmd(self, cmd, params):
                calls.append((cmd, params))
                return {"identifier": "1"}

        watch_turnstile(Chromium())
        self.assertEqual(
            calls,
            [("Page.addScriptToEvaluateOnNewDocument", {"source": _WATCH_RENDER_JS})],
        )

    def test_firefox_registers_a_bidi_preload_script(self):
        from selenium_turnstile import watch_turnstile
        from selenium_turnstile.solver import _WATCH_RENDER_JS

        pinned = []

        class Script:
            def pin(self, source):
                pinned.append(source)
                return "id"

        class Firefox:
            script = Script()

            def execute_cdp_cmd(self, cmd, params):
                raise RuntimeError("CDP support for Firefox has been removed.")

        watch_turnstile(Firefox())
        self.assertEqual(pinned, ["() => {" + _WATCH_RENDER_JS + "}"])

    def test_driver_with_no_route_raises_peak_error(self):
        from selenium_turnstile import watch_turnstile

        with self.assertRaises(PeakError):
            watch_turnstile(object())

    def test_script_never_defines_window_turnstile(self):
        # api.js will not load when "turnstile" is already in window.
        from selenium_turnstile.solver import _WATCH_RENDER_JS

        self.assertNotIn("defineProperty", _WATCH_RENDER_JS)
        self.assertNotIn("window.turnstile =", _WATCH_RENDER_JS)
        self.assertIn("window.top !== window", _WATCH_RENDER_JS)


class DisconnectedDriverTests(unittest.TestCase):
    """SeleniumBase UC Mode and CDP Mode detach chromedriver from Chrome."""

    def _driver(self, connected, as_method=True):
        driver = FakeDriver()
        if as_method:
            driver.is_connected = lambda: connected
        else:
            driver._is_connected = connected
        return driver

    def test_solve_raises_before_any_driver_or_peak_call(self):
        driver = self._driver(False)
        with mock.patch.object(PeakClient, "_post", side_effect=_peak_success) as post:
            with self.assertRaises(PeakError) as ctx:
                solve_turnstile(driver, api_key="pk_test")
        self.assertIn("disconnected", str(ctx.exception))
        self.assertIn("connect()", str(ctx.exception))
        post.assert_not_called()
        self.assertEqual(driver.find_element_calls, [])
        self.assertEqual(driver.execute_script_calls, [])

    def test_helpers_raise_too(self):
        from selenium_turnstile import inject_token, read_sitekey, watch_turnstile

        for call in (
            lambda d: read_sitekey(d),
            lambda d: inject_token(d, TEST_TOKEN),
            lambda d: watch_turnstile(d),
        ):
            with self.assertRaises(PeakError):
                call(self._driver(False))

    def test_private_flag_is_read_when_there_is_no_method(self):
        with self.assertRaises(PeakError):
            solve_turnstile(self._driver(False, as_method=False), api_key="pk_test")

    def test_connected_driver_solves(self):
        for as_method in (True, False):
            driver = self._driver(True, as_method=as_method)
            with mock.patch.object(PeakClient, "_post", side_effect=_peak_success):
                self.assertEqual(solve_turnstile(driver, api_key="pk_test"), TEST_TOKEN)

    def test_probe_that_raises_is_ignored(self):
        driver = FakeDriver()

        def boom():
            raise RuntimeError("no probe")

        driver.is_connected = boom
        with mock.patch.object(PeakClient, "_post", side_effect=_peak_success):
            self.assertEqual(solve_turnstile(driver, api_key="pk_test"), TEST_TOKEN)


if __name__ == "__main__":
    unittest.main(verbosity=2)
