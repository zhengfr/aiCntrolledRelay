"""USB HID 设备发现与收发（hidapi，系统免驱）。"""

from __future__ import annotations

import time
from typing import Optional, Tuple

from . import protocol as P

try:
    import hid  # hidapi（PyPI 包名 hidapi，导入名 hid）
except Exception as exc:  # pragma: no cover
    hid = None
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


class DeviceError(Exception):
    """设备通信错误。"""


class DeviceNotFound(DeviceError):
    """未找到设备。"""


def _require_hid() -> None:
    if hid is None:
        raise DeviceError(
            "缺少 HID 依赖，请先执行：pip install hidapi（导入名 hid）。"
            f" 原始错误：{_IMPORT_ERROR}"
        )


def enumerate_devices(pid: Optional[int] = None) -> list:
    """枚举本产品的 HID 设备（APP 或 BOOT）。"""
    _require_hid()
    result = []
    for pid_value in ((pid,) if pid is not None else (P.PID_APP, P.PID_BOOT)):
        try:
            entries = hid.enumerate(P.VID, pid_value)
        except Exception as exc:
            raise DeviceError(f"HID 枚举失败：{exc}") from exc
        for e in entries:
            result.append(e)
    return result


def describe(entry: dict) -> dict:
    return {
        "path": entry.get("path", b"").decode("utf-8", "replace")
        if isinstance(entry.get("path"), bytes) else str(entry.get("path", "")),
        "vid": entry.get("vendor_id"),
        "pid": entry.get("product_id"),
        "product": entry.get("product_string") or "",
        "serial": entry.get("serial_number") or "",
        "usage_page": entry.get("usage_page"),
        "interface": entry.get("interface_number"),
        "mode": "app" if entry.get("product_id") == P.PID_APP else "boot",
    }


def wait_for_device(pid: int, timeout_s: float = 5.0) -> Optional[dict]:
    """等待指定 PID 的设备出现。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        devices = enumerate_devices(pid)
        if devices:
            return devices[0]
        time.sleep(0.1)
    return None


class HidTransport:
    """一个 HID 设备的帧收发封装。"""

    def __init__(self, entry: Optional[dict] = None) -> None:
        _require_hid()
        self._entry = entry
        self._dev = None
        self._seq = P.SeqCounter()
        self.product = ""
        self.serial = ""
        self.path = ""
        self.pid = 0

    # ---------------- 连接 ----------------

    def open(self, entry: Optional[dict] = None) -> "HidTransport":
        info = describe(entry or self._entry or {})
        if not info["path"]:
            raise DeviceNotFound("未提供设备路径")

        dev = hid.device()
        try:
            dev.open_path((entry or self._entry)["path"])
        except Exception as exc:
            raise DeviceNotFound(f"打开 HID 设备失败：{exc}") from exc

        self._dev = dev
        self._entry = entry or self._entry
        self.product = info["product"]
        self.serial = info["serial"]
        self.path = info["path"]
        self.pid = info["pid"] or 0
        # 清掉上电残留的报告
        for _ in range(4):
            if not dev.read(P.REPORT_LEN, 5):
                break
        return self

    def close(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            except Exception:
                pass
            self._dev = None

    @property
    def is_open(self) -> bool:
        return self._dev is not None

    # ---------------- 收发 ----------------

    def request(self, cmd: int, data: bytes = b"",
                timeout_s: float = 1.0) -> P.Frame:
        """发送命令并等待对应应答（忽略乱序/无关报告）。"""
        if self._dev is None:
            raise DeviceError("设备未打开")

        seq = self._seq.next()
        report = P.build_report(cmd, seq, data)

        try:
            written = self._dev.write(report)
        except Exception as exc:
            raise DeviceError(f"发送失败：{exc}") from exc
        if written is not None and written < 0:
            raise DeviceError("发送失败：hidapi 返回错误")

        deadline = time.time() + timeout_s
        while time.time() < deadline:
            remain_ms = max(1, int((deadline - time.time()) * 1000))
            try:
                raw = self._dev.read(P.REPORT_LEN, remain_ms)
            except Exception as exc:
                raise DeviceError(f"接收失败：{exc}") from exc
            if not raw:
                continue
            payload = P.normalize_report(bytes(raw))
            try:
                frame = P.parse_frame(payload)
            except P.ProtocolError:
                continue
            if frame.cmd != (cmd & 0x7F) or frame.seq != seq:
                continue
            return frame

        raise DeviceError("设备应答超时")

    def send_no_wait(self, cmd: int, data: bytes = b"") -> None:
        if self._dev is None:
            raise DeviceError("设备未打开")
        seq = self._seq.next()
        self._dev.write(P.build_report(cmd, seq, data))


def open_first(pid: int = P.PID_APP, timeout_s: float = 2.0) -> HidTransport:
    entry = wait_for_device(pid, timeout_s)
    if entry is None:
        raise DeviceNotFound(
            f"未找到设备（VID:PID = {P.VID:04X}:{pid:04X}），"
            "请检查 USB 连接与驱动状态"
        )
    return HidTransport(entry).open(entry)
