"""Error mapping tests. No network: Peak's replies are canned.

The reply bodies are copies of what api.peak.fo sent on 2026-12-21 and
2026-12-24. Run: ``python -m unittest discover -s tests -v``.
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from selenium_turnstile import PeakError, PeakProxyError, solve_turnstile  # noqa: E402
from selenium_turnstile import peak  # noqa: E402
from selenium_turnstile.peak import PeakClient, _proxy_host  # noqa: E402

SITEKEY = "0x4AAAAAAABkMYinukE8nzYS"
URL = "https://protected.example/login"

PROXY_REPLY = {
    "success": False,
    "error": "Proxy connection failed - verify proxy format (http://user:pass@ip:port) and availability",
    "error_code": "proxy_error",
    "task_id": "57ae8ca3-cfb1-406d-b8c7-b651c2aa22b8",
}
TIMEOUT_REPLY = {
    "success": False,
    "error": "Request timed out - try again or use a faster proxy",
    "error_code": "timeout",
    "task_id": "03ecced5-fc7d-484b-ba9f-1cab2a2dd682",
}
UNKNOWN_REPLY = {
    "success": False,
    "error": "Solve failed - please try again",
    "error_code": "unknown",
    "task_id": "c1a6e6a6-a8c0-4db3-b3a3-054693ddb2cb",
}
MISSING_FIELDS_REPLY = {
    "success": False,
    "error": "Missing required fields: sitekey, url, proxy",
    "error_code": "missing_fields",
}


class FakeResponse(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def replying(body, status=200):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

    def fake_urlopen(req, timeout=None):
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "error", {}, io.BytesIO(raw))
        return FakeResponse(raw)

    return mock.patch.object(peak.urllib.request, "urlopen", fake_urlopen)


def call(client_proxy=None, **kwargs):
    client = PeakClient("pk_test_key", proxy=client_proxy)
    return client.solve(SITEKEY, URL, **kwargs)


class ProxyErrorTests(unittest.TestCase):
    def test_proxy_error_with_a_proxy_names_the_host_and_hides_the_login(self):
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                call(proxy="http://scott:tiger@203.0.113.7:8080")
        exc = ctx.exception
        self.assertTrue(exc.proxy_sent)
        self.assertEqual(exc.error_code, "proxy_error")
        self.assertEqual(exc.status_code, 200)
        self.assertEqual(exc.task_id, PROXY_REPLY["task_id"])
        text = str(exc)
        self.assertTrue(text.startswith(PROXY_REPLY["error"]))
        self.assertIn("(203.0.113.7:8080)", text)
        self.assertNotIn("scott", text)
        self.assertNotIn("tiger", text)

    def test_proxy_set_on_the_client_counts_as_sent(self):
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                call(client_proxy="http://scott:tiger@proxy.example:3128")
        self.assertTrue(ctx.exception.proxy_sent)
        self.assertIn("(proxy.example:3128)", str(ctx.exception))
        self.assertNotIn("tiger", str(ctx.exception))

    def test_proxy_error_without_a_proxy_points_at_peak(self):
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                call()
        exc = ctx.exception
        self.assertFalse(exc.proxy_sent)
        self.assertIn("sent no proxy", str(exc))
        self.assertIn(peak.STATUS_URL, str(exc))
        self.assertNotIn("curl", str(exc))

    def test_proxy_error_is_still_a_peak_error(self):
        self.assertTrue(issubclass(PeakProxyError, PeakError))
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakError):
                call(proxy="http://203.0.113.7:8080")

    def test_proxy_in_a_format_urlsplit_cannot_read(self):
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                call(proxy="203.0.113.7:8080:scott:tiger")
        self.assertIn("the proxy you passed.", str(ctx.exception))
        self.assertNotIn("tiger", str(ctx.exception))

    def test_proxy_host(self):
        self.assertEqual(_proxy_host("http://u:p@proxy.example:3128"), "proxy.example:3128")
        self.assertEqual(_proxy_host("u:p@10.0.0.1:1080"), "10.0.0.1:1080")
        self.assertEqual(_proxy_host("socks5://10.0.0.1:1080"), "10.0.0.1:1080")
        self.assertEqual(_proxy_host("http://proxy.example"), "proxy.example")
        self.assertIsNone(_proxy_host("1.2.3.4:8080:u:p"))
        self.assertIsNone(_proxy_host(""))

    def test_solve_turnstile_raises_it_through_a_driver(self):
        class Driver:
            current_url = URL

            def execute_script(self, script, *args):
                return None

        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                solve_turnstile(
                    Driver(),
                    api_key="pk_test_key",
                    sitekey=SITEKEY,
                    proxy="http://scott:tiger@203.0.113.7:8080",
                )
        self.assertTrue(ctx.exception.proxy_sent)
        self.assertNotIn("tiger", str(ctx.exception))


class OtherReplyTests(unittest.TestCase):
    def test_timeout_and_unknown_stay_plain_peak_errors_with_fields(self):
        for reply in (TIMEOUT_REPLY, UNKNOWN_REPLY):
            with self.subTest(code=reply["error_code"]):
                with replying(reply):
                    with self.assertRaises(PeakError) as ctx:
                        call(proxy="http://203.0.113.7:8080")
                exc = ctx.exception
                self.assertIs(type(exc), PeakError)
                self.assertEqual(str(exc), reply["error"])
                self.assertEqual(exc.error_code, reply["error_code"])
                self.assertEqual(exc.status_code, 200)
                self.assertEqual(exc.task_id, reply["task_id"])

    def test_http_error_keeps_its_text_and_gains_fields(self):
        with replying(MISSING_FIELDS_REPLY, status=400):
            with self.assertRaises(PeakError) as ctx:
                call()
        exc = ctx.exception
        self.assertIs(type(exc), PeakError)
        self.assertEqual(str(exc), MISSING_FIELDS_REPLY["error"])
        self.assertEqual(exc.error_code, "missing_fields")
        self.assertEqual(exc.status_code, 400)
        self.assertIsNone(exc.task_id)

    def test_http_error_with_a_body_that_is_no_json(self):
        with replying(b"<html>502 Bad Gateway</html>", status=502):
            with self.assertRaises(PeakError) as ctx:
                call()
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertIsNone(ctx.exception.error_code)
        self.assertIn("non-JSON", str(ctx.exception))

    def test_reply_without_a_code(self):
        with replying({"success": False, "error": "insufficient balance"}):
            with self.assertRaises(PeakError) as ctx:
                call()
        self.assertEqual(str(ctx.exception), "insufficient balance")
        self.assertIsNone(ctx.exception.error_code)
        self.assertIsNone(ctx.exception.task_id)

    def test_json_that_is_no_object(self):
        with replying(["x"]):
            with self.assertRaises(PeakError):
                call()

    def test_patched_post_leaves_the_status_empty(self):
        client = PeakClient("pk_test_key")
        with mock.patch.object(PeakClient, "_post", return_value=dict(PROXY_REPLY)):
            with self.assertRaises(PeakProxyError) as ctx:
                client.solve(SITEKEY, URL)
        self.assertIsNone(ctx.exception.status_code)
        self.assertEqual(ctx.exception.error_code, "proxy_error")

    def test_errors_raised_before_any_request_have_empty_fields(self):
        exc = PeakError("boom")
        self.assertEqual(str(exc), "boom")
        self.assertIsNone(exc.error_code)
        self.assertIsNone(exc.status_code)
        self.assertIsNone(exc.task_id)

    def test_success_still_returns_the_token(self):
        with replying({"success": True, "data": {"token": "XXXX.TEST"}}):
            self.assertEqual(call(), "XXXX.TEST")


if __name__ == "__main__":
    unittest.main()
