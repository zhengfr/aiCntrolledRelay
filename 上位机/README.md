# AI Relay 8CH —— 电脑端程序

8 路继电器控制上位机：USB HID **免驱**，8 路独立继电器输出（KF301 端子
COM/NO/NC），支持「吸合时间 / 断开时间 / 循环次数」；板载 **AIN0~AIN7**
扩展接口支持 12 位 ADC 电压采集、数字输入/输出、SPI 主/从、I2C 主/从、
USART，并内置 **8 通道逻辑分析仪** 与 **电压表**，
对外提供 **HTTP 公开 API**，可直接被 AI、脚本、自动化平台调用。

- 图形界面：深色科技风，8 路卡片（4×2）、实时相位进度、通断时间线、
  AIN 分页面板（引脚与总线 / 逻辑分析仪 / 电压表 / 从机 / 计数·PWM·通断）、
  测试序列窗口、运行日志、在线升级
- v1.4：通道扩展为 8 路，按原理图 SCH_Schematic1_2026-12-11 重新映射 IO，
  固件协议同步升级（PING 名称 AIRELAY8、统计长度 36 字节）
- v1.5（纯软件）：UART/Modbus RTU 协议解码与断言、触点寿命测试
  （IEC 61810-2 判据）、Web 远程面板、按序列号多设备管理、MCP 工具补齐
- HTTP API：`http://127.0.0.1:8765`，OpenAPI 文档 `/openapi.json`，网页文档 `/docs`，
  Web 控制面板 `/panel`
- Python 库：`usbrelay.RelayController`，可 `import` 直接控制
- 命令行：`python -m usbrelay ...`
- 在线升级：APP → BOOT → 分包写入 → CRC32 校验 → 自动重启

---

## 一、快速开始

```powershell
cd "E:\pcb\AI控制继电器\上位机"
pip install -r requirements.txt      # 仅一个依赖：hidapi（导入名 hid）
python app.py                        # 启动界面 + API
```

或双击 `start.bat`。

只启动 API（无界面，适合服务器 / AI 常驻调用）：

```powershell
python app.py --no-gui --host 127.0.0.1 --port 8765
```

只启动界面：

```powershell
python app.py --no-api
```

> 依赖说明：`pip install hidapi`（不要安装旧的 `hid` 包，二者导入名冲突）。
> 程序检测不到依赖时会给出提示。

---

## 二、硬件与通道映射

设备 VID:PID（HID）：APP = `0483:5760`，BOOT = `0483:5761`，Windows 7/10/11、
Linux、macOS 均使用系统自带 HID 驱动，无需 inf / WinUSB / 串口驱动。

| 通道 | 继电器 | 控制网络 | MCU 引脚 | 输出端子 |
|---|---|---|---|---|
| CH1 | RELAY1 | IO5 | PA11 | U5 |
| CH2 | RELAY2 | IO6 | PA10 | U2 |
| CH3 | RELAY3 | IO4 | PA9 | U8 |
| CH4 | RELAY4 | IO3 | PC18 | U11 |
| CH5 | RELAY5 | IO7 | PC3 | U17 |
| CH6 | RELAY6 | IO1 | PC19 | U14 |
| CH7 | RELAY7 | IO8 | PB7 | U20 |
| CH8 | RELAY8 | IO2 | PB1 | U23 |

每路 1 个 IO 经 1k 基极电阻驱动 SS8050 NPN 三极管（基极另有 1k 下拉），
集电极接 5V 继电器线圈，并带 1N4007 续流二极管与 LED 指示。
**IO 高电平 = 继电器吸合（COM 与 NO 导通）**，上电默认 8 路全部断开。

### 2.1 AIN0~AIN7 扩展接口

| 网络 | MCU 引脚 | ADC 通道 | 可配置功能 |
|---|---|---|---|
| AIN0 | PA0 | ADC_IN0 | ADC / 数字输入 / 数字输出 / 软件 I2C |
| AIN1 | PA1 | ADC_IN1 | ADC / 数字输入 / 数字输出 / 软件 I2C |
| AIN2 | PA2 | ADC_IN2 | ADC / GPIO / **USART2_TX** |
| AIN3 | PA3 | ADC_IN3 | ADC / GPIO / **USART2_RX** |
| AIN4 | PA4 | ADC_IN4 | ADC / GPIO / **SPI1 片选** / 软件 I2C |
| AIN5 | PA5 | ADC_IN5 | ADC / GPIO / **SPI1_SCK** |
| AIN6 | PA6 | ADC_IN6 | ADC / GPIO / **SPI1_MISO** |
| AIN7 | PA7 | ADC_IN7 | ADC / GPIO / **SPI1_MOSI** |

- ADC：12 位，0~4095，参考 VDD（默认按 3300mV 换算，可配置 1000~5000），采样时间可配
- 数字输入：内部浮空 / 上拉 / 下拉可选；数字输出：推挽
- SPI1 主机：SCK/MISO/MOSI 固定 AIN5/6/7，片选可用 AIN0~AIN4，分频 /2~ /256，CPOL/CPHA 可配
- SPI1 从机：SCK/MISO/MOSI 固定 AIN5/6/7，NSS 用 AIN0~AIN4 软件片选（可选有效电平），
  上位机预装 TX 数据、随时读取主机写入的数据，按帧计数
- I2C 主机：软件模拟，任意两个 AIN 作 SCL/SDA（需要外部上拉，内部上拉约 40kΩ）
- I2C 从机：软件模拟（EXTI 中断状态机），任意两个 AIN 作 SCL/SDA，7 位地址可配，
  支持主机写 / 主机读，建议总线速率 ≤100kHz
- USART2：TX=AIN2(PA2)、RX=AIN3(PA3)，8N1，波特率 1200~3000000
- **逻辑分析仪**：AIN0~AIN7 八通道同时采样，1Hz~1MHz，16~1024 点；
  开始采样时自动把 ADC 引脚切成数字输入，采完恢复原模式
- **电压表**：每通道多次采样统计 min / max / avg（原始值与 mV）与纹波
- 上电默认全部为高阻 ADC 模式，不影响外部电路；与 8 路继电器控制 IO 无冲突

---

## 三、HTTP API

所有接口返回 JSON，已开启 CORS。默认仅监听本机；需要局域网访问时
`python app.py --host 0.0.0.0`，并建议配合 `--api-key`。

### 3.1 设备

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/device` | 连接状态、固件版本、序列号、运行时间 |
| POST | `/api/device/reconnect` | 重新枚举并连接设备 |
| GET | `/api/logs?limit=50` | 运行日志 |

### 3.2 通道

| 方法 | 路径 | Body / 参数 | 说明 |
|---|---|---|---|
| GET | `/api/channels` | — | 8 路完整状态 |
| GET | `/api/channels/{n}` | n=1~8 | 单路状态 |
| POST | `/api/channels/{n}/on` | — | 立即导通 |
| POST | `/api/channels/{n}/off` | — | 立即断开 |
| POST | `/api/channels/{n}/toggle` | — | 翻转 |
| POST | `/api/channels/{n}/pulse` | `{"on_ms":500}` | 单次脉冲：导通后自动断开 |
| PUT | `/api/channels/{n}/schedule` | `{"on_ms":500,"off_ms":500,"repeat":0,"start_on":true}` | 设置通断循环（设备内部定时） |
| DELETE | `/api/channels/{n}/schedule` | — | 停止该路定时（保持当前状态） |
| POST | `/api/channels/{n}/stop` | — | 同 DELETE |
| POST | `/api/all` | `{"state":"on"}` / `{"state":"off"}` / `{"mask":255}` | 全通道控制 |
| POST | `/api/stop` | `{"channel":0}` | 停止定时，0=全部 |

参数约束：

- `on_ms`：1 ~ 3,600,000（1 小时）
- `off_ms`：0 ~ 3,600,000
- `repeat`：0 ~ 65,535，**0 表示无限循环**；`1` 即单次导通脉冲
- `start_on`：true=先导通；false=先断开

### 3.3 AIN 扩展接口

| 方法 | 路径 | Body / 参数 | 说明 |
|---|---|---|---|
| GET | `/api/ain` | — | 8 路模式、电平、ADC 原始值与 mV |
| GET | `/api/ain/{n}` | n=0~7 | 单个引脚 |
| POST | `/api/ain/{n}/mode` | `{"mode":"adc"\|"din"\|"dout","arg":0}` | 设置引脚模式 |
| POST | `/api/ain/{n}/write` | `{"value":0\|1}` | 数字输出（需 dout 模式） |
| GET | `/api/ain/{n}/adc` | — | 单脚 ADC 原始值 / mV |
| POST | `/api/ain/adc` | `{"mask":255}` | 位图扫描 ADC |
| POST | `/api/ain/config` | `{"vref_mv":3300,"sample":7}` | ADC 参考电压 / 采样时间 |
| POST | `/api/spi/config` | `{"prescaler":4,"cpol":0,"cpha":0,"cs_pin":4,"cs_active":0}` | 配置 SPI1 主机 |
| POST | `/api/spi/transfer` | `{"data":"9F000000"}` | SPI 全双工收发 |
| POST | `/api/i2c/config` | `{"scl":0,"sda":1,"speed_khz":100}` | 配置软件 I2C |
| POST | `/api/i2c/transfer` | `{"addr":"0x50","op":2,"write":"00","read_len":2}` | 写 / 读 / 写后读 |
| POST | `/api/uart/config` | `{"baud":115200}` | 配置 USART2（TX=PA2，RX=PA3） |
| POST | `/api/uart/tx` | `{"text":"Hello"}` 或 `{"data":"48656C6C6F"}` | 串口发送 |
| GET | `/api/uart/rx` | `?max=56` | 读取串口接收缓冲 |
| GET | `/api/ain/volt` | `?mask=255&samples=8` | 电压表：每脚 min / max / avg（mV）与纹波 |
| POST | `/api/logic/config` | `{"rate_hz":1000,"length":1024}` | 逻辑分析仪配置 |
| POST | `/api/logic/start` | — | 启动采样 |
| POST | `/api/logic/stop` | — | 停止采样 |
| GET | `/api/logic/status` | — | 采样进度 state / count / length |
| POST | `/api/logic/capture` | `{"rate_hz":1000,"length":1024}` | 采完并返回 8 通道波形与上升沿计数 |
| POST | `/api/spi/slave/config` | `{"cpol":0,"cpha":0,"nss_pin":4,"nss_active":0}` | 配置 SPI1 从机（nss_pin=-1 不检测） |
| POST | `/api/spi/slave/tx` | `{"data":"A1B2C3"}` | 预装从机发送数据（1~64 字节） |
| GET | `/api/spi/slave/rx` | `?max=56` | 读取主机写入的数据（读后清空） |
| GET | `/api/spi/slave/status` | — | 从机状态：帧计数 / 收发长度 / 溢出 |
| POST | `/api/i2c/slave/config` | `{"scl":0,"sda":1,"addr":"0x20"}` | 配置软件 I2C 从机 |
| POST | `/api/i2c/slave/tx` | `{"data":"0102"}` | 预装从机应答数据 |
| GET | `/api/i2c/slave/rx` | `?max=56` | 读取主机写入的数据（读后清空） |
| GET | `/api/i2c/slave/status` | — | 从机状态机与帧计数 |

`arg` 含义：ADC 为采样时间码 0~7；DIN 为 0 浮空 / 1 上拉 / 2 下拉；DOUT 为初始电平。

```bash
# 读取全部 AIN 电压
curl http://127.0.0.1:8765/api/ain

# AIN0 输出高、AIN1 数字输入上拉
curl -X POST http://127.0.0.1:8765/api/ain/0/mode  -d "{\"mode\":\"dout\"}"
curl -X POST http://127.0.0.1:8765/api/ain/0/write -d "{\"value\":1}"
curl -X POST http://127.0.0.1:8765/api/ain/1/mode  -d "{\"mode\":\"din\",\"arg\":1}"

# SPI 读 JEDEC ID（CS=AIN4）
curl -X POST http://127.0.0.1:8765/api/spi/config   -d "{\"prescaler\":4,\"cs_pin\":4}"
curl -X POST http://127.0.0.1:8765/api/spi/transfer -d "{\"data\":\"9F000000\"}"

# I2C 写寄存器 0x00 后读 2 字节（SCL=AIN0, SDA=AIN1）
curl -X POST http://127.0.0.1:8765/api/i2c/config   -d "{\"scl\":0,\"sda\":1}"
curl -X POST http://127.0.0.1:8765/api/i2c/transfer -d "{\"addr\":\"0x50\",\"op\":2,\"write\":\"00\",\"read_len\":2}"

# 串口回环
curl -X POST http://127.0.0.1:8765/api/uart/config -d "{\"baud\":115200}"
curl -X POST http://127.0.0.1:8765/api/uart/tx     -d "{\"text\":\"Hello\"}"
curl "http://127.0.0.1:8765/api/uart/rx?max=56"

# 电压表：8 路各采 8 次，返回 min/max/avg（mV）
curl "http://127.0.0.1:8765/api/ain/volt?mask=255&samples=8"

# 逻辑分析仪：1kHz 采 1024 点，返回 8 通道波形与上升沿计数
curl -X POST http://127.0.0.1:8765/api/logic/capture -d "{\"rate_hz\":1000,\"length\":1024}"

# SPI 从机：预装应答，主机读走后取回主机写入内容
curl -X POST http://127.0.0.1:8765/api/spi/slave/config -d "{\"cpol\":0,\"cpha\":0,\"nss_pin\":4}"
curl -X POST http://127.0.0.1:8765/api/spi/slave/tx     -d "{\"data\":\"A1B2C3\"}"
curl "http://127.0.0.1:8765/api/spi/slave/rx"

# I2C 从机：地址 0x20，SCL=AIN0 SDA=AIN1
curl -X POST http://127.0.0.1:8765/api/i2c/slave/config -d "{\"scl\":0,\"sda\":1,\"addr\":\"0x20\"}"
curl -X POST http://127.0.0.1:8765/api/i2c/slave/tx     -d "{\"data\":\"0102\"}"
curl "http://127.0.0.1:8765/api/i2c/slave/rx"
```

### 3.4 固件升级

| 方法 | 路径 | Body | 说明 |
|---|---|---|---|
| POST | `/api/firmware/update` | `{"path":"...\\app.bin"}` 或 `application/octet-stream` 原始固件 | 在线升级 |
| GET | `/api/firmware/status` | — | 最近一次升级结果 |

### 3.5 示例

```bash
# 查看全部通道
curl http://127.0.0.1:8765/api/channels

# CH1：导通 500ms、断开 800ms，循环 20 次
curl -X PUT http://127.0.0.1:8765/api/channels/1/schedule ^
  -H "Content-Type: application/json" ^
  -d "{\"on_ms\":500,\"off_ms\":800,\"repeat\":20}"

# CH2：每 2 秒通断一次，无限循环
curl -X PUT http://127.0.0.1:8765/api/channels/2/schedule ^
  -H "Content-Type: application/json" ^
  -d "{\"on_ms\":2000,\"off_ms\":2000,\"repeat\":0}"

# CH3：单次导通 1.5 秒后断开
curl -X PUT http://127.0.0.1:8765/api/channels/3/schedule ^
  -H "Content-Type: application/json" ^
  -d "{\"on_ms\":1500,\"off_ms\":0,\"repeat\":1}"

# 立即断开全部
curl -X POST http://127.0.0.1:8765/api/all ^
  -H "Content-Type: application/json" -d "{\"state\":\"off\"}"

# 在线升级
curl -X POST http://127.0.0.1:8765/api/firmware/update ^
  -H "Content-Type: application/json" ^
  -d "{\"path\":\"E:\\\\pcb\\\\ai控制多路USB\\\\ch32x033程序\\\\obj\\\\app\\\\app.bin\"}"
```

响应示例：

```json
{
  "ok": true,
  "channel": {
    "channel": 1, "port": "RELAY1", "net": "IO5", "pin": "PA11",
    "state": true, "active": true, "phase": true,
    "on_ms": 500, "off_ms": 800, "repeat": 20,
    "remain": 17, "phase_left_ms": 286
  }
}
```

### 3.6 多语言示例程序（demo/）

[`demo`](demo) 目录给出 9 个可直接运行的示例，全部走同一套 HTTP API（Python SDK 示例除外），
每个例子都演示：设备信息 → 通道通断/脉冲/定时 → 全开全关 → AIN/电压表 → 逻辑分析仪 → 串口。
**环境配置、运行命令、参数与排错详见 [demo/README.md](demo/README.md)。**

| 语言 | 文件 | 运行方式 |
|---|---|---|
| Python（HTTP，零依赖） | [demo/python/http_demo.py](demo/python/http_demo.py) | `python http_demo.py` |
| Python（原生 USB SDK） | [demo/python/sdk_demo.py](demo/python/sdk_demo.py) | `python sdk_demo.py`（不需要上位机） |
| Node.js 18+ | [demo/javascript/node_demo.js](demo/javascript/node_demo.js) | `node node_demo.js` |
| 浏览器（HTML/JS） | [demo/javascript/browser_demo.html](demo/javascript/browser_demo.html) | 双击打开即可，页面直接调 127.0.0.1:8765 |
| C# / .NET 6+ | [demo/csharp](demo/csharp) | `dotnet run` |
| Java 8+ | [demo/java/RelayDemo.java](demo/java/RelayDemo.java) | `javac -encoding UTF-8 RelayDemo.java` + `java RelayDemo` |
| Go 1.18+ | [demo/go/main.go](demo/go/main.go) | `go run main.go` |
| C（libcurl） | [demo/c/relay_demo.c](demo/c/relay_demo.c) | `gcc relay_demo.c -o relay_demo -lcurl` |
| PowerShell 5.1+ | [demo/powershell/relay_demo.ps1](demo/powershell/relay_demo.ps1) | `powershell -ExecutionPolicy Bypass -File relay_demo.ps1` |

所有示例都接受可选基地址参数（默认 `http://127.0.0.1:8765`），运行前先启动上位机
或 `python -m usbrelay serve`；服务端已开放 CORS，浏览器示例可直接跨域调用。

---

## 四、给 AI 调用

### 4.1 Function Calling / Tools

[ai_tools.json](ai_tools.json) 已按 OpenAI / Claude 工具格式定义好 22 个函数，
并给出 `http_mapping`，可直接加载给模型：

| 工具 | 对应接口 |
|---|---|
| `relay_get_status` | `GET /api/channels` |
| `relay_set_channel` | `POST /api/channels/{n}/on|off` |
| `relay_pulse` | `POST /api/channels/{n}/pulse` |
| `relay_set_schedule` | `PUT /api/channels/{n}/schedule` |
| `relay_stop_schedule` | `POST /api/stop` |
| `relay_all` | `POST /api/all` |
| `relay_device_info` | `GET /api/device` |
| `relay_firmware_update` | `POST /api/firmware/update` |
| `ain_read_all` | `GET /api/ain` |
| `ain_set_mode` | `POST /api/ain/{n}/mode` |
| `ain_write` | `POST /api/ain/{n}/write` |
| `ain_adc_scan` | `POST /api/ain/adc` |
| `ain_voltmeter` | `GET /api/ain/volt` |
| `logic_capture` | `POST /api/logic/capture` |
| `spi_transfer` | `POST /api/spi/config` + `/api/spi/transfer` |
| `spi_slave_setup` | `POST /api/spi/slave/config` + `/api/spi/slave/tx` |
| `spi_slave_read` | `GET /api/spi/slave/rx` + `/api/spi/slave/status` |
| `i2c_transfer` | `POST /api/i2c/config` + `/api/i2c/transfer` |
| `i2c_slave_setup` | `POST /api/i2c/slave/config` + `/api/i2c/slave/tx` |
| `i2c_slave_read` | `GET /api/i2c/slave/rx` + `/api/i2c/slave/status` |
| `uart_send` | `POST /api/uart/config` + `/api/uart/tx` |
| `uart_read` | `GET /api/uart/rx` |

### 4.2 Python 直接调用

```python
from usbrelay import RelayController

c = RelayController()

print(c.snapshot().as_dict())          # 全部状态
c.set_channel(1, True)                 # CH1 导通
c.set_cycle(1, on_ms=500, off_ms=500, repeat=10)
c.stop_cycle(1)                        # 停止定时，保持当前状态
c.all_off()

# AIN 扩展接口
for pin in c.ain_read_all():
    print(pin.net, pin.pin, pin.mode, pin.mv, "mV")
c.ain_set_mode(0, "dout")              # AIN0 输出
c.ain_write(0, True)
c.ain_set_mode(1, "din", 1)            # AIN1 上拉输入

c.spi_config(prescaler=4, cs_pin=4)    # SCK=AIN5 MISO=AIN6 MOSI=AIN7 CS=AIN4
print(c.spi_transfer(bytes.fromhex("9F000000")).hex())

c.i2c_config(0, 1, 100)                # SCL=AIN0 SDA=AIN1
print(c.i2c_transfer(0x50, op=2, write=b"\x00", read_len=2).hex())

c.uart_config(115200)                  # TX=AIN2 RX=AIN3
c.uart_tx(b"Hello")
print(c.uart_rx())

# 电压表（min/max/avg/纹波）
for item in c.voltage_read(0xFF, samples=8):
    print(item["net"], item["avg_mv"], "mV", item["ripple_mv"], "mV 纹波")

# 逻辑分析仪：2kHz 采 256 点，取回 8 通道波形
cap = c.logic_capture(rate_hz=2000, length=256)
print(cap["rate_hz"], cap["count"], len(cap["channels"][0]))

# SPI 从机：预装数据，主机访问后读回
c.spi_slave_config(cpol=0, cpha=0, nss_pin=4, nss_active=0)
c.spi_slave_load_tx(b"\xA1\xB2\xC3")
print(c.spi_slave_read_rx().hex(), c.spi_slave_status())

# 软件 I2C 从机：地址 0x20
c.i2c_slave_config(scl_pin=0, sda_pin=1, addr=0x20)
c.i2c_slave_load_tx(b"\x01\x02")
print(c.i2c_slave_read_rx().hex(), c.i2c_slave_status())
```

### 4.3 命令行

```powershell
python -m usbrelay list
python -m usbrelay status
python -m usbrelay on 1
python -m usbrelay cycle 1 --on 500 --off 500 --repeat 10
python -m usbrelay stop --all
python -m usbrelay all-off
python -m usbrelay fw "..\ch32x033程序\obj\app\app.bin"
python -m usbrelay serve --port 8765
python -m usbrelay ain                       # 读 AIN0~7
python -m usbrelay ain 0 --mode dout --arg 0
python -m usbrelay ain 0 --write 1
python -m usbrelay spi --data 9F000000 --cs 4
python -m usbrelay i2c --addr 0x50 --op 2 --write 00 --read-len 2
python -m usbrelay uart --send "Hello"
python -m usbrelay uart --read
```

---

## 五、固件在线升级

1. 先用 WCHISPTool / MounRiver 烧录一次 `firmware.bin`（含 BOOT + APP，地址 0x0000）；
2. 之后升级只需在界面底部选择 `app.bin` → 开始升级，或调用 API / CLI；
3. 流程：APP 收到 `ENTER_BOOT` → 复位进 BOOT（PID 0x5761）→ 擦除 APP 区 →
   54 字节/包写入 → CRC32 校验 → 写有效标记 → 自动重启回 APP（PID 0x5760）。

断电保护：

- BOOT 区（0x0000~0x1FFF）永不被改写；
- 升级开始先作废旧记录，半包断电后仍停留在 BOOT，可重新升级；
- 只有 CRC32 完全匹配才写入有效标记并跳转 APP。

---

## 六、故障排查

| 现象 | 处理 |
|---|---|
| 提示缺少 HID 依赖 | `pip install hidapi`（不要装 `hid`） |
| 未找到设备 | 检查 USB 线（需数据线）、设备管理器是否出现 HID 设备；重新插拔或点「重新连接」 |
| 端口 8765 被占用 | `python app.py --port 8800` |
| 升级后设备不出现 | 重新插拔 USB；BOOT 会等待重新写入 |
| 某路无输出 | 检查对应 USB 输入是否供电、继电器是否吸合（可先点「单次脉冲」验证） |

---

## 七、目录结构

```
电脑程序/
├─ app.py               入口（GUI + API + 可选 SCPI）
├─ start.bat            双击启动
├─ requirements.txt     依赖（hidapi）
├─ ai_tools.json        AI 工具定义（29 个）
├─ README.md            本文件
├─ demo/                多语言示例（Python / Node / 浏览器 / C# / Java / Go / C / PowerShell）
├─ examples/            测试序列示例（basic_cycle / battery_cycle / spi_power_cycle）
├─ tests/               离线单元测试（python -m unittest discover -s tests）
└─ usbrelay/
   ├─ protocol.py       HID 帧协议与载荷编解码
   ├─ device.py         HID 枚举 / 收发
   ├─ controller.py     控制器、定时命令、计数/PWM/通断、寿命统计、固件升级
   ├─ api_server.py     HTTP API + OpenAPI + 网页文档 + 序列执行
   ├─ sequence.py       JSON 测试序列引擎
   ├─ report.py         HTML 报告 / SVG 波形 / CSV 导出
   ├─ scpi_server.py    SCPI 兼容 TCP 服务（默认 5025）
   ├─ mcp_server.py     MCP stdio 服务器（AI 客户端直连）
   ├─ gui.py            Tkinter 深色界面
   ├─ cli.py            命令行
   └─ __main__.py       python -m usbrelay
```

---

## 八、v1.3 新增能力

### 8.1 频率计 / 脉冲计数器

任一 AIN 引脚可配置为频率计（EXTI 上升沿 + 闸门计数）或累计计数器。
`freq` 模式每个闸门结束更新一次频率；`count` 模式持续累计；`stop` 停止。

```bash
curl -X POST http://127.0.0.1:8765/api/counter/config -H "Content-Type: application/json" -d "{\"pin\":0,\"mode\":\"freq\",\"gate_ms\":200}"
curl "http://127.0.0.1:8765/api/counter/read?pin=0"
# {"pin":0,"mode":"freq","gate_ms":200,"freq_hz":1000,"gate_count":200,"total":...,"done":1}
```

注意：计数由软件中断完成，高频下会丢边沿；实测上限与并发 USB/从机负载有关，
建议 100kHz 以内使用。配置计数会接管该引脚（浮空数字输入）。

### 8.2 软件 PWM / 方波

任一 AIN 引脚输出 1~500Hz、占空比 0~100% 的 PWM（1ms 系统节拍实现，最多 4 路）。
频率与占空比存在整数毫秒量化误差，适合继电器/LED/蜂鸣器/低速激励，不适合精密时序。

```bash
curl -X POST http://127.0.0.1:8765/api/pwm/config -H "Content-Type: application/json" -d "{\"pin\":1,\"freq_hz\":100,\"duty\":25}"
curl -X POST http://127.0.0.1:8765/api/pwm/config -H "Content-Type: application/json" -d "{\"pin\":1,\"enable\":false}"
```

### 8.3 通断粗测

内部上拉（约 40kΩ）后读电平：`closed=true` 表示对地导通。只能判断短接/开关，
不是精密导通电阻测量（4 线电阻与二极管测试需要改板加恒流源）。

```bash
curl -X POST http://127.0.0.1:8765/api/continuity -H "Content-Type: application/json" -d "{\"pin\":2}"
```

### 8.4 继电器寿命统计

固件统计每路"断开→导通"吸合次数（本次上电内，RAM）；上位机把历史累计持久化到
`usbrelay_stats.json`，跨设备重启累加。

```bash
curl http://127.0.0.1:8765/api/stats
# {"device":{"counts":[..4..],"uptime_s":..},"lifetime":{"counts":[..4..]}}
```

### 8.5 JSON 测试序列引擎

序列格式：`{"name":..., "on_error":"stop|continue", "steps":[...]}`。
步骤类型：`on/off/toggle/all/all_off/pulse/schedule/stop/delay`、
`ain_mode/ain_write/adc/volt/logic`、`spi/i2c/uart_config/uart_tx/uart_rx`、
`counter/pwm/continuity`、`assert`（volt/adc/level/freq/closed，带 min/max/equals）、
`log`、`repeat`（嵌套 ≤4 层）。

```bash
# 同步运行并返回完整结果（409 = 已有序列在运行）
curl -X POST http://127.0.0.1:8765/api/sequence/run -H "Content-Type: application/json" -d "{\"sequence\":{\"name\":\"demo\",\"steps\":[{\"type\":\"on\",\"channel\":1},{\"type\":\"delay\",\"ms\":500},{\"type\":\"volt\",\"mask\":1},{\"type\":\"off\",\"channel\":1}]}}"

curl http://127.0.0.1:8765/api/sequence/status      # 运行状态 + 最近结果
curl -X POST http://127.0.0.1:8765/api/sequence/stop
curl http://127.0.0.1:8765/api/sequence/report      # HTML 报告（含 SVG 波形 + 事件打标）
curl "http://127.0.0.1:8765/api/sequence/capture?name=cap1&format=csv"
```

命令行（不需要启动 app）：

```powershell
python -m usbrelay.sequence examples\basic_cycle.json --report out.html --csv-prefix out
```

GUI：主界面「测试序列」按钮 → 选 JSON → 运行/停止 → 导出 HTML / CSV。

### 8.6 SCPI 兼容服务（TCP 5025）

```powershell
python app.py --scpi                 # 随 GUI/API 一起启动
python -m usbrelay.scpi_server       # 或独立启动
```

支持：`*IDN?`、`*RST`、`*CLS`、`SYSTem:ERRor?`、`OUTPut[1..4] ON/OFF/?`、
`OUTPut:ALL`、`SOURce[1..4]:CYCle on,off,repeat`（+:STOP）、
`MEASure:VOLTage:DC? (@0)`（+:ALL?）、`MEASure:FREQuency? (@pin)`、
`MEASure:CONTinuity? (@pin)`、`SENSe:LOGic:CAPture? rate,length`（返回 HEX）。
可用任何 SCPI 客户端（PyVISA `TCPIP::127.0.0.1::5025::SOCKET`、LabVIEW、sscom）。

### 8.7 MCP Server（AI 客户端直连）

把现有 HTTP API 包装成 MCP 工具（29 个），零第三方依赖：

```powershell
python -m usbrelay.mcp_server --base-url http://127.0.0.1:8765
```

Claude Desktop 配置示例：

```json
{
  "mcpServers": {
    "usbrelay": {
      "command": "python",
      "args": ["-m", "usbrelay.mcp_server", "--base-url", "http://127.0.0.1:8765"],
      "env": {"PYTHONPATH": "E:\\pcb\\ai控制多路USB\\电脑程序"}
    }
  }
}
```

工具：`device_info / list_channels / set_channel / toggle_channel / set_all / pulse /
schedule / stop_schedule / ain_read / ain_set_mode / ain_write / voltage_read /
logic_capture / spi_transfer / i2c_transfer / uart_write / uart_read /
counter_config / counter_read / pwm_config / continuity_test / relay_stats /
list_devices / select_device / decode_protocol / life_test_start /
life_test_status / life_test_stop / run_sequence`。

### 8.8 波形事件打标

逻辑分析仪采样窗口内的通道动作与总线事务，会以编号竖线打在波形同一时间轴上
（GUI「逻辑分析仪」页与 HTML 报告中均可见），用于定位"这次跳变是哪次上下电引起的"。

---

## 九、v1.5 新增能力（纯软件，零 BOM）

### 9.1 协议解码与自动断言

支持 UART 通用帧与 **Modbus RTU**：CRC16 校验、按功能码自动分段、异常码解析、
线圈/寄存器值还原。解码器不占用硬件，可离线使用。

```powershell
# 命令行解码（离线）
python -m usbrelay decode "01 03 02 12 34 B5 33" --frame modbus --text

# HTTP 解码
curl -X POST http://127.0.0.1:8765/api/decode -H "Content-Type: application/json" `
  -d '{\"data\":\"01 03 02 12 34 B5 33\",\"frame\":\"modbus\"}'
```

序列中可直接断言应答（`timeout_ms` 内反复读取 UART，失败即停）：

```json
{
  "name": "Modbus 应答校验",
  "steps": [
    {"type": "uart_config", "baud": 9600},
    {"type": "uart_tx", "text": "..."},
    {"type": "assert", "source": "modbus", "timeout_ms": 800,
     "addr": 1, "function": 3, "values": [42], "no_exception": true},
    {"type": "decode", "data": "0103021234B533", "frame": "modbus", "name": "mb"}
  ]
}
```

断言来源：`volt / adc / level / freq / closed / relay / uart / modbus`。
`relay` 断言用 `channel` + `equals` 检查继电器状态；`uart` 支持
`hex / text / regex / min_len`。

### 9.2 触点寿命测试（IEC 61810-2）

按 **连续 2 次或累计 6 次误动作判失效**，可接 AIN 反馈检测触点实际动作：

```powershell
python -m usbrelay lifetest 1 --cycles 1000 --on 100 --off 100 --verify-pin 0 --report lifetest.html
```

```powershell
curl -X POST http://127.0.0.1:8765/api/lifetest/start -H "Content-Type: application/json" `
  -d '{\"channel\":1,\"cycles\":1000,\"on_ms\":100,\"off_ms\":100,\"verify_pin\":0}'
curl http://127.0.0.1:8765/api/lifetest/status
curl http://127.0.0.1:8765/api/lifetest/report > lifetest.html
```

GUI：主界面「触点寿命测试」按钮；序列中也可用 `{"type":"life_test",...}` 步骤。
不接反馈时只统计动作次数与通信异常，判定仅代表命令执行无误。

### 9.3 Web 面板与多设备管理

浏览器打开 `http://127.0.0.1:8765/panel`：8 路通断、电压表、协议解码、
寿命测试与序列运行，手机/平板可直接使用，无需安装任何前端。

多设备（多台 USB 继电器）按序列号管理：

```powershell
curl http://127.0.0.1:8765/api/devices
curl -X POST http://127.0.0.1:8765/api/device/select `
  -H "Content-Type: application/json" -d '{\"serial\":\"SN123\"}'
```

`serial` 为空表示恢复自动选择第一台；GUI/API/MCP 都使用同一份控制器状态。

### 9.4 MCP 新工具

`list_devices`、`select_device`、`decode_protocol`、`life_test_start`、
`life_test_status`、`life_test_stop`，AI 客户端可直接完成"解码→判定→出报告"闭环。
