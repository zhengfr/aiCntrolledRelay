"""UART / Modbus RTU 帧解码与断言辅助（V1.5，纯软件，不依赖硬件）。

典型用法：
    from usbrelay.protocol_decode import decode
    result = decode("01 03 02 12 34 B5 33", frame="modbus")

帧模式：
- raw      整段数据当作一帧
- line     按分隔符切分（默认换行，自动去掉行尾 \\r）
- fixed    按固定长度切分
- modbus   Modbus RTU 流解析（CRC16 校验、异常码、按功能码自动分段）
- auto     先尝试 Modbus，失败再按行切分
"""

from __future__ import annotations

import re
from typing import Optional

MODBUS_FUNCTION_NAMES = {
    0x01: "读线圈",
    0x02: "读离散输入",
    0x03: "读保持寄存器",
    0x04: "读输入寄存器",
    0x05: "写单线圈",
    0x06: "写单寄存器",
    0x0F: "写多线圈",
    0x10: "写多寄存器",
}

MODBUS_EXCEPTION_TEXT = {
    0x01: "非法功能码",
    0x02: "非法数据地址",
    0x03: "非法数据值",
    0x04: "从机设备故障",
    0x05: "确认（处理中）",
    0x06: "从机忙",
}

FRAME_MODES = ("raw", "line", "fixed", "modbus", "auto")


def crc16_modbus(data: bytes) -> int:
    """Modbus RTU CRC16（多项式 0xA001，初值 0xFFFF）。"""
    crc = 0xFFFF
    for byte in bytes(data):
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _u16(data: bytes, offset: int) -> int:
    return (data[offset] << 8) | data[offset + 1]


def _bits_to_values(data: bytes, quantity: int) -> list[int]:
    values = []
    for byte in data:
        for bit in range(8):
            values.append((byte >> bit) & 1)
    return values[:quantity]


def _registers_to_values(data: bytes) -> list[int]:
    return [_u16(data, i) for i in range(0, len(data) - 1, 2)]


def _decode_text(raw: bytes) -> str:
    """尽量把字节解释为可读文本，失败时返回空串。"""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return ""
    if not text:
        return ""
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    return text if printable == len(text) else ""


def _modbus_fields(frame: bytes) -> dict:
    """按功能码解析字段；假定长度与 CRC 已由调用方校验。"""
    addr, function = frame[0], frame[1]
    info: dict = {"addr": addr, "function": function,
                  "function_name": MODBUS_FUNCTION_NAMES.get(
                      function, f"未知功能 0x{function:02X}")}
    if function & 0x80:
        code = frame[2]
        info.update({"type": "exception", "exception": code,
                     "exception_text": MODBUS_EXCEPTION_TEXT.get(code, "未知异常")})
        return info

    payload = frame[2:-2]
    if function in (0x01, 0x02):
        # 8 字节为请求，5+字节数为应答
        if len(frame) == 8:
            info.update({"type": "request", "start": _u16(frame, 2),
                         "quantity": _u16(frame, 4)})
        else:
            count = frame[2]
            values = _bits_to_values(payload[1:], count * 8)
            info.update({"type": "response", "quantity": count * 8,
                         "values": values[:count * 8]})
        return info
    if function in (0x03, 0x04):
        if len(frame) == 8:
            info.update({"type": "request", "start": _u16(frame, 2),
                         "quantity": _u16(frame, 4)})
        else:
            count = frame[2]
            info.update({"type": "response", "quantity": count,
                         "values": _registers_to_values(payload[1:])})
        return info
    if function in (0x05, 0x06):
        info.update({"type": "write", "address": _u16(frame, 2),
                     "value": _u16(frame, 4)})
        return info
    if function in (0x0F, 0x10):
        if len(frame) == 8:
            info.update({"type": "response", "start": _u16(frame, 2),
                         "quantity": _u16(frame, 4)})
            return info
        byte_count = frame[6]
        data = frame[7:7 + byte_count]
        if function == 0x0F:
            values = _bits_to_values(data, _u16(frame, 4))
        else:
            values = _registers_to_values(data)
        info.update({"type": "request", "start": _u16(frame, 2),
                     "quantity": _u16(frame, 4),
                     "byte_count": byte_count, "values": values})
        return info
    info.update({"type": "unknown"})
    return info


def _modbus_candidates(data: bytes, offset: int) -> list[int]:
    """按功能码给出可能的帧总长度，顺序优先最贴合语义的解释。"""
    if offset + 2 > len(data):
        return []
    function = data[offset + 1]
    if function & 0x80:
        return [5]
    lengths: list[int] = []
    if function in (0x01, 0x02, 0x03, 0x04):
        if offset + 3 <= len(data):
            response_len = 5 + data[offset + 2]
            if response_len != 8:
                lengths.append(response_len)
        lengths.append(8)
    elif function in (0x05, 0x06):
        lengths.append(8)
    elif function in (0x0F, 0x10):
        if offset + 7 <= len(data):
            lengths.append(9 + data[offset + 6])
        lengths.append(8)
    else:
        lengths.append(8)
    return [length for length in lengths if offset + length <= len(data)]


def decode_modbus_frame(frame: bytes) -> dict:
    """解析一条已知边界的 Modbus RTU 帧（含 CRC 校验）。"""
    frame = bytes(frame)
    item = {
        "index": 0,
        "hex": frame.hex().upper(),
        "length": len(frame),
        "text": _decode_text(frame),
        "crc_ok": False,
        "valid": False,
    }
    if len(frame) < 5:
        item["error"] = "Modbus 帧至少 5 字节"
        return item
    expect = frame[:-2]
    crc = crc16_modbus(expect)
    item["crc_value"] = crc
    item["crc_ok"] = (crc & 0xFF) == frame[-2] and (crc >> 8) == frame[-1]
    item.update(_modbus_fields(frame))
    item["valid"] = bool(item["crc_ok"])
    if not item["crc_ok"]:
        item["error"] = (f"CRC 不匹配：计算 0x{crc:04X}，"
                         f"帧内 0x{(frame[-1] << 8) | frame[-2]:04X}")
    return item


def decode_modbus_stream(data: bytes, max_frames: int = 256) -> tuple[list[dict], bytes]:
    """从字节流中逐帧解析 Modbus RTU；CRC 失败时向后重同步。"""
    data = bytes(data)
    frames: list[dict] = []
    offset = 0
    while offset + 5 <= len(data) and len(frames) < max_frames:
        picked: Optional[int] = None
        for length in _modbus_candidates(data, offset):
            chunk = data[offset:offset + length]
            crc = crc16_modbus(chunk[:-2])
            if (crc & 0xFF) == chunk[-2] and (crc >> 8) == chunk[-1]:
                picked = length
                break
        if picked is None:
            offset += 1
            continue
        item = decode_modbus_frame(data[offset:offset + picked])
        item["index"] = len(frames) + 1
        item["offset"] = offset
        frames.append(item)
        offset += picked
    return frames, data[offset:]


def _split_frames(data: bytes, mode: str, delimiter: bytes,
                  length: int) -> list[bytes]:
    if mode == "raw":
        return [data] if data else []
    if mode == "line":
        parts = data.split(delimiter)
        frames = [part[:-1] if part.endswith(b"\r") else part for part in parts]
        return [frame for frame in frames if frame]
    if mode == "fixed":
        return [data[i:i + length] for i in range(0, len(data), length)]
    return [data] if data else []


def decode(data, frame: str = "auto", delimiter="\n", length: int = 0,
           max_frames: int = 256) -> dict:
    """解码一段 UART 数据；data 可以是 bytes 或十六进制字符串。"""
    if isinstance(data, str):
        text = data.strip().replace(" ", "").replace("-", "").replace(",", "")
        if text.lower().startswith("0x"):
            text = text[2:]
        try:
            raw = bytes.fromhex(text)
        except ValueError:
            # 非十六进制文本（按行/整段模式）直接按 UTF-8 处理
            if (frame or "auto").lower() in ("line", "raw"):
                raw = data.encode("utf-8")
            else:
                raise ValueError("data 不是有效的十六进制字符串") from None
    else:
        raw = bytes(data)

    mode = (frame or "auto").lower()
    if mode not in FRAME_MODES:
        raise ValueError(f"frame 只能是 {' / '.join(FRAME_MODES)}")
    if isinstance(delimiter, str):
        delimiter = delimiter.encode("utf-8")
    if mode == "fixed" and int(length) < 1:
        raise ValueError("fixed 模式需要 length ≥ 1")

    result = {"ok": True, "frame": mode, "bytes": len(raw),
              "count": 0, "frames": [], "text": _decode_text(raw)}
    if not raw:
        result["ok"] = False
        result["error"] = "没有可解码的数据"
        return result

    if mode in ("modbus", "auto"):
        frames, leftover = decode_modbus_stream(raw, max_frames)
        if frames and (mode == "modbus" or not leftover):
            result.update({"frame": "modbus", "frames": frames,
                           "count": len(frames),
                           "leftover": leftover.hex().upper(),
                           "ok": all(item["crc_ok"] for item in frames)})
            if leftover:
                result["warning"] = f"末尾 {len(leftover)} 字节未组成有效帧"
            return result
        if mode == "modbus":
            result.update({"ok": False, "frames": [],
                           "error": "未找到 CRC 有效的 Modbus RTU 帧"})
            return result

    frames = _split_frames(raw, mode if mode != "auto" else "line",
                           delimiter, max(1, int(length)))
    items = []
    for index, chunk in enumerate(frames[:max_frames], start=1):
        items.append({
            "index": index,
            "hex": chunk.hex().upper(),
            "length": len(chunk),
            "text": _decode_text(chunk),
            "valid": True,
        })
    result.update({"frame": "line" if mode == "auto" else mode,
                   "frames": items, "count": len(items),
                   "ok": bool(items)})
    if not items:
        result["error"] = "没有可解码的帧"
    return result


def format_frames(result: dict) -> str:
    """把解码结果压成便于日志/终端查看的多行文本。"""
    lines = [f"{result.get('frame', '')} · {result.get('count', 0)} 帧 · "
             f"{result.get('bytes', 0)} 字节"]
    for item in result.get("frames", []):
        line = f"#{item.get('index')} {item.get('hex', '')}"
        if "function" in item:
            line += (f"  地址 {item.get('addr')} "
                     f"{item.get('function_name')} [{item.get('type')}]")
            if item.get("values") is not None:
                line += f" 值 {item['values']}"
        elif item.get("text"):
            line += f'  "{item["text"]}"'
        if item.get("crc_ok") is not None and "function" in item:
            line += " CRC✓" if item["crc_ok"] else " CRC✗"
        lines.append(line)
    if result.get("error"):
        lines.append(f"错误：{result['error']}")
    return "\n".join(lines)


def match_frames(result: dict, expect: dict) -> list[str]:
    """按期望条件检查解码结果，返回不满足项（空列表表示通过）。"""
    problems: list[str] = []
    frames = result.get("frames") or []
    if not frames:
        return ["没有解码到任何帧"]

    want_count = expect.get("count")
    if want_count is not None and int(want_count) != len(frames):
        problems.append(f"帧数 {len(frames)} != {want_count}")

    if expect.get("crc") is not None and any("crc_ok" in item for item in frames):
        if bool(expect["crc"]) and not all(item.get("crc_ok") for item in frames):
            problems.append("存在 CRC 校验失败的帧")

    first = frames[0]
    for key in ("addr", "function"):
        if key in expect and int(expect[key]) != first.get(key):
            problems.append(f"{key} {first.get(key)} != {expect[key]}")
    if "type" in expect and str(expect["type"]) != first.get("type"):
        problems.append(f"帧类型 {first.get('type')} != {expect['type']}")
    if expect.get("no_exception") and first.get("type") == "exception":
        problems.append(f"从机返回异常：{first.get('exception_text')}")
    if "exception" in expect and expect["exception"] is not None:
        if int(expect["exception"]) != first.get("exception"):
            problems.append(f"异常码 {first.get('exception')} != {expect['exception']}")
    if "values" in expect:
        want = expect["values"]
        got = first.get("values")
        if not isinstance(want, list):
            want = [want]
        if got is None or list(got[:len(want)]) != [int(v) for v in want]:
            problems.append(f"值 {got} 不匹配 {want}")
    if "equals" in expect and first.get("values"):
        if int(expect["equals"]) != int(first["values"][0]):
            problems.append(f"首个值 {first['values'][0]} != {expect['equals']}")

    for key, pattern in (("hex", r"[0-9A-Fa-f ]+"), ("text", r"[\s\S]*")):
        if key not in expect:
            continue
        want = str(expect[key])
        if key == "hex":
            got = "".join(item["hex"] for item in frames).upper()
            wanted = re.sub(r"[^0-9A-Fa-f]", "", want).upper()
            if got != wanted:
                problems.append(f"十六进制 {got} != {wanted}")
        else:
            got = result.get("text", "")
            if want not in got:
                problems.append(f'文本不包含 "{want}"')
    if "regex" in expect:
        if re.search(str(expect["regex"]), result.get("text", "")) is None:
            problems.append(f"文本不匹配正则 {expect['regex']}")
    if "min_len" in expect and int(result.get("bytes", 0)) < int(expect["min_len"]):
        problems.append(f"字节数 {result.get('bytes')} < {expect['min_len']}")
    return problems
