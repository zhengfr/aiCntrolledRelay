"""
relay_control —— 1路串口继电器 Python 调用库
依据《串口继电器指令表.xlsx》封装:
  帧格式: A0 | 地址(0x01-0xFE) | 操作码 | 校验和
  操作码: 0x00关(无反馈) 0x01开(无反馈) 0x02关(反馈) 0x03开(反馈) 0x04取反 0x05查询

示例:
    from relay_control import RelayBoard
    with RelayBoard("COM68") as rb:
        print(rb.query(1))       # 查询第1路状态
        rb.on(1)                 # 打开第1路 (带反馈)
        rb.toggle(1)             # 取反
        rb.off(1)                # 关闭第1路

命令行:
    python -m relay_control --port COM68 query 1
    python -m relay_control --port COM68 on 1
    python -m relay_control --list-ports
"""
from .protocol import (
    START_BYTE,
    OP_OFF_NO_ACK, OP_ON_NO_ACK, OP_OFF_ACK,
    OP_ON_ACK, OP_TOGGLE_ACK, OP_QUERY_ACK,
    build_frame, parse_response, hex_str,
)
from .relay import RelayBoard, list_serial_ports
from .cli import main

__all__ = [
    "RelayBoard", "list_serial_ports", "main",
    "build_frame", "parse_response", "hex_str",
    "START_BYTE",
    "OP_OFF_NO_ACK", "OP_ON_NO_ACK", "OP_OFF_ACK",
    "OP_ON_ACK", "OP_TOGGLE_ACK", "OP_QUERY_ACK",
]

__version__ = "1.0.0"
