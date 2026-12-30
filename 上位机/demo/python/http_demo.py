#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Python（仅标准库）通过 HTTP API 使用设备。

先启动上位机（二选一）：
    python app.py                 # 图形界面 + HTTP API
    python -m usbrelay serve      # 只启动 HTTP API

运行本示例：
    python http_demo.py                       # 默认 http://127.0.0.1:8765
    python http_demo.py http://127.0.0.1:8765
"""
import json
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765").rstrip("/")


def call(method: str, path: str, payload=None) -> dict:
    """调用一次 API，返回解析后的 JSON；失败抛出 RuntimeError。"""
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=body, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")
        raise RuntimeError(f"{method} {path} -> {exc.code} {detail}") from None


def main() -> None:
    # 1. 健康检查与设备信息
    print("API 版本:", call("GET", "/api/health")["api_version"])
    dev = call("GET", "/api/device")["device"]
    if not dev.get("connected"):
        raise SystemExit(f"设备未连接：{dev.get('error')}")
    print(f"设备：{dev['product']}  序列号 {dev['serial']}  模式 {dev['mode']}  "
          f"固件 {dev['info']['firmware']}")

    # 2. 读取 8 路通道状态
    channels = call("GET", "/api/channels")["channels"]
    for c in channels:
        print(f"  通道{c['channel']} {c['net']}({c['pin']}) "
              f"状态={'导通' if c['state'] else '断开'} "
              f"{'定时运行中' if c['active'] else ''}")

    # 3. 单路吸合 / 断开（继电器 COM-NO 闭合/断开）
    call("POST", "/api/channels/1/on")
    print("通道1 已导通")
    time.sleep(0.4)
    call("POST", "/api/channels/1/off")
    print("通道1 已断开")

    # 4. 脉冲：导通 300ms 后自动断开
    print("通道2 脉冲:", call("POST", "/api/channels/2/pulse", {"on_ms": 300}))

    # 5. 定时循环：导通 500ms / 断开 500ms，循环 2 次
    call("PUT", "/api/channels/3/schedule",
         {"on_ms": 500, "off_ms": 500, "repeat": 2, "start_on": True})
    print("通道3 定时已启动，等待 2 秒…")
    time.sleep(2.0)
    call("DELETE", "/api/channels/3/schedule")
    print("通道3 定时已停止")

    # 6. 全部导通 / 全部断开
    call("POST", "/api/all", {"state": "on"})
    time.sleep(0.3)
    call("POST", "/api/all", {"state": "off"})
    print("全部通道已复位断开")

    # 7. AIN 扩展接口：读取 8 个引脚（模式 / 电平 / 电压）
    ain = call("GET", "/api/ain")
    print(f"AIN 共 {ain['info']['count']} 路，ADC {ain['info']['adc_bits']} 位，"
          f"参考 {ain['info']['vref_mv']}mV")
    for p in ain["pins"]:
        print(f"  {p['net']}({p['pin']}) 模式={p['mode']:<5} "
              f"电平={p['level']} {p['mv']}mV")

    # 8. 电压表：每路采样 8 次，得到 min/max/avg 与纹波
    volt = call("GET", "/api/ain/volt?mask=255&samples=8")
    for v in volt["values"]:
        print(f"  电压表 {v['net']}: 平均 {v['avg_mv']}mV  "
              f"范围 {v['min_mv']}~{v['max_mv']}mV  纹波 {v['ripple_mv']}mV")

    # 9. 逻辑分析仪：1kHz 采样 64 点，返回 8 通道波形
    logic = call("POST", "/api/logic/capture", {"rate_hz": 1000, "length": 64})
    print(f"逻辑分析仪 {logic['count']} 点 @ {logic['rate_hz']}Hz "
          f"（时窗 {logic['duration_ms']}ms）")
    print("  各通道上升沿数:", logic["rising_edges"])

    # 10. USART2（TX=AIN2 / RX=AIN3），需要外部回路才有数据返回
    call("POST", "/api/uart/config", {"baud": 115200})
    call("POST", "/api/uart/tx", {"text": "Hello"})
    print("串口已发送 Hello，收到:", call("GET", "/api/uart/rx?max=56")["rx"] or "（空）")

    print("\n完成。更多接口见 http://127.0.0.1:8765/docs")


if __name__ == "__main__":
    main()
