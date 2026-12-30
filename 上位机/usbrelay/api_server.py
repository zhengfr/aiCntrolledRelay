"""公开 HTTP API（零第三方依赖，便于 AI / 自动化调用）。

默认监听 http://127.0.0.1:8765
文档：/docs      规格：/openapi.json
"""

from __future__ import annotations

import json
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import protocol as P
from .controller import RelayController
from .device import DeviceError
from .lifetest import LifeTestRunner, lifetest_html
from .protocol_decode import decode
from .web_panel import PANEL_HTML

API_VERSION = "1.5.0"


class ApiServer:
    def __init__(self, controller: RelayController, host: str = "127.0.0.1",
                 port: int = 8765, api_key: str = "") -> None:
        self.controller = controller
        self.host = host
        self.port = port
        self.api_key = api_key
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._fw_last: dict = {}
        # 测试序列：同一时刻只允许一个在运行
        self._seq_lock = threading.Lock()
        self._seq_runner = None
        self._seq_result: dict | None = None
        self._seq_state = {"running": False, "done": 0, "started": 0.0,
                           "last": {}}
        # 触点寿命测试：同一时刻只允许一个在运行
        self._life_lock = threading.Lock()
        self._life_runner = None
        self._life_result: dict | None = None
        self._life_state = {"running": False, "done": 0, "target": 0,
                            "misses": 0, "consecutive": 0}

    # ---------------- 生命周期 ----------------

    def start(self) -> "ApiServer":
        handler = _make_handler(self)
        self._httpd = ThreadingHTTPServer((self.host, self.port), handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        name="usbrelay-api", daemon=True)
        self._thread.start()
        self.controller.log(f"HTTP API 已启动：http://{self.host}:{self.port}/docs", "ok")
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    # ---------------- 路由 ----------------

    def dispatch(self, method: str, path: str, query: dict,
                 body: bytes) -> tuple[int, dict]:
        c = self.controller

        if path in ("/", "/api"):
            return HTTPStatus.OK, {"ok": True, "service": "usbrelay",
                                   "version": API_VERSION, "panel": "/panel",
                                   "docs": "/docs", "openapi": "/openapi.json"}

        if path == "/api/health":
            return HTTPStatus.OK, {"ok": True, "time": time.time(),
                                   "api_version": API_VERSION}

        if path == "/panel":
            return HTTPStatus.OK, {"_html": PANEL_HTML}

        if path == "/api/devices":
            try:
                devices = c.list_devices()
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False,
                                                        "error": str(exc)}
            return HTTPStatus.OK, {"ok": True, "devices": devices,
                                   "active": c.describe_connection()}

        if path == "/api/device/select":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                serial = str(payload.get("serial", "")).strip()
                ok = c.select_device(serial)
                if not ok:
                    return HTTPStatus.SERVICE_UNAVAILABLE, {
                        "ok": False,
                        "error": c.last_error or "设备切换失败",
                        "device": c.describe_connection()}
                return HTTPStatus.OK, {"ok": True,
                                       "device": c.describe_connection()}
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/device":
            if not c.describe_connection()["connected"]:
                c.connect()              # 启动后首次查询时惰性探测一次
            conn = c.describe_connection()
            conn["info"] = None          # 结构固定，读取失败时为 null
            if conn["connected"] and conn["mode"] == "app":
                try:
                    conn["info"] = c.info().as_dict()
                except DeviceError as exc:
                    conn["error"] = str(exc)
            return HTTPStatus.OK, {"ok": True, "device": conn}

        if path == "/api/device/reconnect":
            ok = c.connect(force=True)
            return (HTTPStatus.OK if ok else HTTPStatus.SERVICE_UNAVAILABLE), {
                "ok": ok, "device": c.describe_connection(),
                "error": "" if ok else "未找到设备"}

        if path == "/api/channels":
            snap = c.snapshot()
            if not snap.connected:
                return HTTPStatus.SERVICE_UNAVAILABLE, {
                    "ok": False, "error": snap.error, "channels": []}
            return HTTPStatus.OK, {"ok": True, "channels": snap.as_dict()["channels"]}

        if path == "/api/logs":
            limit = int(query.get("limit", ["50"])[0])
            items = list(c.events)[-max(1, min(limit, 400)):]
            return HTTPStatus.OK, {"ok": True, "logs": [
                {"time": t, "level": lv, "message": msg} for t, lv, msg in items]}

        # ---- AIN 扩展接口 ----
        if path == "/api/ain":
            try:
                info = c.ain_info()
                pins = c.ain_read_all()
                return HTTPStatus.OK, {"ok": True, "info": info.as_dict(),
                                       "pins": [p.as_dict() for p in pins]}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/ain/adc":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                mask = int(payload.get("mask", 0xFF)) & 0xFF
                info = c.ain_info()
                values = c.ain_adc(mask)
                for item in values:
                    item["net"] = P.AIN_PIN_MAP[item["index"]][0]
                    item["pin"] = P.AIN_PIN_MAP[item["index"]][1]
                    item.pop("index", None)
                return HTTPStatus.OK, {"ok": True, "mask": mask,
                                       "vref_mv": info.vref_mv,
                                       "values": values}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/ain/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                vref_mv = int(payload.get("vref_mv", 3300))
                sample = int(payload.get("sample", 7))
                c.adc_config(vref_mv, sample)
                return HTTPStatus.OK, {"ok": True, "vref_mv": vref_mv,
                                       "sample": sample}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/ain/volt":
            try:
                mask = int(query.get("mask", ["255"])[0], 0)
                samples = int(query.get("samples", ["8"])[0])
                stats = c.voltage_read(mask, samples)
                return HTTPStatus.OK, {"ok": True, "mask": mask,
                                       "samples": samples,
                                       "vref_mv": c.ain_info().vref_mv,
                                       "values": stats}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        parts = [p for p in path.split("/") if p]
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "ain":
            try:
                pin = int(parts[2])
                c._check_ain_pin(pin)
            except (ValueError, TypeError):
                return HTTPStatus.BAD_REQUEST, {
                    "ok": False, "error": f"AIN 引脚号必须在 0~{P.AIN_COUNT - 1}"}

            rest = parts[3:]
            try:
                if not rest:
                    pins = c.ain_read_all()
                    return HTTPStatus.OK, {"ok": True, "pin": pins[pin].as_dict()}

                action = rest[0]
                if action == "adc":
                    values = c.ain_adc(1 << pin)
                    return HTTPStatus.OK, {"ok": True, **values[pin],
                                           "net": P.AIN_PIN_MAP[pin][0]}
                if action == "mode" and method in ("POST", "PUT"):
                    payload = _load_json(body)
                    mode = str(payload.get("mode", "")).lower()
                    arg = int(payload.get("arg", payload.get("pull", 0)))
                    c.ain_set_mode(pin, mode, arg)
                    return HTTPStatus.OK, {"ok": True, "pin": pin, "mode": mode,
                                           "arg": arg}
                if action == "write" and method == "POST":
                    payload = _load_json(body)
                    value = payload.get("value", 1)
                    if isinstance(value, str):
                        value = value.lower() in ("1", "on", "true", "high")
                    c.ain_write(pin, bool(value))
                    return HTTPStatus.OK, {"ok": True, "pin": pin,
                                           "value": 1 if value else 0}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}
            except json.JSONDecodeError as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"JSON 解析失败：{exc}"}

            return HTTPStatus.NOT_FOUND, {"ok": False, "error": "未知 AIN 操作"}

        if path == "/api/spi/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                c.spi_config(int(payload.get("prescaler", 4)),
                             int(payload.get("cpol", 0)),
                             int(payload.get("cpha", 0)),
                             int(payload.get("cs_pin", 4)),
                             int(payload.get("cs_active", 0)))
                return HTTPStatus.OK, {"ok": True, **payload}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/spi/transfer":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                tx = _parse_bytes(payload.get("data", payload.get("tx", "")))
                rx = c.spi_transfer(tx)
                return HTTPStatus.OK, {"ok": True, "tx": tx.hex(),
                                       "rx": rx.hex(),
                                       "rx_bytes": list(rx)}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/i2c/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                c.i2c_config(int(payload.get("scl", 0)),
                             int(payload.get("sda", 1)),
                             int(payload.get("speed_khz", 100)))
                return HTTPStatus.OK, {"ok": True, **payload}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/i2c/transfer":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                addr = _parse_int(payload.get("addr", 0x50))
                op = int(payload.get("op", 0))
                wr = _parse_bytes(payload.get("write", payload.get("data", "")))
                read_len = int(payload.get("read_len", 0))
                rd = c.i2c_transfer(addr, op, wr, read_len)
                return HTTPStatus.OK, {"ok": True, "addr": addr, "op": op,
                                       "write": wr.hex(), "rx": rd.hex(),
                                       "rx_bytes": list(rd)}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}
            except json.JSONDecodeError as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"JSON 解析失败：{exc}"}

        if path == "/api/uart/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                baud = int(payload.get("baud", 115200))
                c.uart_config(baud)
                return HTTPStatus.OK, {"ok": True, "baud": baud,
                                       "tx": "PA2(AIN2)", "rx": "PA3(AIN3)",
                                       "format": "8N1"}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/uart/tx":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                tx = _parse_bytes(payload.get("data", ""))
                if not tx and payload.get("text"):
                    tx = str(payload["text"]).encode("utf-8")
                c.uart_tx(tx)
                return HTTPStatus.OK, {"ok": True, "sent": tx.hex(),
                                       "length": len(tx)}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/uart/rx":
            try:
                max_len = int(query.get("max", ["56"])[0])
                rx = c.uart_rx(max_len)
                return HTTPStatus.OK, {"ok": True, "rx": rx.hex(),
                                       "rx_bytes": list(rx),
                                       "length": len(rx)}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        # ---- 逻辑分析仪 ----
        if path == "/api/logic/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                rate = int(payload.get("rate_hz", 1000))
                length = int(payload.get("length", 1024))
                c.logic_config(rate, length)
                return HTTPStatus.OK, {"ok": True, "rate_hz": rate,
                                       "length": length}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/logic/start":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                return HTTPStatus.OK, {"ok": True,
                                       **(lambda s: s.as_dict())(c.logic_start())}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/logic/stop":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                c.logic_stop()
                return HTTPStatus.OK, {"ok": True}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/logic/status":
            try:
                return HTTPStatus.OK, {"ok": True,
                                       **c.logic_status().as_dict()}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/logic/capture":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                rate = int(payload.get("rate_hz", 1000))
                length = int(payload.get("length", 1024))
                result = c.logic_capture(rate, length)
                channels = result["channels"]
                edges = [sum(1 for i in range(1, len(ch))
                             if ch[i] and not ch[i - 1]) for ch in channels]
                return HTTPStatus.OK, {
                    "ok": True,
                    "rate_hz": result["rate_hz"],
                    "length": result["length"],
                    "count": result["count"],
                    "duration_ms": round(result["count"] * 1000.0
                                         / max(result["rate_hz"], 1), 3),
                    "samples": result["samples"].hex(),
                    "values": list(result["samples"]),
                    "channels": channels,
                    "rising_edges": edges,
                }
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        # ---- SPI 从机 ----
        if path == "/api/spi/slave/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                c.spi_slave_config(int(payload.get("cpol", 0)),
                                   int(payload.get("cpha", 0)),
                                   int(payload.get("nss_pin", -1)),
                                   int(payload.get("nss_active", 0)))
                return HTTPStatus.OK, {"ok": True, **payload}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/spi/slave/tx":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                tx = _parse_bytes(payload.get("data", payload.get("tx", "")))
                c.spi_slave_load_tx(tx)
                return HTTPStatus.OK, {"ok": True, "tx": tx.hex(),
                                       "length": len(tx)}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/spi/slave/rx":
            try:
                max_len = int(query.get("max", ["56"])[0])
                rx = c.spi_slave_read_rx(max_len)
                return HTTPStatus.OK, {"ok": True, "rx": rx.hex(),
                                       "rx_bytes": list(rx),
                                       "length": len(rx)}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/spi/slave/status":
            try:
                return HTTPStatus.OK, {"ok": True, **c.spi_slave_status()}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        # ---- I2C 从机 ----
        if path == "/api/i2c/slave/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body) if body else {}
                c.i2c_slave_config(int(payload.get("scl", 0)),
                                   int(payload.get("sda", 1)),
                                   _parse_int(payload.get("addr", 0x20)))
                return HTTPStatus.OK, {"ok": True, **payload}
            except (DeviceError, ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/i2c/slave/tx":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                tx = _parse_bytes(payload.get("data", payload.get("tx", "")))
                c.i2c_slave_load_tx(tx)
                return HTTPStatus.OK, {"ok": True, "tx": tx.hex(),
                                       "length": len(tx)}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/i2c/slave/rx":
            try:
                max_len = int(query.get("max", ["56"])[0])
                rx = c.i2c_slave_read_rx(max_len)
                return HTTPStatus.OK, {"ok": True, "rx": rx.hex(),
                                       "rx_bytes": list(rx),
                                       "length": len(rx)}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        if path == "/api/i2c/slave/status":
            try:
                return HTTPStatus.OK, {"ok": True, **c.i2c_slave_status()}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        # ---- v1.3：计数 / PWM / 通断 / 寿命统计 ----
        if path == "/api/counter/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                pin = int(payload.get("pin", 0))
                mode = str(payload.get("mode", "freq")).lower()
                gate = int(payload.get("gate_ms", 1000))
                c.counter_config(pin, mode, gate)
                return HTTPStatus.OK, {"ok": True, "pin": pin, "mode": mode,
                                       "gate_ms": gate}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/counter/read":
            try:
                pin = int(query.get("pin", ["0"])[0])
                return HTTPStatus.OK, {"ok": True, **c.counter_read(pin)}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/pwm/config":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                pin = int(payload.get("pin", 0))
                freq = int(payload.get("freq_hz", 100))
                duty = int(payload.get("duty", 50))
                enable = bool(payload.get("enable", True))
                c.pwm_config(pin, freq, duty, enable)
                return HTTPStatus.OK, {"ok": True, "pin": pin, "freq_hz": freq,
                                       "duty": duty, "enable": enable}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/continuity":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                pin = int(payload.get("pin", 0))
                return HTTPStatus.OK, {"ok": True, **c.continuity_test(pin)}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/stats":
            try:
                return HTTPStatus.OK, {"ok": True, **c.lifetime_stats()}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

        # ---- v1.3：测试序列 ----
        if path == "/api/sequence/run":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                sequence = payload.get("sequence", payload)
                wait = bool(payload.get("wait", True)) if "sequence" in payload else True
                return self._sequence_run(sequence, wait)
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/sequence/status":
            return HTTPStatus.OK, {
                "ok": True, "state": self._seq_state,
                "has_result": self._seq_result is not None,
                "result": _seq_safe(self._seq_result)}

        if path == "/api/sequence/result":
            if self._seq_result is None:
                return HTTPStatus.NOT_FOUND, {"ok": False, "error": "尚未运行序列"}
            full = query.get("full", ["0"])[0] in ("1", "true")
            return HTTPStatus.OK, {"ok": self._seq_result["ok"],
                                   "result": _seq_safe(self._seq_result, full)}

        if path == "/api/sequence/stop":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            if self._seq_runner is not None:
                self._seq_runner.stop()
            return HTTPStatus.OK, {"ok": True, "running": self._seq_state["running"]}

        if path == "/api/sequence/report":
            if self._seq_result is None:
                return HTTPStatus.NOT_FOUND, {"ok": False, "error": "尚未运行序列"}
            from .report import sequence_html
            try:
                dev = c.info().as_dict()
            except (DeviceError, AttributeError):
                dev = None
            events = [(t, msg) for t, _lv, msg in list(c.events)]
            return HTTPStatus.OK, {
                "_html": sequence_html(self._seq_result, dev, events)}

        if path == "/api/sequence/capture":
            if self._seq_result is None:
                return HTTPStatus.NOT_FOUND, {"ok": False, "error": "尚未运行序列"}
            name = query.get("name", [""])[0]
            cap = (self._seq_result.get("captures") or {}).get(name)
            if not isinstance(cap, dict) or "samples" not in cap:
                return HTTPStatus.NOT_FOUND, {"ok": False,
                                              "error": f"没有名为 {name} 的波形采集"}
            if query.get("format", ["csv"])[0] == "csv":
                return HTTPStatus.OK, {"_text": _capture_csv(cap)}
            return HTTPStatus.OK, {"ok": True, "name": name,
                                   "capture": _seq_safe(
                                       {"captures": {name: cap}}, True)["captures"][name]}

        # ---- v1.5：协议解码 / 寿命测试 ----
        if path == "/api/decode":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                data = payload.get("data", payload.get("hex", ""))
                result = decode(
                    data,
                    frame=str(payload.get("frame", "auto")),
                    delimiter=payload.get("delimiter", "\n"),
                    length=int(payload.get("length", 0) or 0))
                if not result.get("ok"):
                    return HTTPStatus.BAD_REQUEST, {
                        "ok": False, "error": result.get("error", "解码失败"),
                        **result}
                return HTTPStatus.OK, {"ok": True, **result}
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/lifetest/start":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                payload = _load_json(body)
                wait = bool(payload.get("wait", False))
                return self._lifetest_start(payload, wait)
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/lifetest/status":
            return HTTPStatus.OK, {
                "ok": True, "state": self._life_state,
                "has_result": self._life_result is not None,
                "result": self._life_result}

        if path == "/api/lifetest/stop":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            runner = self._life_runner
            self._life_state["stopping"] = True
            if runner is not None:
                runner.stop()
            return HTTPStatus.OK, {"ok": True,
                                   "running": self._life_state["running"]}

        if path == "/api/lifetest/report":
            if self._life_result is None:
                return HTTPStatus.NOT_FOUND, {"ok": False, "error": "尚未运行寿命测试"}
            try:
                dev = c.info().as_dict()
            except (DeviceError, AttributeError):
                dev = None
            return HTTPStatus.OK, {"_html": lifetest_html(self._life_result, dev)}

        if path == "/openapi.json":
            return HTTPStatus.OK, openapi_spec()

        if path == "/docs":
            return HTTPStatus.OK, {"_html": DOCS_HTML}

        # ---- 通道相关 ----
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "channels":
            try:
                ch = int(parts[2])
                c._check_channel(ch)
            except (ValueError, TypeError):
                return HTTPStatus.BAD_REQUEST, {
                    "ok": False, "error": f"通道号必须在 1~{P.CHANNELS}"}

            rest = parts[3:]

            if not rest:
                if method == "GET":
                    try:
                        info = c.get_channel(ch)
                    except DeviceError as exc:
                        return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
                    meta = P.PIN_MAP[ch - 1]
                    return HTTPStatus.OK, {"ok": True, "channel": {
                        "channel": info.channel, "port": meta[0],
                        "net": meta[1], "pin": meta[2],
                        "state": info.state, "active": info.active,
                        "phase": info.phase, "on_ms": info.on_ms,
                        "off_ms": info.off_ms, "repeat": info.repeat,
                        "remain": info.remain,
                        "phase_left_ms": info.phase_left_ms}}
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False, "error": "不支持的方法"}

            action = rest[0]
            try:
                if action == "on":
                    c.set_channel(ch, True)
                    return HTTPStatus.OK, {"ok": True, "channel": ch, "state": True}
                if action == "off":
                    c.set_channel(ch, False)
                    return HTTPStatus.OK, {"ok": True, "channel": ch, "state": False}
                if action == "toggle":
                    c.toggle(ch)
                    return HTTPStatus.OK, {"ok": True, "channel": ch, "toggled": True}
                if action == "stop":
                    c.stop_cycle(ch)
                    return HTTPStatus.OK, {"ok": True, "channel": ch, "active": False}
                if action == "schedule":
                    if method == "DELETE":
                        c.stop_cycle(ch)
                        return HTTPStatus.OK, {"ok": True, "channel": ch, "active": False}
                    payload = _load_json(body)
                    on_ms = int(payload.get("on_ms", 500))
                    off_ms = int(payload.get("off_ms", 500))
                    repeat = int(payload.get("repeat", 0))
                    start_on = bool(payload.get("start_on", True))
                    c.set_cycle(ch, on_ms, off_ms, repeat, start_on)
                    return HTTPStatus.OK, {"ok": True, "channel": ch,
                                           "on_ms": on_ms, "off_ms": off_ms,
                                           "repeat": repeat, "start_on": start_on}
                if action == "pulse":
                    payload = _load_json(body) if body else {}
                    on_ms = int(payload.get("on_ms", 500))
                    off_ms = int(payload.get("off_ms", 0))
                    c.set_cycle(ch, on_ms, off_ms, 1, True)
                    return HTTPStatus.OK, {"ok": True, "channel": ch,
                                           "pulse_ms": on_ms}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}
            except json.JSONDecodeError as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"JSON 解析失败：{exc}"}

            return HTTPStatus.NOT_FOUND, {"ok": False, "error": "未知通道操作"}

        if path in ("/api/all", "/api/stop"):
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            try:
                if path == "/api/stop":
                    payload = _load_json(body) if body else {}
                    ch = int(payload.get("channel", 0))
                    c.stop_cycle(ch)
                    return HTTPStatus.OK, {"ok": True, "stopped": ch or "all"}
                payload = _load_json(body)
                if "mask" in payload:
                    mask = int(payload["mask"]) & ((1 << P.CHANNELS) - 1)
                else:
                    state = str(payload.get("state", "off")).lower()
                    mask = (0xFF if state in ("on", "1", "true", "all")
                            else 0x00) & ((1 << P.CHANNELS) - 1)
                c.set_all(mask)
                return HTTPStatus.OK, {"ok": True, "mask": mask}
            except DeviceError as exc:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}

        if path == "/api/firmware/update":
            if method != "POST":
                return HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False}
            return self._firmware_update(body)

        if path == "/api/firmware/status":
            return HTTPStatus.OK, {"ok": True, "last": self._fw_last}

        return HTTPStatus.NOT_FOUND, {"ok": False, "error": f"未知接口 {path}"}

    def _firmware_update(self, body: bytes) -> tuple[int, dict]:
        c = self.controller
        try:
            ctype = ""
            image: bytes
            if body.lstrip()[:1] == b"{":
                payload = _load_json(body)
                ctype = "json"
                path = payload.get("path", "")
                if not path:
                    return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少 path"}
                with open(path, "rb") as f:
                    image = f.read()
            else:
                ctype = "raw"
                image = body
                if not image:
                    return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "固件内容为空"}

            started = time.time()
            result = c.update_firmware(image)
            self._fw_last = {"time": started, "ok": True,
                             "source": ctype, **result}
            return HTTPStatus.OK, {"ok": True, **result}
        except FileNotFoundError as exc:
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"文件不存在：{exc}"}
        except (DeviceError, ValueError) as exc:
            self._fw_last = {"time": time.time(), "ok": False, "error": str(exc)}
            return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": str(exc)}

    # ---------------- 测试序列执行 ----------------

    def _sequence_run(self, sequence: dict, wait: bool) -> tuple[int, dict]:
        from .sequence import SequenceRunner

        if not self._seq_lock.acquire(blocking=False):
            return HTTPStatus.CONFLICT, {"ok": False,
                                         "error": "已有序列在运行，请先停止或等待完成"}
        runner = SequenceRunner(self.controller)
        self._seq_runner = runner
        self._seq_state = {"running": True, "done": 0,
                           "started": time.time(), "last": {}}

        def progress(record: dict) -> None:
            self._seq_state["done"] = record.get("index", 0)
            self._seq_state["last"] = {"type": record.get("type"),
                                       "ok": record.get("ok"),
                                       "error": record.get("error", "")}

        try:
            if wait:
                try:
                    result = runner.run(sequence, progress_cb=progress)
                    self._seq_result = result
                finally:
                    self._seq_state["running"] = False
                return HTTPStatus.OK, {"ok": result["ok"],
                                       "error": result["error"],
                                       "result": _seq_safe(result)}
            threading.Thread(target=self._sequence_bg,
                             args=(runner, sequence, progress),
                             name="usbrelay-sequence", daemon=True).start()
            return HTTPStatus.OK, {"ok": True, "started": True}
        except (ValueError, TypeError) as exc:
            self._seq_state["running"] = False
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}
        finally:
            if wait:
                self._seq_lock.release()

    def _sequence_bg(self, runner, sequence: dict, progress) -> None:
        try:
            self._seq_result = runner.run(sequence, progress_cb=progress)
        except Exception as exc:            # 序列内部异常也记录，避免状态卡死
            self._seq_result = {"name": str(sequence.get("name", "")),
                                "ok": False, "error": str(exc),
                                "steps": [], "captures": {}}
        finally:
            self._seq_state["running"] = False
            self._seq_lock.release()

    # ---------------- 触点寿命测试执行 ----------------

    def _lifetest_start(self, payload: dict, wait: bool) -> tuple[int, dict]:
        cycles = int(payload.get("cycles", 100))
        runner = LifeTestRunner(
            self.controller,
            channel=int(payload.get("channel", 1)),
            cycles=cycles,
            on_ms=int(payload.get("on_ms", 100)),
            off_ms=int(payload.get("off_ms", 100)),
            verify_pin=int(payload.get("verify_pin", -1)),
            max_consecutive=int(payload.get("max_consecutive", 2)),
            max_total=int(payload.get("max_total", 6)),
            settle_ms=int(payload.get("settle_ms", 0)))

        if not self._life_lock.acquire(blocking=False):
            return HTTPStatus.CONFLICT, {
                "ok": False, "error": "已有寿命测试在运行，请先停止或等待完成"}

        self._life_runner = runner
        self._life_result = None
        self._life_state = {"running": True, "done": 0, "target": cycles,
                            "misses": 0, "consecutive": 0, "stopping": False}

        def progress(info: dict) -> None:
            self._life_state.update({
                "done": info.get("cycle", 0),
                "misses": info.get("misses", 0),
                "consecutive": info.get("consecutive", 0),
                "verdict": info.get("verdict", "")})

        try:
            if wait:
                try:
                    result = runner.run(progress_cb=progress)
                    self._life_result = result
                finally:
                    self._life_state["running"] = False
                    self._life_runner = None
                return HTTPStatus.OK, {"ok": result["ok"],
                                       "error": result["error"],
                                       "result": result}
            threading.Thread(target=self._lifetest_bg, args=(runner, progress),
                             name="usbrelay-lifetest", daemon=True).start()
            return HTTPStatus.OK, {"ok": True, "started": True}
        except (ValueError, TypeError) as exc:
            self._life_state["running"] = False
            self._life_runner = None
            return HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}
        finally:
            if wait:
                self._life_lock.release()

    def _lifetest_bg(self, runner, progress) -> None:
        try:
            self._life_result = runner.run(progress_cb=progress)
        except Exception as exc:
            self._life_result = {"name": f"触点寿命测试 CH{runner.channel}",
                                 "ok": False, "verdict": "FAIL",
                                 "error": str(exc), "failures": [],
                                 "cycles_done": 0, "misses": 0,
                                 "consecutive_misses": 0,
                                 "target_cycles": runner.cycles,
                                 "start": time.time(), "end": time.time(),
                                 "duration_s": 0.0}
        finally:
            self._life_state["running"] = False
            self._life_state["stopping"] = False
            self._life_runner = None
            self._life_lock.release()


# ---------------- HTTP Handler ----------------


def _load_json(body: bytes) -> dict:
    if not body:
        return {}
    return json.loads(body.decode("utf-8"))


def _parse_int(value) -> int:
    """支持 80、'0x50'、'80'。"""
    if isinstance(value, str):
        return int(value, 0)
    return int(value)


def _parse_bytes(value) -> bytes:
    """把 '01 02 AB' / '0102ab' / [1,2,171] 转成 bytes；空值返回 b''。"""
    if value is None or value == "":
        return b""
    if isinstance(value, (list, tuple)):
        return bytes(int(v) & 0xFF for v in value)
    if isinstance(value, str):
        text = value.strip().replace(" ", "").replace("-", "").replace(",", "")
        if text.lower().startswith("0x"):
            text = text[2:]
        if len(text) % 2:
            raise ValueError("十六进制字符串长度必须为偶数")
        return bytes.fromhex(text)
    raise ValueError("data 必须是十六进制字符串或整数数组")


def _seq_safe(result: dict | None, full: bool = False) -> dict | None:
    """把序列结果转成 JSON 可序列化形式；波形原始字节默认只留元信息。"""
    if result is None:
        return None
    out = {k: v for k, v in result.items() if k != "captures"}
    caps = {}
    for name, cap in (result.get("captures") or {}).items():
        if isinstance(cap, dict) and "samples" in cap:
            item = {"rate_hz": cap.get("rate_hz"), "length": cap.get("length"),
                    "count": cap.get("count")}
            if full:
                item["samples"] = bytes(cap["samples"]).hex()
            caps[name] = item
        else:
            caps[name] = cap
    out["captures"] = caps
    return out


def _capture_csv(cap: dict) -> str:
    samples = bytes(cap.get("samples", b""))
    rate = max(1, int(cap.get("rate_hz", 1000)))
    lines = ["index,time_ms," + ",".join(f"AIN{i}" for i in range(P.AIN_COUNT))]
    for idx, value in enumerate(samples):
        t = idx * 1000.0 / rate
        bits = ",".join(str((value >> ch) & 1) for ch in range(P.AIN_COUNT))
        lines.append(f"{idx},{t:.3f},{bits}")
    return "\n".join(lines) + "\n"


def _make_handler(server: ApiServer):
    class Handler(BaseHTTPRequestHandler):
        server_version = "usbrelay/1.0"

        def log_message(self, fmt, *args):  # 静默，避免刷屏
            pass

        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods",
                             "GET,POST,PUT,DELETE,OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Content-Type, X-API-Key")

        def _respond(self, status: int, payload: dict):
            if "_html" in payload:
                data = payload["_html"].encode("utf-8")
                ctype = "text/html; charset=utf-8"
            elif "_text" in payload:
                data = payload["_text"].encode("utf-8")
                ctype = "text/plain; charset=utf-8"
            else:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                ctype = "application/json; charset=utf-8"
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self._cors()
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self.send_response(HTTPStatus.NO_CONTENT)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _handle(self, method: str):
            if server.api_key:
                if self.headers.get("X-API-Key", "") != server.api_key:
                    self._respond(HTTPStatus.UNAUTHORIZED,
                                  {"ok": False, "error": "API Key 无效"})
                    return

            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length > 0 else b""
            query = parse_qs(parsed.query)

            try:
                status, payload = server.dispatch(method, parsed.path, query, body)
            except Exception as exc:  # 兜底，避免线程崩溃
                status, payload = HTTPStatus.INTERNAL_SERVER_ERROR, {
                    "ok": False, "error": f"服务器异常：{exc}"}
            self._respond(int(status), payload)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._handle("PUT")

        def do_DELETE(self):
            self._handle("DELETE")

    return Handler


# ---------------- OpenAPI ----------------


def _channel_param():
    return {"name": "channel", "in": "path", "required": True,
            "schema": {"type": "integer", "minimum": 1, "maximum": P.CHANNELS}}


def _ain_pin_param():
    return {"name": "pin", "in": "path", "required": True,
            "schema": {"type": "integer", "minimum": 0,
                       "maximum": P.AIN_COUNT - 1}}


def openapi_spec() -> dict:
    channel_ops = {
        "/api/channels/{channel}/on": {
            "post": {
                "summary": "导通指定通道（立即导通）",
                "parameters": [_channel_param()],
                "responses": {"200": {"description": "成功"}},
            }
        },
        "/api/channels/{channel}/off": {
            "post": {
                "summary": "断开指定通道",
                "parameters": [_channel_param()],
                "responses": {"200": {"description": "成功"}},
            }
        },
        "/api/channels/{channel}/toggle": {
            "post": {
                "summary": "取反指定通道",
                "parameters": [_channel_param()],
                "responses": {"200": {"description": "成功"}},
            }
        },
        "/api/channels/{channel}/pulse": {
            "post": {
                "summary": "单次脉冲：导通 on_ms 后自动断开",
                "parameters": [_channel_param()],
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "on_ms": {"type": "integer", "minimum": 1,
                                  "maximum": 3600000, "default": 500},
                        "off_ms": {"type": "integer", "minimum": 0,
                                   "maximum": 3600000, "default": 0},
                    }}}}},
                "responses": {"200": {"description": "成功"}},
            }
        },
        "/api/channels/{channel}/schedule": {
            "put": {
                "summary": "设置导通/断开时间循环",
                "parameters": [_channel_param()],
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {
                        "type": "object",
                        "properties": {
                            "on_ms": {"type": "integer", "minimum": 1,
                                      "maximum": 3600000, "default": 500},
                            "off_ms": {"type": "integer", "minimum": 0,
                                       "maximum": 3600000, "default": 500},
                            "repeat": {"type": "integer", "minimum": 0,
                                       "maximum": 65535, "default": 0,
                                       "description": "0 表示无限循环"},
                            "start_on": {"type": "boolean", "default": True},
                        },
                    }}},
                },
                "responses": {"200": {"description": "成功"}},
            },
            "delete": {
                "summary": "停止该通道定时（保持当前继电器状态）",
                "parameters": [_channel_param()],
                "responses": {"200": {"description": "成功"}},
            },
        },
        "/api/channels/{channel}": {
            "get": {
                "summary": "读取单个通道状态与定时参数",
                "parameters": [_channel_param()],
                "responses": {"200": {"description": "成功"}},
            }
        },
    }

    return {
        "openapi": "3.0.3",
        "info": {
            "title": "AI Relay 8CH + AIN8 API",
            "version": API_VERSION,
            "description": "8 路继电器控制 + AIN0~AIN7 多功能扩展接口"
                           "（ADC 电压采集 / 数字输入输出 / SPI 主从 / I2C 主从 / USART / "
                           "逻辑分析仪 / 电压表）。"
                           "V1.5 增加 UART/Modbus RTU 协议解码、触点寿命测试（IEC 61810-2）、"
                           "Web 面板与按序列号多设备管理。"
                           "USB HID 免驱，所有接口返回 JSON，支持浏览器/脚本/AI 直接调用。",
        },
        "servers": [{"url": "http://127.0.0.1:8765"}],
        "paths": {
            "/api/health": {"get": {"summary": "健康检查",
                                    "responses": {"200": {"description": "OK"}}}},
            "/api/device": {"get": {"summary": "设备连接与固件信息",
                                    "responses": {"200": {"description": "OK"}}}},
            "/api/device/reconnect": {"post": {"summary": "重新连接设备",
                                               "responses": {"200": {"description": "OK"}}}},
            "/api/channels": {"get": {"summary": "读取全部 8 路状态",
                                      "responses": {"200": {"description": "OK"}}}},
            "/api/all": {"post": {
                "summary": "全部导通/断开",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "state": {"type": "string", "enum": ["on", "off"]},
                        "mask": {"type": "integer", "minimum": 0,
                                 "maximum": (1 << P.CHANNELS) - 1},
                    }}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/stop": {"post": {
                "summary": "停止定时（channel=0 表示全部）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {"channel": {"type": "integer",
                                               "minimum": 0, "maximum": P.CHANNELS}},
                }}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/logs": {"get": {"summary": "读取运行日志（?limit=50）",
                                  "responses": {"200": {"description": "OK"}}}},
            "/api/ain": {"get": {"summary": "读取 AIN0~AIN7 模式与实时值",
                                 "responses": {"200": {"description": "OK"}}}},
            "/api/ain/{pin}": {"get": {
                "summary": "读取单个 AIN 引脚",
                "parameters": [_ain_pin_param()],
                "responses": {"200": {"description": "OK"}}}},
            "/api/ain/{pin}/mode": {"post": {
                "summary": "设置引脚模式：adc / din / dout",
                "parameters": [_ain_pin_param()],
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "mode": {"type": "string",
                                 "enum": ["adc", "din", "dout"]},
                        "arg": {"type": "integer", "minimum": 0, "maximum": 2,
                                "description": "ADC=采样码；DIN=0浮空/1上拉/2下拉；DOUT=初始电平"},
                    },
                    "required": ["mode"]}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/ain/{pin}/write": {"post": {
                "summary": "数字输出（需先设为 dout）",
                "parameters": [_ain_pin_param()],
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {"value": {"type": "integer",
                                             "enum": [0, 1]}},
                    "required": ["value"]}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/ain/{pin}/adc": {"get": {
                "summary": "读取单个引脚 ADC 原始值与电压",
                "parameters": [_ain_pin_param()],
                "responses": {"200": {"description": "OK"}}}},
            "/api/ain/adc": {"post": {
                "summary": "按位图扫描 ADC（mask bit0=AIN0）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {"mask": {"type": "integer",
                                            "minimum": 0, "maximum": 255,
                                            "default": 255}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/ain/config": {"post": {
                "summary": "配置 ADC 参考电压与采样时间",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "vref_mv": {"type": "integer", "minimum": 1000,
                                    "maximum": 5000, "default": 3300},
                        "sample": {"type": "integer", "minimum": 0,
                                   "maximum": 7, "default": 7}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/spi/config": {"post": {
                "summary": "配置 SPI1 主机（SCK=AIN5 MISO=AIN6 MOSI=AIN7）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "prescaler": {"type": "integer", "minimum": 0,
                                      "maximum": 7, "default": 4,
                                      "description": "0~7 对应 48MHz/2~/256"},
                        "cpol": {"type": "integer", "enum": [0, 1]},
                        "cpha": {"type": "integer", "enum": [0, 1]},
                        "cs_pin": {"type": "integer", "minimum": -1,
                                   "maximum": 4, "default": 4,
                                   "description": "-1=不使用片选"},
                        "cs_active": {"type": "integer", "enum": [0, 1]}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/spi/transfer": {"post": {
                "summary": "SPI 全双工收发（data 为十六进制字符串或字节数组）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {"data": {"type": "string",
                                            "example": "9F000000"}},
                    "required": ["data"]}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/i2c/config": {"post": {
                "summary": "配置软件 I2C（任选两个 AIN 引脚）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "scl": {"type": "integer", "minimum": 0,
                                "maximum": 7, "default": 0},
                        "sda": {"type": "integer", "minimum": 0,
                                "maximum": 7, "default": 1},
                        "speed_khz": {"type": "integer", "minimum": 10,
                                      "maximum": 400, "default": 100}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/i2c/transfer": {"post": {
                "summary": "I2C 写 / 读 / 写后读",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "addr": {"type": "string", "example": "0x50"},
                        "op": {"type": "integer", "enum": [0, 1, 2],
                               "description": "0=写 1=读 2=写后读"},
                        "write": {"type": "string", "example": "00"},
                        "read_len": {"type": "integer", "minimum": 0,
                                     "maximum": 56, "default": 0}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/uart/config": {"post": {
                "summary": "配置 USART2（TX=AIN2 PA2，RX=AIN3 PA3，8N1）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {"baud": {"type": "integer",
                                            "minimum": 1200,
                                            "maximum": 3000000,
                                            "default": 115200}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/uart/tx": {"post": {
                "summary": "UART 发送（data 十六进制或 text 文本）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {"data": {"type": "string", "example": "48656C6C6F"},
                                   "text": {"type": "string"}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/uart/rx": {"get": {
                "summary": "读取 UART 接收缓冲（?max=56）",
                "responses": {"200": {"description": "OK"}}}},
            "/api/ain/volt": {"get": {
                "summary": "电压表：每通道多次采样的 min/max/avg（mV）",
                "parameters": [
                    {"name": "mask", "in": "query", "schema": {"type": "integer",
                                                               "minimum": 0,
                                                               "maximum": 255,
                                                               "default": 255}},
                    {"name": "samples", "in": "query", "schema": {"type": "integer",
                                                                  "minimum": 1,
                                                                  "maximum": 32,
                                                                  "default": 8}},
                ],
                "responses": {"200": {"description": "OK"}}}},
            "/api/logic/config": {"post": {
                "summary": "逻辑分析仪配置（8 通道，1Hz~1MHz，16~1024 点）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "rate_hz": {"type": "integer", "minimum": 1,
                                    "maximum": 1000000, "default": 1000},
                        "length": {"type": "integer", "minimum": 16,
                                   "maximum": P.LA_MAX_LEN, "default": 1024}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/logic/start": {"post": {
                "summary": "启动采样（自动把 ADC 引脚切为数字输入，采完恢复）",
                "responses": {"200": {"description": "OK"}}}},
            "/api/logic/stop": {"post": {
                "summary": "停止采样", "responses": {"200": {"description": "OK"}}}},
            "/api/logic/status": {"get": {
                "summary": "采样状态（state / count / length / progress）",
                "responses": {"200": {"description": "OK"}}}},
            "/api/logic/capture": {"post": {
                "summary": "配置 + 采样 + 取回全部波形（含 8 通道电平序列与上升沿计数）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "rate_hz": {"type": "integer", "minimum": 1,
                                    "maximum": 1000000, "default": 1000},
                        "length": {"type": "integer", "minimum": 16,
                                   "maximum": P.LA_MAX_LEN, "default": 1024}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/spi/slave/config": {"post": {
                "summary": "配置 SPI1 从机（SCK=AIN5 MISO=AIN6 MOSI=AIN7，软件片选）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "cpol": {"type": "integer", "enum": [0, 1]},
                        "cpha": {"type": "integer", "enum": [0, 1]},
                        "nss_pin": {"type": "integer", "minimum": -1,
                                    "maximum": 4, "default": -1,
                                    "description": "-1=不检测片选"},
                        "nss_active": {"type": "integer", "enum": [0, 1]}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/spi/slave/tx": {"post": {
                "summary": "预装从机待发送数据（1~64 字节）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {"data": {"type": "string",
                                            "example": "A1B2C3"}},
                    "required": ["data"]}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/spi/slave/rx": {"get": {
                "summary": "读取从机收到的数据（?max=56）",
                "responses": {"200": {"description": "OK"}}}},
            "/api/spi/slave/status": {"get": {
                "summary": "从机状态（rx_len / tx_len / frames / overflow）",
                "responses": {"200": {"description": "OK"}}}},
            "/api/i2c/slave/config": {"post": {
                "summary": "配置软件 I2C 从机（任选两个 AIN 引脚 + 7 位地址）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {
                        "scl": {"type": "integer", "minimum": 0,
                                "maximum": 7, "default": 0},
                        "sda": {"type": "integer", "minimum": 0,
                                "maximum": 7, "default": 1},
                        "addr": {"type": "string", "example": "0x20"}}}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/i2c/slave/tx": {"post": {
                "summary": "预装从机待发送数据（1~64 字节）",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object",
                    "properties": {"data": {"type": "string", "example": "0102"}},
                    "required": ["data"]}}}},
                "responses": {"200": {"description": "OK"}}}},
            "/api/i2c/slave/rx": {"get": {
                "summary": "读取主机写入从机的数据（?max=56）",
                "responses": {"200": {"description": "OK"}}}},
            "/api/i2c/slave/status": {"get": {
                "summary": "从机状态（state / rx_len / tx_len / frames）",
                "responses": {"200": {"description": "OK"}}}},
            "/api/firmware/update": {"post": {
                "summary": "在线升级固件（JSON path 或 application/octet-stream 原始固件）",
                "requestBody": {"content": {
                    "application/json": {"schema": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"]}},
                    "application/octet-stream": {"schema": {"type": "string",
                                                             "format": "binary"}},
                }},
                "responses": {"200": {"description": "升级完成"}}}},
            "/api/firmware/status": {"get": {"summary": "最近一次升级结果",
                                             "responses": {"200": {"description": "OK"}}}},
            **channel_ops,
            **_V13_PATHS,
        },
    }


def _pin_body(fields: dict) -> dict:
    return {"content": {"application/json": {"schema": {
        "type": "object", "properties": fields}}}}


_V13_PATHS = {
    "/api/counter/config": {"post": {
        "summary": "配置频率计/计数器（mode=stop/freq/count，gate_ms 10~10000）",
        "requestBody": _pin_body({
            "pin": {"type": "integer", "minimum": 0, "maximum": 7},
            "mode": {"type": "string", "enum": ["stop", "freq", "count"],
                     "default": "freq"},
            "gate_ms": {"type": "integer", "minimum": 10, "maximum": 10000,
                        "default": 1000}}),
        "responses": {"200": {"description": "OK"}}}},
    "/api/counter/read": {"get": {
        "summary": "读取计数结果（freq_hz / gate_count / total / done）",
        "parameters": [{"name": "pin", "in": "query", "schema": {
            "type": "integer", "minimum": 0, "maximum": 7, "default": 0}}],
        "responses": {"200": {"description": "OK"}}}},
    "/api/pwm/config": {"post": {
        "summary": "软件 PWM / 方波输出（1~500Hz，占空比 0~100%）",
        "requestBody": _pin_body({
            "pin": {"type": "integer", "minimum": 0, "maximum": 7},
            "freq_hz": {"type": "integer", "minimum": 1, "maximum": 500,
                        "default": 100},
            "duty": {"type": "integer", "minimum": 0, "maximum": 100,
                     "default": 50},
            "enable": {"type": "boolean", "default": True}}),
        "responses": {"200": {"description": "OK"}}}},
    "/api/continuity": {"post": {
        "summary": "通断测试（内部上拉粗测，closed=true 表示对地导通）",
        "requestBody": _pin_body({
            "pin": {"type": "integer", "minimum": 0, "maximum": 7}}),
        "responses": {"200": {"description": "OK"}}}},
    "/api/stats": {"get": {
        "summary": "继电器动作统计：设备本次上电计数 + 上位机跨重启累计",
        "responses": {"200": {"description": "OK"}}}},
    "/api/sequence/run": {"post": {
        "summary": "运行 JSON 测试序列（wait=true 同步等待结果，false 后台运行）",
        "requestBody": _pin_body({
            "sequence": {"type": "object", "description": "序列定义（steps 数组）"},
            "wait": {"type": "boolean", "default": True}}),
        "responses": {"200": {"description": "OK"},
                      "409": {"description": "已有序列在运行"}}}},
    "/api/sequence/status": {"get": {
        "summary": "序列运行状态与最近一次结果摘要",
        "responses": {"200": {"description": "OK"}}}},
    "/api/sequence/result": {"get": {
        "summary": "最近一次序列结果（?full=1 时波形以 hex 返回）",
        "responses": {"200": {"description": "OK"}}}},
    "/api/sequence/stop": {"post": {
        "summary": "停止正在运行的序列",
        "responses": {"200": {"description": "OK"}}}},
    "/api/sequence/report": {"get": {
        "summary": "最近一次序列的 HTML 报告（含波形 SVG 与事件打标）",
        "responses": {"200": {"description": "HTML"}}}},
    "/api/sequence/capture": {"get": {
        "summary": "导出某次波形采集（?name=cap1&format=csv 或 json）",
        "responses": {"200": {"description": "OK"}}}},
    "/panel": {"get": {"summary": "Web 远程控制面板（自包含 HTML）",
                       "responses": {"200": {"description": "HTML"}}}},
    "/api/devices": {"get": {
        "summary": "枚举全部 APP/BOOT 设备（含序列号与当前选中标记）",
        "responses": {"200": {"description": "OK"}}}},
    "/api/device/select": {"post": {
        "summary": "按序列号切换目标设备，serial 为空表示自动选择第一台",
        "requestBody": {"content": {"application/json": {"schema": {
            "type": "object",
            "properties": {"serial": {"type": "string"}}}}}},
        "responses": {"200": {"description": "OK"},
                      "503": {"description": "设备不存在"}}}},
    "/api/decode": {"post": {
        "summary": "UART/Modbus RTU 帧解码（不占用硬件）",
        "requestBody": {"content": {"application/json": {"schema": {
            "type": "object",
            "properties": {
                "data": {"type": "string", "description": "十六进制字符串"},
                "frame": {"type": "string",
                          "enum": ["modbus", "auto", "line", "raw", "fixed"]},
                "delimiter": {"type": "string", "default": "\n"},
                "length": {"type": "integer", "minimum": 1},
            },
            "required": ["data"]}}}},
        "responses": {"200": {"description": "OK"},
                      "400": {"description": "数据或参数错误"}}}},
    "/api/lifetest/start": {"post": {
        "summary": "启动触点寿命测试（IEC 61810-2 判据）",
        "requestBody": {"content": {"application/json": {"schema": {
            "type": "object",
            "properties": {
                "channel": {"type": "integer", "minimum": 1, "maximum": P.CHANNELS},
                "cycles": {"type": "integer", "minimum": 1},
                "on_ms": {"type": "integer", "minimum": 1},
                "off_ms": {"type": "integer", "minimum": 0},
                "verify_pin": {"type": "integer", "minimum": -1,
                               "maximum": P.AIN_COUNT - 1,
                               "description": "反馈 AIN 引脚，-1=不接反馈"},
                "max_consecutive": {"type": "integer", "default": 2},
                "max_total": {"type": "integer", "default": 6},
                "settle_ms": {"type": "integer", "default": 0},
                "wait": {"type": "boolean", "default": False},
            },
            "required": ["channel"]}}}},
        "responses": {"200": {"description": "OK"},
                      "409": {"description": "已有寿命测试在运行"}}}},
    "/api/lifetest/status": {"get": {
        "summary": "寿命测试进度与最近一次结果",
        "responses": {"200": {"description": "OK"}}}},
    "/api/lifetest/stop": {"post": {
        "summary": "停止寿命测试",
        "responses": {"200": {"description": "OK"}}}},
    "/api/lifetest/report": {"get": {
        "summary": "最近一次寿命测试的 HTML 报告",
        "responses": {"200": {"description": "HTML"}}}},
}


DOCS_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>AI Relay 8CH + AIN8 API</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; background:#070B14; color:#E6F1FF;
         font-family:"Segoe UI","Microsoft YaHei UI",sans-serif; }
  header { padding:36px 48px 20px; background:
      radial-gradient(900px 220px at 12% -40%, #00E5FF33, transparent),
      radial-gradient(700px 200px at 88% -30%, #FF3D9A22, transparent); }
  h1 { margin:0 0 6px; font-size:30px; letter-spacing:2px; }
  h1 span { color:#00E5FF; }
  .sub { color:#6B8299; font-size:13px; letter-spacing:1px; }
  main { padding: 10px 48px 60px; max-width: 1120px; }
  .grid { display:grid; grid-template-columns: 1fr 1fr; gap:16px; }
  .card { background:#0D1522; border:1px solid #17263A; border-radius:14px;
          padding:18px 20px; box-shadow:0 0 30px #00e5ff08 inset; }
  .method { display:inline-block; font-size:11px; font-weight:700;
            padding:2px 8px; border-radius:6px; margin-right:10px; }
  .get { background:#00e5ff22; color:#00E5FF; }
  .post { background:#00ffa322; color:#00FFA3; }
  .put { background:#ffb02022; color:#FFB020; }
  .delete { background:#ff3d9a22; color:#FF3D9A; }
  code, pre { font-family: Consolas, monospace; }
  pre { background:#050A12; border:1px solid #132235; border-radius:10px;
        padding:14px 16px; overflow:auto; font-size:12.5px; color:#B7D6EA; }
  .path { font-size:14px; color:#E6F1FF; }
  .desc { color:#8AA2B8; font-size:12.5px; margin-top:6px; }
  .tag { color:#6B8299; font-size:12px; margin:26px 0 10px;
         letter-spacing:2px; text-transform:uppercase; }
  a { color:#00E5FF; }
</style>
</head>
<body>
<header>
  <h1>AI RELAY <span>8CH</span> + AIN8</h1>
  <div class="sub">USB HID 免驱 · 8 路继电器输出（COM/NO/NC）· AIN0~AIN7 ADC / GPIO / SPI / I2C / UART</div>
  <div class="sub" style="margin-top:8px">
    <a href="/panel">▸ Web 控制面板</a> ·
    <a href="/openapi.json">OpenAPI 规格</a> ·
    v1.5：协议解码 / 触点寿命测试 / 多设备管理
  </div>
</header>
<main>
  <div class="tag">快速开始</div>
  <pre>curl http://127.0.0.1:8765/api/channels

# 让 1 号通道每 500ms 导通、500ms 断开，循环 10 次
curl -X PUT http://127.0.0.1:8765/api/channels/1/schedule \\
  -H "Content-Type: application/json" \\
  -d "{\\"on_ms\\":500,\\"off_ms\\":500,\\"repeat\\":10}"

# 立即断开全部
curl -X POST http://127.0.0.1:8765/api/all \\
  -H "Content-Type: application/json" -d "{\\"state\\":\\"off\\"}"

# 读取 AIN0~AIN7 电压与模式
curl http://127.0.0.1:8765/api/ain

# AIN0 设为输出并置高，AIN1 设为数字输入（上拉）
curl -X POST http://127.0.0.1:8765/api/ain/0/mode -H "Content-Type: application/json" -d "{\\"mode\\":\\"dout\\"}"
curl -X POST http://127.0.0.1:8765/api/ain/0/write -H "Content-Type: application/json" -d "{\\"value\\":1}"
curl -X POST http://127.0.0.1:8765/api/ain/1/mode -H "Content-Type: application/json" -d "{\\"mode\\":\\"din\\",\\"arg\\":1}"

# SPI：AIN5=SCK AIN6=MISO AIN7=MOSI，读 JEDEC ID
curl -X POST http://127.0.0.1:8765/api/spi/config -H "Content-Type: application/json" -d "{\\"prescaler\\":4,\\"cs_pin\\":4}"
curl -X POST http://127.0.0.1:8765/api/spi/transfer -H "Content-Type: application/json" -d "{\\"data\\":\\"9F000000\\"}"

# I2C：SCL=AIN0 SDA=AIN1，写后读 2 字节
curl -X POST http://127.0.0.1:8765/api/i2c/config -H "Content-Type: application/json" -d "{\\"scl\\":0,\\"sda\\":1,\\"speed_khz\\":100}"
curl -X POST http://127.0.0.1:8765/api/i2c/transfer -H "Content-Type: application/json" -d "{\\"addr\\":\\"0x50\\",\\"op\\":2,\\"write\\":\\"00\\",\\"read_len\\":2}"

# UART2：AIN2=TX AIN3=RX
curl -X POST http://127.0.0.1:8765/api/uart/config -H "Content-Type: application/json" -d "{\\"baud\\":115200}"
curl -X POST http://127.0.0.1:8765/api/uart/tx -H "Content-Type: application/json" -d "{\\"text\\":\\"Hello\\"}"

# 电压表：读全部通道 min/max/avg（每脚采样 8 次）
curl "http://127.0.0.1:8765/api/ain/volt?mask=255&samples=8"

# 逻辑分析仪：1kHz 采样 1024 点，返回 8 通道波形
curl -X POST http://127.0.0.1:8765/api/logic/capture -H "Content-Type: application/json" -d "{\\"rate_hz\\":1000,\\"length\\":1024}"

# SPI 从机：预装应答数据，主机读走后再取回主机写入内容
curl -X POST http://127.0.0.1:8765/api/spi/slave/config -H "Content-Type: application/json" -d "{\\"cpol\\":0,\\"cpha\\":0,\\"nss_pin\\":4}"
curl -X POST http://127.0.0.1:8765/api/spi/slave/tx -H "Content-Type: application/json" -d "{\\"data\\":\\"A1B2C3\\"}"
curl http://127.0.0.1:8765/api/spi/slave/rx

# I2C 从机：地址 0x20，SCL=AIN0 SDA=AIN1
curl -X POST http://127.0.0.1:8765/api/i2c/slave/config -H "Content-Type: application/json" -d "{\\"scl\\":0,\\"sda\\":1,\\"addr\\":\\"0x20\\"}"
curl -X POST http://127.0.0.1:8765/api/i2c/slave/tx -H "Content-Type: application/json" -d "{\\"data\\":\\"0102\\"}"</pre>

  <div class="tag">接口列表</div>
  <div class="grid">
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/channels</span>
      <div class="desc">读取 8 路状态、吸合/断开时间、剩余次数</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/channels/{n}</span>
      <div class="desc">读取单路详细信息（n = 1~8）</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/channels/{n}/on</span>
      <div class="desc">立即导通</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/channels/{n}/off</span>
      <div class="desc">立即断开</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/channels/{n}/toggle</span>
      <div class="desc">翻转当前状态</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/channels/{n}/pulse</span>
      <div class="desc">单次脉冲：{"on_ms":500} 导通后自动断开</div></div>
    <div class="card"><span class="method put">PUT</span>
      <span class="path">/api/channels/{n}/schedule</span>
      <div class="desc">设置导通/断开时间与循环次数（设备内部定时）</div></div>
    <div class="card"><span class="method delete">DELETE</span>
      <span class="path">/api/channels/{n}/schedule</span>
      <div class="desc">停止该路定时，保持当前继电器状态</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/all</span>
      <div class="desc">{"state":"on"|"off"} 或 {"mask":0~255} 全通道控制</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/stop</span>
      <div class="desc">{"channel":0~4} 停止定时，0=全部</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/device</span>
      <div class="desc">连接状态、固件版本、运行时间</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/device/reconnect</span>
      <div class="desc">重新枚举并连接设备</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/firmware/update</span>
      <div class="desc">在线升级固件（JSON path 或二进制 body）</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/firmware/status</span>
      <div class="desc">最近一次升级结果</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/logs</span>
      <div class="desc">运行日志，?limit=50</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/ain</span>
      <div class="desc">AIN0~AIN7 模式、电平、ADC 原始值与电压</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/ain/{pin}</span>
      <div class="desc">单个 AIN 引脚（pin = 0~7）</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/ain/{pin}/mode</span>
      <div class="desc">{"mode":"adc|din|dout","arg":0~2}</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/ain/{pin}/write</span>
      <div class="desc">{"value":0|1} 数字输出</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/ain/{pin}/adc</span>
      <div class="desc">单脚 ADC 原始值与 mV</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/ain/adc</span>
      <div class="desc">{"mask":255} 位图扫描 ADC</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/ain/config</span>
      <div class="desc">{"vref_mv":3300,"sample":7}</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/spi/config</span>
      <div class="desc">SPI1 主机：分频 / CPOL / CPHA / 片选</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/spi/transfer</span>
      <div class="desc">{"data":"9F000000"} 全双工收发</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/i2c/config</span>
      <div class="desc">{"scl":0,"sda":1,"speed_khz":100}</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/i2c/transfer</span>
      <div class="desc">{"addr":"0x50","op":0|1|2,"write":"00","read_len":2}</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/uart/config</span>
      <div class="desc">{"baud":115200} TX=AIN2 RX=AIN3</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/uart/tx</span>
      <div class="desc">{"text":"Hello"} 或 {"data":"48656C6C6F"}</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/uart/rx</span>
      <div class="desc">读取串口接收缓冲，?max=56</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/ain/volt</span>
      <div class="desc">电压表：?mask=255&amp;samples=8，返回每脚 min/max/avg（mV）</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/logic/config</span>
      <div class="desc">{"rate_hz":1000,"length":1024} 逻辑分析仪配置</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/logic/start</span>
      <div class="desc">启动 8 通道采样</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/logic/stop</span>
      <div class="desc">停止采样</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/logic/status</span>
      <div class="desc">采样进度 state / count / length</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/logic/capture</span>
      <div class="desc">一次完成采样并返回 8 通道波形与上升沿计数</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/spi/slave/config</span>
      <div class="desc">SPI1 从机：CPOL / CPHA / 软件片选</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/spi/slave/tx</span>
      <div class="desc">{"data":"A1B2"} 预装从机发送数据</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/spi/slave/rx</span>
      <div class="desc">读取主机发来的数据</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/spi/slave/status</span>
      <div class="desc">从机收发长度与帧计数</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/i2c/slave/config</span>
      <div class="desc">{"scl":0,"sda":1,"addr":"0x20"} 软件 I2C 从机</div></div>
    <div class="card"><span class="method post">POST</span>
      <span class="path">/api/i2c/slave/tx</span>
      <div class="desc">{"data":"0102"} 预装从机应答数据</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/i2c/slave/rx</span>
      <div class="desc">读取主机写入的数据</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/api/i2c/slave/status</span>
      <div class="desc">从机状态机与帧计数</div></div>
    <div class="card"><span class="method get">GET</span>
      <span class="path">/openapi.json</span>
      <div class="desc">OpenAPI 3.0 规格，可直接导入 AI 工具</div></div>
  </div>

  <div class="tag">响应示例</div>
  <pre>{
  "ok": true,
  "channel": {
    "channel": 1, "port": "RELAY1", "net": "IO5", "pin": "PA11",
    "state": true, "active": true, "phase": true,
    "on_ms": 500, "off_ms": 500, "repeat": 10,
    "remain": 7, "phase_left_ms": 286
  }
}</pre>
</main>
</body>
</html>
"""
