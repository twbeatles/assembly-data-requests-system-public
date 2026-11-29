# -*- coding: utf-8 -*-
"""ISSUE-004 regression: body validation parity with the portal + limit clamp.

`web/body.py` used to accept Transfer-Encoding and short reads that the
collection portal rejects, and `int(limit)` outside guards turned a bad input
into a 500. Every case below drives production code (the real mixin, the real
`clamp_limit`, the real `suggest`) with invalid inputs.
"""

import io
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from web.body import JsonBodyMixin


class _StubHandler(JsonBodyMixin):
    def __init__(self, headers, body: bytes):
        self.headers = headers
        self.rfile = io.BytesIO(body)


def _read(headers, body: bytes):
    return _StubHandler(headers or {}, body).read_json_body_detail()


class TestWebBodyLimits(unittest.TestCase):
    def test_valid_body_ok(self):
        data, status, _ = _read({"Content-Length": "7"}, b'{"a":1}')
        self.assertEqual(status, 200)
        self.assertEqual(data, {"a": 1})

    def test_transfer_encoding_rejected_like_portal(self):
        _, status, _ = _read(
            {"Content-Length": "7", "Transfer-Encoding": "chunked"}, b'{"a":1}'
        )
        self.assertEqual(status, 413)

    def test_short_read_is_connection_drop_not_json_error(self):
        _, status, msg = _read({"Content-Length": "100"}, b'{"a":1}')
        self.assertEqual(status, 400)
        self.assertIn("끊겼", msg)

    def test_missing_content_length(self):
        _, status, _ = _read({}, b"{}")
        self.assertEqual(status, 400)

    def test_malformed_json(self):
        _, status, _ = _read({"Content-Length": "5"}, b'{"a":')
        self.assertEqual(status, 400)

    def test_oversized_body(self):
        _, status, _ = _read({"Content-Length": str(5 * 1024 * 1024 + 1)}, b"x")
        self.assertEqual(status, 413)


class TestClampLimit(unittest.TestCase):
    def test_values(self):
        from services.ledger.history import clamp_limit

        self.assertEqual(clamp_limit("25", default=10, maximum=50), 25)
        self.assertEqual(clamp_limit("abc", default=10, maximum=50), 10)
        self.assertEqual(clamp_limit(None, default=10, maximum=50), 10)
        self.assertEqual(clamp_limit(0, default=10, maximum=50), 1)
        self.assertEqual(clamp_limit(99999, default=10, maximum=50), 50)
        self.assertEqual(clamp_limit("7", default=100, maximum=1000), 7)

    def test_suggest_with_non_numeric_limit_does_not_raise(self):
        import shutil

        from services.ledger_service import LedgerService

        tmp = Path(tempfile.mkdtemp(prefix="audit4_suggest_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        svc = LedgerService(
            db_path=tmp / "test_suggest.db",
            json_path=tmp / "data_requests.json",
            base_dir=tmp,
        )
        # Must not raise ValueError (old code) and must return a list.
        self.assertEqual(svc.suggest("김", limit="abc"), [])
        self.assertIsInstance(svc.suggest("김", limit=99999), list)


if __name__ == "__main__":
    unittest.main()
