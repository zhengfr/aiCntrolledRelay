# 多语言示例程序 · 使用说明

本目录给出 9 个示例，演示如何用不同语言控制这台设备。除 Python SDK 示例外，全部通过
本机 HTTP API（默认 `http://127.0.0.1:8765`）访问，因此**配置方式完全一致**，只需换语言写请求。

每个示例都按同样的顺序演示：

1. 读取 API 版本、设备信息（型号 / 序列号 / 固件 / 运行时间）
2. 读取 8 路通道状态（吸合 / 断开 / 定时中）
3. 通道 1 导通 400ms 后断开
4. 通道 2 发出 300ms 单次脉冲
5. 通道 3 定时循环（通 500ms / 断 500ms，2 次）后停止
6. 全部导通 300ms，再全部断开
7. 读取 AIN0~AIN7 引脚状态（模式 / 电平 / 电压）
8. 电压表：每路采样 8 次，得到 min / max / avg / 纹波
9. 逻辑分析仪：1kHz 采样 64 点，打印 8 通道上升沿计数
10. 串口 USART2（TX=AIN2 / RX=AIN3）发送并读取

> 示例会真实切换继电器输出，请确认被测设备允许通断后再运行。

---

## 一、通用准备

### 1.1 硬件与上位机

1. 用 USB 线把控制板接到电脑（USB 免驱，无需装驱动）。
2. 启动上位机，二选一：

```bat
:: 方式 A：图形界面 + HTTP API（推荐，能看日志）
python app.py

:: 方式 B：只启动 HTTP API，无界面
python -m usbrelay serve
:: 或
python app.py --no-gui
```

3. 确认服务已起来：浏览器打开 <http://127.0.0.1:8765/docs>，
   或执行：

```bat
curl http://127.0.0.1:8765/api/health
```

返回 `{"ok": true, "time": ..., "api_version": "1.2.0"}` 即正常。

### 1.2 修改监听地址 / 端口 / API Key

```bat
python app.py --host 0.0.0.0 --port 9000            :: 允许局域网访问、改端口
python -m usbrelay serve --host 0.0.0.0 --port 9000
python app.py --api-key mysecret                    :: 启用 API Key
```

- 改端口后，示例启动时把基地址作为参数传入即可（各语言写法见后文）。
- 启用 `--api-key` 后，所有请求都要带请求头 `X-API-Key: mysecret`，
  示例脚本默认没带这个头，学习阶段建议先不加 Key。

### 1.3 Python 依赖（仅上位机需要）

```bat
cd 电脑程序
pip install -r requirements.txt
```

示例脚本里的 Python HTTP 版只用标准库，不需要额外装包。

### 1.4 参数约定

- 所有示例的基地址参数都是可选的，缺省为 `http://127.0.0.1:8765`。
- 浏览器示例没有参数入口，如需改地址，编辑 `browser_demo.html` 里的
  `const BASE = 'http://127.0.0.1:8765';` 这一行。

---

## 二、Windows 快捷验证

只想先确认整条链路通不通，按下面顺序跑两个最小示例即可：

```bat
cd 电脑程序
python app.py                       :: 窗口别关

:: 另开一个终端
python demo\python\http_demo.py     :: 走 HTTP
```

---

## 三、各语言运行方式

### 3.1 Python（HTTP，零依赖）

- 环境：Python 3.8+
- 目录：`demo/python/`
- 运行：

```bat
python demo\python\http_demo.py
python demo\python\http_demo.py http://127.0.0.1:9000
```

- 说明：用 `urllib` 手写请求，适合嵌到自己的 Python 脚本里当模板。
- 正常输出片段：

```text
API 版本: 1.2.0
设备：AI Relay 8CH  序列号 SIM0001  模式 app  固件 1.2.0+1
  通道1 IO1(PC19) 状态=断开
  ...
通道2 脉冲: {'ok': True, 'channel': 2, 'pulse_ms': 300}
  电压表 AIN7: 平均 846mV  范围 564~1128mV  纹波 564mV
逻辑分析仪 64 点 @ 1000Hz （时窗 64.0ms）
  各通道上升沿数: [32, 16, 8, 28, 14, 7, 3, 2]
```

### 3.2 Python（原生 USB SDK，不经 HTTP）

- 环境：Python 3.8+，已装 `hidapi`（`pip install -r requirements.txt`）
- 运行：**不需要启动上位机**，直接：

```bat
python demo\python\sdk_demo.py
```

- 说明：
  - 直接读写 USB HID 报文，延迟最低，适合做自动化测试或嵌入工具。
  - 与上位机抢同一个设备，运行前先关掉 `app.py`，避免应答串包。
  - 示例会把 AIN0 临时设为数字输出、点亮后再恢复 ADC 模式。
  - 末尾的 SPI / I2C 主机调用是注释状态，接好外部器件后再打开。

### 3.3 Node.js

- 环境：Node.js 18+（需要内置 `fetch`）
- 运行：

```bat
node demo\javascript\node_demo.js
node demo\javascript\node_demo.js http://127.0.0.1:9000
```

- 说明：零依赖，不用 `npm install`；可直接复制文件里的 `call()` 函数到自己的项目。

### 3.4 浏览器（HTML + JS）

- 环境：任意现代浏览器
- 运行：双击 `demo/javascript/browser_demo.html`
- 说明：
  - 服务端已开 CORS（`Access-Control-Allow-Origin: *`），`file://` 直接打开也能调通。
  - 页面功能：设备信息卡片、8 路通道吸合/断开/脉冲、AIN 引脚表、电压表按钮、
    逻辑分析仪（可选 100Hz~1MHz，采 512 点后画 8 通道波形）、运行日志。
  - 状态每 1.5 秒自动刷新。

### 3.5 C# / .NET

- 环境：.NET SDK 6.0 及以上（只有运行时不够，需要 SDK 才能 `dotnet run`）
- 目录：`demo/csharp/`
- 运行：

```bat
cd demo\csharp
dotnet run
dotnet run -- http://127.0.0.1:9000
```

- 说明：默认 `TargetFramework` 为 `net8.0`，若本机只装了 .NET 6/7，
  把 `RelayDemo.csproj` 里的 `net8.0` 改成 `net6.0` / `net7.0` 即可。

### 3.6 Java

- 环境：JDK 8 及以上（示例只用 `HttpURLConnection`，不依赖第三方库）
- 运行：

```bat
cd demo\java
javac -encoding UTF-8 RelayDemo.java
java RelayDemo
java RelayDemo http://127.0.0.1:9000
```

- 说明：
  - 必须带 `-encoding UTF-8`，否则中文注释/字符串在 GBK 环境下会乱码。
  - 控制台中文显示异常时，先执行 `chcp 65001`，或用
    `java "-Dfile.encoding=UTF-8" RelayDemo`。
  - 文件里的 `J` 工具类只是演示用的极简 JSON 取值，工程里建议换 Jackson / Gson。

### 3.7 Go

- 环境：Go 1.18+
- 运行：

```bat
go run demo\go\main.go
go run demo\go\main.go http://127.0.0.1:9000
```

- 说明：仅标准库（`net/http` + `encoding/json`），单文件即可运行，无需 `go mod init`；
  要编译成 exe 用 `go build -o relay_demo.exe demo\go\main.go`。

### 3.8 C（libcurl）

- 环境：C 编译器 + libcurl 开发库
- 安装 libcurl：
  - Ubuntu/Debian：`sudo apt install libcurl4-openssl-dev`
  - macOS：系统自带（若报错 `brew install curl`）
  - Windows：用 MSYS2 `pacman -S mingw-w64-x86_64-curl`，或装 curl for Windows 后用 MSVC 链接
- 编译运行：

```bat
:: MSYS2 / MinGW
gcc demo\c\relay_demo.c -o relay_demo -lcurl
relay_demo
relay_demo http://127.0.0.1:9000

:: MSVC（路径按本机 curl 安装位置调整）
cl demo\c\relay_demo.c /I"C:\curl\include" "C:\curl\lib\libcurl.lib"
```

- 说明：文件里自带极简 JSON 取值函数，只用于演示；正式项目建议用 cJSON / jansson。

### 3.9 PowerShell

- 环境：Windows PowerShell 5.1+ 或 PowerShell 7
- 运行：

```powershell
powershell -ExecutionPolicy Bypass -File demo\powershell\relay_demo.ps1
powershell -ExecutionPolicy Bypass -File demo\powershell\relay_demo.ps1 -Base http://127.0.0.1:9000
```

- 说明：
  - 用 `Invoke-RestMethod`，Windows 上无需装任何东西。
  - 文件是 **UTF-8 带 BOM** 保存的；若自己用编辑器另存，请保持带 BOM，
    否则 PowerShell 5.1 会按 GBK 解析导致中文乱码、引号报错。

---

## 四、示例与接口对照

| 示例中的动作 | HTTP 请求 |
|---|---|
| 读取设备信息 | `GET /api/device`（固件号在 `device.info.firmware`） |
| 读取全部通道 | `GET /api/channels` |
| 通道导通 / 断开 | `POST /api/channels/{n}/on`、`POST /api/channels/{n}/off` |
| 单次脉冲 | `POST /api/channels/{n}/pulse` `{"on_ms":300}` |
| 定时循环 / 停止 | `PUT /api/channels/{n}/schedule`、`DELETE /api/channels/{n}/schedule` |
| 全部开 / 关 | `POST /api/all` `{"state":"on"｜"off"}` |
| AIN 引脚状态 | `GET /api/ain` |
| 电压表 | `GET /api/ain/volt?mask=255&samples=8` |
| 逻辑分析仪 | `POST /api/logic/capture` `{"rate_hz":1000,"length":64}` |
| 串口 | `POST /api/uart/config`、`POST /api/uart/tx`、`GET /api/uart/rx` |

完整接口（含 SPI / I2C 主从、AIN 模式与输出、固件升级）见
<http://127.0.0.1:8765/docs>，字段定义见 `http://127.0.0.1:8765/openapi.json` 和上级目录 README。

---

## 五、常见问题

| 现象 | 原因与处理 |
|---|---|
| `503` / `{"ok": false, "error": "设备未连接"}` | 板子没插好、被其他进程独占（同时开了 GUI 和 SDK 示例）、或 USB 线只有充电线；重新插拔后 `POST /api/device/reconnect` |
| 启动报端口被占用（`10048`） | 已有实例在跑，改端口 `--port 9000`，示例再传新基地址 |
| 示例打印「设备未连接: ...」 | 先用 `/api/device` 看 `connected` 与 `error` 字段，`mode=boot` 表示设备停在升级模式，需重新插拔或完成升级 |
| 通道状态变了但被测设备没反应 | 检查对应通道的端子接线（COM/NO）、继电器是否吸合、外部回路是否供电；先用单次脉冲验证 |
| 电压表读数接近 0 | 引脚仍是 DOUT 输出低，或外部信号没接上；先把该脚设为 `adc` 模式 |
| 逻辑分析仪全是 0 | 被测信号没接到 AIN 脚，或该脚被设为输出；ADC 模式引脚在采样时会自动切成数字输入 |
| 串口收不到数据 | AIN2/AIN3（PA2/PA3）必须外部环回或接对端设备，示例本身不带回环 |
| SPI / I2C 主机无应答 | 需要外部器件；I2C 还要外部上拉电阻（AIN 引脚无硬件 I2C） |
| 浏览器示例跨域报错 | 服务端已允许任意来源；若仍失败，检查是否把基地址写成了 `https` 或端口不对 |
| 升级过程中失败 | 升级有 CRC 校验与分包保护，失败后重新插拔即可重试，别在写入时断电 |

---

## 六、运行顺序建议

1. 先跑 `python demo\python\http_demo.py`，确认设备、通道、AIN、仪表全部正常；
2. 再按自己项目的语言挑一份示例，把 `call()`（或等价函数）拷进工程；
3. 需要低延迟、无 HTTP 时，改用 Python SDK 示例的调用方式；
4. 需要 AI 调用时，给模型加载上级目录的 `ai_tools.json`，工具会映射到同一批接口。
