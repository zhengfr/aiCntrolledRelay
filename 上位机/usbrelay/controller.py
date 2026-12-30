"""继电器控制器：连接管理、命令封装、固件升级与状态快照。"""

from __future__ import annotations

import collections
import json
import os
import sys
import threading
import time
import zlib
from typing import Callable, Optional

from . import protocol as P
from .device import (
    DeviceError, DeviceNotFound, HidTransport, describe,
    enumerate_devices,
)

FW_MAX_SIZE = 0xD000          # 52KB，与固件 BOOT_APP_MAX_SIZE 一致


def app_dir() -> str:
    """程序根目录：源码运行为项目目录，打包成 exe 后为 exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))




class RelayController:
    """线程安全的继电器控制入口（GUI / HTTP API / CLI 共用）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._transport: Optional[HidTransport] = None
        self._info: Optional[P.DeviceInfo] = None
        self._channels: dict[int, P.ChannelInfo] = {}
        self._last_error = ""
        self._last_connect_try = 0.0
        self._serial = ""            # 多设备：按序列号锁定目标设备，空=自动选第一台
        self.events: collections.deque = collections.deque(maxlen=400)
        self.log_hook: Optional[Callable[[str, str], None]] = None
        self._started = False
        # 继电器累计寿命：设备计数只在上电周期内有效，这里做跨重启累加并持久化
        self._stats_path = os.path.join(app_dir(), "usbrelay_stats.json")
        self._lifetime = self._load_lifetime()
        self._stats_saved = 0.0

    # ---------------- 日志 ----------------

    def log(self, text: str, level: str = "info") -> None:
        entry = (time.time(), level, text)
        self.events.append(entry)
        if self.log_hook:
            try:
                self.log_hook(level, text)
            except Exception:
                pass

    # ---------------- 连接 ----------------

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._transport is not None and self._transport.is_open

    @property
    def mode(self) -> str:
        with self._lock:
            if self._transport is None:
                return "offline"
            return "app" if self._transport.pid == P.PID_APP else "boot"

    def connect(self, force: bool = False, serial: Optional[str] = None) -> bool:
        with self._lock:
            if serial is not None:
                self._serial = str(serial).strip()
            if self._transport is not None and self._transport.is_open and not force:
                return True

            self._close_locked()
            try:
                entry = self._pick_entry(P.PID_APP, 0.6)
                if entry is None:
                    # 没有 APP，可能正处于 BOOT 升级模式
                    entry = self._pick_entry(P.PID_BOOT, 0.2)
            except DeviceError as exc:
                self._last_error = str(exc)
                self._last_connect_try = time.time()
                return False

            if entry is None:
                self._last_error = (f"未找到序列号 {self._serial} 的设备"
                                    if self._serial else "未找到设备")
                self._last_connect_try = time.time()
                return False

            try:
                transport = HidTransport(entry).open(entry)
            except DeviceError as exc:
                self._last_error = str(exc)
                self._last_connect_try = time.time()
                return False

            self._transport = transport
            self._last_error = ""
            info = describe(entry)
            self.log(f"已连接 {info['product'] or P.DEVICE_NAME} "
                     f"({info['serial'] or '无序列号'}) PID=0x{info['pid']:04X}", "ok")

            if transport.pid == P.PID_APP:
                try:
                    self._refresh_info_locked()
                except DeviceError:
                    pass
            return True

    @staticmethod
    def _entry_serial(entry: dict) -> str:
        serial = entry.get("serial_number") or ""
        if isinstance(serial, bytes):
            serial = serial.decode("utf-8", "replace")
        return str(serial)

    def _pick_entry(self, pid: int, timeout_s: float) -> Optional[dict]:
        """按序列号筛选设备；未指定序列号时取第一台。"""
        deadline = time.time() + max(0.0, timeout_s)
        while True:
            entries = enumerate_devices(pid)
            if self._serial:
                entries = [e for e in entries
                           if self._entry_serial(e) == self._serial]
            if entries:
                return entries[0]
            if time.time() >= deadline:
                return None
            time.sleep(0.1)

    @property
    def last_error(self) -> str:
        return self._last_error

    def list_devices(self) -> list[dict]:
        """枚举当前在线的 APP / BOOT 设备，并标出当前连接的一台。"""
        current = self.describe_connection()
        result = []
        for entry in enumerate_devices():
            info = describe(entry)
            info["active"] = bool(
                current["connected"] and current["serial"] == info["serial"]
                and current["pid"] == info["pid"])
            result.append(info)
        return result

    def select_device(self, serial: str = "") -> bool:
        """按序列号切换目标设备；传空字符串恢复自动选择第一台。"""
        serial = str(serial).strip()
        with self._lock:
            self._close_locked()
            self._serial = serial
        return self.connect(force=True, serial=serial)

    def disconnect(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    def describe_connection(self) -> dict:
        with self._lock:
            t = self._transport
            if t is None:
                return {"connected": False, "mode": "offline",
                        "product": "", "serial": "", "pid": 0}
            return {
                "connected": t.is_open,
                "mode": "app" if t.pid == P.PID_APP else "boot",
                "product": t.product,
                "serial": t.serial,
                "pid": t.pid,
            }

    # ---------------- 底层命令 ----------------

    def _call(self, cmd: int, data: bytes = b"", timeout_s: float = 1.0,
              retry: bool = True) -> P.Frame:
        with self._lock:
            if self._transport is None or not self._transport.is_open:
                if not self.connect():
                    raise DeviceError(self._last_error or "设备未连接")

            try:
                frame = self._transport.request(cmd, data, timeout_s)
            except DeviceError:
                if not retry:
                    raise
                self.log("通信异常，尝试重新连接…", "warn")
                self._close_locked()
                if not self.connect(force=True):
                    raise
                frame = self._transport.request(cmd, data, timeout_s)

            if not frame.ok:
                detail = P.STATUS_TEXT.get(frame.status, f"状态码 {frame.status}")
                raise DeviceError(f"设备返回错误：{detail}")
            return frame

    def _refresh_info_locked(self) -> P.DeviceInfo:
        frame = self._transport.request(P.CMD_INFO, b"", 1.0)
        if not frame.ok:
            raise DeviceError("读取设备信息失败")
        self._info = P.parse_info(frame.data)
        return self._info

    # ---------------- 查询 ----------------

    def info(self) -> P.DeviceInfo:
        with self._lock:
            self.connect()
            if self.mode != "app":
                raise DeviceError("设备处于 BOOT 模式")
            return self._refresh_info_locked()

    def status(self) -> dict:
        frame = self._call(P.CMD_GET_STATUS)
        if len(frame.data) < 2:
            raise DeviceError("状态应答长度不足")
        return {"mask": frame.data[0], "active_mask": frame.data[1]}

    def get_channel(self, channel: int) -> P.ChannelInfo:
        self._check_channel(channel)
        frame = self._call(P.CMD_GET_CH, bytes([channel]))
        return P.parse_channel(frame.data)

    def ping(self) -> dict:
        frame = self._call(P.CMD_PING)
        name = frame.data[:8].decode("ascii", "replace")
        ver = list(frame.data[8:12])
        return {"name": name, "version": ver}

    # ---------------- 控制 ----------------

    @staticmethod
    def _check_channel(channel: int) -> None:
        if not (1 <= int(channel) <= P.CHANNELS):
            raise ValueError(f"通道号必须在 1~{P.CHANNELS} 之间")

    def set_channel(self, channel: int, state: bool) -> None:
        self._check_channel(channel)
        self._call(P.CMD_SET_CH, bytes([channel, 1 if state else 0]))
        self._mark_local(channel, state)
        self.log(f"CH{channel} -> {'吸合 ON' if state else '断开 OFF'}")

    def set_all(self, mask: int) -> None:
        self._call(P.CMD_SET_ALL, bytes([mask & 0xFF]))
        for ch in range(1, P.CHANNELS + 1):
            self._mark_local(ch, bool((mask >> (ch - 1)) & 1))
        self.log(f"全部通道 -> 0b{mask & 0xFF:08b}")

    def all_on(self) -> None:
        self.set_all((1 << P.CHANNELS) - 1)

    def all_off(self) -> None:
        self._call(P.CMD_ALL_OFF)
        for ch in range(1, P.CHANNELS + 1):
            c = self._channels.get(ch)
            if c:
                c.state = False
                c.active = False
        self.log("全部断开，并停止所有定时")

    def toggle(self, channel: int) -> None:
        self._check_channel(channel)
        self._call(P.CMD_TOGGLE, bytes([channel]))
        c = self._channels.get(channel)
        if c:
            c.state = not c.state
            c.active = False
        self.log(f"CH{channel} 取反")

    def set_cycle(self, channel: int, on_ms: int, off_ms: int,
                  repeat: int = 0, start_on: bool = True) -> None:
        self._check_channel(channel)
        if on_ms < 1 or on_ms > 3600000:
            raise ValueError("导通时间必须在 1~3600000 ms")
        if off_ms < 0 or off_ms > 3600000:
            raise ValueError("断开时间必须在 0~3600000 ms")
        if repeat < 0 or repeat > 65535:
            raise ValueError("循环次数必须在 0~65535（0=无限）")
        data = P.pack_cycle(channel, start_on, on_ms, off_ms, repeat)
        self._call(P.CMD_SET_CYCLE, data)
        c = self._channels.get(channel)
        if c:
            c.on_ms, c.off_ms = on_ms, off_ms
            c.repeat, c.remain = repeat, repeat
            c.active, c.phase, c.state = True, start_on, start_on
        self.log(f"CH{channel} 定时启动：导通 {on_ms}ms / 断开 {off_ms}ms / "
                 f"次数 {'∞' if repeat == 0 else repeat}")

    def stop_cycle(self, channel: int = 0) -> None:
        if channel != 0:
            self._check_channel(channel)
        self._call(P.CMD_STOP_CYCLE, bytes([channel]))
        targets = range(1, P.CHANNELS + 1) if channel == 0 else (channel,)
        for ch in targets:
            c = self._channels.get(ch)
            if c:
                c.active = False
        self.log("停止定时：" + ("全部通道" if channel == 0 else f"CH{channel}"))

    def _mark_local(self, channel: int, state: bool) -> None:
        c = self._channels.get(channel)
        if c:
            c.state = state
            c.active = False

    # ---------------- AIN 扩展接口 ----------------

    @staticmethod
    def _check_ain_pin(pin: int) -> None:
        if not (0 <= int(pin) < P.AIN_COUNT):
            raise ValueError(f"AIN 引脚号必须在 0~{P.AIN_COUNT - 1}")

    def ain_info(self) -> P.AinInfo:
        frame = self._call(P.CMD_AIN_INFO)
        return P.parse_ain_info(frame.data)

    def ain_read_all(self) -> list[P.AinPin]:
        frame = self._call(P.CMD_AIN_READ_ALL)
        return P.parse_ain_all(frame.data)

    def ain_set_mode(self, pin: int, mode: str, arg: int = 0) -> None:
        self._check_ain_pin(pin)
        if mode not in ("adc", "din", "dout"):
            raise ValueError("模式只能是 adc / din / dout；"
                             "SPI/I2C/UART 请使用对应总线配置接口")
        data = bytes([pin, P.AIN_MODE_CODE[mode], int(arg) & 0xFF])
        self._call(P.CMD_AIN_SET_MODE, data)
        self.log(f"AIN{pin} -> {mode.upper()}（arg={arg}）")

    def ain_write(self, pin: int, value: bool) -> None:
        self._check_ain_pin(pin)
        self._call(P.CMD_AIN_WRITE, bytes([pin, 1 if value else 0]))
        self.log(f"AIN{pin} 输出 -> {'高' if value else '低'}")

    def ain_adc(self, mask: int = 0xFF) -> list[dict]:
        frame = self._call(P.CMD_AIN_ADC, bytes([mask & 0xFF]))
        if len(frame.data) < 17:
            raise DeviceError("AIN_ADC 应答长度不足")
        vref = self.ain_info().vref_mv
        result = []
        for i in range(P.AIN_COUNT):
            raw = P.u16(frame.data, 1 + i * 2)
            result.append({"index": i, "raw": raw,
                           "mv": (raw * vref) // 4095})
        return result

    def adc_config(self, vref_mv: int = 3300, sample: int = 7) -> None:
        if not (1000 <= int(vref_mv) <= 5000):
            raise ValueError("参考电压必须在 1000~5000 mV")
        if not (0 <= int(sample) <= 7):
            raise ValueError("采样时间码必须在 0~7")
        self._call(P.CMD_ADC_CFG,
                   int(vref_mv).to_bytes(2, "little") + bytes([sample]))
        self.log(f"ADC 配置：Vref={vref_mv}mV 采样码={sample}")

    def spi_config(self, prescaler: int = 4, cpol: int = 0, cpha: int = 0,
                   cs_pin: int = 4, cs_active: int = 0) -> None:
        prescaler = int(prescaler)
        if not (0 <= prescaler <= 7):
            raise ValueError("SPI 分频码必须在 0~7（/2 ~ /256）")
        if int(cs_pin) == -1:
            cs_pin = 0xFF
        if not (int(cs_pin) == 0xFF or 0 <= int(cs_pin) <= 4):
            raise ValueError("SPI 片选只能是 AIN0~AIN4 或 -1（不使用）")
        data = bytes([prescaler, 1 if cpol else 0, 1 if cpha else 0,
                      int(cs_pin), 1 if cs_active else 0])
        self._call(P.CMD_SPI_CFG, data)
        self.log(f"SPI1 主机：48MHz/{2 << int(prescaler)} CPOL={cpol} "
                 f"CPHA={cpha} CS={'无' if cs_pin == 0xFF else 'AIN' + str(cs_pin)}")

    def spi_transfer(self, data: bytes) -> bytes:
        data = bytes(data)
        if not (1 <= len(data) <= P.MAX_DATA):
            raise ValueError(f"SPI 数据长度必须为 1~{P.MAX_DATA}")
        frame = self._call(P.CMD_SPI_XFER, data)
        return frame.data

    def i2c_config(self, scl_pin: int = 0, sda_pin: int = 1,
                   speed_khz: int = 100) -> None:
        self._check_ain_pin(scl_pin)
        self._check_ain_pin(sda_pin)
        if scl_pin == sda_pin:
            raise ValueError("SCL 与 SDA 不能是同一个引脚")
        if not (10 <= int(speed_khz) <= 400):
            raise ValueError("I2C 速率必须在 10~400 kHz")
        self._call(P.CMD_I2C_CFG,
                   bytes([scl_pin, sda_pin]) + int(speed_khz).to_bytes(2, "little"))
        self.log(f"软件 I2C：SCL=AIN{scl_pin} SDA=AIN{sda_pin} {speed_khz}kHz")

    def i2c_transfer(self, addr: int, op: int = 0, write: bytes = b"",
                     read_len: int = 0) -> bytes:
        if not (0 <= int(addr) <= 0x7F):
            raise ValueError("I2C 地址必须为 7 位（0~0x7F）")
        if op not in (0, 1, 2):
            raise ValueError("I2C 操作必须是 0=写 / 1=读 / 2=写后读")
        write = bytes(write)
        if len(write) > 52:
            raise ValueError("I2C 写数据过长（≤52 字节）")
        if not (0 <= int(read_len) <= P.MAX_DATA):
            raise ValueError(f"I2C 读长度必须为 0~{P.MAX_DATA}")
        frame = self._call(P.CMD_I2C_XFER,
                           P.pack_i2c_xfer(addr, op, write, read_len))
        return frame.data

    def uart_config(self, baud: int = 115200) -> None:
        if not (1200 <= int(baud) <= 3000000):
            raise ValueError("波特率必须在 1200~3000000")
        self._call(P.CMD_UART_CFG, int(baud).to_bytes(4, "little"))
        self.log(f"USART2：TX=AIN2(PA2) RX=AIN3(PA3) {baud} 8N1")

    def uart_tx(self, data: bytes) -> None:
        data = bytes(data)
        if not (1 <= len(data) <= P.MAX_DATA):
            raise ValueError(f"UART 发送长度必须为 1~{P.MAX_DATA}")
        self._call(P.CMD_UART_TX, data)

    def uart_rx(self, max_len: int = P.MAX_DATA) -> bytes:
        max_len = max(1, min(int(max_len), P.MAX_DATA))
        frame = self._call(P.CMD_UART_RX, bytes([max_len]))
        if not frame.data:
            return b""
        count = min(frame.data[0], len(frame.data) - 1)
        return frame.data[1:1 + count]

    # ---------------- SPI 从机 ----------------

    def spi_slave_config(self, cpol: int = 0, cpha: int = 0,
                         nss_pin: int = -1, nss_active: int = 0) -> None:
        if int(nss_pin) == -1:
            nss_pin = 0xFF
        if not (int(nss_pin) == 0xFF or 0 <= int(nss_pin) <= 4):
            raise ValueError("SPI 从机片选只能是 AIN0~AIN4 或 -1（不检测）")
        data = bytes([1 if cpol else 0, 1 if cpha else 0,
                      int(nss_pin), 1 if nss_active else 0])
        self._call(P.CMD_SPI_SLAVE_CFG, data)
        self.log("SPI1 从机：SCK=AIN5 MISO=AIN6 MOSI=AIN7 "
                 f"CPOL={cpol} CPHA={cpha} "
                 f"NSS={'无' if nss_pin == 0xFF else 'AIN' + str(nss_pin)}")

    def spi_slave_load_tx(self, data: bytes) -> None:
        data = bytes(data)
        if not (1 <= len(data) <= 64):
            raise ValueError("SPI 从机预装数据长度必须为 1~64")
        self._call(P.CMD_SPI_SLAVE_DATA, bytes([0]) + data)
        self.log(f"SPI 从机预装 TX {len(data)} 字节：{data.hex()}")

    def spi_slave_read_rx(self, max_len: int = 56) -> bytes:
        max_len = max(1, min(int(max_len), P.MAX_DATA - 1))
        frame = self._call(P.CMD_SPI_SLAVE_DATA, bytes([1]))
        if not frame.data:
            return b""
        count = min(frame.data[0], len(frame.data) - 1, max_len)
        return frame.data[1:1 + count]

    def spi_slave_status(self) -> dict:
        frame = self._call(P.CMD_SPI_SLAVE_DATA, bytes([2]))
        if len(frame.data) < 5:
            raise DeviceError("SPI 从机状态应答长度不足")
        return {"overflow": bool(frame.data[0] & 1),
                "rx_len": frame.data[1], "tx_len": frame.data[2],
                "tx_index": frame.data[3], "frames": frame.data[4]}

    # ---------------- 软件 I2C 从机 ----------------

    def i2c_slave_config(self, scl_pin: int = 0, sda_pin: int = 1,
                         addr: int = 0x20) -> None:
        self._check_ain_pin(scl_pin)
        self._check_ain_pin(sda_pin)
        if scl_pin == sda_pin:
            raise ValueError("SCL 与 SDA 不能是同一个引脚")
        if not (0 <= int(addr) <= 0x7F):
            raise ValueError("I2C 从机地址必须为 7 位（0~0x7F）")
        self._call(P.CMD_I2C_SLAVE_CFG,
                   bytes([scl_pin, sda_pin, int(addr)]))
        self.log(f"软件 I2C 从机：SCL=AIN{scl_pin} SDA=AIN{sda_pin} "
                 f"地址 0x{int(addr):02X}")

    def i2c_slave_load_tx(self, data: bytes) -> None:
        data = bytes(data)
        if not (1 <= len(data) <= 64):
            raise ValueError("I2C 从机预装数据长度必须为 1~64")
        self._call(P.CMD_I2C_SLAVE_DATA, bytes([0]) + data)
        self.log(f"I2C 从机预装 TX {len(data)} 字节：{data.hex()}")

    def i2c_slave_read_rx(self, max_len: int = 56) -> bytes:
        max_len = max(1, min(int(max_len), P.MAX_DATA - 1))
        frame = self._call(P.CMD_I2C_SLAVE_DATA, bytes([1]))
        if not frame.data:
            return b""
        count = min(frame.data[0], len(frame.data) - 1, max_len)
        return frame.data[1:1 + count]

    def i2c_slave_status(self) -> dict:
        frame = self._call(P.CMD_I2C_SLAVE_DATA, bytes([2]))
        if len(frame.data) < 5:
            raise DeviceError("I2C 从机状态应答长度不足")
        states = ("idle", "addr", "rx", "ack", "tx", "ackin")
        code = frame.data[0]
        return {"state": states[code] if code < len(states) else str(code),
                "rx_len": frame.data[1], "tx_len": frame.data[2],
                "tx_index": frame.data[3], "frames": frame.data[4]}

    # ---------------- 逻辑分析仪 ----------------

    def logic_config(self, rate_hz: int = 1000, length: int = 1024) -> None:
        rate_hz = int(rate_hz)
        length = int(length)
        if not (1 <= rate_hz <= 1000000):
            raise ValueError("采样率必须在 1~1000000 Hz")
        if not (16 <= length <= P.LA_MAX_LEN):
            raise ValueError(f"采样点数必须在 16~{P.LA_MAX_LEN}")
        self._call(P.CMD_LA_CFG,
                   rate_hz.to_bytes(4, "little") + length.to_bytes(2, "little"))
        self.log(f"逻辑分析仪配置：{rate_hz}Hz × {length} 点")

    def logic_status(self) -> P.LogicStatus:
        return P.parse_la_status(self._call(P.CMD_LA_STATUS).data)

    def logic_read(self, offset: int = 0, count: int = P.LA_READ_CHUNK) -> bytes:
        count = max(1, min(int(count), P.LA_READ_CHUNK))
        data = int(offset).to_bytes(2, "little") + bytes([count])
        frame = self._call(P.CMD_LA_READ, data)
        if len(frame.data) < 3:
            raise DeviceError("LA_READ 应答长度不足")
        got = frame.data[2]
        return frame.data[3:3 + got]

    def logic_start(self) -> P.LogicStatus:
        self._call(P.CMD_LA_START, timeout_s=2.0)
        return self.logic_status()

    def logic_stop(self) -> None:
        self._call(P.CMD_LA_STOP)
        self.log("逻辑分析仪已停止")

    def logic_capture(self, rate_hz: int = 1000, length: int = 1024,
                      timeout_s: float = 30.0) -> dict:
        """配置 -> 启动 -> 轮询到完成 -> 取回全部采样点。"""
        self.logic_config(rate_hz, length)
        self.logic_start()

        deadline = time.time() + max(timeout_s, length / max(rate_hz, 1) + 5.0)
        status = self.logic_status()
        while status.state == "running" and time.time() < deadline:
            time.sleep(0.05)
            status = self.logic_status()

        if status.state == "running":
            self.logic_stop()
            raise DeviceError("逻辑分析仪采集超时")

        samples = bytearray()
        while len(samples) < status.count:
            chunk = self.logic_read(len(samples), P.LA_READ_CHUNK)
            if not chunk:
                break
            samples.extend(chunk)

        data = bytes(samples[:status.count])
        return {
            "rate_hz": status.rate_hz,
            "length": status.length,
            "count": len(data),
            "samples": data,
            "channels": P.samples_to_channels(data),
        }

    # ---------------- 电压表 ----------------

    def voltage_read(self, mask: int = 0xFF, samples: int = 8) -> list[dict]:
        if not (1 <= int(samples) <= 32):
            raise ValueError("采样次数必须在 1~32")
        data = bytes([mask & 0xFF, int(samples)])
        frame = self._call(P.CMD_VOLT_READ, data, timeout_s=2.0)
        vref = self.ain_info().vref_mv
        return [s.as_dict() for s in P.parse_volt(frame.data, vref)]

    # ---------------- 频率计 / 计数器 / PWM / 通断（v1.3） ----------------

    def counter_config(self, pin: int, mode: str = "freq",
                       gate_ms: int = 1000) -> None:
        self._check_ain_pin(pin)
        if mode not in P.COUNTER_MODES:
            raise ValueError("计数模式只能是 stop / freq / count")
        if not (10 <= int(gate_ms) <= 10000):
            raise ValueError("闸门时间必须在 10~10000 ms")
        data = bytes([pin, P.COUNTER_MODES.index(mode)]) + \
            int(gate_ms).to_bytes(2, "little")
        self._call(P.CMD_COUNTER_CFG, data)
        self.log(f"AIN{pin} 计数模式 -> {mode}（gate={gate_ms}ms）")

    def counter_read(self, pin: int) -> dict:
        self._check_ain_pin(pin)
        frame = self._call(P.CMD_COUNTER_READ, bytes([pin]))
        if len(frame.data) < 17:
            raise DeviceError("COUNTER_READ 应答长度不足")
        d = frame.data
        code = d[1]
        return {
            "pin": d[0],
            "mode": P.COUNTER_MODES[code] if code < len(P.COUNTER_MODES) else str(code),
            "gate_ms": P.u16(d, 2),
            "freq_hz": P.u32(d, 4),
            "gate_count": P.u32(d, 8),
            "total": P.u32(d, 12),
            "done": d[16],
        }

    def pwm_config(self, pin: int, freq_hz: int = 100, duty: int = 50,
                   enable: bool = True) -> None:
        self._check_ain_pin(pin)
        if not (1 <= int(freq_hz) <= 500):
            raise ValueError("软件 PWM 频率必须在 1~500 Hz")
        if not (0 <= int(duty) <= 100):
            raise ValueError("占空比必须在 0~100")
        data = bytes([pin, 1 if enable else 0]) + \
            int(freq_hz).to_bytes(2, "little") + bytes([int(duty)])
        self._call(P.CMD_PWM_CFG, data)
        self.log(f"AIN{pin} PWM {'启动' if enable else '停止'}："
                 f"{freq_hz}Hz 占空比 {duty}%")

    def continuity_test(self, pin: int) -> dict:
        self._check_ain_pin(pin)
        frame = self._call(P.CMD_CONT_TEST, bytes([pin]))
        if len(frame.data) < 3:
            raise DeviceError("CONT_TEST 应答长度不足")
        return {"pin": frame.data[0], "closed": bool(frame.data[1]),
                "level": frame.data[2]}

    # ---------------- 继电器动作统计（v1.3） ----------------

    def relay_stats(self) -> dict:
        frame = self._call(P.CMD_RELAY_STATS)
        need = P.CHANNELS * 4 + 4
        if len(frame.data) < need:
            raise DeviceError("RELAY_STATS 应答长度不足")
        return {"counts": [P.u32(frame.data, i * 4) for i in range(P.CHANNELS)],
                "uptime_s": P.u32(frame.data, P.CHANNELS * 4)}

    def _load_lifetime(self) -> dict:
        try:
            with open(self._stats_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data.get("total"), list) and len(data["total"]) == P.CHANNELS:
                return data
        except (OSError, ValueError):
            pass
        return {"total": [0] * P.CHANNELS, "prev": [0] * P.CHANNELS,
                "uptime_s": 0}

    def _save_lifetime(self) -> None:
        try:
            with open(self._stats_path, "w", encoding="utf-8") as f:
                json.dump(self._lifetime, f)
            self._stats_saved = time.time()
        except OSError:
            pass

    def lifetime_stats(self) -> dict:
        """设备本次上电计数 + 上位机持久化的历史累计（跨重启）。"""
        dev = self.relay_stats()
        with self._lock:
            st = self._lifetime
            prev = st.get("prev", [0] * P.CHANNELS)
            rebooted = (dev["uptime_s"] < st.get("uptime_s", 0)) or any(
                cur < old for cur, old in zip(dev["counts"], prev))
            if rebooted:
                st["total"] = [t + old for t, old in zip(st["total"], prev)]
                prev = [0] * P.CHANNELS
            lifetime = [t + cur for t, cur in zip(st["total"], dev["counts"])]
            changed = (dev["counts"] != prev) or rebooted
            st["prev"] = list(dev["counts"])
            st["uptime_s"] = dev["uptime_s"]
            if changed and (time.time() - self._stats_saved > 5.0):
                self._save_lifetime()
            return {"device": dev, "lifetime": {"counts": lifetime}}

    # ---------------- 固件升级 ----------------

    def enter_boot(self) -> None:
        self._call(P.CMD_ENTER_BOOT, timeout_s=1.0)
        self.log("已请求进入 BOOT 升级模式", "warn")
        with self._lock:
            self._close_locked()

    def update_firmware(self, image: bytes | str,
                        progress: Optional[Callable[[int, int], None]] = None) -> dict:
        """在线升级：APP -> BOOT -> 分包写入 -> 校验 -> 重启回 APP。"""
        if isinstance(image, str):
            with open(image, "rb") as f:
                image = f.read()
        image = bytes(image)

        size = len(image)
        if size == 0 or size > FW_MAX_SIZE:
            raise ValueError(f"固件大小非法：{size} 字节（上限 {FW_MAX_SIZE}）")

        crc = zlib.crc32(image) & 0xFFFFFFFF
        self.log(f"开始升级：{size} 字节 CRC32=0x{crc:08X}")

        # 1) 让 APP 进入 BOOT
        try:
            if self.connected and self.mode == "app":
                self.enter_boot()
        except DeviceError:
            pass

        with self._lock:
            self._close_locked()

        # 2) 等待 BOOT 设备
        boot_entry = self._pick_entry(P.PID_BOOT, 6.0)
        if boot_entry is None:
            raise DeviceError("未等到 BOOT 设备（PID 0x5761）")

        boot = None
        for _ in range(10):
            try:
                boot = HidTransport(boot_entry).open(boot_entry)
                break
            except DeviceError:
                time.sleep(0.15)
                candidate = self._pick_entry(P.PID_BOOT, 0.15)
                if candidate is not None:
                    boot_entry = candidate
        if boot is None:
            raise DeviceError("无法打开 BOOT 设备")

        try:
            self.log("BOOT 已连接，开始写入", "warn")
            boot.request(P.CMD_FW_BEGIN,
                         size.to_bytes(4, "little") + crc.to_bytes(4, "little"),
                         timeout_s=5.0)
            if progress:
                progress(0, size)

            total = (size + P.FW_CHUNK - 1) // P.FW_CHUNK
            for seq in range(total):
                chunk = image[seq * P.FW_CHUNK:(seq + 1) * P.FW_CHUNK]
                frame = boot.request(P.CMD_FW_DATA,
                                     bytes([seq & 0xFF]) + chunk,
                                     timeout_s=2.0)
                if not frame.ok:
                    raise DeviceError(
                        f"写入第 {seq} 包失败："
                        f"{P.STATUS_TEXT.get(frame.status, frame.status)}")
                if progress and (seq % 8 == 0 or seq + 1 == total):
                    progress(min(size, (seq + 1) * P.FW_CHUNK), size)

            frame = boot.request(P.CMD_FW_END, b"", timeout_s=6.0)
            if not frame.ok:
                raise DeviceError(
                    "结束升级失败："
                    f"{P.STATUS_TEXT.get(frame.status, frame.status)}")
        finally:
            try:
                boot.close()
            except Exception:
                pass

        self.log("升级完成，等待设备重启…", "ok")

        # 3) 等待 APP 重新枚举
        entry = self._pick_entry(P.PID_APP, 8.0)
        if entry is None:
            raise DeviceError("升级已写入，但设备未重新枚举，请重新插拔 USB")

        with self._lock:
            self._close_locked()
            self._transport = HidTransport(entry).open(entry)
            self._refresh_info_locked()

        info = self._info
        self.log(f"设备已回到 APP，固件版本 {info.firmware}", "ok")
        return {"size": size, "crc32": f"{crc:08X}",
                "firmware": info.firmware if info else ""}

    # ---------------- 快照 ----------------

    def snapshot(self, refresh: bool = True) -> P.Snapshot:
        with self._lock:
            if not self.connected:
                if refresh and time.time() - self._last_connect_try > 1.0:
                    self.connect()
            t = self._transport
            if t is None or not t.is_open:
                return P.Snapshot(connected=False, mode="offline",
                                  error=self._last_error or "设备未连接")

            snap = P.Snapshot(connected=True,
                              mode="app" if t.pid == P.PID_APP else "boot",
                              product=t.product, serial=t.serial, path=t.path)

            if snap.mode != "app" or not refresh:
                snap.info = self._info
                snap.channels = [self._channels.get(ch, P.ChannelInfo(ch))
                                 for ch in range(1, P.CHANNELS + 1)]
                return snap

            try:
                self._info = self._refresh_info_locked()
                snap.info = self._info
                for ch in range(1, P.CHANNELS + 1):
                    frame = t.request(P.CMD_GET_CH, bytes([ch]), 0.4)
                    if frame.ok and len(frame.data) >= 20:
                        self._channels[ch] = P.parse_channel(frame.data)
                snap.channels = [self._channels.get(ch, P.ChannelInfo(ch))
                                 for ch in range(1, P.CHANNELS + 1)]
                snap.error = ""
            except DeviceError as exc:
                snap.error = str(exc)
                self._last_error = str(exc)
                self._close_locked()

            return snap
