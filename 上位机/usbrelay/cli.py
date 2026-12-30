"""命令行入口：python -m usbrelay <命令>。"""

from __future__ import annotations

import argparse
import json
import sys

from . import protocol as P
from .controller import RelayController
from .device import DeviceError, enumerate_devices, describe


def _controller() -> RelayController:
    c = RelayController()
    if not c.connect():
        raise SystemExit("未找到设备：请确认 USB 已连接（VID:PID 0483:5760）")
    return c


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_list(_args) -> int:
    devices = enumerate_devices()
    if not devices:
        print("未发现设备（VID:PID 0483:5760/5761）")
        return 1
    _print([describe(d) for d in devices])
    return 0


def cmd_info(_args) -> int:
    c = _controller()
    _print({"connection": c.describe_connection(), "info": c.info().as_dict()})
    return 0


def cmd_status(_args) -> int:
    c = _controller()
    snap = c.snapshot()
    _print(snap.as_dict())
    return 0


def cmd_on(args) -> int:
    c = _controller()
    c.set_channel(args.channel, True)
    _print({"ok": True, "channel": args.channel, "state": True})
    return 0


def cmd_off(args) -> int:
    c = _controller()
    c.set_channel(args.channel, False)
    _print({"ok": True, "channel": args.channel, "state": False})
    return 0


def cmd_toggle(args) -> int:
    c = _controller()
    c.toggle(args.channel)
    _print({"ok": True, "channel": args.channel, "toggled": True})
    return 0


def cmd_all_on(_args) -> int:
    c = _controller()
    c.all_on()
    _print({"ok": True, "mask": (1 << P.CHANNELS) - 1})
    return 0


def cmd_all_off(_args) -> int:
    c = _controller()
    c.all_off()
    _print({"ok": True, "mask": 0x00})
    return 0


def cmd_cycle(args) -> int:
    c = _controller()
    c.set_cycle(args.channel, args.on, args.off,
                repeat=args.repeat, start_on=not args.start_off)
    _print({"ok": True, "channel": args.channel,
            "on_ms": args.on, "off_ms": args.off,
            "repeat": args.repeat})
    return 0


def cmd_stop(args) -> int:
    c = _controller()
    c.stop_cycle(0 if args.all else args.channel)
    _print({"ok": True, "stopped": "all" if args.all else args.channel})
    return 0


def cmd_ain(args) -> int:
    c = _controller()
    if args.mode is not None:
        if args.pin is None:
            print("错误：--mode 需要指定 AIN 引脚号 0~7", file=sys.stderr)
            return 2
        c.ain_set_mode(args.pin, args.mode, args.arg)
        _print({"ok": True, "pin": args.pin, "mode": args.mode})
        return 0
    if args.write is not None:
        if args.pin is None:
            print("错误：--write 需要指定 AIN 引脚号 0~7", file=sys.stderr)
            return 2
        c.ain_write(args.pin, bool(args.write))
        _print({"ok": True, "pin": args.pin, "value": args.write})
        return 0
    _print({"ok": True, "info": c.ain_info().as_dict(),
            "pins": [p.as_dict() for p in c.ain_read_all()]})
    return 0


def cmd_spi(args) -> int:
    c = _controller()
    c.spi_config(args.prescaler, args.cpol, args.cpha, args.cs, 0)
    tx = bytes.fromhex(args.data.replace(" ", ""))
    rx = c.spi_transfer(tx)
    _print({"ok": True, "tx": tx.hex(), "rx": rx.hex(),
            "rx_bytes": list(rx)})
    return 0


def cmd_i2c(args) -> int:
    c = _controller()
    c.i2c_config(args.scl, args.sda, args.speed)
    wr = bytes.fromhex(args.write.replace(" ", "")) if args.write else b""
    rx = c.i2c_transfer(int(args.addr, 0), args.op, wr, args.read_len)
    _print({"ok": True, "addr": args.addr, "op": args.op,
            "write": wr.hex(), "rx": rx.hex(), "rx_bytes": list(rx)})
    return 0


def cmd_uart(args) -> int:
    c = _controller()
    c.uart_config(args.baud)
    if args.read:
        rx = c.uart_rx(args.max)
        _print({"ok": True, "rx": rx.hex(), "text": rx.decode("utf-8", "replace")})
        return 0
    data = (bytes.fromhex(args.data.replace(" ", "")) if args.data
            else (args.send or "").encode("utf-8"))
    c.uart_tx(data)
    _print({"ok": True, "sent": data.hex(), "length": len(data)})
    return 0


def cmd_volt(args) -> int:
    c = _controller()
    _print({"ok": True, "mask": args.mask, "samples": args.samples,
            "values": c.voltage_read(args.mask, args.samples)})
    return 0


def cmd_logic(args) -> int:
    c = _controller()
    result = c.logic_capture(args.rate, args.length)
    edges = [sum(1 for i in range(1, len(ch)) if ch[i] and not ch[i - 1])
             for ch in result["channels"]]
    _print({"ok": True, "rate_hz": result["rate_hz"],
            "count": result["count"], "length": result["length"],
            "samples": result["samples"].hex(), "rising_edges": edges})
    return 0


def cmd_decode(args) -> int:
    """离线协议解码，不需要连接硬件。"""
    from .protocol_decode import decode, format_frames
    result = decode(args.data, frame=args.frame,
                    delimiter=args.delimiter, length=args.length)
    if args.text:
        print(format_frames(result))
    else:
        _print(result)
    return 0 if result.get("ok") else 1


def cmd_lifetest(args) -> int:
    from .lifetest import LifeTestRunner

    c = _controller()
    runner = LifeTestRunner(c, channel=args.channel, cycles=args.cycles,
                            on_ms=args.on, off_ms=args.off,
                            verify_pin=args.verify_pin)
    last = [0]

    def progress(info):
        if info["cycle"] - last[0] >= max(1, args.cycles // 20) or info["cycle"] == 1:
            last[0] = info["cycle"]
            print(f"\r进度 {info['cycle']}/{info['cycles']} "
                  f"误动作 {info['misses']} 连续 {info['consecutive']}",
                  end="", file=sys.stderr)

    result = runner.run(progress_cb=progress)
    print("", file=sys.stderr)
    if args.report:
        from .lifetest import lifetest_html
        from .report import save_html
        try:
            dev = c.info().as_dict()
        except Exception:
            dev = None
        save_html(args.report, lifetest_html(result, dev))
    _print(result)
    return 0 if result["ok"] else 1


def cmd_fw(args) -> int:
    c = RelayController()
    c.log_hook = lambda level, text: print(f"[{level}] {text}", file=sys.stderr)
    if not c.connect():
        raise DeviceError("未找到设备：请确认 USB 已连接（VID:PID 0483:5760）")
    def progress(done, total):
        pct = 0 if total == 0 else int(done * 100 / total)
        print(f"\r升级进度 {pct:3d}%  ({done}/{total})", end="", file=sys.stderr)

    result = c.update_firmware(args.file, progress)
    print("", file=sys.stderr)
    _print({"ok": True, **result})
    return 0


def cmd_gui(_args) -> int:
    from .gui import run
    run()
    return 0


def cmd_serve(args) -> int:
    from .api_server import ApiServer
    server = ApiServer(RelayController(), host=args.host, port=args.port)
    server.start()
    print(f"API 已启动：http://{args.host}:{args.port}/docs")
    try:
        while True:
            import time
            time.sleep(1)
    except KeyboardInterrupt:
        server.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="usbrelay",
        description="多路 AI 控制继电器（USB HID 免驱）命令行工具",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="列出 HID 设备").set_defaults(func=cmd_list)
    sub.add_parser("info", help="读取设备信息").set_defaults(func=cmd_info)
    sub.add_parser("status", help="读取全部通道状态").set_defaults(func=cmd_status)

    for name, func, text in (("on", cmd_on, "导通指定通道"),
                             ("off", cmd_off, "断开指定通道"),
                             ("toggle", cmd_toggle, "取反指定通道")):
        s = sub.add_parser(name, help=text)
        s.add_argument("channel", type=int, choices=range(1, P.CHANNELS + 1))
        s.set_defaults(func=func)

    sub.add_parser("all-on", help="全部导通").set_defaults(func=cmd_all_on)
    sub.add_parser("all-off", help="全部断开").set_defaults(func=cmd_all_off)

    s = sub.add_parser("cycle", help="设置导通/断开时间循环")
    s.add_argument("channel", type=int, choices=range(1, P.CHANNELS + 1))
    s.add_argument("--on", type=int, required=True, help="导通时间 ms（1~3600000）")
    s.add_argument("--off", type=int, required=True, help="断开时间 ms（0~3600000）")
    s.add_argument("--repeat", type=int, default=0, help="循环次数，0=无限（默认）")
    s.add_argument("--start-off", action="store_true", help="从断开相位开始")
    s.set_defaults(func=cmd_cycle)

    s = sub.add_parser("stop", help="停止定时（保持当前状态）")
    s.add_argument("channel", nargs="?", type=int, default=1,
                   choices=range(1, P.CHANNELS + 1))
    s.add_argument("--all", action="store_true", help="停止所有通道的定时")
    s.set_defaults(func=cmd_stop)

    s = sub.add_parser("ain", help="AIN 扩展接口：读状态/设模式/写输出")
    s.add_argument("pin", nargs="?", type=int, choices=range(0, P.AIN_COUNT),
                   help="AIN 引脚号 0~7")
    s.add_argument("--mode", choices=["adc", "din", "dout"], help="设置引脚模式")
    s.add_argument("--arg", type=int, default=1,
                   help="DIN 上下拉 0/1/2；ADC 采样码 0~7；DOUT 初始电平")
    s.add_argument("--write", type=int, choices=[0, 1], help="数字输出电平")
    s.set_defaults(func=cmd_ain)

    s = sub.add_parser("spi", help="SPI1 主机收发（十六进制）")
    s.add_argument("--data", required=True, help="发送数据，如 9F000000")
    s.add_argument("--prescaler", type=int, default=4, choices=range(0, 8),
                   help="分频码 0=/2 … 7=/256")
    s.add_argument("--cpol", type=int, default=0, choices=[0, 1])
    s.add_argument("--cpha", type=int, default=0, choices=[0, 1])
    s.add_argument("--cs", type=int, default=4, help="片选 AIN0~4，-1=不使用")
    s.set_defaults(func=cmd_spi)

    s = sub.add_parser("i2c", help="软件 I2C 读写")
    s.add_argument("--addr", required=True, help="7 位地址，如 0x50")
    s.add_argument("--op", type=int, default=0, choices=[0, 1, 2],
                   help="0=写 1=读 2=写后读")
    s.add_argument("--write", default="", help="写数据十六进制")
    s.add_argument("--read-len", dest="read_len", type=int, default=0)
    s.add_argument("--scl", type=int, default=0)
    s.add_argument("--sda", type=int, default=1)
    s.add_argument("--speed", type=int, default=100, help="kHz")
    s.set_defaults(func=cmd_i2c)

    s = sub.add_parser("uart", help="USART2 发送/接收")
    s.add_argument("--baud", type=int, default=115200)
    s.add_argument("--send", help="发送文本")
    s.add_argument("--data", help="发送十六进制")
    s.add_argument("--read", action="store_true", help="读取接收缓冲")
    s.add_argument("--max", type=int, default=56)
    s.set_defaults(func=cmd_uart)

    s = sub.add_parser("volt", help="电压表：MIN/MAX/AVG（mV）")
    s.add_argument("--mask", type=lambda v: int(v, 0), default=0xFF)
    s.add_argument("--samples", type=int, default=8, help="每脚采样次数 1~32")
    s.set_defaults(func=cmd_volt)

    s = sub.add_parser("logic", help="逻辑分析仪：采集 AIN0~AIN7 波形")
    s.add_argument("--rate", type=int, default=1000, help="采样率 Hz（1~1M）")
    s.add_argument("--length", type=int, default=1024, help="采样点数（16~1024）")
    s.set_defaults(func=cmd_logic)

    s = sub.add_parser("fw", help="在线升级固件")
    s.add_argument("file", help="app.bin / firmware.bin 路径")
    s.set_defaults(func=cmd_fw)

    s = sub.add_parser("decode", help="离线解码 UART / Modbus RTU 数据")
    s.add_argument("data", help="十六进制数据，如 '01 03 02 12 34 B5 33'")
    s.add_argument("--frame", default="modbus",
                   choices=["modbus", "auto", "line", "raw", "fixed"])
    s.add_argument("--delimiter", default="\n")
    s.add_argument("--length", type=int, default=0, help="fixed 模式的帧长")
    s.add_argument("--text", action="store_true", help="输出易读文本而非 JSON")
    s.set_defaults(func=cmd_decode)

    s = sub.add_parser("lifetest", help="触点寿命测试（IEC 61810-2）")
    s.add_argument("channel", type=int, choices=range(1, P.CHANNELS + 1))
    s.add_argument("--cycles", type=int, default=100, help="循环次数")
    s.add_argument("--on", type=int, default=100, help="吸合时间 ms")
    s.add_argument("--off", type=int, default=100, help="断开时间 ms")
    s.add_argument("--verify-pin", dest="verify_pin", type=int, default=-1,
                   help="反馈 AIN 引脚 0~7，-1=不接反馈")
    s.add_argument("--report", help="输出 HTML 报告路径")
    s.set_defaults(func=cmd_lifetest)

    sub.add_parser("gui", help="启动图形界面").set_defaults(func=cmd_gui)

    s = sub.add_parser("serve", help="只启动 HTTP API 服务")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(func=cmd_serve)

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (DeviceError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
