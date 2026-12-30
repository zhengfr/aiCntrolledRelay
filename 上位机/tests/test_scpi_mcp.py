"""SCPI 与 MCP 的离线单元测试。"""

from __future__ import annotations

import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from usbrelay.mcp_server import McpServer
from usbrelay.scpi_server import ScpiServer


class FakeController:
    """仅实现测试覆盖到的控制器接口。"""

    def __init__(self) -> None:
        self.states = [False] * 4
        self.cycles = []
        self.stops = []
        self.capture_args = None
        self.counter_args = None
        self.voltage_args = None

    def describe_connection(self) -> dict:
        return {"serial": "SN123", "product": "AI Relay 8CH"}

    def info(self):
        return SimpleNamespace(as_dict=lambda: {"firmware": "1.2.3+4"})

    def snapshot(self):
        return SimpleNamespace(
            connected=True,
            channels=[SimpleNamespace(state=state) for state in self.states],
            info=self.info(),
        )

    def set_channel(self, channel: int, state: bool) -> None:
        self.states[channel - 1] = state

    def set_all(self, mask: int) -> None:
        self.states = [bool(mask & (1 << index)) for index in range(4)]

    def all_off(self) -> None:
        self.states = [False] * 4

    def set_cycle(self, channel: int, on_ms: int, off_ms: int,
                  repeat: int = 0, start_on: bool = True) -> None:
        self.cycles.append((channel, on_ms, off_ms, repeat, start_on))

    def stop_cycle(self, channel: int = 0) -> None:
        self.stops.append(channel)

    def voltage_read(self, mask: int = 0xFF, samples: int = 8) -> list[dict]:
        self.voltage_args = (mask, samples)
        return [{"index": pin, "avg_mv": 1000 + pin * 100}
                for pin in range(8)]

    def counter_config(self, pin: int, mode: str = "freq",
                       gate_ms: int = 1000) -> None:
        self.counter_args = (pin, mode, gate_ms)

    def counter_read(self, pin: int) -> dict:
        return {"freq_hz": 1234.5}

    def continuity_test(self, pin: int) -> dict:
        return {"closed": True}

    def logic_capture(self, rate_hz: int, length: int) -> dict:
        self.capture_args = (rate_hz, length)
        return {"samples": b"\x00\xA5\xFF", "count": 3}


class ScpiServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = FakeController()
        self.server = ScpiServer(self.controller, port=0).start()
        self.assertGreater(self.server.port, 0)
        self.client = socket.create_connection(("127.0.0.1", self.server.port),
                                               timeout=3)
        self.client.settimeout(3)
        self.reader = self.client.makefile("rb")

    def tearDown(self) -> None:
        self.reader.close()
        self.client.close()
        self.server.stop()

    def command(self, text: str) -> None:
        self.client.sendall(text.encode("ascii") + b"\n")

    def query(self, text: str) -> str:
        self.command(text)
        response = self.reader.readline()
        self.assertTrue(response.endswith(b"\n"))
        return response.decode("ascii").rstrip("\r\n")

    def test_identity_and_output(self) -> None:
        self.assertEqual(self.query("*IDN?"),
                         "AI Relay 8CH,AIRELAY8,SN123,1.2.3+4")
        self.command("OUTPut1 ON")
        self.assertEqual(self.query("OUTP1?"), "1")
        self.command("outp1 0")
        self.assertEqual(self.query("OUTPUT1?"), "0")
        self.command("OUTP:ALL ON")
        self.assertEqual(self.query("OUTP4?"), "1")

    def test_voltage_and_logic_capture(self) -> None:
        self.assertEqual(self.query("MEAS:VOLT:DC? (@0)"), "1.000")
        self.assertEqual(self.controller.voltage_args, (1, 8))
        expected = ",".join("%.3f" % (1.0 + pin * 0.1) for pin in range(8))
        self.assertEqual(self.query("MEASURE:VOLTAGE:DC:ALL?"), expected)
        self.assertEqual(self.query("SENSe:LOGic:CAPture? 1000,16"), "00A5FF")
        self.assertEqual(self.controller.capture_args, (1000, 16))

    def test_error_queue_and_clear(self) -> None:
        self.command("NOT:A:COMMAND?")
        self.assertEqual(self.query("SYST:ERR?"), '-113,"Undefined header"')
        self.assertEqual(self.query("SYSTEM:ERROR?"), '0,"No error"')
        self.command("UNKNOWN")
        self.command("*CLS")
        self.assertEqual(self.query("SYST:ERR?"), '0,"No error"')

    def test_cycle_and_reset(self) -> None:
        self.command("SOURce2:CYCle 100,200,3")
        self.command("SOUR2:CYC:STOP")
        self.command("SOUR:CYC:STOP:ALL")
        self.command("*RST")
        self.assertEqual(self.query("SYST:ERR?"), '0,"No error"')
        self.assertEqual(self.controller.cycles,
                         [(2, 100, 200, 3, True)])
        self.assertEqual(self.controller.stops, [2, 0, 0])
        self.assertEqual(self.controller.states, [False] * 4)

    def test_frequency_and_continuity(self) -> None:
        self.assertEqual(self.query("MEAS:FREQ? (@3)"), "1234.5")
        self.assertEqual(self.controller.counter_args, (3, "freq", 200))
        self.assertEqual(self.query("MEAS:CONT? (@3)"), "1")


class FakeApiHandler(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, fmt, *args) -> None:
        pass

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        body = json.loads(raw) if raw else None
        type(self).requests.append((self.command, self.path, body))

        routes = {
            ("GET", "/api/device"): (200, {"ok": True,
                                           "device": {"serial": "FAKE"}}),
            ("POST", "/api/channels/1/on"): (200, {"ok": True,
                                                   "channel": 1, "state": True}),
            ("GET", "/api/stats"): (200, {"ok": True, "operations": 7}),
        }
        status, result = routes.get((self.command, self.path),
                                    (404, {"ok": False, "error": "模拟接口不存在"}))
        data = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _handle
    do_POST = _handle


class McpServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeApiHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = "http://127.0.0.1:%d" % cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def setUp(self) -> None:
        FakeApiHandler.requests.clear()
        self.server = McpServer(self.base_url)

    def rpc(self, request_id: int, method: str, params: dict | None = None) -> dict:
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        response = self.server.handle_message(message)
        self.assertIsNotNone(response)
        return response

    def test_initialize_and_tools_list(self) -> None:
        response = self.rpc(1, "initialize")
        self.assertEqual(response["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(response["result"]["serverInfo"],
                         {"name": "usbrelay", "version": "1.5.0"})
        self.assertIn("tools", response["result"]["capabilities"])
        self.assertIsNone(self.server.handle_message({
            "jsonrpc": "2.0", "method": "notifications/initialized",
        }))

        tools = self.rpc(2, "tools/list")["result"]["tools"]
        self.assertGreaterEqual(len(tools), 20)
        self.assertTrue(all(tool["description"] for tool in tools))
        self.assertTrue(all(tool["inputSchema"]["type"] == "object"
                            for tool in tools))
        self.assertEqual(self.rpc(3, "ping")["result"], {})
        self.assertEqual(self.rpc(4, "missing")["error"]["code"], -32601)

    def test_tools_call_forwarding(self) -> None:
        response = self.rpc(1, "tools/call", {
            "name": "set_channel", "arguments": {"channel": 1, "state": True},
        })
        result = response["result"]
        self.assertNotIn("isError", result)
        self.assertTrue(json.loads(result["content"][0]["text"])["ok"])
        self.assertIn(("POST", "/api/channels/1/on", {}), FakeApiHandler.requests)

        response = self.rpc(2, "tools/call", {"name": "relay_stats", "arguments": {}})
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertEqual(payload["operations"], 7)
        self.assertIn(("GET", "/api/stats", None), FakeApiHandler.requests)

        response = self.rpc(3, "tools/call", {"name": "device_info", "arguments": {}})
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertEqual(payload["device"]["serial"], "FAKE")

    def test_tools_call_error(self) -> None:
        response = self.rpc(1, "tools/call", {
            "name": "set_channel", "arguments": {"channel": 2, "state": False},
        })
        result = response["result"]
        self.assertTrue(result["isError"])
        self.assertIn("模拟接口不存在", result["content"][0]["text"])

        response = self.rpc(2, "tools/call", {"name": "not_a_tool", "arguments": {}})
        self.assertTrue(response["result"]["isError"])

    def test_logic_result_truncation(self) -> None:
        values = [index & 1 for index in range(1024)]
        text = self.server._format_logic({
            "ok": True, "rate_hz": 1000, "count": len(values), "values": values,
        })
        self.assertIn("已截断为前 64 点", text)
        summary = json.loads(text.split("\n", 1)[1])
        self.assertEqual(len(summary["values"]), 64)
        self.assertEqual(summary["rising_edges"][0], 512)
        self.assertEqual(summary["count"], 1024)


if __name__ == "__main__":
    unittest.main()
