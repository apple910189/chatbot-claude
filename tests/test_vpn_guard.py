"""vpn_guard 的 unittest：mock urlopen，涵蓋 200/401/403/timeout/快取/開關行為。"""

import os
import unittest
import urllib.error
from unittest import mock

import vpn_guard


def _http_error(code):
    return urllib.error.HTTPError(
        url="https://api.anthropic.com/v1/models", code=code, msg="", hdrs=None, fp=None
    )


class FakeResponse:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ProbeTests(unittest.TestCase):
    def setUp(self):
        vpn_guard.reset_cache()

    def test_200_is_reachable(self):
        with mock.patch("vpn_guard.urllib.request.urlopen", return_value=FakeResponse(200)):
            self.assertTrue(vpn_guard.probe())

    def test_401_is_reachable(self):
        with mock.patch("vpn_guard.urllib.request.urlopen", side_effect=_http_error(401)):
            self.assertTrue(vpn_guard.probe())

    def test_403_is_unreachable(self):
        with mock.patch("vpn_guard.urllib.request.urlopen", side_effect=_http_error(403)):
            self.assertFalse(vpn_guard.probe())

    def test_timeout_is_unreachable(self):
        with mock.patch("vpn_guard.urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            self.assertFalse(vpn_guard.probe())

    def test_urlerror_is_unreachable(self):
        with mock.patch(
            "vpn_guard.urllib.request.urlopen",
            side_effect=urllib.error.URLError("no route to host"),
        ):
            self.assertFalse(vpn_guard.probe())


class CacheTests(unittest.TestCase):
    def setUp(self):
        vpn_guard.reset_cache()

    def test_result_is_cached_within_max_age(self):
        with mock.patch(
            "vpn_guard.urllib.request.urlopen", return_value=FakeResponse(200)
        ) as m:
            self.assertTrue(vpn_guard.check_route(max_age=30))
            self.assertTrue(vpn_guard.check_route(max_age=30))
            self.assertEqual(m.call_count, 1)

    def test_max_age_zero_bypasses_cache(self):
        with mock.patch(
            "vpn_guard.urllib.request.urlopen", return_value=FakeResponse(200)
        ) as m:
            self.assertTrue(vpn_guard.check_route(max_age=0))
            self.assertTrue(vpn_guard.check_route(max_age=0))
            self.assertEqual(m.call_count, 2)

    def test_failure_result_is_cached_too(self):
        with mock.patch(
            "vpn_guard.urllib.request.urlopen",
            side_effect=urllib.error.URLError("down"),
        ) as m:
            self.assertFalse(vpn_guard.check_route(max_age=30))
            self.assertFalse(vpn_guard.check_route(max_age=30))
            self.assertEqual(m.call_count, 1)


class EnsureRouteTests(unittest.TestCase):
    def setUp(self):
        vpn_guard.reset_cache()
        # ensure_anthropic_route 預設關閉，測試時明確啟用。
        self._env = mock.patch.dict(os.environ, {"ANTHROPIC_ROUTE_CHECK": "1"})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_disabled_by_default_skips_probe(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_ROUTE_CHECK": "0"}):
            with mock.patch("vpn_guard.urllib.request.urlopen") as m:
                vpn_guard.ensure_anthropic_route()   # 關閉時不探測、不拋例外
                m.assert_not_called()

    def test_raises_with_vpn_hint_when_unreachable(self):
        with mock.patch(
            "vpn_guard.urllib.request.urlopen",
            side_effect=urllib.error.URLError("down"),
        ):
            with self.assertRaises(vpn_guard.AnthropicRouteUnavailable) as ctx:
                vpn_guard.ensure_anthropic_route()
            self.assertIn("請手動開啟 VPN 後再試。", str(ctx.exception))

    def test_passes_when_reachable(self):
        with mock.patch("vpn_guard.urllib.request.urlopen", return_value=FakeResponse(200)):
            vpn_guard.ensure_anthropic_route()   # 不應拋例外

    def test_ensure_ignores_stale_cache(self):
        # 先塞一個成功快取，之後斷線：ensure 不吃快取，必須重測並拋例外。
        with mock.patch("vpn_guard.urllib.request.urlopen", return_value=FakeResponse(200)):
            self.assertTrue(vpn_guard.check_route(max_age=30))
        with mock.patch(
            "vpn_guard.urllib.request.urlopen",
            side_effect=urllib.error.URLError("down"),
        ):
            with self.assertRaises(vpn_guard.AnthropicRouteUnavailable):
                vpn_guard.ensure_anthropic_route()


if __name__ == "__main__":
    unittest.main()
