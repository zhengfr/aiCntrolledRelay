"""JSON 测试序列引擎：执行、断言、采集与可中断延时。"""

from __future__ import annotations

import argparse
import json
import threading
import time

from .protocol_decode import decode, decode_modbus_stream, match_frames


class _Halt(Exception):
    """失败且需要终止序列。"""


class _Stopped(Exception):
    """用户请求停止。"""


def _as_int(value, name: str) -> int:
    try:
        return int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是整数") from exc


def _as_bytes(value, name: str) -> bytes:
    if isinstance(value, bytes):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是十六进制字符串")
    try:
        return bytes.fromhex(value)
    except ValueError as exc:
        raise ValueError(f"{name} 不是有效的十六进制字符串") from exc


def _item_at(items: list, pin: int) -> dict:
    for item in items:
        data = item.as_dict() if hasattr(item, "as_dict") else item
        if int(data.get("index", data.get("pin", -1))) == pin:
            return data
    raise ValueError(f"读取结果中找不到引脚 {pin}")


class SequenceRunner:
    """在现有控制器上同步执行序列；progress_cb 接收每个完成的步骤记录。"""

    def __init__(self, controller) -> None:
        self.controller = controller
        self._stop_event = threading.Event()
        self._life_runner = None

    def stop(self) -> None:
        """请求停止；在步间及延时切片内生效。"""
        self._stop_event.set()
        runner = self._life_runner
        if runner is not None:
            runner.stop()

    def run(self, sequence: dict, progress_cb=None) -> dict:
        if not isinstance(sequence, dict):
            raise ValueError("序列必须是 JSON 对象")
        on_error = sequence.get("on_error", "stop")
        if on_error not in ("stop", "continue"):
            raise ValueError("on_error 只能是 stop 或 continue")

        self._stop_event.clear()
        records: list[dict] = []
        captures: dict = {}
        start = time.time()
        error = ""

        try:
            steps = sequence.get("steps", [])
            if not isinstance(steps, list):
                raise ValueError("steps 必须是数组")
            self._run_steps(steps, 0, on_error, records, captures, progress_cb)
        except _Stopped:
            error = "已手动停止"
        except _Halt as exc:
            error = str(exc)
        except Exception as exc:
            error = str(exc)

        end = time.time()
        ok = not error and all(item["ok"] for item in records)
        if not ok and not error:
            failed = next((item for item in reversed(records) if not item["ok"]), None)
            error = failed["error"] if failed else "序列执行失败"
        return {
            "name": str(sequence.get("name", "未命名序列")),
            "ok": ok,
            "start": start,
            "end": end,
            "duration_s": round(max(0.0, end - start), 3),
            "steps": records,
            "captures": captures,
            "error": error,
        }

    @staticmethod
    def _notify(progress_cb, record: dict) -> None:
        record["end"] = time.time()
        if progress_cb:
            try:
                progress_cb(record)
            except Exception:
                pass

    def _run_steps(self, steps: list, depth: int, on_error: str,
                   records: list, captures: dict, progress_cb) -> None:
        for step in steps:
            if self._stop_event.is_set():
                raise _Stopped()
            if not isinstance(step, dict):
                step = {"type": "", "value": step}
            kind = str(step.get("type", "")).lower()
            record = {
                "index": len(records) + 1,
                "type": kind,
                "params": {k: v for k, v in step.items() if k != "type"},
                "start": time.time(),
                "end": 0.0,
                "ok": False,
                "error": "",
                "data": {},
            }
            records.append(record)

            try:
                if kind == "repeat":
                    if depth >= 4:
                        raise ValueError("repeat 最多嵌套 4 层")
                    count = _as_int(step.get("count", 0), "count")
                    if count <= 0:
                        raise ValueError("repeat 的 count 必须大于 0")
                    children = step.get("steps", [])
                    if not isinstance(children, list):
                        raise ValueError("repeat 的 steps 必须是数组")
                    record["data"] = {"count": count}
                else:
                    record["data"] = self._execute(kind, step, captures)
                record["ok"] = True
            except _Stopped:
                record["error"] = "已手动停止"
                self._notify(progress_cb, record)
                raise
            except Exception as exc:
                record["error"] = str(exc)
                self._notify(progress_cb, record)
                if on_error == "stop":
                    raise _Halt(str(exc)) from exc
                continue
            self._notify(progress_cb, record)

            # 子步骤的终止异常直接冒泡，避免 repeat 重复通知。
            if kind == "repeat":
                for _ in range(count):
                    self._run_steps(children, depth + 1, on_error,
                                    records, captures, progress_cb)

    def _delay(self, ms: int) -> None:
        ms = _as_int(ms, "ms")
        if ms < 0:
            raise ValueError("延时时长不能小于 0")
        deadline = time.monotonic() + ms / 1000.0
        while True:
            if self._stop_event.is_set():
                raise _Stopped()
            left = deadline - time.monotonic()
            if left <= 0:
                return
            self._stop_event.wait(min(0.05, left))

    def _capture_name(self, step: dict, default: str) -> str:
        name = str(step.get("name", default)).strip()
        if not name:
            raise ValueError("capture 名称不能为空")
        return name

    def _execute(self, kind: str, step: dict, captures: dict) -> dict:
        c = self.controller
        if kind in ("on", "off", "toggle"):
            ch = _as_int(step.get("channel", 1), "channel")
            if kind == "toggle":
                c.toggle(ch)
            else:
                c.set_channel(ch, kind == "on")
            return {"channel": ch}
        if kind == "all":
            mask = _as_int(step.get("mask", 0), "mask")
            c.set_all(mask)
            return {"mask": mask}
        if kind == "all_off":
            c.all_off()
            return {}
        if kind == "pulse":
            ch = _as_int(step.get("channel", 1), "channel")
            on_ms = _as_int(step.get("on_ms", 500), "on_ms")
            if on_ms < 1:
                raise ValueError("pulse 的 on_ms 必须大于 0")
            c.set_channel(ch, True)
            try:
                self._delay(on_ms)
            finally:
                c.set_channel(ch, False)
            return {"channel": ch, "on_ms": on_ms}
        if kind == "schedule":
            ch = _as_int(step.get("channel", 1), "channel")
            on_ms = _as_int(step.get("on_ms", 500), "on_ms")
            off_ms = _as_int(step.get("off_ms", 500), "off_ms")
            repeat = _as_int(step.get("repeat", 0), "repeat")
            start_on = bool(step.get("start_on", True))
            c.set_cycle(ch, on_ms, off_ms, repeat, start_on)
            return {"channel": ch, "repeat": repeat}
        if kind == "stop":
            ch = _as_int(step.get("channel", 0), "channel")
            c.stop_cycle(ch)
            return {"channel": ch}
        if kind == "delay":
            ms = _as_int(step.get("ms", 0), "ms")
            self._delay(ms)
            return {"ms": ms}
        if kind == "ain_mode":
            pin = _as_int(step.get("pin", 0), "pin")
            mode = str(step.get("mode", "adc")).lower()
            arg = _as_int(step.get("arg", 0), "arg")
            c.ain_set_mode(pin, mode, arg)
            return {"pin": pin, "mode": mode, "arg": arg}
        if kind == "ain_write":
            pin = _as_int(step.get("pin", 0), "pin")
            value = bool(step.get("value", 0))
            c.ain_write(pin, value)
            return {"pin": pin, "value": int(value)}
        if kind == "adc":
            mask = _as_int(step.get("mask", 0xFF), "mask")
            name = self._capture_name(step, "adc")
            values = c.ain_adc(mask)
            captures[name] = values
            return {"name": name, "values": values}
        if kind == "volt":
            mask = _as_int(step.get("mask", 0xFF), "mask")
            samples = _as_int(step.get("samples", 8), "samples")
            name = self._capture_name(step, "volt")
            values = c.voltage_read(mask, samples)
            captures[name] = values
            return {"name": name, "values": values}
        if kind == "logic":
            rate_hz = _as_int(step.get("rate_hz", 1000), "rate_hz")
            length = _as_int(step.get("length", 1024), "length")
            name = self._capture_name(step, "logic")
            start_epoch = time.time()
            capture = dict(c.logic_capture(rate_hz, length))
            capture["start_epoch"] = start_epoch
            captures[name] = capture
            return {"name": name, "rate_hz": capture.get("rate_hz", rate_hz),
                    "count": capture.get("count", length)}
        if kind == "spi":
            tx = _as_bytes(step.get("data", ""), "data")
            rx = c.spi_transfer(tx)
            return {"tx": tx.hex().upper(), "rx": rx.hex().upper()}
        if kind == "i2c":
            addr = _as_int(step.get("addr", 0x50), "addr")
            op = _as_int(step.get("op", 0), "op")
            write = _as_bytes(step.get("write", ""), "write")
            read_len = _as_int(step.get("read_len", 0), "read_len")
            rx = c.i2c_transfer(addr, op, write, read_len)
            return {"addr": addr, "rx": rx.hex().upper()}
        if kind == "uart_config":
            baud = _as_int(step.get("baud", 115200), "baud")
            c.uart_config(baud)
            return {"baud": baud}
        if kind == "uart_tx":
            data = str(step.get("text", "")).encode("utf-8")
            c.uart_tx(data)
            return {"length": len(data)}
        if kind == "uart_rx":
            max_len = _as_int(step.get("max", 56), "max")
            data = c.uart_rx(max_len)
            return {"hex": data.hex().upper(),
                    "text": data.decode("utf-8", "replace")}
        if kind == "counter":
            pin = _as_int(step.get("pin", 0), "pin")
            mode = str(step.get("mode", "freq")).lower()
            gate_ms = _as_int(step.get("gate_ms", 1000), "gate_ms")
            c.counter_config(pin, mode, gate_ms)
            if mode != "stop":
                self._delay(gate_ms)
            return c.counter_read(pin)
        if kind == "pwm":
            pin = _as_int(step.get("pin", 0), "pin")
            freq_hz = _as_int(step.get("freq_hz", 100), "freq_hz")
            duty = _as_int(step.get("duty", 50), "duty")
            enable = bool(step.get("enable", True))
            c.pwm_config(pin, freq_hz, duty, enable)
            return {"pin": pin, "freq_hz": freq_hz, "duty": duty,
                    "enable": enable}
        if kind == "continuity":
            return c.continuity_test(_as_int(step.get("pin", 0), "pin"))
        if kind == "decode":
            raw = self._decode_source(step, captures)
            name = self._capture_name(step, "decode")
            result = decode(raw, frame=str(step.get("frame", "auto")),
                            delimiter=step.get("delimiter", "\n"),
                            length=_as_int(step.get("length", 0), "length"))
            captures[name] = result
            if not result.get("ok"):
                raise ValueError(result.get("error") or "解码失败")
            return {"name": name, "frame": result["frame"],
                    "count": result["count"],
                    "frames": result["frames"][:8]}
        if kind == "life_test":
            from .lifetest import LifeTestRunner

            channel = _as_int(step.get("channel", 1), "channel")
            runner = LifeTestRunner(
                c, channel=channel,
                cycles=_as_int(step.get("cycles", 100), "cycles"),
                on_ms=_as_int(step.get("on_ms", 100), "on_ms"),
                off_ms=_as_int(step.get("off_ms", 100), "off_ms"),
                verify_pin=_as_int(step.get("verify_pin", -1), "verify_pin"),
                max_consecutive=_as_int(step.get("max_consecutive", 2),
                                        "max_consecutive"),
                max_total=_as_int(step.get("max_total", 6), "max_total"))
            self._life_runner = runner
            try:
                result = runner.run()
            finally:
                self._life_runner = None
            captures[self._capture_name(step, f"life_ch{channel}")] = result
            if result["stopped"] or self._stop_event.is_set():
                raise _Stopped()
            if not result["ok"]:
                raise AssertionError(
                    f"寿命测试失败：{result['verdict']}，误动作 {result['misses']} 次"
                    f"（连续 {result['consecutive_misses']} 次）")
            return {"verdict": result["verdict"],
                    "cycles_done": result["cycles_done"],
                    "misses": result["misses"]}
        if kind == "assert":
            return self._assert(step, captures)
        if kind == "log":
            text = str(step.get("text", ""))
            c.log(text)
            return {"text": text}
        raise ValueError(f"未知步骤类型：{kind or '(空)'}")

    @staticmethod
    def _decode_source(step: dict, captures: dict) -> bytes:
        if "data" in step:
            return _as_bytes(step.get("data", ""), "data")
        name = str(step.get("source", "")).strip()
        capture = captures.get(name)
        if not isinstance(capture, dict):
            raise ValueError(f"找不到采集 {name or '(空)'}")
        raw = capture.get("samples", b"")
        if isinstance(raw, str):
            raw = bytes.fromhex(raw)
        return bytes(raw)

    def _assert(self, step: dict, captures: dict) -> dict:
        """支持超时重试：timeout_ms 内反复采样/读取，直到通过或超时。"""
        timeout_ms = _as_int(step.get("timeout_ms", 0), "timeout_ms")
        interval_ms = _as_int(step.get("interval_ms", 100), "interval_ms")
        if timeout_ms < 0:
            raise ValueError("timeout_ms 不能为负")
        if interval_ms < 1:
            raise ValueError("interval_ms 必须大于 0")

        source = str(step.get("source", "")).lower()
        deadline = time.monotonic() + timeout_ms / 1000.0
        started = time.monotonic()
        buffer = bytearray()
        attempts = 0
        while True:
            attempts += 1
            value, problems = self._eval_assert(step, captures, buffer)
            if not problems:
                suffix = ""
                if source == "modbus":
                    suffix = f" AIN{step.get('pin')}" if step.get("pin") is not None else ""
                elif step.get("pin") is not None:
                    suffix = f" AIN{step.get('pin')}"
                return {"source": source, "value": value, "attempts": attempts,
                        "elapsed_ms": int((time.monotonic() - started) * 1000),
                        "target": suffix.strip()}
            if time.monotonic() >= deadline:
                raise AssertionError(f"断言失败（{source}）：" + "；".join(problems))
            self._stop_event.wait(interval_ms / 1000.0)

    def _eval_assert(self, step: dict, captures: dict,
                     buffer: bytearray) -> tuple:
        c = self.controller
        source = str(step.get("source", "")).lower()

        # 协议断言：累积接收缓冲，可用 timeout_ms 等待应答
        if source in ("uart", "modbus"):
            data = c.uart_rx(_as_int(step.get("max", 56), "max"))
            buffer.extend(bytes(data or b""))
            raw = bytes(buffer)
            if source == "modbus":
                frames, leftover = decode_modbus_stream(raw)
                result = {"ok": bool(frames), "frame": "modbus",
                          "bytes": len(raw), "count": len(frames),
                          "frames": frames,
                          "text": raw.decode("utf-8", "replace")}
                if leftover:
                    result["warning"] = f"末尾 {len(leftover)} 字节未成帧"
            else:
                result = decode(raw, frame=str(step.get("frame", "auto")),
                                delimiter=step.get("delimiter", "\n"),
                                length=_as_int(step.get("length", 0), "length"))
            value = [item.get("hex") for item in result.get("frames", [])]
            if source == "uart" and not value:
                value = raw.hex().upper()
            return value, match_frames(result, self._expectations(step))

        pin = _as_int(step.get("pin", 0), "pin")
        if source == "volt":
            value = _item_at(c.voltage_read(1 << pin, _as_int(
                step.get("samples", 8), "samples")), pin)["avg_mv"]
        elif source == "adc":
            value = _item_at(c.ain_adc(1 << pin), pin)["mv"]
        elif source == "level":
            value = _item_at(c.ain_read_all(), pin)["level"]
        elif source == "freq":
            gate_ms = _as_int(step.get("gate_ms", 1000), "gate_ms")
            c.counter_config(pin, "freq", gate_ms)
            self._delay(gate_ms)
            value = c.counter_read(pin)["freq_hz"]
        elif source == "closed":
            value = c.continuity_test(pin)["closed"]
        elif source in ("relay", "channel"):
            channel = _as_int(step.get("channel", step.get("pin", 1)), "channel")
            value = int(bool(c.get_channel(channel).state))
        else:
            raise ValueError(f"未知断言来源：{source or '(空)'}")

        return value, self._compare(value, step)

    @staticmethod
    def _expectations(step: dict) -> dict:
        """提取协议断言条件；type 是步骤类型，帧类型用 frame_type 表达。"""
        keys = ("count", "crc", "addr", "function", "frame_type",
                "no_exception", "exception", "values", "equals", "hex",
                "text", "regex", "min_len")
        expect = {key: step[key] for key in keys if key in step}
        if "frame_type" in expect:
            expect["type"] = expect.pop("frame_type")
        return expect

    @staticmethod
    def _compare(value, step: dict) -> list[str]:
        keys = ("min_mv", "max_mv", "min", "max", "equals")
        if not any(key in step for key in keys):
            raise ValueError("断言至少需要一个比较条件")
        problems = []
        for key, symbol in (("min_mv", ">="), ("min", ">=")):
            if key in step and value < step[key]:
                problems.append(f"{value} {symbol} {step[key]} 不成立")
        for key, symbol in (("max_mv", "<="), ("max", "<=")):
            if key in step and value > step[key]:
                problems.append(f"{value} {symbol} {step[key]} 不成立")
        if "equals" in step and value != step["equals"]:
            problems.append(f"{value} != {step['equals']}")
        return problems


def load_sequence(path: str) -> dict:
    """从 UTF-8 JSON 文件读取序列。"""
    with open(path, "r", encoding="utf-8-sig") as f:
        sequence = json.load(f)
    if not isinstance(sequence, dict) or not isinstance(sequence.get("steps"), list):
        raise ValueError("序列文件必须包含 steps 数组")
    return sequence


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="执行 USB 继电器 JSON 测试序列")
    parser.add_argument("sequence", help="序列 JSON 文件")
    parser.add_argument("--report", help="输出独立 HTML 报告")
    parser.add_argument("--csv-prefix", help="导出每个逻辑采集的 CSV 文件名前缀")
    args = parser.parse_args(argv)

    # 仅 CLI 导入硬件控制器，离线使用引擎无需 HID 依赖。
    from .controller import RelayController

    controller = RelayController()
    result = SequenceRunner(controller).run(load_sequence(args.sequence))
    device_info = None
    try:
        device_info = controller.info().as_dict()
        if hasattr(controller, "relay_stats"):
            device_info["relay_stats"] = controller.relay_stats()
    except Exception:
        pass

    events = [(item[0], item[2]) for item in controller.events]
    if args.report:
        from .report import save_html, sequence_html
        save_html(args.report, sequence_html(result, device_info, events))
    if args.csv_prefix:
        from .report import export_csv
        for name, capture in result["captures"].items():
            if isinstance(capture, dict) and ("samples" in capture or "channels" in capture):
                safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)
                export_csv(capture, f"{args.csv_prefix}_{safe or 'logic'}.csv")

    print(f"{result['name']}：{'通过' if result['ok'] else '失败'}，"
          f"{len(result['steps'])} 步，{result['duration_s']:.3f}s")
    if result["error"]:
        print(result["error"])
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
