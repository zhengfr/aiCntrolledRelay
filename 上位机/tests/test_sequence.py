"""测试序列与报告模块的离线单元测试。"""

from __future__ import annotations

import collections
import os
import tempfile
import threading
import time
import unittest

from usbrelay.report import (
    events_to_marks, export_csv, save_html, sequence_html, waveform_svg,
)
from usbrelay.sequence import SequenceRunner


class _Pin:
    def __init__(self, index: int) -> None:
        self.index = index

    def as_dict(self) -> dict:
        return {"index": self.index, "net": f"AIN{self.index}",
                "pin": f"PA{self.index}", "mode": "adc", "level": 1,
                "raw": 1241 + self.index, "mv": 1000 + self.index * 100}


class _Info:
    def as_dict(self) -> dict:
        return {"channels": 4, "firmware": "1.2.3+4"}


class FakeController:
    """确定的硬件替身，不访问 USB。"""

    def __init__(self) -> None:
        self.calls = []
        self.states = [False] * 5
        self.events = collections.deque(maxlen=100)

    def set_channel(self, ch: int, state: bool) -> None:
        self.calls.append(("set_channel", ch, state))
        self.states[ch] = state

    def set_all(self, mask: int) -> None:
        self.calls.append(("set_all", mask))
        for ch in range(1, 5):
            self.states[ch] = bool(mask & (1 << (ch - 1)))

    def all_off(self) -> None:
        self.calls.append(("all_off",))
        self.states = [False] * 5

    def toggle(self, ch: int) -> None:
        self.calls.append(("toggle", ch))
        self.states[ch] = not self.states[ch]

    def set_cycle(self, ch: int, on_ms: int, off_ms: int,
                  repeat: int = 0, start_on: bool = True) -> None:
        self.calls.append(("set_cycle", ch, on_ms, off_ms, repeat, start_on))

    def stop_cycle(self, ch: int = 0) -> None:
        self.calls.append(("stop_cycle", ch))

    def ain_set_mode(self, pin: int, mode: str, arg: int = 0) -> None:
        self.calls.append(("ain_set_mode", pin, mode, arg))

    def ain_write(self, pin: int, value: bool) -> None:
        self.calls.append(("ain_write", pin, value))

    def ain_read_all(self) -> list:
        self.calls.append(("ain_read_all",))
        return [_Pin(pin) for pin in range(8)]

    def ain_adc(self, mask: int = 0xFF) -> list[dict]:
        self.calls.append(("ain_adc", mask))
        return [{"index": pin, "raw": 1241 + pin,
                 "mv": 1000 + pin * 100} for pin in range(8)]

    def voltage_read(self, mask: int = 0xFF, samples: int = 8) -> list[dict]:
        self.calls.append(("voltage_read", mask, samples))
        return [{"index": pin, "min_mv": 990 + pin * 100,
                 "max_mv": 1010 + pin * 100, "avg_mv": 1000 + pin * 100,
                 "ripple_mv": 20} for pin in range(8)]

    def logic_capture(self, rate_hz: int = 1000, length: int = 1024) -> dict:
        self.calls.append(("logic_capture", rate_hz, length))
        samples = bytes(sum(((((index // (ch + 1)) ^ ch) & 1) << ch)
                            for ch in range(8)) for index in range(length))
        channels = [[(value >> ch) & 1 for value in samples] for ch in range(8)]
        return {"rate_hz": rate_hz, "length": length, "count": length,
                "samples": samples, "channels": channels}

    def spi_transfer(self, data: bytes) -> bytes:
        self.calls.append(("spi_transfer", data))
        return b"\xEF\x40\x18"

    def i2c_transfer(self, addr: int, op: int = 0, write: bytes = b"",
                     read_len: int = 0) -> bytes:
        self.calls.append(("i2c_transfer", addr, op, write, read_len))
        return bytes(range(read_len))

    def uart_config(self, baud: int) -> None:
        self.calls.append(("uart_config", baud))

    def uart_tx(self, data: bytes) -> None:
        self.calls.append(("uart_tx", data))

    def uart_rx(self, max_len: int = 56) -> bytes:
        self.calls.append(("uart_rx", max_len))
        return b"OK"[:max_len]

    def counter_config(self, pin: int, mode: str = "freq", gate_ms: int = 1000) -> None:
        self.calls.append(("counter_config", pin, mode, gate_ms))

    def counter_read(self, pin: int) -> dict:
        self.calls.append(("counter_read", pin))
        return {"pin": pin, "mode": "freq", "gate_ms": 0,
                "freq_hz": 1000, "gate_count": 1, "total": 1, "done": True}

    def pwm_config(self, pin: int, freq_hz: int = 100, duty: int = 50,
                   enable: bool = True) -> None:
        self.calls.append(("pwm_config", pin, freq_hz, duty, enable))

    def continuity_test(self, pin: int) -> dict:
        self.calls.append(("continuity_test", pin))
        return {"pin": pin, "closed": True, "level": 1}

    def relay_stats(self) -> dict:
        return {"counts": [1, 2, 3, 4], "uptime_s": 12}

    def info(self) -> _Info:
        return _Info()

    def log(self, text: str, level: str = "info") -> None:
        self.calls.append(("log", text, level))
        self.events.append((time.time(), level, text))


class SequenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = FakeController()
        self.runner = SequenceRunner(self.controller)

    def test_full_sequence(self) -> None:
        sequence = {
            "name": "完整离线序列",
            "steps": [
                {"type": "on", "channel": 1},
                {"type": "off", "channel": 1},
                {"type": "toggle", "channel": 2},
                {"type": "all", "mask": 15},
                {"type": "all_off"},
                {"type": "pulse", "channel": 1, "on_ms": 1},
                {"type": "schedule", "channel": 1, "on_ms": 10,
                 "off_ms": 20, "repeat": 2, "start_on": False},
                {"type": "stop", "channel": 0},
                {"type": "delay", "ms": 1},
                {"type": "ain_mode", "pin": 0, "mode": "adc", "arg": 0},
                {"type": "ain_write", "pin": 1, "value": 1},
                {"type": "adc", "mask": 255, "name": "adc0"},
                {"type": "volt", "mask": 255, "samples": 8, "name": "volt0"},
                {"type": "logic", "rate_hz": 1000, "length": 64, "name": "wave0"},
                {"type": "spi", "data": "9F000000"},
                {"type": "i2c", "addr": "0x50", "op": 2,
                 "write": "00", "read_len": 2},
                {"type": "uart_config", "baud": 115200},
                {"type": "uart_tx", "text": "Hello"},
                {"type": "uart_rx", "max": 56},
                {"type": "counter", "pin": 0, "mode": "freq", "gate_ms": 0},
                {"type": "pwm", "pin": 1, "freq_hz": 100, "duty": 50, "enable": True},
                {"type": "continuity", "pin": 2},
                {"type": "assert", "source": "volt", "pin": 0,
                 "min_mv": 0, "max_mv": 5000},
                {"type": "assert", "source": "adc", "pin": 1, "equals": 1100},
                {"type": "assert", "source": "level", "pin": 0, "equals": 1},
                {"type": "assert", "source": "freq", "pin": 0,
                 "gate_ms": 0, "equals": 1000},
                {"type": "assert", "source": "closed", "pin": 2, "equals": True},
                {"type": "log", "text": "离线测试完成"},
            ],
        }
        progress = []
        result = self.runner.run(sequence, progress.append)
        self.assertTrue(result["ok"], result["error"])
        self.assertEqual(set(result["captures"]), {"adc0", "volt0", "wave0"})
        self.assertEqual(len(progress), len(result["steps"]))
        self.assertTrue(all(step["ok"] for step in result["steps"]))
        by_type = {step["type"]: step for step in result["steps"]}
        self.assertEqual(by_type["spi"]["data"]["rx"], "EF4018")
        self.assertEqual(by_type["i2c"]["data"]["rx"], "0001")
        self.assertEqual(by_type["uart_rx"]["data"]["text"], "OK")
        self.assertEqual(result["captures"]["wave0"]["count"], 64)

    def test_assert_failure_stops_sequence(self) -> None:
        result = self.runner.run({
            "on_error": "stop",
            "steps": [
                {"type": "assert", "source": "volt", "pin": 0, "max_mv": 500},
                {"type": "on", "channel": 2},
            ],
        })
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["steps"]), 1)
        self.assertIn("断言失败", result["error"])
        self.assertFalse(any(call[0] == "set_channel" for call in self.controller.calls))

    def test_continue_and_unknown_type(self) -> None:
        result = self.runner.run({
            "on_error": "continue",
            "steps": [{"type": "not_exists"}, {"type": "log", "text": "继续"}],
        })
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["steps"]), 2)
        self.assertFalse(result["steps"][0]["ok"])
        self.assertTrue(result["steps"][1]["ok"])
        self.assertIn("未知步骤类型", result["error"])

    def test_repeat_count_and_nesting(self) -> None:
        result = self.runner.run({
            "steps": [{
                "type": "repeat", "count": 3,
                "steps": [
                    {"type": "toggle", "channel": 1},
                    {"type": "repeat", "count": 2,
                     "steps": [{"type": "log", "text": "内层"}]},
                ],
            }],
        })
        self.assertTrue(result["ok"], result["error"])
        types = [step["type"] for step in result["steps"]]
        self.assertEqual(types.count("toggle"), 3)
        self.assertEqual(types.count("log"), 6)
        self.assertEqual(types.count("repeat"), 4)
        self.assertEqual(len(result["steps"]), 13)

    def test_nested_failure_stops_without_duplicate_progress(self) -> None:
        progress = []
        result = self.runner.run({
            "steps": [
                {"type": "repeat", "count": 2, "steps": [
                    {"type": "assert", "source": "volt", "pin": 0, "max_mv": 500},
                    {"type": "log", "text": "不应执行"},
                ]},
                {"type": "log", "text": "也不应执行"},
            ],
        }, progress.append)
        self.assertFalse(result["ok"])
        self.assertEqual([step["type"] for step in result["steps"]], ["repeat", "assert"])
        self.assertEqual(len(progress), 2)
        self.assertFalse(any(call[0] == "log" for call in self.controller.calls))

    def test_zero_repeat_is_invalid(self) -> None:
        result = self.runner.run({"steps": [{"type": "repeat", "count": 0, "steps": []}]})
        self.assertFalse(result["ok"])
        self.assertIn("大于 0", result["error"])

    def test_stop_interrupts_long_delay(self) -> None:
        result_holder = []
        started = threading.Event()

        def target() -> None:
            started.set()
            result_holder.append(self.runner.run({
                "steps": [{"type": "delay", "ms": 5000},
                          {"type": "on", "channel": 1}],
            }))

        thread = threading.Thread(target=target)
        thread.start()
        self.assertTrue(started.wait(1))
        time.sleep(0.08)
        self.runner.stop()
        thread.join(1.5)
        self.assertFalse(thread.is_alive())
        result = result_holder[0]
        self.assertFalse(result["ok"])
        self.assertIn("停止", result["error"])
        self.assertLess(result["duration_s"], 1.0)
        self.assertEqual(len(result["steps"]), 1)
        self.assertFalse(any(call[0] == "set_channel" for call in self.controller.calls))

    def test_csv_svg_and_html(self) -> None:
        result = self.runner.run({
            "name": "报告离线测试",
            "steps": [{"type": "log", "text": "开始采集"},
                      {"type": "logic", "rate_hz": 1000, "length": 64,
                       "name": "wave_report"}],
        })
        self.assertTrue(result["ok"], result["error"])
        capture = result["captures"]["wave_report"]
        event_time = capture["start_epoch"] + 0.01
        events = [(event_time, "翻转点")]
        marks = events_to_marks(events, capture["start_epoch"], 1000, 64)
        self.assertEqual(marks[0]["sample"], 10)

        svg = waveform_svg(capture, events)
        self.assertIn("<svg", svg)
        self.assertIn("#0d1117", svg)
        self.assertIn("AIN0", svg)
        self.assertIn("翻转点", svg)
        self.assertIn("[1]", svg)

        page = sequence_html(result, {"firmware": "1.2.3",
                                      "relay_stats": self.controller.relay_stats()}, events)
        self.assertIn("<!doctype html>", page)
        self.assertIn("报告离线测试", page)
        self.assertIn("步骤明细", page)
        self.assertIn("逻辑采集：wave_report", page)
        self.assertIn("CH1 1 次", page)
        self.assertIn("翻转点", page)

        with tempfile.TemporaryDirectory() as directory:
            csv_path = os.path.join(directory, "wave.csv")
            html_path = os.path.join(directory, "report.html")
            export_csv(capture, csv_path)
            save_html(html_path, page)
            with open(csv_path, "r", encoding="utf-8") as f:
                csv_text = f.read()
            with open(html_path, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), page)
        self.assertIn("index,time_ms,AIN0,AIN1,AIN2,AIN3,AIN4,AIN5,AIN6,AIN7", csv_text)
        self.assertIn("10,10.000", csv_text)


if __name__ == "__main__":
    unittest.main()
