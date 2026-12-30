/**
 * @file    protocol.h
 * @brief   HID 帧协议（APP 模式，PID 0x5760）。
 *
 *  HID 报告 64 字节：首字节为 Report ID，随后 63 字节负载。
 *  负载中的帧格式：
 *
 *    0xA5 0x5A | cmd | seq | len | status/data[len] | sum8
 *
 *    - cmd    命令字（应答时置最高位）
 *    - seq    序号，应答原样返回
 *    - len    数据长度（0~56）
 *    - status 应答状态：0=成功，非 0=错误码
 *    - sum8   从 0xA5 到数据末尾的字节累加和
 *
 *  命令列表（REQ -> 应答）：
 *    0x01 PING        -> "AIRELAY8" + 版本号
 *    0x02 INFO        -> 通道数/版本/运行秒数/状态位图
 *    0x03 GET_STATUS  -> 吸合位图 + 定时运行位图
 *    0x04 SET_CH      -> ch, state
 *    0x05 SET_ALL     -> mask
 *    0x06 TOGGLE      -> ch
 *    0x07 SET_CYCLE   -> ch, start_on, on_ms(u32), off_ms(u32), repeat(u16)
 *    0x08 STOP_CYCLE  -> ch（0=全部）
 *    0x09 GET_CH      -> ch 的详细信息
 *    0x0A ALL_OFF     -> 全部断开并停止定时
 *    0x0B ENTER_BOOT  -> 应答后复位进入 BOOT（PID 0x5761）
 *    0x0C RELAY_STATS -> CH1~CH8 吸合次数(u32) + 运行秒数(u32)，共 36 字节
 *
 *  AIN0~AIN7 扩展接口（v1.1，见 ain.h）：
 *    0x10 AIN_INFO    -> 8/12bit/vref + 8 个引脚当前模式
 *    0x11 AIN_READ_ALL-> 8 × [mode, level, raw(u16), mv(u16)]
 *    0x12 AIN_SET_MODE-> pin, mode(adc/din/dout), arg
 *    0x13 AIN_WRITE   -> pin, value
 *    0x14 AIN_ADC     -> mask -> [mask, 8 × raw(u16)]
 *    0x15 SPI_CFG     -> prescaler, cpol, cpha, cs_pin(0xFF=无), cs_active
 *    0x16 SPI_XFER    -> tx[] -> rx[]（等长，≤56）
 *    0x17 I2C_CFG     -> scl_pin, sda_pin, khz(u16)
 *    0x18 I2C_XFER    -> addr, op(0写/1读/2写后读), wr_len, wr[], rd_len
 *    0x19 UART_CFG    -> baud(u32)
 *    0x1A UART_TX     -> data[]
 *    0x1B UART_RX     -> 读出接收缓冲 [len, data...]
 *    0x1C ADC_CFG     -> vref_mv(u16), sample(0~7)
 *
 *  AIN 从机 / 仪表（v1.2，见 ain.h）：
 *    0x40 LA_CFG       -> rate_hz(u32), len(u16)  逻辑分析仪配置
 *    0x41 LA_START     -> 启动采样（高速档阻塞到采完）
 *    0x42 LA_STOP      -> 停止采样
 *    0x43 LA_STATUS    -> state, flags, rate(u32), count(u16), len(u16)
 *    0x44 LA_READ      -> offset(u16), max -> [offset(u16), n, samples...]
 *    0x45 VOLT_READ    -> mask, samples -> [mask, samples, 8 × (min,max,avg)]
 *    0x46 SPI_SLAVE_CFG  -> cpol, cpha, nss_pin(0xFF=无), nss_active
 *    0x47 SPI_SLAVE_DATA -> op(0装TX/1读RX/2状态) + data
 *    0x48 I2C_SLAVE_CFG  -> scl, sda, addr7
 *    0x49 I2C_SLAVE_DATA -> op(0装TX/1读RX/2状态) + data
 *
 *  频率计/计数器、软件 PWM、通断测试、继电器动作计数（v1.3）：
 *    0x4A COUNTER_CFG  -> pin, mode(0停/1频率/2累计), gate_ms(u16)
 *    0x4B COUNTER_READ -> pin -> 17 字节计数结果
 *    0x4C PWM_CFG      -> pin, enable, freq_hz(u16), duty
 *    0x4D CONT_TEST    -> pin -> [pin, closed, level]
 */
#ifndef __PROTOCOL_H
#define __PROTOCOL_H

#include "ch32x035.h"

#ifdef __cplusplus
extern "C" {
#endif

#define PROTO_HID_REPORT_IN     0x01
#define PROTO_HID_REPORT_OUT    0x02
#define PROTO_REPORT_LEN        64
#define PROTO_MAX_DATA          56

/* 命令字 */
#define PROTO_CMD_PING          0x01
#define PROTO_CMD_INFO          0x02
#define PROTO_CMD_GET_STATUS    0x03
#define PROTO_CMD_SET_CH        0x04
#define PROTO_CMD_SET_ALL       0x05
#define PROTO_CMD_TOGGLE        0x06
#define PROTO_CMD_SET_CYCLE     0x07
#define PROTO_CMD_STOP_CYCLE    0x08
#define PROTO_CMD_GET_CH        0x09
#define PROTO_CMD_ALL_OFF       0x0A
#define PROTO_CMD_ENTER_BOOT    0x0B
#define PROTO_CMD_RELAY_STATS   0x0C

/* AIN 扩展接口命令 */
#define PROTO_CMD_AIN_INFO      0x10
#define PROTO_CMD_AIN_READ_ALL  0x11
#define PROTO_CMD_AIN_SET_MODE  0x12
#define PROTO_CMD_AIN_WRITE     0x13
#define PROTO_CMD_AIN_ADC       0x14
#define PROTO_CMD_SPI_CFG       0x15
#define PROTO_CMD_SPI_XFER      0x16
#define PROTO_CMD_I2C_CFG       0x17
#define PROTO_CMD_I2C_XFER      0x18
#define PROTO_CMD_UART_CFG      0x19
#define PROTO_CMD_UART_TX       0x1A
#define PROTO_CMD_UART_RX       0x1B
#define PROTO_CMD_ADC_CFG       0x1C

/* AIN 从机 / 仪表命令 */
#define PROTO_CMD_LA_CFG        0x40
#define PROTO_CMD_LA_START      0x41
#define PROTO_CMD_LA_STOP       0x42
#define PROTO_CMD_LA_STATUS     0x43
#define PROTO_CMD_LA_READ       0x44
#define PROTO_CMD_VOLT_READ     0x45
#define PROTO_CMD_SPI_SLAVE_CFG  0x46
#define PROTO_CMD_SPI_SLAVE_DATA 0x47
#define PROTO_CMD_I2C_SLAVE_CFG  0x48
#define PROTO_CMD_I2C_SLAVE_DATA 0x49
#define PROTO_CMD_COUNTER_CFG    0x4A
#define PROTO_CMD_COUNTER_READ   0x4B
#define PROTO_CMD_PWM_CFG        0x4C
#define PROTO_CMD_CONT_TEST      0x4D

/* 应答状态码 */
#define PROTO_OK                0x00
#define PROTO_ERR_CMD           0x01
#define PROTO_ERR_PARAM         0x02
#define PROTO_ERR_LEN           0x03
#define PROTO_ERR_CHECKSUM      0x04
#define PROTO_ERR_STATE         0x05

/* 初始化（含协议解析器复位） */
void PROTO_Init(void);

/* 主循环：解析 HID 报告并执行命令 */
void PROTO_Poll(void);

/* 1ms 节拍（TIM3 中断中调用） */
void PROTO_TimeTick(void);

/* 当前毫秒计数 */
uint32_t PROTO_Now(void);

#ifdef __cplusplus
}
#endif

#endif /* __PROTOCOL_H */
