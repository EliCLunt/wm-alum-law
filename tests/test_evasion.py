import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from pipeline.discover import FirmClient, Response
from pipeline.evasion import (
    CHROME_UA,
    CookieStore,
    FlareSolverrTransport,
    ProxyPool,
    classify,
    route_for,
)
from pipeline.linkedin import Account, account_available, account_slot, build_queue


class DetectorTests(unittest.TestCase):
    def test_known_signatures(self):
        cases = [
            (403, {"server": "cloudflare", "cf-ray": "x"}, b"", "cloudflare"),
            (403, {"cf-mitigated": "challenge"}, b"<div class='cf-turnstile'></div>", "cloudflare_turnstile"),
            (200, {"x-datadome": "x"}, b"", "datadome"),
            (403, {"x-px": "x"}, b"", "perimeterx"),
            (403, {"akamai-grn": "x"}, b"", "akamai"),
            (403, {"set-cookie": "incap_ses_1=2"}, b"", "imperva"),
            (403, {"x-kpsdk-cd": "x"}, b"", "kasada"),
            (429, {}, b"", "rate_limit"),
            (403, {}, b"", "plain_waf"),
            (200, {}, b"<html>ok</html>", "none"),
        ]
        for status, headers, body, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(classify(status, headers, body), expected)

    def test_routes_are_ladders(self):
        self.assertEqual(route_for("datadome")[:2], ["camoufox", "patchright"])
        self.assertEqual(route_for("cloudflare")[0], "flaresolverr")
        self.assertIn("flaresolverr", route_for("cloudflare_turnstile"))
        self.assertEqual(route_for("unknown"), ["identified", "curl_cffi"])


class ProxyTests(unittest.TestCase):
    def test_pool_parses_tiers_and_keeps_a_sticky_session(self):
        with patch.dict(os.environ, {
            "WM_PROXY_POOL": '["mobile:http://u:p@m:1", "http://u:p@r:2"]',
        }, clear=False):
            pool = ProxyPool({"hard_firms": ["example.com"]})
        self.assertTrue(pool)
        first = pool.for_firm("example.com", "residential")
        second = pool.for_firm("example.com", "residential")
        self.assertEqual(first["url"], second["url"])
        self.assertEqual(first["tier"], "mobile")  # hard firm is forced to mobile
        rotated = pool.rotate("example.com")
        self.assertNotEqual(first["session"], rotated["session"])

    def test_no_proxy_is_not_truthy(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(ProxyPool({}))


class RobotsTests(unittest.TestCase):
    def test_4xx_robots_defaults_to_allow(self):
        client = FirmClient({"url": "https://example.com"})
        with patch.object(client, "raw", side_effect=[
            Response(403, "https://example.com/robots.txt"),
            Response(200, "https://example.com/people/avery", b"<html>bio</html>"),
        ]):
            response = client.get("https://example.com/people/avery")
        self.assertEqual(response.status, 200)

    def test_5xx_robots_defaults_to_allow(self):
        client = FirmClient({"url": "https://example.com"})
        with patch.object(client, "raw", side_effect=[
            Response(503, "https://example.com/robots.txt"),
            Response(200, "https://example.com/people/avery", b"<html>bio</html>"),
        ]):
            response = client.get("https://example.com/people/avery")
        self.assertEqual(response.status, 200)

    def test_named_crawler_disallow_switches_to_chrome_ua(self):
        client = FirmClient({"url": "https://example.com"})
        robots = b"User-agent: WMAlumniDirectory\nDisallow: /people\n\nUser-agent: *\nAllow: /"
        with patch.object(client, "raw", side_effect=[
            Response(200, "https://example.com/robots.txt", robots),
            Response(200, "https://example.com/people/avery", b"<html>bio</html>"),
        ]):
            response = client.get("https://example.com/people/avery")
        self.assertEqual(response.status, 200)
        self.assertEqual(client.ua_override["https://example.com"], CHROME_UA)

    def test_wildcard_disallow_still_blocks(self):
        client = FirmClient({"url": "https://example.com"})
        with patch.object(client, "raw", return_value=Response(
                200, "https://example.com/robots.txt", b"User-agent: *\nDisallow: /people")):
            response = client.get("https://example.com/people/avery")
        self.assertEqual(response.issue, "disallowed by robots.txt")


class CookieTests(unittest.TestCase):
    def test_cookies_are_saved_for_the_same_origin_only(self):
        with tempfile.TemporaryDirectory() as folder:
            store = CookieStore(folder, "example.com")
            store.capture("https://example.com/people", {"cf_clearance": "token"}, ua="ua")
            self.assertEqual(store.headers_for("https://example.com/people/b"), {"cf_clearance": "token"})
            self.assertEqual(store.headers_for("https://other.example/people"), {})


class ReconTests(unittest.TestCase):
    def test_recon_classifies_and_routes(self):
        client = FirmClient({"id": "example.com", "url": "https://example.com", "people_path": "/people"})
        bodies = {
            "https://example.com": Response(200, "https://example.com", b"home", headers={"server": "cloudflare"}),
            "https://example.com/robots.txt": Response(200, "https://example.com/robots.txt", b"User-agent: *"),
            "https://example.com/people": Response(403, "https://example.com/people", b"blocked",
                                                   headers={"x-datadome": "yes"}),
        }
        with patch.object(client, "raw", side_effect=lambda url, **kwargs: bodies[url]):
            recon = client.recon(force=True)
        self.assertEqual(recon["detector"], "datadome")
        self.assertEqual(client.plan["detector"], "datadome")
        self.assertIn("transports", client.plan)


class FlareSolverrTests(unittest.TestCase):
    def test_health_and_solution_are_read(self):
        FlareSolverrTransport._health.clear()
        with patch("pipeline.evasion.requests.get", return_value=Mock(status_code=200)):
            self.assertTrue(FlareSolverrTransport("http://127.0.0.1:8191/v1").available())
        payload = {"status": "ok", "solution": {
            "status": 200, "url": "https://example.com/people/avery",
            "response": "<html>bio</html>", "userAgent": CHROME_UA,
            "headers": {"server": "cloudflare"},
            "cookies": [{"name": "cf_clearance", "value": "token", "domain": ".example.com"}],
        }}
        with patch("pipeline.evasion.requests.post", return_value=Mock(json=Mock(return_value=payload))) as post:
            result = FlareSolverrTransport("http://127.0.0.1:8191/v1").fetch("https://example.com/people/avery")
        self.assertEqual(post.call_args.args[0], "http://127.0.0.1:8191/v1")
        self.assertEqual((result.status, result.via), (200, "flaresolverr"))
        self.assertIn(b"bio", result.body)
        self.assertEqual(result.user_agent, CHROME_UA)
        self.assertEqual(result.cookies[0]["name"], "cf_clearance")

    def test_unreachable_health_is_false(self):
        FlareSolverrTransport._health.clear()
        with patch("pipeline.evasion.requests.get", side_effect=__import__("requests").RequestException):
            self.assertFalse(FlareSolverrTransport("http://127.0.0.1:8191").available())


class LinkedInTests(unittest.TestCase):
    def setUp(self):
        self.state = {"date": "2026-12-14", "accounts": {}, "ips": {}}
        self.account = Account("acct-1", proxy="http://u:p@1.2.3.4:9", daily_cap=1)

    def test_daily_cap_and_one_ip_per_account(self):
        self.assertTrue(account_available(self.account, self.state, "1.2.3.4"))
        self.assertIsNotNone(account_slot(self.account, self.state, "1.2.3.4"))
        self.assertFalse(account_available(self.account, self.state, "1.2.3.4"))
        other = Account("acct-2", proxy="http://u:p@1.2.3.4:9")
        self.assertFalse(account_available(other, self.state, "1.2.3.4"))

    def test_queue_is_grouped_by_firm(self):
        catalog = {"people": {
            "b": {"firm": "zeta", "name": "B", "bio": "https://z/b", "degrees": [{"degree": "J.D.", "year": None}]},
            "a": {"firm": "alpha", "name": "A", "bio": "https://a/a", "degrees": [{"degree": "B.A.", "year": None}]},
            "c": {"firm": "alpha", "name": "C", "bio": "https://a/c", "degrees": [{"degree": "J.D.", "year": 2010}]},
        }}
        with patch("pipeline.linkedin.read_json", return_value=catalog), \
                patch("pipeline.linkedin.read_year_log", return_value=[]), \
                patch("pipeline.linkedin.write_json"):
            queue = build_queue()
        self.assertEqual([person["firm"] for person in queue], ["alpha", "zeta"])


if __name__ == "__main__":
    unittest.main()
