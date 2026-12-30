"""usbrelay —— 多路 USB 通断控制（USB HID 免驱）上位机库。

面向 AI 调用：
    from usbrelay import RelayController
    c = RelayController()
    c.set_cycle(1, on_ms=500, off_ms=500, repeat=10)
    print(c.snapshot().as_dict())
"""

from .controller import RelayController
from .lifetest import LifeTestRunner
from .protocol_decode import decode, decode_modbus_stream
from .protocol import (
    AIN_COUNT, AIN_PIN_MAP, AinInfo, AinPin, CHANNELS, ChannelInfo,
    DEVICE_NAME, DeviceInfo, LogicStatus, PID_APP, PID_BOOT, VID, PIN_MAP,
    ProtocolError, Snapshot, VoltStat,
)
from .device import DeviceError, DeviceNotFound, enumerate_devices

__version__ = "1.5.0"

__all__ = [
    "RelayController", "CHANNELS", "ChannelInfo", "DeviceInfo",
    "AIN_COUNT", "AIN_PIN_MAP", "AinInfo", "AinPin",
    "LogicStatus", "VoltStat", "DEVICE_NAME",
    "PID_APP", "PID_BOOT", "VID", "PIN_MAP", "ProtocolError",
    "Snapshot", "DeviceError", "DeviceNotFound", "enumerate_devices",
    "LifeTestRunner", "decode", "decode_modbus_stream",
]
