"""
1路串口继电器 通讯协议封装
依据《串口继电器指令表.xlsx》:
  帧格式: [起始标志 0xA0] [地址 0x01-0xFE] [操作数据] [校验和低8位]
  校验码 = (数据1 + 数据2 + 数据3) % 0x100
"""
from __future__ import annotations

START_BYTE = 0xA0

# 操作数据
OP_OFF_NO_ACK = 0x00   # 关（不反馈）
OP_ON_NO_ACK = 0x01    # 开（不反馈）
OP_OFF_ACK = 0x02      # 关（反馈）
OP_ON_ACK = 0x03       # 开（反馈）
OP_TOGGLE_ACK = 0x04   # 取反（反馈）
OP_QUERY_ACK = 0x05    # 查询状态（反馈）


def build_frame(addr: int, op: int) -> bytes:
    """根据 地址 + 操作码 构造 4 字节帧"""
    if not (1 <= addr <= 254):
        raise ValueError(f"地址码超出范围(1-254): {addr}")
    if op not in (OP_OFF_NO_ACK, OP_ON_NO_ACK, OP_OFF_ACK,
                  OP_ON_ACK, OP_TOGGLE_ACK, OP_QUERY_ACK):
        raise ValueError(f"非法操作码: {op}")
    checksum = (START_BYTE + addr + op) & 0xFF
    return bytes([START_BYTE, addr & 0xFF, op & 0xFF, checksum])


def parse_response(frame: bytes) -> dict:
    """解析反馈帧, 返回 {addr, state, raw}; 反馈数据3: 0x00关, 0x01开"""
    if not frame or len(frame) < 4:
        raise ValueError(f"反馈帧长度错误: {frame!r}")
    b0, b1, b2, b3 = frame[0], frame[1], frame[2], frame[3]
    if b0 != START_BYTE:
        raise ValueError(f"起始标志错误: 0x{b0:02X}")
    if (b0 + b1 + b2) & 0xFF != b3:
        raise ValueError(f"校验和错误: 帧={frame.hex(' ').upper()}")
    return {
        "addr": b1,
        "state": "on" if b2 == 0x01 else ("off" if b2 == 0x00 else f"unknown(0x{b2:02X})"),
        "raw": frame,
    }


def hex_str(frame: bytes) -> str:
    return " ".join(f"{b:02X}" for b in frame)
