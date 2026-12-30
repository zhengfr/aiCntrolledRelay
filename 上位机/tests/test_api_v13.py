"""v1.3 新增 HTTP 端点的离线集成测试（直接调 dispatch，不起 socket）。"""

from __future__ import annotations

import json
import time
import unittest

from usbrelay.api_server import ApiServer, openapi_spec

from tests.test_sequence import FakeController


class _ApiFake(FakeController):
    """补齐 /api/stats 需要的寿命统计接口。"""

    def lifetime_stats(self) -> dict:
        return {"device": self.relay_stats(),
                "lifetime": {"counts": [10, 20, 30, 40]}}


def _body(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


class ApiV13Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = _ApiFake()
        self.server = ApiServer(self.controller)

    def test_counter_pwm_continuity_stats(self) -> None:
        status, resp = self.server.dispatch(
            "POST", "/api/counter/config", {},
            _body({"pin": 0, "mode": "freq", "gate_ms": 200}))
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"])

        status, resp = self.server.dispatch(
            "GET", "/api/counter/read", {"pin": ["0"]}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(resp["freq_hz"], 1000)

        status, resp = self.server.dispatch(
            "POST", "/api/pwm/config", {},
            _body({"pin": 1, "freq_hz": 100, "duty": 25}))
        self.assertEqual(status, 200)
        self.assertTrue(resp["enable"])

        status, resp = self.server.dispatch(
            "POST", "/api/continuity", {}, _body({"pin": 2}))
        self.assertEqual(status, 200)
        self.assertTrue(resp["closed"])

        status, resp = self.server.dispatch("GET", "/api/stats", {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(resp["lifetime"]["counts"], [10, 20, 30, 40])

    def test_sequence_sync_and_exports(self) -> None:
        sequence = {
            "name": "API 序列",
            "steps": [
                {"type": "on", "channel": 1},
                {"type": "volt", "mask": 1, "samples": 2, "name": "v"},
                {"type": "logic", "rate_hz": 1000, "length": 32, "name": "cap1"},
                {"type": "assert", "source": "volt", "pin": 0,
                 "min_mv": 500, "max_mv": 1500},
                {"type": "off", "channel": 1},
            ],
        }
        status, resp = self.server.dispatch(
            "POST", "/api/sequence/run", {},
            _body({"sequence": sequence, "wait": True}))
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"], resp.get("error"))
        # 同步响应里的波形只保留元信息，不含原始字节
        self.assertEqual(resp["result"]["captures"]["cap1"]["count"], 32)
        self.assertNotIn("samples", resp["result"]["captures"]["cap1"])

        status, resp = self.server.dispatch("GET", "/api/sequence/status", {}, b"")
        self.assertEqual(status, 200)
        self.assertFalse(resp["state"]["running"])
        self.assertTrue(resp["has_result"])

        status, resp = self.server.dispatch(
            "GET", "/api/sequence/result", {"full": ["1"]}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(len(resp["result"]["captures"]["cap1"]["samples"]), 64)

        status, resp = self.server.dispatch("GET", "/api/sequence/report", {}, b"")
        self.assertEqual(status, 200)
        self.assertIn("API 序列", resp["_html"])
        self.assertIn("<svg", resp["_html"])

        status, resp = self.server.dispatch(
            "GET", "/api/sequence/capture", {"name": ["cap1"], "format": ["csv"]}, b"")
        self.assertEqual(status, 200)
        self.assertTrue(resp["_text"].startswith("index,time_ms,AIN0"))
        self.assertEqual(len(resp["_text"].strip().splitlines()), 33)

    def test_sequence_conflict_and_stop(self) -> None:
        sequence = {"name": "慢序列", "steps": [
            {"type": "repeat", "count": 50, "steps": [{"type": "delay", "ms": 50}]}]}
        status, resp = self.server.dispatch(
            "POST", "/api/sequence/run", {},
            _body({"sequence": sequence, "wait": False}))
        self.assertEqual(status, 200)
        self.assertTrue(resp["started"])

        status, resp = self.server.dispatch(
            "POST", "/api/sequence/run", {},
            _body({"sequence": sequence, "wait": False}))
        self.assertEqual(status, 409)

        status, _ = self.server.dispatch("POST", "/api/sequence/stop", {}, b"")
        self.assertEqual(status, 200)
        deadline = time.time() + 3.0
        while time.time() < deadline:
            _, resp = self.server.dispatch("GET", "/api/sequence/status", {}, b"")
            if not resp["state"]["running"]:
                break
            time.sleep(0.05)
        self.assertFalse(resp["state"]["running"])

    def test_openapi_contains_new_paths(self) -> None:
        spec = openapi_spec()
        for path in ("/api/counter/config", "/api/counter/read", "/api/pwm/config",
                     "/api/continuity", "/api/stats", "/api/sequence/run",
                     "/api/sequence/status", "/api/sequence/result",
                     "/api/sequence/stop", "/api/sequence/report",
                     "/api/sequence/capture"):
            self.assertIn(path, spec["paths"], path)
        json.dumps(spec)  # 规格本身必须可序列化


if __name__ == "__main__":
    unittest.main()
