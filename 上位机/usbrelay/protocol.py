"""HID 帧协议定义与编解码（与固件 protocol.h / boot_main.c 一一对应）。

一帧位于 63 字节 HID 报告负载中：

    A5 5A | cmd | seq | len | status/data[len] | sum8

- cmd    命令字（应答帧最高位置 1）
- seq    请求序号，应答原样返回
- len    数据长度（0~56）
- status 应答状态：0=成功
- sum8   从 0xA5 到数据末尾的字节累加和（uint8）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

VID = 0x0483
PID_APP = 0x5760
PID_BOOT = 0x5761

REPORT_ID_IN = 0x01
REPORT_ID_OUT = 0x02
REPORT_LEN = 64
MAX_DATA = 56

CMD_PING = 0x01
CMD_INFO = 0x02
CMD_GET_STATUS = 0x03
CMD_SET_CH = 0x04
CMD_SET_ALL = 0x05
CMD_TOGGLE = 0x06
CMD_SET_CYCLE = 0x07
CMD_STOP_CYCLE = 0x08
CMD_GET_CH = 0x09
CMD_ALL_OFF = 0x0A
CMD_ENTER_BOOT = 0x0B
CMD_RELAY_STATS = 0x0C

CMD_AIN_INFO = 0x10
CMD_AIN_READ_ALL = 0x11
CMD_AIN_SET_MODE = 0x12
CMD_AIN_WRITE = 0x13
CMD_AIN_ADC = 0x14
CMD_SPI_CFG = 0x15
CMD_SPI_XFER = 0x16
CMD_I2C_CFG = 0x17
CMD_I2C_XFER = 0x18
CMD_UART_CFG = 0x19
CMD_UART_TX = 0x1A
CMD_UART_RX = 0x1B
CMD_ADC_CFG = 0x1C

CMD_LA_CFG = 0x40
CMD_LA_START = 0x41
CMD_LA_STOP = 0x42
CMD_LA_STATUS = 0x43
CMD_LA_READ = 0x44
CMD_VOLT_READ = 0x45
CMD_SPI_SLAVE_CFG = 0x46
CMD_SPI_SLAVE_DATA = 0x47
CMD_I2C_SLAVE_CFG = 0x48
CMD_I2C_SLAVE_DATA = 0x49

# v1.3：频率计/计数器、软件 PWM、通断测试
CMD_COUNTER_CFG = 0x4A
CMD_COUNTER_READ = 0x4B
CMD_PWM_CFG = 0x4C
CMD_CONT_TEST = 0x4D

COUNTER_MODES = ("stop", "freq", "count")

CMD_FW_BEGIN = 0x20
CMD_FW_DATA = 0x21
CMD_FW_END = 0x22
CMD_FW_ABORT = 0x23
CMD_FW_REBOOT = 0x24

FW_CHUNK = 54
CHANNELS = 8
DEVICE_NAME = "AI Relay 8CH"

AIN_COUNT = 8
AIN_MODES = ("adc", "din", "dout", "spi", "i2c", "uart")
AIN_MODE_CODE = {name: idx for idx, name in enumerate(AIN_MODES)}
AIN_PIN_MAP = [
    ("AIN0", "PA0"), ("AIN1", "PA1"), ("AIN2", "PA2"),
    ("AIN3", "PA3"), ("AIN4", "PA4"), ("AIN5", "PA5"),
    ("AIN6", "PA6"), ("AIN7", "PA7"),
]

STATUS_TEXT = {
    0x00: "成功",
    0x01: "命令不支持",
    0x02: "参数错误",
    0x03: "长度错误",
    0x04: "校验和错误",
    0x05: "状态错误（总线未配置或无应答）",
    0x06: "Flash 写入失败",
    0x07: "CRC 校验失败",
}


class ProtocolError(Exception):
    """协议解析或应答错误。"""


@dataclass
class Frame:
    cmd: int
    seq: int
    status: int
    data: bytes = b""

    @property
    def ok(self) -> bool:
        return self.status == 0


def sum8(data: bytes) -> int:
    return sum(data) & 0xFF


def build_frame(cmd: int, seq: int, data: bytes = b"") -> bytes:
    """构造 63 字节报告负载（不含 Report ID）。"""
    if len(data) > MAX_DATA:
        raise ValueError(f"数据长度 {len(data)} 超过协议上限 {MAX_DATA}")
    body = bytes([0xA5, 0x5A, cmd & 0xFF, seq & 0xFF, len(data)]) + bytes(data)
    body += bytes([sum8(body)])
    return body.ljust(REPORT_LEN - 1, b"\x00")


def build_report(cmd: int, seq: int, data: bytes = b"") -> bytes:
    """构造完整 64 字节 HID OUT 报告（含 Report ID）。"""
    return bytes([REPORT_ID_OUT]) + build_frame(cmd, seq, data)


def normalize_report(raw: bytes) -> bytes:
    """把 hidapi read() 结果统一成 63 字节帧负载。

    Windows 会带上 Report ID，其它平台可能不带；这里做统一裁剪。
    """
    data = bytes(raw)
    if len(data) == REPORT_LEN and data and data[0] == REPORT_ID_IN:
        data = data[1:]
    elif len(data) == REPORT_LEN + 1 and data and data[0] == REPORT_ID_IN:
        data = data[1:65]
    return data


def parse_frame(payload: bytes) -> Frame:
    """解析 63 字节帧负载；格式错误抛 ProtocolError。"""
    if len(payload) < 6:
        raise ProtocolError("报告长度不足")
    if payload[0] != 0xA5 or payload[1] != 0x5A:
        raise ProtocolError("帧头不匹配（收到 %02X %02X）" % (payload[0], payload[1]))

    cmd = payload[2]
    seq = payload[3]
    length = payload[4]
    status = payload[5]

    if length > MAX_DATA or 6 + length >= len(payload):
        raise ProtocolError("帧长度字段非法")
    body = payload[: 6 + length]
    if sum8(body) != payload[6 + length]:
        raise ProtocolError("校验和不匹配")

    return Frame(cmd=cmd & 0x7F, seq=seq, status=status,
                 data=payload[6: 6 + length])


# ---------------- 载荷解析 ----------------


def u16(data: bytes, offset: int) -> int:
    return data[offset] | (data[offset + 1] << 8)


def u32(data: bytes, offset: int) -> int:
    return (data[offset] | (data[offset + 1] << 8)
            | (data[offset + 2] << 16) | (data[offset + 3] << 24))


def pack_cycle(channel: int, start_on: bool, on_ms: int,
               off_ms: int, repeat: int) -> bytes:
    return (bytes([channel & 0xFF, 1 if start_on else 0])
            + int(on_ms).to_bytes(4, "little")
            + int(off_ms).to_bytes(4, "little")
            + int(repeat).to_bytes(2, "little"))


@dataclass
class ChannelInfo:
    channel: int
    state: bool = False
    active: bool = False
    phase: bool = False
    on_ms: int = 500
    off_ms: int = 500
    repeat: int = 0
    remain: int = 0
    phase_left_ms: int = 0


@dataclass
class DeviceInfo:
    channels: int = CHANNELS
    fw_major: int = 0
    fw_minor: int = 0
    fw_patch: int = 0
    fw_build: int = 0
    uptime_s: int = 0
    mask: int = 0
    active_mask: int = 0

    @property
    def firmware(self) -> str:
        return f"{self.fw_major}.{self.fw_minor}.{self.fw_patch}+{self.fw_build}"

    def as_dict(self) -> dict:
        return {
            "channels": self.channels,
            "firmware": self.firmware,
            "firmware_tuple": [self.fw_major, self.fw_minor,
                               self.fw_patch, self.fw_build],
            "uptime_s": self.uptime_s,
            "mask": self.mask,
            "active_mask": self.active_mask,
        }


def parse_info(data: bytes) -> DeviceInfo:
    if len(data) < 11:
        raise ProtocolError("INFO 应答长度不足")
    return DeviceInfo(
        channels=data[0],
        fw_major=data[1], fw_minor=data[2],
        fw_patch=data[3], fw_build=data[4],
        uptime_s=u32(data, 5),
        mask=data[9],
        active_mask=data[10],
    )


def parse_channel(data: bytes) -> ChannelInfo:
    if len(data) < 20:
        raise ProtocolError("GET_CH 应答长度不足")
    return ChannelInfo(
        channel=data[0],
        state=bool(data[1]),
        active=bool(data[2]),
        phase=bool(data[3]),
        on_ms=u32(data, 4),
        off_ms=u32(data, 8),
        repeat=u16(data, 12),
        remain=u16(data, 14),
        phase_left_ms=u32(data, 16),
    )


PIN_MAP = [
    ("RELAY1", "IO5", "PA11"),   # CH1  端子 U5
    ("RELAY2", "IO6", "PA10"),   # CH2  端子 U2
    ("RELAY3", "IO4", "PA9"),    # CH3  端子 U8
    ("RELAY4", "IO3", "PC18"),   # CH4  端子 U11
    ("RELAY5", "IO7", "PC3"),    # CH5  端子 U17
    ("RELAY6", "IO1", "PC19"),   # CH6  端子 U14
    ("RELAY7", "IO8", "PB7"),    # CH7  端子 U20
    ("RELAY8", "IO2", "PB1"),    # CH8  端子 U23
]


# ---------------- AIN 扩展接口 ----------------


@dataclass
class AinInfo:
    count: int = AIN_COUNT
    adc_bits: int = 12
    vref_mv: int = 3300
    modes: List[str] = field(default_factory=lambda: ["adc"] * AIN_COUNT)

    def as_dict(self) -> dict:
        return {
            "count": self.count,
            "adc_bits": self.adc_bits,
            "vref_mv": self.vref_mv,
            "modes": list(self.modes),
            "pins": [{"net": net, "pin": pin, "mode": mode}
                     for (net, pin), mode in zip(AIN_PIN_MAP, self.modes)],
        }


@dataclass
class AinPin:
    index: int
    net: str = ""
    pin: str = ""
    mode: str = "adc"
    level: int = 0
    raw: int = 0
    mv: int = 0

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "net": self.net or AIN_PIN_MAP[self.index][0],
            "pin": self.pin or AIN_PIN_MAP[self.index][1],
            "mode": self.mode,
            "level": self.level,
            "raw": self.raw,
            "mv": self.mv,
            "voltage": round(self.mv / 1000.0, 3),
        }


def parse_ain_info(data: bytes) -> AinInfo:
    if len(data) < 12:
        raise ProtocolError("AIN_INFO 应答长度不足")
    modes = []
    for i in range(AIN_COUNT):
        code = data[4 + i]
        modes.append(AIN_MODES[code] if code < len(AIN_MODES) else str(code))
    return AinInfo(count=data[0], adc_bits=data[1],
                   vref_mv=u16(data, 2), modes=modes)


def parse_ain_all(data: bytes) -> List[AinPin]:
    if len(data) < AIN_COUNT * 6:
        raise ProtocolError("AIN_READ_ALL 应答长度不足")

    pins = []
    for i in range(AIN_COUNT):
        off = i * 6
        code = data[off]
        net, pin = AIN_PIN_MAP[i]
        pins.append(AinPin(
            index=i, net=net, pin=pin,
            mode=AIN_MODES[code] if code < len(AIN_MODES) else str(code),
            level=data[off + 1],
            raw=u16(data, off + 2),
            mv=u16(data, off + 4),
        ))
    return pins


def pack_i2c_xfer(addr: int, op: int, write: bytes = b"",
                  read_len: int = 0) -> bytes:
    """[addr, op, wr_len, wr..., rd_len]"""
    return (bytes([addr & 0x7F, op & 0xFF, len(write)]) + bytes(write)
            + bytes([read_len & 0xFF]))


# ---------------- 逻辑分析仪 / 电压表 / 从机 ----------------

LA_MAX_LEN = 1024
LA_STATES = ("idle", "running", "done")
LA_READ_CHUNK = 53          # 单帧可回传的采样点上限


@dataclass
class LogicStatus:
    state: str = "idle"
    rate_hz: int = 1000
    count: int = 0
    length: int = 1024

    @property
    def progress(self) -> float:
        return (self.count / self.length) if self.length else 0.0

    def as_dict(self) -> dict:
        return {"state": self.state, "rate_hz": self.rate_hz,
                "count": self.count, "length": self.length,
                "progress": round(self.progress, 3)}


@dataclass
class VoltStat:
    index: int
    min_raw: int = 0
    max_raw: int = 0
    avg_raw: int = 0
    vref_mv: int = 3300

    def _mv(self, raw: int) -> int:
        return (raw * self.vref_mv) // 4095

    def as_dict(self) -> dict:
        net, pin = AIN_PIN_MAP[self.index]
        return {
            "index": self.index, "net": net, "pin": pin,
            "min_raw": self.min_raw, "max_raw": self.max_raw,
            "avg_raw": self.avg_raw,
            "min_mv": self._mv(self.min_raw),
            "max_mv": self._mv(self.max_raw),
            "avg_mv": self._mv(self.avg_raw),
            "min_v": round(self._mv(self.min_raw) / 1000.0, 3),
            "max_v": round(self._mv(self.max_raw) / 1000.0, 3),
            "avg_v": round(self._mv(self.avg_raw) / 1000.0, 3),
            "ripple_mv": self._mv(self.max_raw) - self._mv(self.min_raw),
        }


def parse_la_status(data: bytes) -> LogicStatus:
    if len(data) < 10:
        raise ProtocolError("LA_STATUS 应答长度不足")
    code = data[0]
    return LogicStatus(
        state=LA_STATES[code] if code < len(LA_STATES) else str(code),
        rate_hz=u32(data, 2), count=u16(data, 6), length=u16(data, 8))


def parse_volt(data: bytes, vref_mv: int = 3300) -> List[VoltStat]:
    if len(data) < 2 + AIN_COUNT * 6:
        raise ProtocolError("VOLT_READ 应答长度不足")
    stats = []
    for i in range(AIN_COUNT):
        off = 2 + i * 6
        stats.append(VoltStat(index=i,
                              min_raw=u16(data, off),
                              max_raw=u16(data, off + 2),
                              avg_raw=u16(data, off + 4),
                              vref_mv=vref_mv))
    return stats


def samples_to_channels(samples: bytes) -> List[List[int]]:
    """把每字节的 8 通道位图拆成 8 条通道的电平序列。"""
    channels = [[0] * len(samples) for _ in range(AIN_COUNT)]
    for idx, value in enumerate(samples):
        for ch in range(AIN_COUNT):
            channels[ch][idx] = (value >> ch) & 1
    return channels


class SeqCounter:
    def __init__(self) -> None:
        self._value = 0

    def next(self) -> int:
        self._value = (self._value + 1) & 0xFF
        return self._value


@dataclass
class Snapshot:
    connected: bool = False
    mode: str = "offline"          # offline / app / boot
    product: str = ""
    serial: str = ""
    path: str = ""
    info: Optional[DeviceInfo] = None
    channels: List[ChannelInfo] = field(default_factory=list)
    error: str = ""

    def as_dict(self) -> dict:
        return {
            "connected": self.connected,
            "mode": self.mode,
            "product": self.product,
            "serial": self.serial,
            "path": self.path,
            "error": self.error,
            "device": self.info.as_dict() if self.info else None,
            "channels": [
                {
                    "channel": c.channel,
                    "port": PIN_MAP[c.channel - 1][0],
                    "net": PIN_MAP[c.channel - 1][1],
                    "pin": PIN_MAP[c.channel - 1][2],
                    "state": c.state,
                    "active": c.active,
                    "phase": c.phase,
                    "on_ms": c.on_ms,
                    "off_ms": c.off_ms,
                    "repeat": c.repeat,
                    "remain": c.remain,
                    "phase_left_ms": c.phase_left_ms,
                }
                for c in self.channels
            ],
        }
