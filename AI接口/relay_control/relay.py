"""
RelayBoard: 串口继电器板的高级封装
通过 pyserial 连接串口, 提供 开/关/取反/查询 等高层 API。
"""
from __future__ import annotations

import time
from typing import Optional

import serial
import serial.tools.list_ports

from .protocol import (
    START_BYTE,
    OP_OFF_NO_ACK, OP_ON_NO_ACK, OP_OFF_ACK,
    OP_ON_ACK, OP_TOGGLE_ACK, OP_QUERY_ACK,
    build_frame, parse_response, hex_str,
)


class RelayBoard:
    def __init__(
        self,
        port: str = "COM68",
        baudrate: int = 9600,
        timeout: float = 0.5,
        default_addr: int = 1,
    ):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.default_addr = default_addr
        self._ser: Optional[serial.Serial] = None

    # ---------- 上下文管理 ----------
    def open(self) -> "RelayBoard":
        self._ser = serial.Serial(
            port=self.port,
            baudrate=self.baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=self.timeout,
        )
        time.sleep(0.1)
        return self

    def close(self) -> None:
        if self._ser and self._ser.is_open:
            self._ser.close()
        self._ser = None

    def __enter__(self) -> "RelayBoard":
        return self.open()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @property
    def is_open(self) -> bool:
        return bool(self._ser and self._ser.is_open)

    # ---------- 底层收发 ----------
    def _write_read(self, addr: int, op: int, expect_response: bool) -> Optional[dict]:
        if not self.is_open:
            raise RuntimeError("串口未打开, 请先 open() 或使用 with RelayBoard(...) as rb:")
        frame = build_frame(addr, op)
        self._ser.reset_input_buffer()
        self._ser.write(frame)
        self._ser.flush()
        if not expect_response:
            return None
        # 反馈帧固定 4 字节
        resp = self._ser.read(4)
        if len(resp) < 4:
            raise IOError(f"未收到完整反馈 (期望4字节, 实际 {len(resp)} 字节): {resp.hex(' ').upper()}")
        return parse_response(resp)

    # ---------- 高层 API ----------
    def on(self, addr: Optional[int] = None, ack: bool = True) -> Optional[dict]:
        """打开指定路数 (默认带反馈)"""
        op = OP_ON_ACK if ack else OP_ON_NO_ACK
        return self._write_read(addr or self.default_addr, op, expect_response=ack)

    def off(self, addr: Optional[int] = None, ack: bool = True) -> Optional[dict]:
        """关闭指定路数 (默认带反馈)"""
        op = OP_OFF_ACK if ack else OP_OFF_NO_ACK
        return self._write_read(addr or self.default_addr, op, expect_response=ack)

    def toggle(self, addr: Optional[int] = None) -> dict:
        """取反指定路数"""
        return self._write_read(addr or self.default_addr, OP_TOGGLE_ACK, expect_response=True)

    def query(self, addr: Optional[int] = None) -> dict:
        """查询指定路数状态"""
        return self._write_read(addr or self.default_addr, OP_QUERY_ACK, expect_response=True)


# ---------- 工具函数 ----------
def list_serial_ports():
    """列出本机所有可用串口"""
    return [p.device for p in serial.tools.list_ports.comports()]
