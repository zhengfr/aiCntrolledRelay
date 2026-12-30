# CH32X033 8 路继电器控制固件（BOOT + APP）

芯片：**CH32X033F8P6**（RISC-V QingKe V2A，48MHz HSI，64KB Flash）
功能：8 路独立继电器（KF301 端子 COM/NO/NC，SS8050 驱动 + 1N4007 续流 + LED 指示），USB **HID 免驱**，
支持吸合/断开时间与循环次数；AIN0~AIN7 支持 12 位 ADC、数字输入输出、
SPI1 主/从、软件 I2C 主/从、USART2，并提供 **8 通道逻辑分析仪**、**电压表**、
**频率计/计数器**、**软件 PWM** 与 **通断测试**；支持继电器吸合计数和电脑端在线升级。

---

## 一、Flash 分区

| 区域 | 地址 | 大小 | 链接脚本 | 说明 |
|---|---|---|---|---|
| BOOT | `0x0000 ~ 0x1FFF` | 8KB | `SRC/Ld/Link_boot.ld` | 在线升级，只写 APP 区 |
| APP | `0x2000 ~ 0xEFFF` | 52KB | `SRC/Ld/Link_app.ld` | 主程序 |
| META_A | `0xF000` | 256B | — | APP 有效记录（size + CRC32 + flags） |
| META_B | `0xF400` | 256B | — | 双备份 |

BOOT 永不改写；升级流程硬锁在 `0x2000~0xEFFF`。

---

## 二、USB（HID 免驱）

| 模式 | VID:PID | 产品名 |
|---|---|---|
| APP | `0483:5760` | AI Relay 8CH |
| BOOT | `0483:5761` | AI Relay 8CH BOOT |
| ROM ISP | `1A86:55E0` | 仅工厂首次烧录/救砖 |

- HID 接口：EP1 IN + EP2 OUT，Interrupt 64 字节，1ms 轮询
- Report ID：`0x01` 设备→主机，`0x02` 主机→设备，负载 63 字节
- Windows / Linux / macOS 系统自带 HID 驱动，无需 inf、WinUSB、串口驱动

---

## 三、HID 帧协议

负载帧格式：

```
A5 5A | cmd | seq | len | status/data[len] | sum8
```

- `cmd` 命令字，应答时最高位置 1
- `seq` 请求序号，应答原样返回
- `len` 数据长度 0~56
- `sum8` 从 `0xA5` 到数据末尾的累加和

### APP 命令（PID 0x5760）

| 命令 | 数据 | 说明 |
|---|---|---|
| `0x01` PING | — | 返回 `"AIRELAY8"` + 版本 |
| `0x02` INFO | — | 通道数/版本/运行秒数/状态位图 |
| `0x03` GET_STATUS | — | 导通位图 + 定时运行位图 |
| `0x04` SET_CH | ch, state | 立即导通/断开（取消该路定时） |
| `0x05` SET_ALL | mask | 全通道 |
| `0x06` TOGGLE | ch | 翻转 |
| `0x07` SET_CYCLE | ch, start_on, on_ms(u32), off_ms(u32), repeat(u16) | 通断循环，repeat=0 无限 |
| `0x08` STOP_CYCLE | ch（0=全部） | 停止定时，保持当前状态 |
| `0x09` GET_CH | ch | 状态/导通/断开/剩余次数/相位剩余时间 |
| `0x0A` ALL_OFF | — | 全部断开并停止定时 |
| `0x0B` ENTER_BOOT | — | 应答后复位进 BOOT |
| `0x0C` RELAY_STATS | — | 返回 CH1~CH8 吸合次数(u32) + 运行秒数(u32)，共 36 字节 |
| `0x10` AIN_INFO | — | 8 / 12bit / vref + 8 个引脚模式 |
| `0x11` AIN_READ_ALL | — | 8 × [mode, level, raw(u16), mv(u16)] |
| `0x12` AIN_SET_MODE | pin, mode, arg | adc / din / dout |
| `0x13` AIN_WRITE | pin, value | 数字输出 |
| `0x14` AIN_ADC | mask | 返回 [mask, 8 × raw(u16)] |
| `0x15` SPI_CFG | prescaler, cpol, cpha, cs_pin(0xFF=无), cs_active | SPI1 主机 |
| `0x16` SPI_XFER | tx[] | 全双工，返回等长 rx[] |
| `0x17` I2C_CFG | scl_pin, sda_pin, khz(u16) | 软件 I2C |
| `0x18` I2C_XFER | addr, op, wr_len, wr[], rd_len | 0=写 1=读 2=写后读 |
| `0x19` UART_CFG | baud(u32) | USART2，8N1 |
| `0x1A` UART_TX | data[] | 串口发送 |
| `0x1B` UART_RX | max(可选) | 返回 [len, data...] |
| `0x1C` ADC_CFG | vref_mv(u16), sample(0~7) | ADC 参考电压 / 采样时间 |
| `0x40` LA_CFG | rate_hz(u32), len(u16) | 逻辑分析仪：1Hz~1MHz，16~1024 点 |
| `0x41` LA_START | — | 启动采样（≤100kHz 后台中断采样，>100kHz 忙等待） |
| `0x42` LA_STOP | — | 停止采样并恢复引脚模式 |
| `0x43` LA_STATUS | — | state, flags, rate(u32), count(u16), len(u16) |
| `0x44` LA_READ | offset(u16), max | 返回 [offset(u16), n, samples...]（n≤53） |
| `0x45` VOLT_READ | mask, samples(1~32) | 返回 [mask, samples, 8 × (min,max,avg u16)] |
| `0x46` SPI_SLAVE_CFG | cpol, cpha, nss_pin(0xFF=无), nss_active | SPI1 从机（软件片选） |
| `0x47` SPI_SLAVE_DATA | op(0装TX/1读RX/2状态) + data | 从机收发 |
| `0x48` I2C_SLAVE_CFG | scl_pin, sda_pin, addr7 | 软件 I2C 从机 |
| `0x49` I2C_SLAVE_DATA | op(0装TX/1读RX/2状态) + data | 从机收发 |
| `0x4A` COUNTER_CFG | pin, mode(0停/1频率/2累计), gate_ms(u16) | 频率闸门 10~10000ms |
| `0x4B` COUNTER_READ | pin | 返回 [pin, mode, gate(u16), freq(u32), 最近闸门计数(u32), 累计计数(u32), done] |
| `0x4C` PWM_CFG | pin, enable, freq_hz(u16), duty | 1~500Hz、0~100%，最多同时 4 路 |
| `0x4D` CONT_TEST | pin | 内部上拉粗测，返回 [pin, closed, level] |

### BOOT 命令（PID 0x5761）

| 命令 | 数据 | 说明 |
|---|---|---|
| `0x20` BEGIN | size(u32) + crc32(u32) | 擦除 APP 区 |
| `0x21` DATA | seq(u8) + 54 字节 | 顺序写入，序号可重发 |
| `0x22` END | — | 校验 CRC、写有效标记、重启 |
| `0x23` ABORT | — | 放弃升级 |
| `0x24` REBOOT | — | 直接重启 |
| `0x01` PING | — | 返回 `"AIRELBOOT"` + 版本 |

CRC32 多项式 `0xEDB88320`。

---

## 四、硬件引脚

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
集电极接 5V 继电器线圈，线圈并联 1N4007 续流二极管，并带 LED 指示。
**IO 高电平 = 继电器吸合（COM 与 NO 导通），上电默认全部断开。**

### AIN0~AIN7（扩展排针 H6/H7）

| 网络 | MCU | ADC | 复用 |
|---|---|---|---|
| AIN0 | PA0 | IN0 | GPIO / 软件 I2C（主/从） / SPI 片选 |
| AIN1 | PA1 | IN1 | GPIO / 软件 I2C（主/从） / SPI 片选 |
| AIN2 | PA2 | IN2 | GPIO / USART2_TX / SPI 片选 |
| AIN3 | PA3 | IN3 | GPIO / USART2_RX / SPI 片选 |
| AIN4 | PA4 | IN4 | GPIO / SPI1 片选 / 软件 I2C（主/从） |
| AIN5 | PA5 | IN5 | GPIO / SPI1_SCK（主/从） |
| AIN6 | PA6 | IN6 | GPIO / SPI1_MISO（主/从） |
| AIN7 | PA7 | IN7 | GPIO / SPI1_MOSI（主/从） |

上电默认 8 个引脚均为高阻模拟输入（ADC 模式），不会影响外部电路；
与 8 路继电器 IO（PA11/PA10/PA9/PC18/PC3/PC19/PB7/PB1）无冲突。

扩展能力要点：

- **SPI1 从机**：SPI1 硬件从模式 + 中断收发缓冲（64 字节 TX/RX），
  NSS 用 AIN0~AIN4 任一引脚做软件片选（EXTI 检测帧边界），
  上位机预装 TX、主机访问后读回 RX
- **软件 I2C 从机**：EXTI 双边沿中断状态机（START/地址/ACK/收/发/STOP），
  7 位地址可配，建议总线 ≤100kHz
- **逻辑分析仪**：定时器定速采样 `GPIOA->INDR` 低 8 位，8 通道同时；
  ≤100kHz 用 TIM2 中断后台采样，>100kHz 用忙等待轮询保证 1MHz；
  采样期间 ADC 引脚自动切为浮空数字输入，结束自动恢复
- **电压表**：每通道多次 ADC 采样，返回 min/max/avg 原始值（上位机换算 mV）
- **频率计/计数器（v1.3）**：任一 AIN 浮空输入，EXTI 上升沿计数；
  频率模式按 10~10000ms 闸门更新，累计模式保存 32 位脉冲总数
- **软件 PWM / 方波（v1.3）**：1ms 节拍相位累加，1~500Hz、0~100% 占空比，最多 4 路
- **通断测试（v1.3）**：切换为内部上拉输入，稳定 2ms 后读电平，低电平视为对外导通
- **继电器动作计数（v1.3）**：每路仅在断开→导通跳变时累计，上电初始化不计数
- 切换引脚模式或重新配置总线时，会自动解除从机中断绑定，并停止所占用引脚的计数/PWM

---

## 五、构建

前置：MounRiver Studio 2 的 RISC-V GCC（路径见 `build.ps1` 中的 `$bin`）。

```powershell
cd "E:\pcb\ai控制多路USB\ch32x033程序"

# 构建 BOOT + APP + 合并 firmware
powershell -ExecutionPolicy Bypass -File build.ps1

# 只构建 APP（生成升级包）
powershell -ExecutionPolicy Bypass -File build.ps1 -Target app

# 只构建 BOOT
powershell -ExecutionPolicy Bypass -File build.ps1 -Target boot
```

产物：

| 文件 | 说明 |
|---|---|
| `obj/app/app.bin` | APP 升级包（在线升级/上位机使用） |
| `obj/boot/boot.bin` | BOOT（8KB 内） |
| `obj/firmware.bin/.hex` | BOOT+APP 合并包，首次烧录用（0x0000 起始） |

---

## 六、首次烧录与升级

1. 首次：WCHISPTool / MounRiver 烧录 `obj/firmware.bin` 到 `0x00000000`；
2. 之后：电脑端程序「固件在线升级」或
   `python -m usbrelay fw obj\app\app.bin`，自动进入 BOOT 完成升级；
3. 升级中断电不会变砖：BOOT 不被改写，重插后仍可重新升级。

版本号在 `code/GPIO_Toggle/User/fw_version.h` 修改。

---

## 七、目录

```
ch32x033程序/
├─ build.ps1                     统一构建脚本
├─ code/BOOT/boot_main.c         BOOT 主程序（HID 升级）
├─ code/GPIO_Toggle/User/
│  ├─ main.c                      APP 入口
│  ├─ relay.c / relay.h           8 路继电器控制 + 时间引擎
│  ├─ ain.c / ain.h               AIN0~7 ADC / GPIO / 总线 / 逻辑分析仪 / 计数器 / PWM / 通断测试
│  ├─ protocol.c / protocol.h     HID 帧协议
│  ├─ usb_desc.c / usb_bulk.c     HID 描述符与端点收发
│  ├─ ch32x035_usbfs_device.c     WCH USBFS 驱动（HID 适配）
│  ├─ boot_meta.c / boot_meta.h   升级记录 + CRC32 + Flash 擦写
│  └─ fw_version.h                固件版本
├─ SRC/                           WCH SDK（启动、外设、链接脚本）
└─ obj/                           构建输出
```

电脑端程序与公开 API 见 `..\电脑程序\README.md`。
