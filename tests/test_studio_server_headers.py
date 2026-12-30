# SPDX-License-Identifier: MIT
# test-lane: serial (Studio stop limit)
"""Non-ASCII authentication headers are refused with a status, never by a dropped connection."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_studio_security as studio_security  # noqa: E402
from harness_core.studio import server  # noqa: E402

ODD = "é"


class NonAsciiHeaderTests(studio_security.StudioSecurityFixture):
    def test_each_compared_header_refuses_a_non_ascii_value(self):
        status, _headers, _body = self.request("GET", "/api/session", host=self.record["host"] + ODD)
        self.assertEqual(status, 403)
        status, _headers, _body = self.request(
            "POST", server.CONTROL_BOOTSTRAP, {"Authorization": "Bearer " + ODD})
        self.assertEqual(status, 401)

        _issued, status, bootstrap_headers, _body = self.bootstrap(origin="null")
        self.assertEqual(status, 200)
        cookie = self.cookie(bootstrap_headers)
        session = json.loads(self.request("GET", "/api/session", {"Cookie": cookie})[2])
        body = b"{}"
        base = {"Cookie": cookie, "Content-Type": "application/json",
                "Content-Length": str(len(body)), "Origin": self.record["url"].rstrip("/"),
                "X-Studio-CSRF": session["csrf_token"]}
        for name in ("Origin", "X-Studio-CSRF"):
            headers = dict(base, **{name: base[name] + ODD})
            refused, _headers, payload = self.request("POST", "/api/session", headers, body)
            self.assertEqual(refused, 403, name)
            self.assertEqual(json.loads(payload), {"error": "request_refused"})
        self.assertEqual(self.request("POST", "/api/session", base, body)[0], 200)


if __name__ == "__main__":
    unittest.main()
