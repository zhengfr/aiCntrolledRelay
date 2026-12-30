"""V1.5 新功能离线测试：协议解码、寿命测试、序列断言、API 与 MCP。"""

from __future__ import annotations

import json
import time
import unittest
from types import SimpleNamespace

from usbrelay.api_server import ApiServer, openapi_spec
from usbrelay.lifetest import LifeTestRunner, lifetest_html
from usbrelay.mcp_server import McpServer, _tools
from usbrelay.protocol_decode import (
    crc16_modbus, decode, decode_modbus_stream, format_frames, match_frames,
)
from usbrelay.sequence import SequenceRunner

from tests.test_sequence import FakeController


def modbus_frame(*body: int) -> bytes:
    """按给定字节补 CRC，便于构造测试帧。"""
    raw = bytes(body)
    crc = crc16_modbus(raw)
    return raw + bytes([crc & 0xFF, crc >> 8])


class ProtocolDecodeTests(unittest.TestCase):
    def test_crc_known_vector(self) -> None:
        # 经典 Modbus 请求：01 03 00 00 00 0A -> CRC C5 CD
        self.assertEqual(modbus_frame(0x01, 0x03, 0x00, 0x00, 0x00, 0x0A).hex().upper(),
                         "01030000000AC5CD")

    def test_request_and_response(self) -> None:
        request = decode(modbus_frame(0x01, 0x03, 0x00, 0x10, 0x00, 0x02),
                         frame="modbus")
        self.assertTrue(request["ok"])
        frame = request["frames"][0]
        self.assertEqual((frame["addr"], frame["function"], frame["type"]),
                         (1, 3, "request"))
        self.assertEqual((frame["start"], frame["quantity"]), (0x10, 2))

        response = decode(modbus_frame(0x01, 0x03, 0x04, 0x00, 0x0A, 0x00, 0x0B),
                          frame="modbus")
        frame = response["frames"][0]
        self.assertEqual(frame["type"], "response")
        self.assertEqual(frame["values"], [10, 11])
        self.assertTrue(frame["crc_ok"])

    def test_exception_and_bad_crc(self) -> None:
        result = decode(modbus_frame(0x02, 0x83, 0x02), frame="modbus")
        frame = result["frames"][0]
        self.assertEqual(frame["type"], "exception")
        self.assertEqual(frame["exception_text"], "非法数据地址")

        broken = bytearray(modbus_frame(0x01, 0x03, 0x02, 0x00, 0x2A))
        broken[-1] ^= 0xFF
        result = decode(bytes(broken), frame="modbus")
        self.assertFalse(result["ok"])
        self.assertIn("未找到", result["error"])

    def test_stream_resync_and_line(self) -> None:
        first = modbus_frame(0x01, 0x03, 0x02, 0x00, 0x01)
        second = modbus_frame(0x02, 0x06, 0x00, 0x05, 0x00, 0x07)
        frames, leftover = decode_modbus_stream(b"\x00\xFF" + first + second)
        self.assertEqual(len(frames), 2)
        self.assertEqual(leftover, b"")

        line = decode("OK\r\nTEMP=25\r\n", frame="line")
        self.assertEqual(line["count"], 2)
        self.assertEqual(line["frames"][1]["text"], "TEMP=25")

    def test_match_frames_expectations(self) -> None:
        result = decode(modbus_frame(0x01, 0x03, 0x02, 0x00, 0x2A),
                        frame="modbus")
        self.assertEqual(match_frames(result, {"addr": 1, "function": 3,
                                               "values": [42],
                                               "no_exception": True}), [])
        problems = match_frames(result, {"addr": 2, "values": [1]})
        self.assertEqual(len(problems), 2)
        self.assertIn("modbus", format_frames(result).lower())


class LifeFake:
    """寿命测试用替身：反馈可配置为正常、反相或损坏。"""

    def __init__(self, feedback: str = "normal") -> None:
        self.feedback = feedback
        self.state = False
        self.commands = 0

    def set_channel(self, channel: int, state: bool) -> None:
        self.state = state
        self.commands += 1

    def continuity_test(self, pin: int) -> dict:
        closed = self.state if self.feedback == "normal" else not self.state
        return {"pin": pin, "closed": closed, "level": 0 if closed else 1}

    def relay_stats(self) -> dict:
        return {"counts": [self.commands // 2] * 8, "uptime_s": 1}


class LifeTestTests(unittest.TestCase):
    def test_pass_cycles_and_report(self) -> None:
        controller = LifeFake("normal")
        result = LifeTestRunner(controller, channel=2, cycles=5,
                                on_ms=1, off_ms=1, verify_pin=0).run()
        self.assertEqual(result["verdict"], "PASS")
        self.assertTrue(result["ok"])
        self.assertEqual(result["cycles_done"], 5)
        self.assertEqual(result["misses"], 0)
        page = lifetest_html(result, {"firmware": "1.5.0"})
        self.assertIn("IEC 61810-2", page)
        self.assertIn("PASS", page)
        self.assertIn("1.5.0", page)

    def test_consecutive_failures_trigger_iec(self) -> None:
        result = LifeTestRunner(LifeFake("invert"), channel=1, cycles=100,
                                on_ms=1, off_ms=1, verify_pin=0).run()
        self.assertEqual(result["verdict"], "FAIL")
        self.assertFalse(result["ok"])
        self.assertLessEqual(result["cycles_done"], 2)
        self.assertGreaterEqual(result["consecutive_misses"], 2)

    def test_stop_marks_stopped(self) -> None:
        runner = LifeTestRunner(LifeFake("normal"), channel=1, cycles=100000,
                                on_ms=5, off_ms=5)
        import threading
        holder = []
        thread = threading.Thread(target=lambda: holder.append(runner.run()))
        thread.start()
        time.sleep(0.06)
        runner.stop()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(holder[0]["verdict"], "STOPPED")
        self.assertLess(holder[0]["cycles_done"], 100000)


class SequenceFake(FakeController):
    def __init__(self) -> None:
        super().__init__()
        self.uart_queue = []
        self.states = [False] * 9

    def get_channel(self, channel: int):
        return SimpleNamespace(state=self.states[channel])

    def uart_rx(self, max_len: int = 56) -> bytes:
        self.calls.append(("uart_rx", max_len))
        return self.uart_queue.pop(0) if self.uart_queue else b""

    def set_channel(self, ch: int, state: bool) -> None:
        super().set_channel(ch, state)
        self.states[ch] = state


class SequenceV15Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = SequenceFake()
        self.runner = SequenceRunner(self.controller)

    def test_relay_assert_and_decode_step(self) -> None:
        response = modbus_frame(0x01, 0x03, 0x02, 0x00, 0x2A)
        sequence = {"steps": [
            {"type": "on", "channel": 1},
            {"type": "assert", "source": "relay", "channel": 1, "equals": 1},
            {"type": "decode", "data": response.hex(), "frame": "modbus",
             "name": "mb"},
            {"type": "assert", "source": "relay", "channel": 1, "equals": 0},
        ]}
        result = self.runner.run(sequence)
        self.assertFalse(result["ok"])
        self.assertIn("断言失败", result["error"])
        self.assertEqual(result["steps"][1]["data"]["value"], 1)
        capture = result["captures"]["mb"]
        self.assertEqual(capture["frames"][0]["values"], [42])

    def test_uart_assert_with_timeout(self) -> None:
        response = modbus_frame(0x01, 0x03, 0x02, 0x00, 0x2A)
        self.controller.uart_queue = [b"", b"", response]
        result = self.runner.run({"steps": [
            {"type": "assert", "source": "modbus", "timeout_ms": 800,
             "interval_ms": 20, "addr": 1, "function": 3,
             "values": [42], "no_exception": True},
        ]})
        self.assertTrue(result["ok"], result["error"])
        self.assertGreaterEqual(result["steps"][0]["data"]["attempts"], 2)

    def test_life_test_step(self) -> None:
        result = self.runner.run({"steps": [
            {"type": "life_test", "channel": 1, "cycles": 3,
             "on_ms": 1, "off_ms": 1},
        ]})
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(result["steps"][0]["data"]["verdict"], "PASS")


class ApiFake(SequenceFake):
    def lifetime_stats(self) -> dict:
        return {"device": self.relay_stats(), "lifetime": {"counts": [0] * 8}}

    def list_devices(self) -> list[dict]:
        return [{"serial": "SN001", "pid": 0x5760, "mode": "app",
                 "active": True}]

    def select_device(self, serial: str = "") -> bool:
        self.selected = serial
        return True

    def describe_connection(self) -> dict:
        return {"connected": True, "mode": "app", "product": "AI Relay 8CH",
                "serial": "SN001", "pid": 0x5760}

    @property
    def last_error(self) -> str:
        return ""


def _json(payload: dict) -> bytes:
    return json.dumps(payload).encode("utf-8")


class ApiV15Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = ApiFake()
        self.server = ApiServer(self.controller)

    def test_decode_endpoint(self) -> None:
        frame = modbus_frame(0x01, 0x03, 0x02, 0x00, 0x2A).hex()
        status, resp = self.server.dispatch(
            "POST", "/api/decode", {},
            _json({"data": frame, "frame": "modbus"}))
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["frames"][0]["values"], [42])

        status, resp = self.server.dispatch(
            "POST", "/api/decode", {}, _json({"data": "ZZ"}))
        self.assertEqual(status, 400)

    def test_panel_and_devices(self) -> None:
        status, resp = self.server.dispatch("GET", "/panel", {}, b"")
        self.assertEqual(status, 200)
        self.assertIn("Web 面板", resp["_html"])
        self.assertIn("/api/lifetest/start", resp["_html"])

        status, resp = self.server.dispatch("GET", "/api/devices", {}, b"")
        self.assertEqual(status, 200)
        self.assertEqual(resp["devices"][0]["serial"], "SN001")

        status, resp = self.server.dispatch(
            "POST", "/api/device/select", {}, _json({"serial": "SN001"}))
        self.assertEqual(status, 200)
        self.assertEqual(self.controller.selected, "SN001")

    def test_lifetest_lifecycle(self) -> None:
        status, resp = self.server.dispatch(
            "POST", "/api/lifetest/start", {},
            _json({"channel": 2, "cycles": 3, "on_ms": 1, "off_ms": 1,
                   "wait": True}))
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"], resp.get("error"))
        self.assertEqual(resp["result"]["verdict"], "PASS")

        status, resp = self.server.dispatch("GET", "/api/lifetest/status", {}, b"")
        self.assertEqual(status, 200)
        self.assertFalse(resp["state"]["running"])
        self.assertTrue(resp["has_result"])

        status, resp = self.server.dispatch("GET", "/api/lifetest/report", {}, b"")
        self.assertEqual(status, 200)
        self.assertIn("寿命测试报告", resp["_html"])
        self.assertIn("IEC 61810-2", resp["_html"])

        status, resp = self.server.dispatch(
            "POST", "/api/lifetest/start", {},
            _json({"channel": 0, "cycles": 1}))
        self.assertEqual(status, 400)

    def test_openapi_has_v15_paths(self) -> None:
        spec = openapi_spec()
        for path in ("/panel", "/api/devices", "/api/device/select",
                     "/api/decode", "/api/lifetest/start",
                     "/api/lifetest/status", "/api/lifetest/stop",
                     "/api/lifetest/report"):
            self.assertIn(path, spec["paths"], path)
        self.assertEqual(spec["info"]["version"], "1.5.0")


class McpV15Tests(unittest.TestCase):
    def test_new_tools_listed_and_forwarded(self) -> None:
        tools = {tool["name"]: tool for tool in _tools()}
        for name in ("list_devices", "select_device", "decode_protocol",
                     "life_test_start", "life_test_status",
                     "life_test_stop"):
            self.assertIn(name, tools)
            self.assertTrue(tools[name]["description"])
        self.assertEqual(tools["decode_protocol"]["inputSchema"]["required"],
                         ["data"])

        server = McpServer("http://127.0.0.1:9")
        calls = []

        def fake_request(method, path, payload=None):
            calls.append((method, path, payload))
            return {"ok": True}

        server._request = fake_request
        server.call_tool("decode_protocol", {"data": "0103", "frame": "modbus"})
        server.call_tool("life_test_start", {"channel": 3, "cycles": 5})
        server.call_tool("life_test_stop", {})
        self.assertEqual(calls[0], ("POST", "/api/decode",
                                    {"data": "0103", "frame": "modbus"}))
        self.assertEqual(calls[1][1], "/api/lifetest/start")
        self.assertEqual(calls[1][2]["channel"], 3)
        self.assertEqual(calls[2][1], "/api/lifetest/stop")


if __name__ == "__main__":
    unittest.main()
