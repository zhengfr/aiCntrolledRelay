"""MCP stdio 服务器，通过换行分隔的 JSON-RPC 2.0 调用本机 HTTP API。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "usbrelay", "version": "1.5.0"}
DEFAULT_BASE_URL = "http://127.0.0.1:8765"
LOGIC_RESULT_LIMIT = 12000


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    result = {"type": "object", "properties": properties}
    if required:
        result["required"] = required
    return result


def _tools() -> list[dict]:
    """返回工具元数据；所有参数均使用 JSON Schema 描述。"""
    channel = {"type": "integer", "minimum": 1, "maximum": 8}
    pin = {"type": "integer", "minimum": 0, "maximum": 7}
    specs = [
        ("device_info", "读取设备连接、序列号与固件信息", _schema({})),
        ("list_channels", "读取全部八路继电器状态", _schema({})),
        ("set_channel", "吸合或断开指定继电器", _schema({
            "channel": channel, "state": {"type": "boolean"},
        }, ["channel", "state"])),
        ("toggle_channel", "翻转指定继电器状态", _schema({
            "channel": channel,
        }, ["channel"])),
        ("set_all", "按统一状态或位图控制全部继电器", _schema({
            "state": {"type": "string", "enum": ["on", "off"]},
            "mask": {"type": "integer", "minimum": 0, "maximum": 255},
        })),
        ("pulse", "让指定继电器输出一次定时脉冲", _schema({
            "channel": channel,
            "on_ms": {"type": "integer", "minimum": 1, "default": 500},
        }, ["channel"])),
        ("schedule", "设置指定继电器的吸合/断开循环", _schema({
            "channel": channel,
            "on_ms": {"type": "integer", "minimum": 1, "default": 500},
            "off_ms": {"type": "integer", "minimum": 0, "default": 500},
            "repeat": {"type": "integer", "minimum": 0, "maximum": 65535,
                       "default": 0, "description": "0 表示无限循环"},
            "start_on": {"type": "boolean", "default": True},
        }, ["channel"])),
        ("stop_schedule", "停止一路或全部继电器定时，0 表示全部", _schema({
            "channel": {"type": "integer", "minimum": 0, "maximum": 8,
                        "default": 0},
        })),
        ("ain_read", "读取八路 AIN 的模式、电平与 ADC 值", _schema({})),
        ("ain_set_mode", "设置 AIN 引脚为 adc、din 或 dout", _schema({
            "pin": pin,
            "mode": {"type": "string", "enum": ["adc", "din", "dout"]},
            "arg": {"type": "integer", "minimum": 0, "maximum": 2,
                    "default": 0},
        }, ["pin", "mode"])),
        ("ain_write", "设置 AIN 数字输出电平", _schema({
            "pin": pin, "value": {"type": ["boolean", "integer"]},
        }, ["pin", "value"])),
        ("voltage_read", "按位图读取 AIN 电压统计", _schema({
            "mask": {"type": "integer", "minimum": 0, "maximum": 255,
                     "default": 255},
            "samples": {"type": "integer", "minimum": 1, "maximum": 32,
                        "default": 8},
        })),
        ("logic_capture", "采集八路逻辑波形；大结果仅返回统计和前 64 点", _schema({
            "rate_hz": {"type": "integer", "minimum": 1, "default": 1000},
            "length": {"type": "integer", "minimum": 16, "default": 1024},
        })),
        ("spi_transfer", "SPI 全双工传输，data 为十六进制字符串", _schema({
            "data": {"type": "string", "description": "例如 9F000000"},
        }, ["data"])),
        ("i2c_transfer", "执行 I2C 写、读或写后读", _schema({
            "addr": {"type": ["integer", "string"], "default": "0x50"},
            "op": {"type": "integer", "enum": [0, 1, 2], "default": 0},
            "write": {"type": "string", "default": ""},
            "read_len": {"type": "integer", "minimum": 0, "default": 0},
        })),
        ("uart_write", "通过 UART 发送文本或十六进制数据", _schema({
            "text": {"type": "string"},
            "data": {"type": "string", "description": "十六进制字符串"},
        })),
        ("uart_read", "读取 UART 接收缓冲区", _schema({
            "max": {"type": "integer", "minimum": 1, "default": 56},
        })),
        ("counter_config", "配置引脚计数器模式与门控时间", _schema({
            "pin": pin, "mode": {"type": "string", "default": "freq"},
            "gate_ms": {"type": "integer", "minimum": 1, "default": 1000},
        }, ["pin"])),
        ("counter_read", "读取指定引脚的计数器结果", _schema({
            "pin": pin,
        }, ["pin"])),
        ("pwm_config", "配置指定引脚的 PWM 频率、占空比与开关", _schema({
            "pin": pin,
            "freq_hz": {"type": "number", "minimum": 0, "default": 1000},
            "duty": {"type": "number", "minimum": 0, "default": 50},
            "enable": {"type": "boolean", "default": True},
        }, ["pin"])),
        ("continuity_test", "测试指定引脚的线路导通状态", _schema({
            "pin": pin,
        }, ["pin"])),
        ("relay_stats", "读取继电器动作与运行统计", _schema({})),
        ("list_devices", "枚举在线设备（APP/BOOT），返回序列号与当前选中标记", _schema({})),
        ("select_device", "按序列号切换目标设备；serial 留空恢复自动选择", _schema({
            "serial": {"type": "string", "default": ""},
        })),
        ("decode_protocol", "解码 UART/Modbus RTU 数据（十六进制），返回帧、CRC 与字段", _schema({
            "data": {"type": "string", "description": "十六进制字符串"},
            "frame": {"type": "string",
                      "enum": ["modbus", "auto", "line", "raw", "fixed"],
                      "default": "modbus"},
            "delimiter": {"type": "string", "default": "\n"},
            "length": {"type": "integer", "minimum": 1, "default": 0},
        }, ["data"])),
        ("life_test_start", "启动触点寿命测试（IEC 61810-2：连续 2 次或累计 6 次误动作判失效）", _schema({
            "channel": channel,
            "cycles": {"type": "integer", "minimum": 1, "default": 100},
            "on_ms": {"type": "integer", "minimum": 1, "default": 100},
            "off_ms": {"type": "integer", "minimum": 0, "default": 100},
            "verify_pin": {"type": "integer", "minimum": -1, "maximum": 7,
                           "default": -1, "description": "反馈 AIN 引脚，-1=不接反馈"},
            "max_consecutive": {"type": "integer", "default": 2},
            "max_total": {"type": "integer", "default": 6},
            "wait": {"type": "boolean", "default": False},
        }, ["channel"])),
        ("life_test_status", "读取寿命测试进度与最近一次判定结果", _schema({})),
        ("life_test_stop", "停止正在运行的寿命测试", _schema({})),
        ("run_sequence", "运行继电器动作序列并等待完成", _schema({
            "sequence": {"type": "object", "description": "序列定义对象"},
        }, ["sequence"])),
    ]
    return [{"name": name, "description": description, "inputSchema": schema}
            for name, description, schema in specs]


class McpServer:
    """无第三方依赖的 MCP 工具服务。"""

    def __init__(self, base_url: str | None = None, timeout: float = 60.0) -> None:
        self.base_url = (base_url or os.environ.get("USBRELAY_API")
                         or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout

    # ---------------- HTTP 调用 ----------------

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = Request(self.base_url + path, data=data, headers=headers,
                          method=method)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(raw).get("error", raw)
            except (ValueError, AttributeError):
                detail = raw
            raise RuntimeError(f"HTTP {exc.code}: {detail or exc.reason}") from exc
        except URLError as exc:
            raise RuntimeError(f"HTTP API 连接失败：{exc.reason}") from exc
        try:
            result = json.loads(raw)
        except ValueError as exc:
            raise RuntimeError("HTTP API 未返回有效 JSON") from exc
        if isinstance(result, dict) and result.get("ok") is False:
            raise RuntimeError(str(result.get("error") or "HTTP API 执行失败"))
        return result

    @staticmethod
    def _pretty(value) -> str:
        return json.dumps(value, ensure_ascii=False, indent=2)

    @classmethod
    def _format_logic(cls, result: dict) -> str:
        """限制大型波形上下文，同时保留完整波形的上升沿统计。"""
        full_text = cls._pretty(result)
        count = int(result.get("count", result.get("length", 0)) or 0)
        if count <= 256 and len(full_text.encode("utf-8")) <= LOGIC_RESULT_LIMIT:
            return full_text

        values = result.get("values")
        if not isinstance(values, list):
            samples = result.get("samples", "")
            try:
                values = list(bytes.fromhex(samples)) if isinstance(samples, str) else []
            except ValueError:
                values = []
        channels = result.get("channels")
        edges = result.get("rising_edges")
        if not isinstance(edges, list):
            if isinstance(channels, list):
                edges = [sum(1 for before, after in zip(channel, channel[1:])
                             if after and not before) for channel in channels]
            else:
                edges = [sum(1 for before, after in zip(values, values[1:])
                             if ((after >> bit) & 1) and not ((before >> bit) & 1))
                         for bit in range(8)]
        summary = {
            "ok": result.get("ok", True),
            "rate_hz": result.get("rate_hz"),
            "count": count,
            "rising_edges": edges,
            "values": values[:64],
            "truncated": True,
        }
        return ("结果过大，已截断为前 64 点；上升沿统计基于完整数据。\n"
                + cls._pretty(summary))

    # ---------------- 工具分发 ----------------

    def call_tool(self, name: str, args: dict) -> dict:
        if name == "device_info":
            return self._request("GET", "/api/device")
        if name == "list_channels":
            return self._request("GET", "/api/channels")
        if name == "set_channel":
            channel = int(args["channel"])
            action = "on" if args["state"] else "off"
            return self._request("POST", f"/api/channels/{channel}/{action}", {})
        if name == "toggle_channel":
            return self._request("POST", f"/api/channels/{int(args['channel'])}/toggle", {})
        if name == "set_all":
            if "mask" in args:
                payload = {"mask": int(args["mask"])}
            elif "state" in args:
                payload = {"state": str(args["state"]).lower()}
            else:
                raise ValueError("set_all 需要 state 或 mask")
            return self._request("POST", "/api/all", payload)
        if name == "pulse":
            channel = int(args["channel"])
            return self._request("POST", f"/api/channels/{channel}/pulse",
                                 {"on_ms": int(args.get("on_ms", 500))})
        if name == "schedule":
            channel = int(args["channel"])
            payload = {
                "on_ms": int(args.get("on_ms", 500)),
                "off_ms": int(args.get("off_ms", 500)),
                "repeat": int(args.get("repeat", 0)),
                "start_on": bool(args.get("start_on", True)),
            }
            return self._request("PUT", f"/api/channels/{channel}/schedule", payload)
        if name == "stop_schedule":
            return self._request("POST", "/api/stop",
                                 {"channel": int(args.get("channel", 0))})
        if name == "ain_read":
            return self._request("GET", "/api/ain")
        if name == "ain_set_mode":
            pin = int(args["pin"])
            return self._request("POST", f"/api/ain/{pin}/mode", {
                "mode": str(args["mode"]).lower(), "arg": int(args.get("arg", 0)),
            })
        if name == "ain_write":
            pin = int(args["pin"])
            return self._request("POST", f"/api/ain/{pin}/write",
                                 {"value": args["value"]})
        if name == "voltage_read":
            query = urlencode({"mask": int(args.get("mask", 255)),
                               "samples": int(args.get("samples", 8))})
            return self._request("GET", "/api/ain/volt?" + query)
        if name == "logic_capture":
            return self._request("POST", "/api/logic/capture", {
                "rate_hz": int(args.get("rate_hz", 1000)),
                "length": int(args.get("length", 1024)),
            })
        if name == "spi_transfer":
            return self._request("POST", "/api/spi/transfer", {"data": args["data"]})
        if name == "i2c_transfer":
            payload = {key: args[key] for key in ("addr", "op", "write", "read_len")
                       if key in args}
            return self._request("POST", "/api/i2c/transfer", payload)
        if name == "uart_write":
            payload = {key: args[key] for key in ("text", "data") if key in args}
            if not payload:
                raise ValueError("uart_write 需要 text 或 data")
            return self._request("POST", "/api/uart/tx", payload)
        if name == "uart_read":
            query = urlencode({"max": int(args.get("max", 56))})
            return self._request("GET", "/api/uart/rx?" + query)
        if name == "counter_config":
            return self._request("POST", "/api/counter/config", {
                "pin": int(args["pin"]), "mode": str(args.get("mode", "freq")),
                "gate_ms": int(args.get("gate_ms", 1000)),
            })
        if name == "counter_read":
            return self._request("GET", "/api/counter/read?"
                                 + urlencode({"pin": int(args["pin"])}))
        if name == "pwm_config":
            return self._request("POST", "/api/pwm/config", {
                "pin": int(args["pin"]),
                "freq_hz": args.get("freq_hz", 1000),
                "duty": args.get("duty", 50),
                "enable": bool(args.get("enable", True)),
            })
        if name == "continuity_test":
            return self._request("POST", "/api/continuity", {"pin": int(args["pin"])})
        if name == "relay_stats":
            return self._request("GET", "/api/stats")
        if name == "list_devices":
            return self._request("GET", "/api/devices")
        if name == "select_device":
            return self._request("POST", "/api/device/select",
                                 {"serial": str(args.get("serial", ""))})
        if name == "decode_protocol":
            payload = {
                "data": args["data"],
                "frame": str(args.get("frame", "modbus")),
            }
            if "delimiter" in args:
                payload["delimiter"] = args["delimiter"]
            if int(args.get("length", 0) or 0) > 0:
                payload["length"] = int(args["length"])
            return self._request("POST", "/api/decode", payload)
        if name == "life_test_start":
            return self._request("POST", "/api/lifetest/start", {
                "channel": int(args["channel"]),
                "cycles": int(args.get("cycles", 100)),
                "on_ms": int(args.get("on_ms", 100)),
                "off_ms": int(args.get("off_ms", 100)),
                "verify_pin": int(args.get("verify_pin", -1)),
                "max_consecutive": int(args.get("max_consecutive", 2)),
                "max_total": int(args.get("max_total", 6)),
                "wait": bool(args.get("wait", False)),
            })
        if name == "life_test_status":
            return self._request("GET", "/api/lifetest/status")
        if name == "life_test_stop":
            return self._request("POST", "/api/lifetest/stop", {})
        if name == "run_sequence":
            if not isinstance(args["sequence"], dict):
                raise ValueError("sequence 必须是对象")
            return self._request("POST", "/api/sequence/run",
                                 {"sequence": args["sequence"], "wait": True})
        raise ValueError(f"未知工具：{name}")

    # ---------------- JSON-RPC ----------------

    @staticmethod
    def _response(request_id, result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _error(request_id, code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": code, "message": message}}

    def handle_message(self, message: dict) -> dict | None:
        """处理一个 JSON-RPC 对象；通知没有应答。"""
        if not isinstance(message, dict):
            return self._error(None, -32600, "Invalid Request")
        if "id" not in message:
            return None
        request_id = message["id"]
        method = message.get("method")

        if method == "initialize":
            return self._response(request_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            })
        if method == "ping":
            return self._response(request_id, {})
        if method == "tools/list":
            return self._response(request_id, {"tools": _tools()})
        if method == "tools/call":
            params = message.get("params") or {}
            name = params.get("name", "")
            arguments = params.get("arguments") or {}
            try:
                if not isinstance(arguments, dict):
                    raise ValueError("arguments 必须是对象")
                result = self.call_tool(name, arguments)
                if name == "logic_capture":
                    text = self._format_logic(result)
                else:
                    text = self._pretty(result)
                return self._response(request_id, {
                    "content": [{"type": "text", "text": text}],
                })
            except Exception as exc:
                return self._response(request_id, {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                })
        if method == "notifications/initialized":
            return None
        return self._error(request_id, -32601, "Method not found")

    def run_stdio(self) -> None:
        """逐行读取请求，应答后立即刷新标准输出。"""
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError as exc:
                response = self._error(None, -32700, f"Parse error: {exc}")
            else:
                response = self.handle_message(message)
            if response is not None:
                sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI Relay 8CH MCP stdio 服务")
    parser.add_argument("--base-url", default=None,
                        help="HTTP API 地址，也可用 USBRELAY_API 环境变量")
    args = parser.parse_args(argv)
    McpServer(args.base_url).run_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
