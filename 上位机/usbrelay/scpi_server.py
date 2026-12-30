"""SCPI 兼容 TCP 服务，默认监听 127.0.0.1:5025。"""

from __future__ import annotations

import argparse
import collections
import re
import socketserver
import threading
import time


class ScpiServer:
    """多客户端 SCPI 服务；每条命令占一行，查询应答以换行结尾。"""

    def __init__(self, controller, host: str = "127.0.0.1", port: int = 5025) -> None:
        self.controller = controller
        self.host = host
        self.port = port
        self._tcpd: socketserver.ThreadingTCPServer | None = None
        self._thread: threading.Thread | None = None
        self._errors = collections.deque(maxlen=32)
        self._error_lock = threading.Lock()

    # ---------------- 生命周期 ----------------

    def start(self) -> "ScpiServer":
        if self._tcpd is not None:
            return self
        server = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                try:
                    while True:
                        raw = self.rfile.readline()
                        if not raw:
                            break
                        response = server.execute(raw.decode("ascii", "replace"))
                        if response is not None:
                            self.wfile.write(response.encode("ascii") + b"\n")
                            self.wfile.flush()
                except (ConnectionError, OSError):
                    # 客户端主动断开是常态，静默结束即可
                    pass

        class TcpServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._tcpd = TcpServer((self.host, self.port), Handler)
        self.port = int(self._tcpd.server_address[1])
        self._thread = threading.Thread(target=self._tcpd.serve_forever,
                                        name="usbrelay-scpi", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._tcpd is not None:
            self._tcpd.shutdown()
            self._tcpd.server_close()
            self._tcpd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    # ---------------- 错误队列 ----------------

    def _push_error(self, code: int, message: str) -> None:
        with self._error_lock:
            self._errors.append((code, message))

    def _pop_error(self) -> str:
        with self._error_lock:
            code, message = (self._errors.popleft() if self._errors
                             else (0, "No error"))
        return f'{code},"{message}"'

    # ---------------- 命令解析 ----------------

    @staticmethod
    def _match(segment: str, pattern: str) -> bool:
        return re.fullmatch(pattern, segment, re.IGNORECASE) is not None

    @classmethod
    def _channel(cls, segment: str, pattern: str) -> int | None:
        match = re.fullmatch(pattern + r"([1-4]?)", segment, re.IGNORECASE)
        return int(match.group(1) or 1) if match else None

    @staticmethod
    def _state(text: str) -> bool:
        value = text.strip().upper()
        if value not in ("ON", "OFF", "1", "0"):
            raise ValueError("状态只能是 ON/OFF/1/0")
        return value in ("ON", "1")

    @staticmethod
    def _pins(text: str) -> list[int]:
        match = re.fullmatch(r"\(\s*@([^)]*)\)", text.strip())
        if not match:
            raise ValueError("通道列表格式应为 (@0)")
        pins = []
        for item in match.group(1).split(","):
            pin = int(item.strip())
            if not 0 <= pin <= 7:
                raise ValueError("AIN 引脚号必须在 0~7")
            pins.append(pin)
        if not pins:
            raise ValueError("通道列表不能为空")
        return pins

    @staticmethod
    def _pin(text: str) -> int:
        pins = ScpiServer._pins(text)
        if len(pins) != 1:
            raise ValueError("此命令只接受一个引脚")
        return pins[0]

    @staticmethod
    def _select_voltages(values: list[dict], pins: list[int]) -> list[dict]:
        if all("index" in item for item in values):
            indexed = {int(item["index"]): item for item in values}
            return [indexed[pin] for pin in pins]
        if len(values) == 8:
            return [values[pin] for pin in pins]
        if len(values) == len(pins):
            return values
        raise ValueError("电压应答与通道列表不匹配")

    def execute(self, line: str) -> str | None:
        """执行一行命令；非查询命令和未知命令不应答。"""
        text = line.strip()
        if not text:
            return None
        fields = text.split(None, 1)
        query = fields[0].endswith("?")
        header = fields[0].removesuffix("?").lstrip(":").upper()
        argument = fields[1].strip() if len(fields) == 2 else ""
        parts = header.split(":")

        try:
            # 通用命令
            if header == "*IDN" and query:
                connection = self.controller.describe_connection()
                serial = connection.get("serial") or "NA"
                try:
                    firmware = self.controller.info().as_dict().get("firmware") or "NA"
                except Exception:
                    firmware = "NA"
                return f"AI Relay 8CH,AIRELAY8,{serial},{firmware}"
            if header == "*RST" and not query:
                self.controller.all_off()
                self.controller.stop_cycle(0)
                return None
            if header == "*CLS" and not query:
                with self._error_lock:
                    self._errors.clear()
                return None
            if (len(parts) == 2 and query
                    and self._match(parts[0], r"SYST(?:EM)?")
                    and self._match(parts[1], r"ERR(?:OR)?")):
                return self._pop_error()

            # 继电器输出
            if len(parts) == 1:
                channel = self._channel(parts[0], r"OUTP(?:UT)?")
                if channel is not None:
                    if query:
                        snap = self.controller.snapshot()
                        item = snap.channels[channel - 1]
                        state = (item.get("state") if isinstance(item, dict)
                                 else item.state)
                        return "1" if state else "0"
                    self.controller.set_channel(channel, self._state(argument))
                    return None
            if (len(parts) == 2 and not query
                    and self._match(parts[0], r"OUTP(?:UT)?")
                    and parts[1] == "ALL"):
                self.controller.set_all(0xFF if self._state(argument) else 0)
                return None

            # 通道循环
            if len(parts) == 2:
                channel = self._channel(parts[0], r"SOUR(?:CE)?")
                if (channel is not None and not query
                        and self._match(parts[1], r"CYC(?:LE)?")):
                    on_ms, off_ms, repeat = [int(v.strip())
                                             for v in argument.split(",")]
                    self.controller.set_cycle(channel, on_ms, off_ms, repeat)
                    return None
            if len(parts) == 3:
                channel = self._channel(parts[0], r"SOUR(?:CE)?")
                if (channel is not None and not query
                        and self._match(parts[1], r"CYC(?:LE)?")
                        and parts[2] == "STOP"):
                    self.controller.stop_cycle(channel)
                    return None
            if (len(parts) == 4 and not query
                    and self._match(parts[0], r"SOUR(?:CE)?")
                    and self._match(parts[1], r"CYC(?:LE)?")
                    and parts[2:] == ["STOP", "ALL"]):
                self.controller.stop_cycle(0)
                return None

            # 电压、频率、导通测量
            if (len(parts) == 3 and query
                    and self._match(parts[0], r"MEAS(?:URE)?")
                    and self._match(parts[1], r"VOLT(?:AGE)?")
                    and parts[2] == "DC"):
                pins = self._pins(argument)
                mask = sum(1 << pin for pin in pins)
                values = self.controller.voltage_read(mask=mask, samples=8)
                selected = self._select_voltages(values, pins)
                return ",".join("%.3f" % (float(item["avg_mv"]) / 1000.0)
                                for item in selected)
            if (len(parts) == 4 and query
                    and self._match(parts[0], r"MEAS(?:URE)?")
                    and self._match(parts[1], r"VOLT(?:AGE)?")
                    and parts[2:] == ["DC", "ALL"]):
                values = self.controller.voltage_read(mask=0xFF, samples=8)
                selected = self._select_voltages(values, list(range(8)))
                return ",".join("%.3f" % (float(item["avg_mv"]) / 1000.0)
                                for item in selected)
            if (len(parts) == 2 and query
                    and self._match(parts[0], r"MEAS(?:URE)?")
                    and self._match(parts[1], r"FREQ(?:UENCY)?")):
                pin = self._pin(argument)
                self.controller.counter_config(pin, mode="freq", gate_ms=200)
                time.sleep(0.25)
                return str(self.controller.counter_read(pin)["freq_hz"])
            if (len(parts) == 2 and query
                    and self._match(parts[0], r"MEAS(?:URE)?")
                    and self._match(parts[1], r"CONT(?:INUITY)?")):
                result = self.controller.continuity_test(self._pin(argument))
                return "1" if result["closed"] else "0"

            # 逻辑采集
            if (len(parts) == 3 and query
                    and self._match(parts[0], r"SENS(?:E)?")
                    and self._match(parts[1], r"LOG(?:IC)?")
                    and self._match(parts[2], r"CAP(?:TURE)?")):
                rate_hz, length = [int(v.strip()) for v in argument.split(",")]
                result = self.controller.logic_capture(rate_hz, length)
                return bytes(result["samples"]).hex().upper()
        except Exception as exc:
            self._push_error(-200, "Execution error")
            return None

        self._push_error(-113, "Undefined header")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI Relay 8CH SCPI TCP 服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=5025, help="监听端口")
    args = parser.parse_args(argv)

    # 仅在 CLI 入口加载真实设备控制器。
    from .controller import RelayController

    controller = RelayController()
    server = ScpiServer(controller, args.host, args.port).start()
    print(f"SCPI 服务已启动：{server.host}:{server.port}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        controller.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
