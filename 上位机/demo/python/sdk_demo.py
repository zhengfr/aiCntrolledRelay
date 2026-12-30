#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Python 原生 SDK 示例：直接走 USB HID，不经过 HTTP，也不需要启动上位机。

运行：
    cd 电脑程序
    python demo/python/sdk_demo.py
"""
import os
import sys
import time

# 让 demo 目录也能直接 import 上位机包
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from usbrelay import RelayController, enumerate_devices  # noqa: E402


def main() -> None:
    # 1. 枚举设备（可区分 APP 运行态与 BOOT 升级态）
    for d in enumerate_devices():
        print(f"发现设备：{d.product} 序列号={d.serial} PID=0x{d.pid:04X}")

    ctl = RelayController()
    if not ctl.connect():
        raise SystemExit("未找到设备（请确认已插好 USB、继电器板供电正常）")

    info = ctl.info()
    print(f"固件 {info.firmware}  通道数 {info.channels}  运行 {info.uptime_s}s")

    # 2. 通道控制
    ctl.set_channel(1, True)          # 通道1 导通
    time.sleep(0.4)
    ctl.set_channel(1, False)         # 通道1 断开
    ctl.set_cycle(2, 300, 300, 2)     # 通道2：通 300ms / 断 300ms，循环 2 次
    time.sleep(1.4)
    ctl.stop_cycle(0)                 # 停止全部定时
    ctl.all_off()

    for ch in ctl.snapshot().channels:
        print(f"  通道{ch.channel}: {'导通' if ch.state else '断开'}"
              f"{'（定时中）' if ch.active else ''}")

    # 3. AIN 扩展接口：数字输出 + 模拟采集
    ctl.ain_set_mode(0, "dout", 0)    # AIN0 设为推挽输出
    ctl.ain_write(0, True)
    time.sleep(0.05)
    print("AIN0 输出高电平，当前电平 =", ctl.ain_read_all()[0].level)
    ctl.ain_set_mode(0, "adc", 0)     # 恢复模拟输入

    for p in ctl.ain_read_all():
        print(f"  {p.net}({p.pin}) 模式={p.mode:<5} {p.mv}mV")

    # 4. ADC 扫描与电压表统计
    for item in ctl.ain_adc(0xFF):
        print("  ADC", item["net"], item["raw"], item["mv"], "mV")
    for v in ctl.voltage_read(0xFF, samples=8):
        print(f"  电压表 {v['net']}: {v['avg_mv']}mV "
              f"({v['min_mv']}~{v['max_mv']}mV, 纹波 {v['ripple_mv']}mV)")

    # 5. 逻辑分析仪：2kHz 采 128 点
    cap = ctl.logic_capture(2000, 128)
    edges = [sum(1 for i in range(1, len(c))
                 if c[i] and not c[i - 1]) for c in cap["channels"]]
    print(f"逻辑分析仪 {cap['count']} 点 @ {cap['rate_hz']}Hz，上升沿 {edges}")

    # 6. USART2（TX=AIN2 / RX=AIN3）
    ctl.uart_config(115200)
    ctl.uart_tx(b"Hello from Python SDK")
    time.sleep(0.05)
    rx = ctl.uart_rx()
    print("串口收到:", rx if rx else "（空）")

    # 7. SPI / I2C 主机（需要外部器件才有意义）
    # ctl.spi_config(prescaler=4, cpol=0, cpha=0, cs_pin=4, cs_active=0)
    # print("SPI 回环:", ctl.spi_transfer(b"\x9F\x00\x00").hex())
    # ctl.i2c_config(0, 1, 100)
    # print("I2C 读:", ctl.i2c_transfer(0x50, 2, b"\x00", 4).hex())

    ctl.all_off()
    ctl.disconnect()
    print("完成")


if __name__ == "__main__":
    main()
