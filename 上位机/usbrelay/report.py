"""深色科技风测试报告：逻辑波形 SVG、CSV 与独立 HTML。"""

from __future__ import annotations

import csv
import html
import json
import time


_COLORS = ("#58a6ff", "#3fb950", "#f778ba", "#d29922",
           "#39c5cf", "#ff7b72", "#a5d6ff", "#d2a8ff")


def _channels(capture: dict) -> tuple[list[list[int]], int]:
    channels = capture.get("channels")
    if not channels:
        samples = capture.get("samples", b"")
        if isinstance(samples, str):
            samples = bytes.fromhex(samples)
        samples = bytes(samples)
        channels = [[(value >> ch) & 1 for value in samples] for ch in range(8)]
    count = int(capture.get("count") or max((len(v) for v in channels), default=0))
    result = []
    for ch in range(8):
        values = list(channels[ch]) if ch < len(channels) else []
        values = [1 if value else 0 for value in values[:count]]
        values.extend([0] * (count - len(values)))
        result.append(values)
    return result, count


def events_to_marks(events: list | None, start_epoch: float,
                    rate_hz: int, count: int) -> list[dict]:
    """把 epoch 事件转为波形采样点标记，丢弃采集范围外的事件。"""
    marks = []
    for event in events or []:
        epoch, text = event[0], event[1]
        sample = int(round((float(epoch) - float(start_epoch)) * rate_hz))
        if 0 <= sample < count:
            marks.append({"sample": sample, "text": str(text),
                          "number": len(marks) + 1})
    return marks


def _marks(events: list | None, capture: dict, rate_hz: int, count: int) -> list[dict]:
    """同时接受 events_to_marks 结果和原始 (epoch, 文本)。"""
    marks = []
    for event in events or []:
        if isinstance(event, dict):
            sample = int(event.get("sample", event.get("index", -1)))
            if 0 <= sample < count:
                marks.append({"sample": sample, "text": str(event.get("text", "")),
                              "number": int(event.get("number", len(marks) + 1))})
        elif "start_epoch" in capture:
            converted = events_to_marks([event], capture["start_epoch"], rate_hz, count)
            for item in converted:
                item["number"] = len(marks) + 1
                marks.append(item)
    return marks


def _step_path(values: list[int], left: float, width: float,
               top: float) -> str:
    """按像素分桶，保留桶内高低极值并画阶梯线。"""
    if not values:
        return ""
    bins = min(len(values), max(1, int(width)))
    parts: list[str] = []
    previous_y = None
    for bucket in range(bins):
        begin = bucket * len(values) // bins
        end = (bucket + 1) * len(values) // bins
        group = values[begin:end] or values[begin:begin + 1]
        first, last = group[0], group[-1]
        levels = [first]
        for level in (min(group), max(group), last):
            if level != levels[-1]:
                levels.append(level)
        x0 = left + width * bucket / bins
        x1 = left + width * (bucket + 1) / bins
        for pos, level in enumerate(levels):
            xa = x0 + (x1 - x0) * pos / len(levels)
            xb = x0 + (x1 - x0) * (pos + 1) / len(levels)
            y = top + (2 if level else 24)
            if previous_y is None:
                parts.append(f"M{xa:.2f},{y:.2f}")
            else:
                parts.append(f"H{xa:.2f}")
                if y != previous_y:
                    parts.append(f"V{y:.2f}")
            parts.append(f"H{xb:.2f}")
            previous_y = y
    return "".join(parts)


def _ms(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text or "0"


def waveform_svg(capture: dict, events: list | None = None,
                 width: int = 1000) -> str:
    """绘制 AIN0 在上的八通道波形；事件可用 events_to_marks 预转换。"""
    channels, count = _channels(capture)
    rate_hz = max(1, int(capture.get("rate_hz", 1000)))
    marks = _marks(events, capture, rate_hz, count)
    width = max(360, int(width))
    left, right, top, pitch = 64, 16, 54, 44
    plot_width = width - left - right
    bottom = top + pitch * 8
    axis_y = bottom + 26
    legend_y = axis_y + 34
    height = legend_y + len(marks) * 19 + (10 if marks else 0)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="八通道逻辑波形">',
        f'<rect width="{width}" height="{height}" fill="#0d1117"/>',
        f'<text x="{left}" y="22" fill="#e6edf3" font-size="14" '
        f'font-family="Consolas,monospace">8 通道逻辑波形 · {rate_hz} Hz · {count} 点</text>',
    ]
    for tick in range(6):
        x = left + plot_width * tick / 5
        value = (max(0, count - 1) / rate_hz * 1000.0) * tick / 5
        out.append(f'<line x1="{x:.2f}" y1="{top - 8}" x2="{x:.2f}" y2="{bottom}" '
                   'stroke="#21262d" stroke-width="1"/>')
        out.append(f'<text x="{x:.2f}" y="{axis_y}" fill="#8b949e" font-size="11" '
                   'text-anchor="middle" font-family="Consolas,monospace">'
                   f'{_ms(value)} ms</text>')
    for ch, values in enumerate(channels):
        y = top + ch * pitch
        out.append(f'<text x="{left - 10}" y="{y + 17}" fill="{_COLORS[ch]}" '
                   'font-size="12" text-anchor="end" font-family="Consolas,monospace">'
                   f'AIN{ch}</text>')
        out.append(f'<line x1="{left}" y1="{y + 32}" x2="{width - right}" y2="{y + 32}" '
                   'stroke="#21262d"/>')
        path = _step_path(values, left, plot_width, y)
        if path:
            out.append(f'<path d="{path}" fill="none" stroke="{_COLORS[ch]}" '
                       'stroke-width="1.35" stroke-linejoin="round"/>')
    for mark in marks:
        x = left + plot_width * mark["sample"] / max(1, count - 1)
        number = mark["number"]
        out.append(f'<line x1="{x:.2f}" y1="32" x2="{x:.2f}" y2="{bottom}" '
                   'stroke="#f0b35b" stroke-width="1" stroke-dasharray="4 3"/>')
        out.append(f'<text x="{x + 3:.2f}" y="43" fill="#f0b35b" font-size="11" '
                   f'font-family="Consolas,monospace">[{number}]</text>')
        out.append(f'<text x="{left}" y="{legend_y + (number - 1) * 19}" '
                   'fill="#c9d1d9" font-size="12" font-family="sans-serif">'
                   f'[{number}] {html.escape(mark["text"])}</text>')
    out.append('</svg>')
    return "".join(out)


def export_csv(capture: dict, path: str) -> None:
    """导出采样序号、毫秒时间和八通道电平。"""
    channels, count = _channels(capture)
    rate_hz = max(1, int(capture.get("rate_hz", 1000)))
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["index", "time_ms"] + [f"AIN{i}" for i in range(8)])
        for index in range(count):
            writer.writerow([index, f"{index * 1000.0 / rate_hz:.3f}"]
                            + [channels[ch][index] for ch in range(8)])


def _json_default(value):
    if isinstance(value, bytes):
        return value.hex().upper()
    if hasattr(value, "as_dict"):
        return value.as_dict()
    return str(value)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                      default=_json_default)


def _epoch(value) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(value)))
    except (TypeError, ValueError):
        return "-"


def sequence_html(result: dict, device_info: dict | None = None,
                  events: list | None = None) -> str:
    """生成不依赖外部资源的完整测试报告。"""
    steps = result.get("steps", [])
    passed = sum(1 for step in steps if step.get("ok"))
    failed = len(steps) - passed
    title = str(result.get("name", "测试序列"))
    device_rows = []
    for key, value in (device_info or {}).items():
        if key == "relay_stats":
            continue
        shown = _json(value) if isinstance(value, (dict, list)) else str(value)
        device_rows.append(f'<tr><th>{html.escape(str(key))}</th>'
                           f'<td>{html.escape(shown)}</td></tr>')

    rows = []
    for step in steps:
        ok = bool(step.get("ok"))
        rows.append(
            f'<tr class="{"ok" if ok else "bad"}">'
            f'<td>{step.get("index", "")}</td>'
            f'<td><code>{html.escape(str(step.get("type", "")))}</code></td>'
            f'<td class="data">{html.escape(_json(step.get("params", {})))}</td>'
            f'<td>{html.escape(_epoch(step.get("start")))}</td>'
            f'<td>{max(0.0, float(step.get("end", 0)) - float(step.get("start", 0))):.3f}s</td>'
            f'<td class="status">{"通过" if ok else "失败"}</td>'
            f'<td class="data">{html.escape(_json(step.get("data", {})))}</td>'
            f'<td>{html.escape(str(step.get("error", "")))}</td></tr>')

    waves = []
    for name, capture in result.get("captures", {}).items():
        if not isinstance(capture, dict) or not ("samples" in capture or "channels" in capture):
            continue
        count = int(capture.get("count", 0))
        rate = max(1, int(capture.get("rate_hz", 1000)))
        start_epoch = float(capture.get("start_epoch", result.get("start", 0)))
        marks = events_to_marks(events, start_epoch, rate, count)
        waves.append(f'<section class="card"><h2>逻辑采集：{html.escape(str(name))}</h2>'
                     '<div class="wave">'
                     f'{waveform_svg(capture, marks)}</div></section>')

    stats = result.get("relay_stats") or (device_info or {}).get("relay_stats")
    stats_html = ""
    if stats:
        counts = stats.get("counts", [])
        count_text = " · ".join(f"CH{i + 1} {value} 次" for i, value in enumerate(counts))
        stats_html = (f'<p class="stats">继电器计数：{html.escape(count_text)}'
                      f'；运行 {html.escape(str(stats.get("uptime_s", 0)))}s</p>')
    error_html = (f'<div class="error">{html.escape(str(result.get("error")))}</div>'
                  if result.get("error") else "")
    device_html = ('<section class="card"><h2>设备信息</h2><table class="device">'
                   + "".join(device_rows) + '</table></section>') if device_rows else ""

    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} · 测试序列报告</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#0d1117;color:#e6edf3;font:14px/1.55 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
main{{max-width:1180px;margin:auto;padding:30px 20px}}h1{{margin:0 0 6px;font-size:28px}}h2{{font-size:17px;color:#79c0ff}}.muted{{color:#8b949e}}
.card{{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:18px;margin:18px 0;box-shadow:0 8px 28px #0003}}
.summary{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px}}.metric{{background:#0d1117;border:1px solid #30363d;border-radius:8px;padding:12px}}
.metric b{{display:block;font-size:23px;color:#58a6ff}}.metric.fail b{{color:#f85149}}.metric.pass b{{color:#3fb950}}
.table-wrap,.wave{{overflow-x:auto}}table{{width:100%;border-collapse:collapse}}th,td{{padding:9px;border-bottom:1px solid #30363d;text-align:left;vertical-align:top}}
th{{color:#9da7b3}}tr.bad td{{background:#f8514915;color:#ffa198}}tr.bad td.data{{color:#e6edf3}}.status{{font-weight:700;white-space:nowrap}}.data{{max-width:300px;word-break:break-all;font:12px Consolas,monospace}}
.device th{{width:180px}}.error{{border:1px solid #f85149;background:#f8514918;color:#ffa198;padding:12px;border-radius:8px}}.stats{{color:#d29922}}
code{{color:#a5d6ff}}svg{{display:block;min-width:720px;max-width:100%;height:auto;border-radius:6px}}
</style></head><body><main>
<header><h1>{html.escape(title)}</h1><div class="muted">测试序列报告 · {html.escape(_epoch(result.get("start")))}</div></header>
<section class="card"><h2>结果汇总</h2><div class="summary">
<div class="metric"><span>总步数</span><b>{len(steps)}</b></div>
<div class="metric pass"><span>通过</span><b>{passed}</b></div>
<div class="metric fail"><span>失败</span><b>{failed}</b></div>
<div class="metric"><span>耗时</span><b>{float(result.get("duration_s", 0)):.3f}s</b></div>
<div class="metric {'pass' if result.get('ok') else 'fail'}"><span>结果</span><b>{'通过' if result.get('ok') else '失败'}</b></div>
</div>{stats_html}</section>{error_html}{device_html}
<section class="card"><h2>步骤明细</h2><div class="table-wrap"><table>
<thead><tr><th>#</th><th>类型</th><th>参数</th><th>开始时间</th><th>耗时</th><th>状态</th><th>数据</th><th>错误</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></section>{''.join(waves)}
</main></body></html>'''


def save_html(path: str, html_text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(html_text)
