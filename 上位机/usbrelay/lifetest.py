"""继电器触点寿命测试引擎（IEC 61810-2 失效判据，V1.5 纯软件）。

判据：连续 2 次误动作，或累计 6 次误动作，判定触点失效。
误动作通过 AIN 反馈引脚的通断状态判断（需把触点辅助接点接到 AINx，
并把该引脚配置为 din + 上拉）；不接反馈时只统计动作次数与通信错误。
"""

from __future__ import annotations

import html
import json
import threading
import time

from . import protocol as P

IEC_MAX_CONSECUTIVE = 2
IEC_MAX_TOTAL = 6
IEC_STANDARD = "IEC 61810-2:2017"
FAILURE_LOG_LIMIT = 200


class LifeTestRunner:
    """在指定通道上反复吸合/断开，并按 IEC 判据给出 PASS / FAIL。"""

    def __init__(self, controller, channel: int = 1, cycles: int = 1000,
                 on_ms: int = 100, off_ms: int = 100,
                 verify_pin: int = -1,
                 max_consecutive: int = IEC_MAX_CONSECUTIVE,
                 max_total: int = IEC_MAX_TOTAL,
                 settle_ms: int = 0) -> None:
        self.controller = controller
        self.channel = int(channel)
        self.cycles = int(cycles)
        self.on_ms = int(on_ms)
        self.off_ms = int(off_ms)
        self.verify_pin = int(verify_pin)
        self.max_consecutive = int(max_consecutive)
        self.max_total = int(max_total)
        self.settle_ms = int(settle_ms)
        self._stop = threading.Event()
        self._validate()

    def _validate(self) -> None:
        if not (1 <= self.channel <= P.CHANNELS):
            raise ValueError(f"通道号必须在 1~{P.CHANNELS}")
        if not (1 <= self.cycles <= 10_000_000):
            raise ValueError("循环次数必须在 1~10000000")
        if not (1 <= self.on_ms <= 600_000):
            raise ValueError("吸合时间必须在 1~600000 ms")
        if not (0 <= self.off_ms <= 600_000):
            raise ValueError("断开时间必须在 0~600000 ms")
        if self.verify_pin != -1 and not (0 <= self.verify_pin < P.AIN_COUNT):
            raise ValueError(f"反馈引脚必须是 -1 或 0~{P.AIN_COUNT - 1}")
        if self.max_consecutive < 1 or self.max_total < 1:
            raise ValueError("失效判据阈值必须大于 0")
        if not (0 <= self.settle_ms <= 5000):
            raise ValueError("反馈稳定时间必须在 0~5000 ms")

    def stop(self) -> None:
        """请求停止；在延时与循环边界立即生效。"""
        self._stop.set()

    def _sleep(self, ms: int) -> bool:
        """可中断延时；返回 False 表示被停止。"""
        if ms <= 0:
            return not self._stop.is_set()
        return not self._stop.wait(ms / 1000.0)

    def _read_feedback(self, expected_on: bool) -> tuple[bool, str]:
        """读取反馈触点；返回 (是否正确, 说明)。未接反馈时始终正确。"""
        if self.verify_pin < 0:
            return True, "未接反馈"
        if self.settle_ms:
            if not self._sleep(self.settle_ms):
                return True, "已停止"
        result = self.controller.continuity_test(self.verify_pin)
        closed = bool(result.get("closed"))
        return closed == expected_on, "闭合" if closed else "断开"

    def run(self, progress_cb=None) -> dict:
        """执行寿命测试并返回汇总结果。"""
        self._stop.clear()
        start = time.time()
        misses = 0
        consecutive = 0
        cycles_done = 0
        failures: list[dict] = []
        error = ""
        stopped = False
        phase = "idle"

        try:
            device_channels = self._device_channels()
            if self.channel > device_channels:
                raise ValueError(f"当前固件只有 {device_channels} 路继电器，"
                                 f"无法测试 CH{self.channel}")
            for cycle in range(1, self.cycles + 1):
                if self._stop.is_set():
                    stopped = True
                    break
                phase = "on"
                self.controller.set_channel(self.channel, True)
                if not self._sleep(self.on_ms):
                    stopped = True
                    break
                ok, detail = self._read_feedback(True)
                if not ok:
                    misses += 1
                    consecutive += 1
                    self._record(failures, cycle, "on", detail)
                else:
                    consecutive = 0

                if not self._reached_limit(consecutive, misses):
                    phase = "off"
                    self.controller.set_channel(self.channel, False)
                    if not self._sleep(self.off_ms):
                        stopped = True
                        break
                    ok, detail = self._read_feedback(False)
                    if not ok:
                        misses += 1
                        consecutive += 1
                        self._record(failures, cycle, "off", detail)
                    else:
                        consecutive = 0

                cycles_done = cycle
                if progress_cb:
                    try:
                        progress_cb({
                            "cycle": cycle, "cycles": self.cycles,
                            "misses": misses, "consecutive": consecutive,
                            "verdict": self._verdict(consecutive, misses),
                            "phase": phase,
                        })
                    except Exception:
                        pass
                if self._reached_limit(consecutive, misses):
                    break
        except Exception as exc:  # 设备通信异常等
            error = str(exc)
        finally:
            try:
                self.controller.set_channel(self.channel, False)
            except Exception:
                pass

        end = time.time()
        verdict = self._verdict(consecutive, misses)
        if stopped:
            verdict = "STOPPED"
        if error:
            verdict = "FAIL"
        ok = verdict == "PASS"

        result = {
            "name": f"触点寿命测试 CH{self.channel}",
            "channel": self.channel,
            "ok": ok,
            "verdict": verdict,
            "standard": IEC_STANDARD,
            "criteria": {"max_consecutive": self.max_consecutive,
                         "max_total": self.max_total},
            "target_cycles": self.cycles,
            "cycles_done": cycles_done,
            "operations": cycles_done * 2,
            "misses": misses,
            "consecutive_misses": consecutive,
            "verify_pin": self.verify_pin,
            "verify": self.verify_pin >= 0,
            "on_ms": self.on_ms,
            "off_ms": self.off_ms,
            "start": start,
            "end": end,
            "duration_s": round(max(0.0, end - start), 3),
            "failures": failures,
            "error": error,
            "stopped": stopped,
        }
        result["device_ops"] = self._device_ops(cycles_done)
        return result

    def _reached_limit(self, consecutive: int, misses: int) -> bool:
        return consecutive >= self.max_consecutive or misses >= self.max_total

    def _verdict(self, consecutive: int, misses: int) -> str:
        return "FAIL" if self._reached_limit(consecutive, misses) else "PASS"

    @staticmethod
    def _record(failures: list, cycle: int, phase: str, detail: str) -> None:
        if len(failures) < FAILURE_LOG_LIMIT:
            failures.append({"cycle": cycle, "phase": phase,
                             "detail": detail, "time": time.time()})

    def _device_channels(self) -> int:
        """读取固件实际通道数；读取失败时按协议上限处理。"""
        try:
            info = self.controller.info()
            data = info.as_dict() if hasattr(info, "as_dict") else info
            count = int(data.get("channels", P.CHANNELS))
            return count if 1 <= count <= P.CHANNELS else P.CHANNELS
        except Exception:
            return P.CHANNELS

    def _device_ops(self, cycles_done: int) -> dict:
        """对比设备动作计数，验证实际执行次数（无该接口时返回空）。"""
        try:
            stats = self.controller.relay_stats()
            counts = stats.get("counts") or []
            return {"channel_count": counts[self.channel - 1]
                    if len(counts) >= self.channel else None,
                    "expected": cycles_done}
        except Exception:
            return {}


def lifetest_html(result: dict, device_info: dict | None = None) -> str:
    """生成自包含的寿命测试 HTML 报告。"""
    verdict = str(result.get("verdict", ""))
    ok = bool(result.get("ok"))
    rows = []
    for item in result.get("failures", []):
        rows.append(
            f'<tr class="bad"><td>{item.get("cycle")}</td>'
            f'<td>{"吸合" if item.get("phase") == "on" else "断开"}</td>'
            f'<td>{html.escape(str(item.get("detail", "")))}</td>'
            f'<td>{html.escape(_epoch(item.get("time")))}</td></tr>')
    device_rows = []
    for key, value in (device_info or {}).items():
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        device_rows.append(f'<tr><th>{html.escape(str(key))}</th>'
                           f'<td>{html.escape(str(value))}</td></tr>')
    criteria = result.get("criteria", {})
    error_html = (f'<div class="error">{html.escape(str(result.get("error")))}</div>'
                  if result.get("error") else "")
    title = str(result.get("name", "触点寿命测试"))
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · 寿命测试报告</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#0d1117;color:#e6edf3;font:14px/1.55 "Microsoft YaHei",-apple-system,sans-serif}}
main{{max-width:1000px;margin:auto;padding:30px 20px}}h1{{margin:0 0 6px;font-size:26px}}h2{{font-size:16px;color:#79c0ff}}
.muted{{color:#8b949e}}.card{{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:18px;margin:18px 0}}
.summary{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px}}
.metric{{background:#0d1117;border:1px solid #30363d;border-radius:8px;padding:12px}}
.metric b{{display:block;font-size:24px;color:#58a6ff}}.pass b{{color:#3fb950}}.fail b{{color:#f85149}}
table{{width:100%;border-collapse:collapse}}th,td{{padding:9px;border-bottom:1px solid #30363d;text-align:left}}
th{{color:#9da7b3}}tr.bad td{{background:#f8514915;color:#ffa198}}
.device th{{width:180px}}.error{{border:1px solid #f85149;background:#f8514918;color:#ffa198;padding:12px;border-radius:8px}}
</style></head><body><main>
<header><h1>{html.escape(title)}</h1>
<div class="muted">{html.escape(str(result.get("standard", "")))} · {html.escape(_epoch(result.get("start")))}</div></header>
<section class="card"><h2>结果汇总</h2><div class="summary">
<div class="metric {'pass' if ok else 'fail'}"><span>判定</span><b>{html.escape(verdict)}</b></div>
<div class="metric"><span>完成次数</span><b>{result.get("cycles_done", 0)}</b></div>
<div class="metric"><span>目标次数</span><b>{result.get("target_cycles", 0)}</b></div>
<div class="metric"><span>误动作</span><b>{result.get("misses", 0)}</b></div>
<div class="metric"><span>连续误动作</span><b>{result.get("consecutive_misses", 0)}</b></div>
<div class="metric"><span>耗时</span><b>{float(result.get("duration_s", 0)):.2f}s</b></div>
</div>
<p class="muted">判据：连续 {criteria.get("max_consecutive", 2)} 次或累计
{criteria.get("max_total", 6)} 次误动作判失效；反馈：
{"AIN" + str(result.get("verify_pin")) if result.get("verify") else "未接反馈（仅统计动作）"}；
吸合 {result.get("on_ms", 0)} ms / 断开 {result.get("off_ms", 0)} ms。</p>
</section>{error_html}
<section class="card"><h2>误动作记录</h2><table>
<thead><tr><th>循环</th><th>相位</th><th>实际反馈</th><th>时间</th></tr></thead>
<tbody>{''.join(rows) or '<tr><td colspan="4" class="muted">无误动作</td></tr>'}</tbody></table></section>
{('<section class="card"><h2>设备信息</h2><table class="device">' + "".join(device_rows) + '</table></section>') if device_rows else ""}
</main></body></html>'''


def _epoch(value) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(value)))
    except (TypeError, ValueError):
        return "-"
