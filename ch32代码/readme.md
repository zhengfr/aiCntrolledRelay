# CH32X033 固件功能逻辑说明

本文说明 `ch32代码` 目录下固件的运行逻辑，重点描述启动、任务调度、继电器控制、
AIN 多功能接口和在线升级之间的关系。逐字节 HID 协议见
[code/readme.md](code/readme.md)，电脑端调用方式见
[../上位机/README.md](../上位机/README.md)。

## 1. 固件概况

- MCU：**CH32X033F8P6**，RISC-V QingKe V2A，48 MHz HSI，64 KB Flash。
- 当前 APP 版本：**1.4.0+1**，版本号集中在
  `code/GPIO_Toggle/User/fw_version.h`。
- 主功能：8 路继电器独立控制、设备端通断定时、8 路动作计数。
- 扩展功能：AIN0～AIN7 提供 ADC、数字 IO、SPI、I2C、UART、逻辑分析仪、
  电压表、频率计/计数器、软件 PWM 和通断测试。
- 通信方式：USB HID 免驱；APP 使用 `0483:5760`，BOOT 使用 `0483:5761`。
- 升级方式：固定 BOOT + 可升级 APP，上位机可在线更新 `app.bin`。

V1.5 的协议解码、序列断言、触点寿命测试和 Web 面板属于上位机功能，
本固件仍保持 `1.4.0+1`，无需为上述上位机功能单独升级。

## 2. 总体结构与数据流

```text
电脑端 GUI / Web / Python / SCPI / MCP
                    │
                    │ USB HID，64 字节报告
                    ▼
       EP2 OUT → 接收环形缓冲（512 字节）
                    │
                    ▼
             PROTO_Poll() 主循环取包
                    │
             帧头/长度/sum8 校验
                    │
                    ▼
          protocol.c 按命令字分发处理
             ┌──────┴─────────┐
             ▼                ▼
       relay.c 继电器       ain.c 扩展接口
       立即/定时/计数       ADC/GPIO/总线/仪表
             │                │
             └──────┬─────────┘
                    ▼
             组织应答 + sum8
                    │
       发送环形缓冲（512 字节）→ EP1 IN
                    │
                    ▼
                  电脑端
```

固件采用“**主循环协作式调度 + 中断采集/计时**”，没有 RTOS：

- 主循环处理 USB 命令和继电器相位切换。
- TIM3 每 1 ms 更新系统毫秒计数、频率闸门和软件 PWM。
- USB、USART2、SPI1、TIM2、EXTI 分别处理对应硬件事件。
- 继电器和 AIN 的状态均保存在 RAM，复位后恢复默认状态。

## 3. 上电与 BOOT 跳转逻辑

BOOT 入口位于 `code/BOOT/boot_main.c`。

```text
复位
  │
  ▼
读取 META_A / META_B，选择序号较新的有效记录
  │
  ├─ APP 标记有效、大小合法、CRC32 一致，且没有 UPGRADE 请求
  │       └─ 直接跳转 APP（0x2000）
  │
  ├─ 无 META，或存在可兼容的旧 APP 记录
  │       └─ 通过 app_looks_flashed() 做早期固件兼容跳转
  │
  └─ 需要升级或无法跳转
          └─ 初始化 48 MHz 时钟、TIM3、USB，以 PID 0x5761 枚举
```

进入升级模式后：

- 如果旧 APP 仍有效，只是收到升级请求，但 10 秒未收到 `BEGIN`，BOOT 清除
  `UPGRADE` 标记并回跳旧 APP。
- 一旦执行 `BEGIN`，APP 区已被擦除，此后不再回退，只能完成升级或留在 BOOT。
- BOOT 只擦写 APP 区，不主动改写自身。

### APP 初始化顺序

`code/GPIO_Toggle/User/main.c` 的初始化顺序如下：

1. 配置中断优先级、系统时钟和延时。
2. 重新打开全局中断（BOOT 跳转前曾关闭中断）。
3. `RELAY_Init()`：8 路 GPIO 推挽输出，立即全部断开。
4. `AIN_Init()`：AIN0～AIN7 全部设为高阻模拟输入，并初始化 ADC。
5. `BOOT_META_SelfRegister()`：计算当前 APP 大小与 CRC，必要时更新 META。
6. 初始化 TIM3 1 ms 节拍、USB HID 和协议层。
7. 进入主循环。

## 4. 主循环与中断分工

### 4.1 主循环

```c
while (1)
{
    PROTO_Poll();              // 取出完整 HID 报告、解析并执行命令
    RELAY_Tick(PROTO_Now());   // 根据系统毫秒数推进继电器相位
}
```

继电器定时不依赖上位机持续发送命令；上位机断开或电脑休眠后，设备仍会按
已经下发的参数继续运行，直到循环完成或被停止。

### 4.2 TIM3：1 ms 系统节拍

`TIM3_IRQHandler()` 每次执行：

- `PROTO_TimeTick()`：`now_ms` 加 1，为协议查询和继电器定时提供时间基准。
- `AIN_Tick1ms()`：更新频率计闸门，并逐路推进软件 PWM 相位。

### 4.3 其他中断

| 中断 | 用途 |
|---|---|
| USBFS | HID 枚举、EP1 发送、EP2 接收、环形缓冲填充 |
| USART2 | 接收字节写入 256 字节 UART 环形缓冲 |
| SPI1 | SPI 从机接收中断与发送缓冲供给 |
| TIM2 | ≤100 kHz 时的逻辑分析仪后台采样 |
| EXTI7_0 | 上升沿计数、SPI 从机软件片选、软件 I2C 从机状态机 |
| HardFault | 触发系统复位 |

## 5. USB HID 与命令处理逻辑

### 5.1 HID 收发

- EP1 IN：设备到电脑，Report ID `0x01`。
- EP2 OUT：电脑到设备，Report ID `0x02`。
- 每个报告 64 字节，负载帧格式为：

```text
A5 5A | cmd | seq | len | status/data | sum8
```

- 每个 OUT 报告只包含一帧，不做跨报告拼包。
- 接收缓冲接近满时，EP2 改为 NAK，让主机暂缓发送，降低丢包概率。
- 应答命令字为 `cmd | 0x80`，`seq` 原样返回，便于上位机匹配请求与应答。
- 帧头、长度或校验错误不会执行硬件操作；错误命令返回对应错误状态。

### 5.2 命令分组

| 功能组 | 命令范围 | 处理逻辑 |
|---|---|---|
| 设备信息 | `0x01`～`0x03`、`0x0C` | 返回版本、8 路状态位图、运行时间和动作计数 |
| 继电器控制 | `0x04`～`0x0B` | 单路、位图、翻转、定时、停止、全断、进入 BOOT |
| AIN 基础功能 | `0x10`～`0x14`、`0x1C` | 模式、数字读写、ADC 扫描和采样配置 |
| 主机总线 | `0x15`～`0x1B` | SPI 主机、软件 I2C 主机、USART2 |
| 逻辑分析仪/电压表 | `0x40`～`0x45` | 配置、启动、停止、读状态和分块读样本 |
| SPI/I2C 从机 | `0x46`～`0x49` | 配置、预装 TX、读取 RX、查询帧状态 |
| 计数/PWM/通断 | `0x4A`～`0x4D` | 频率/累计计数、软件 PWM、低电平导通检测 |

BOOT 使用独立命令 `0x20`～`0x24` 完成固件传输与校验。

## 6. 继电器功能逻辑

### 6.1 引脚映射

| 通道 | MCU | 原理图网络 | 继电器/端子 |
|---|---|---|---|
| CH1 | PA11 | IO5 | RELAY1 / U5 |
| CH2 | PA10 | IO6 | RELAY2 / U2 |
| CH3 | PA9 | IO4 | RELAY3 / U8 |
| CH4 | PC18 | IO3 | RELAY4 / U11 |
| CH5 | PC3 | IO7 | RELAY5 / U17 |
| CH6 | PC19 | IO1 | RELAY6 / U14 |
| CH7 | PB7 | IO8 | RELAY7 / U20 |
| CH8 | PB1 | IO2 | RELAY8 / U23 |

高电平驱动 SS8050，继电器吸合，COM 与 NO 导通；低电平断开。
上电、进入 BOOT 和 `ALL_OFF` 都会将 8 路置于断开状态。

### 6.2 单路状态

每路维护以下状态：

- `state`：当前吸合/断开状态。
- `active`：是否有定时任务运行。
- `phase`：当前处于吸合相位还是断开相位。
- `on_ms`、`off_ms`：两个相位的时长。
- `repeat`、`remain`：设定吸合次数和剩余次数。
- `phase_start`、`deadline`：当前相位时间基准和结束时间。
- `on_count`：断开→吸合的累计次数。

### 6.3 立即控制与定时控制的关系

- `SET_CH`、`SET_ALL`、`TOGGLE` 属于立即控制，**会取消涉及通道的定时任务**。
- `STOP_CYCLE` 只取消定时，保持当前输出状态。
- `ALL_OFF` 同时取消全部定时并断开全部通道。
- 位图 bit0～bit7 分别对应 CH1～CH8。

### 6.4 通断循环状态机

```text
SET_CYCLE(ch, start_on, on_ms, off_ms, repeat)
                    │
                    ▼
         立即进入 start_on 指定相位
                    │
                    ▼
        第一次 RELAY_Tick() 建立 deadline
                    │
          ┌─────────┴─────────┐
          ▼                   ▼
      吸合相位结束         断开相位结束
          │                   │
      切换为断开            切换为吸合，on_count++
          │                   │
      有限次数时 remain--      │
          │                   │
     remain == 0 ?            │
       ├─ 是：结束任务         │
       └─ 否：进入断开相位 ────┘
```

- `on_ms` 范围 1～3,600,000 ms，`off_ms` 范围 0～3,600,000 ms。
- `repeat=0` 表示无限循环；有限循环在完成最后一次断开后结束。
- 时间比较使用有符号差值，兼容毫秒计数回绕。
- 若系统滞后超过 1 秒，会重新对齐当前相位，避免连续追赶旧节拍。
- 定时精度为协作式毫秒级，不应视为硬实时或硬件 PWM。

### 6.5 动作计数

- 只在断开→吸合时加 1，重复发送“吸合”不会重复计数。
- 上电初始化不计数。
- 计数和运行时间均保存在 RAM，掉电不保存。

## 7. AIN0～AIN7 功能逻辑

### 7.1 引脚与固定复用关系

| AIN | MCU/ADC | 固定或可用复用 |
|---|---|---|
| AIN0 | PA0 / IN0 | ADC、GPIO、I2C、SPI 软件片选 |
| AIN1 | PA1 / IN1 | ADC、GPIO、I2C、SPI 软件片选 |
| AIN2 | PA2 / IN2 | ADC、GPIO、I2C、**USART2_TX**、SPI 软件片选 |
| AIN3 | PA3 / IN3 | ADC、GPIO、I2C、**USART2_RX**、SPI 软件片选 |
| AIN4 | PA4 / IN4 | ADC、GPIO、I2C、SPI 软件片选 |
| AIN5 | PA5 / IN5 | ADC、GPIO、**SPI1_SCK** |
| AIN6 | PA6 / IN6 | ADC、GPIO、**SPI1_MISO** |
| AIN7 | PA7 / IN7 | ADC、GPIO、**SPI1_MOSI** |

默认全部为 ADC 高阻输入。输入电压不能超过实际 ADC 参考电压；板上无分压时，
默认按 3.3 V 参考换算，不能把 5 V 直接接入 ADC 引脚。

### 7.2 模式切换与资源互斥

普通模式为 ADC、数字输入 DIN、数字输出 DOUT；总线模式另记录为 SPI、I2C、UART。

在接管引脚前，固件会按涉及范围执行资源释放：

1. 解除该引脚上的 SPI/I2C 从机中断绑定。
2. 停止该引脚的计数器和软件 PWM。
3. 再修改 GPIO 模式和 `ain_mode[]`。

因此，同一个物理引脚不能同时承担两种互斥功能。SPI、I2C 的主从角色共享对应
外设和引脚，切换配置会释放相关资源，但不应同时按两种角色使用。上位机配置新总线后，
应重新确认相关 AIN 的模式。

### 7.3 ADC 与电压表

- ADC1 独立、单通道、软件触发、12 位右对齐。
- 每次读取时选择 `ADC_Channel_0 + pin`，等待转换完成，并带循环保护。
- `vref_mv` 只用于换算，可在 1000～5000 mV 范围配置；默认 3300 mV。
- 采样时间代码 0～7，对应 SDK 的 ADC 采样周期选项。
- 非 ADC 模式引脚在 ADC 扫描中返回 0。
- 电压表对选中通道采样 1～32 次，返回原始值的 min/max/avg，上位机再换算为
  mV、V 和纹波。

### 7.4 SPI1 主机

- 固定 AIN5=SCK、AIN6=MISO、AIN7=MOSI。
- 支持 CPOL/CPHA 四种模式，MSB 优先，8 位全双工。
- 分频可选 2～256，即 48 MHz 下的不同 SCK 速率。
- 片选可不用，或选择 AIN0～AIN4 中一路，支持高/低有效。
- 一次传输最多 56 字节；片选在整次传输前拉有效、结束后恢复。

### 7.5 软件 I2C 主机

- SCL、SDA 可任选两个不同的 AIN。
- 速率限制在 10～400 kHz，使用 GPIO 释放/拉低模拟开漏总线。
- 支持写、读、写后重复起始再读。
- 地址为 7 位，固件负责左移并附加读写位。
- 任一字节未收到 ACK 时发送 STOP 并返回状态错误。

### 7.6 USART2

- 固定 AIN2=TX、AIN3=RX，8N1，无硬件流控。
- 波特率范围 1200～3,000,000。
- RX 中断写入 256 字节环形缓冲，`UART_RX` 每次最多取出 55 字节。
- 缓冲满时丢弃后续新字节，上位机应及时读取；它不替代完整流控串口。

### 7.7 SPI/I2C 从机

- SPI 从机使用 SPI1 硬件从模式和中断缓冲；AIN0～AIN4 可承担软件 NSS，
  EXTI 用于识别帧边界。电脑端先预装 TX，再在外部主机访问后读取 RX。
- I2C 从机使用 SCL/SDA 双边沿中断和软件状态机处理 START、地址、ACK、
  收发和 STOP；支持 7 位地址，建议总线速率不超过 100 kHz。
- 两类从机均有固定大小的 TX/RX 缓冲和帧状态，不能当作无限长度流接口。

### 7.8 频率计与累计计数器

- 任一 AIN 可配置为浮空输入，EXTI 只统计上升沿。
- 频率模式：TIM3 按 10～10000 ms 闸门结算，`freq = 窗口脉冲数 × 1000 / gate_ms`。
- 累计模式：保存 32 位总脉冲数。
- 新配置会清零计数状态；读取时短暂关中断，取得一致快照。

### 7.9 软件 PWM / 方波

- 1～500 Hz，0～100% 占空比，最多同时 4 路。
- 由 1 ms 中断逐路比较 `phase_ms < on_ms` 决定输出电平。
- 周期按 `1000 / freq_hz` 取整，时间分辨率为 1 ms；高频率下占空比调节粒度较粗。

### 7.10 通断测试

- 将目标 AIN 临时配置为内部上拉数字输入。
- 稳定 2 ms 后读取电平，低电平判定为对外导通。
- 这是无源粗测，不用于带电电压测量或精确接触电阻测量。

### 7.11 逻辑分析仪

- 同时读取 `GPIOA->INDR` 低 8 位，每字节对应 AIN0～AIN7 的一个采样点。
- 采样率 1 Hz～1 MHz，长度 16～1024 点。
- ADC 模式引脚在采样前自动改为浮空数字输入，结束/停止后自动恢复 ADC。
- ≤100 kHz：TIM2 中断后台采样，USB 和主循环继续运行。
- >100 kHz：忙等待定时器标志，保证采样节拍；采样期间主循环会暂时阻塞。
- 样本通过 `LA_READ` 分块读取，避免超过单个 HID 报告的负载上限。

## 8. 在线升级逻辑

### 8.1 APP 请求升级

```text
上位机发送 ENTER_BOOT
        │
        ▼
APP 先应答 → 等待应答发出 → 全部继电器断开
        │
        ▼
写入 UPGRADE 标记并复位
        │
        ▼
BOOT 枚举为 0483:5761
```

### 8.2 BOOT 接收 APP

| 阶段 | 逻辑 |
|---|---|
| `BEGIN` | 校验大小和 CRC 参数；作废旧 META；擦除 APP；初始化包序号与页缓冲 |
| `DATA` | 每包携带序号和最多 54 字节数据；按顺序写入 256 字节页并累计 CRC |
| 丢包重发 | 已确认的上一包可重复确认，不重复写入 |
| `END` | 补齐最后一页；检查总长度和 CRC32；写入 VALID 标记 |
| 完成 | 应答后复位，BOOT 校验新 APP 并跳转 |
| `ABORT` | 放弃后续传输；若 APP 已擦除则仍需重新升级 |

META_A/META_B 使用递增序号双备份，写入后回读校验。Flash 擦写期间短暂关闭
中断，避免 Flash 操作与中断取指冲突。

## 9. Flash 分区与构建产物

| 区域 | 地址 | 大小 | 用途 |
|---|---|---|---|
| BOOT | `0x0000～0x1FFF` | 8 KB | 启动判断、HID 在线升级 |
| APP | `0x2000～0xEFFF` | 52 KB | 继电器和 AIN 主功能 |
| META_A | `0xF000` | 256 B 记录页 | APP 大小、CRC、标志、版本、序号 |
| META_B | `0xF400` | 256 B 记录页 | 双备份 |

构建命令：

```powershell
cd "E:\pcb\AI控制继电器\ch32代码"

# BOOT + APP + 合并整包
powershell -ExecutionPolicy Bypass -File build.ps1

# 只生成 APP 在线升级包
powershell -ExecutionPolicy Bypass -File build.ps1 -Target app

# 只生成 BOOT
powershell -ExecutionPolicy Bypass -File build.ps1 -Target boot
```

| 产物 | 用途 |
|---|---|
| `obj/app/app.bin` | 通过 HID 在线升级 APP |
| `obj/boot/boot.bin` | 单独构建的 BOOT |
| `obj/firmware.bin` / `.hex` | BOOT + APP 合并整包，从 `0x00000000` 烧录 |

在线升级：

```powershell
cd "E:\pcb\AI控制继电器\上位机"
python -m usbrelay fw "..\ch32代码\obj\app\app.bin"
```

编译器路径在 `build.ps1` 的 `$bin` 中配置，当前指向 MounRiver Studio 2 自带
RISC-V GCC。

## 10. 源码文件职责

```text
ch32代码/
├─ build.ps1                       BOOT/APP 编译、链接和整包合并
├─ code/
│  ├─ BOOT/boot_main.c             BOOT 启动判断与升级状态机
│  ├─ GPIO_Toggle/User/
│  │  ├─ main.c                    APP 初始化和主循环
│  │  ├─ relay.c / relay.h         8 路 GPIO、通断状态机、动作计数
│  │  ├─ ain.c / ain.h             ADC/GPIO/总线/从机/仪表/逻辑分析
│  │  ├─ protocol.c / protocol.h   HID 帧校验、命令分发、应答
│  │  ├─ usb_desc.c / .h           APP/BOOT 的 HID 描述符
│  │  ├─ usb_bulk.c / .h           USB 环形缓冲、NAK 流控、端点收发
│  │  ├─ ch32x035_usbfs_device.c   WCH USBFS 底层适配
│  │  ├─ ch32x035_it.c             TIM3 与异常入口
│  │  ├─ boot_meta.c / .h          META 双备份、CRC32、Flash 擦写
│  │  ├─ fw_version.h              固件版本和构建号
│  │  └─ system_ch32x035.c         系统时钟配置
│  └─ readme.md                    完整 HID 命令和字段说明
├─ SRC/                            WCH SDK、启动文件和链接脚本
└─ obj/                            构建输出
```

## 11. 当前验证状态与使用边界

当前 `1.4.0+1` 固件已完成真机验证：

- PING 返回 `AIRELAY8`，INFO 返回 8 通道。
- CH1～CH8 通断和状态回读正常。
- 单次脉冲、有限循环、停止定时、全部断开正常。
- 8 路动作计数与理论动作次数一致。
- AIN 8 路读取、电压表和 8 通道逻辑分析仪正常。

使用时需要注意：

- 继电器定时、软件 PWM 和频率闸门是软件毫秒级实现。
- 高速逻辑分析仪采样期间会阻塞主循环，不适合同时执行高实时性 USB 操作。
- 动作计数、总线缓冲和配置均不持久化，复位后需由上位机重新配置。
- AIN 通断测试和电压测量不能混用；带电测量前必须确认引脚模式和输入范围。
- 上位机 V1.5 的寿命测试若不连接 AIN 辅助触点反馈，只能证明控制命令和
  继电器驱动流程执行正常，不能据此认定触点电气寿命合格。
