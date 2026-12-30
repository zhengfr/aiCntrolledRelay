# aiCntrolledRelay

8 路 USB HID 继电器 + AIN 扩展接口（ADC / GPIO / SPI / I2C / USART / 逻辑分析仪）上位机与 AI 接口代码。

## 目录

| 目录 | 内容 |
|---|---|
| `上位机/` | 电脑端程序：深色 Tkinter 界面、HTTP API、Web 面板、SCPI、MCP Server、多语言示例 |
| `AI接口/` | `relay_control` Python SDK（AI / 脚本直接调用继电器） |
| `ch32代码/` | CH32X035 固件源码：BOOT 引导 + APP（8 路继电器、AIN 扩展、USB HID 在线升级），`build.ps1` 一键编译 |

## 快速开始

```powershell
cd 上位机
pip install -r requirements.txt
python app.py
```

HTTP API：`http://127.0.0.1:8765`，文档 `/docs`，Web 面板 `/panel`。
