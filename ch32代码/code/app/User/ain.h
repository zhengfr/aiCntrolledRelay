/**
 * @file    ain.h
 * @brief   AIN0 ~ AIN7 多功能扩展接口。
 *
 *  硬件映射（原理图 H6/H7 扩展排针，MCU 引脚为 CH32X033 的 PA0~PA7）：
 *
 *    网络    MCU 引脚   ADC 通道   复用能力
 *    AIN0    PA0        ADC_IN0    GPIO / ADC
 *    AIN1    PA1        ADC_IN1    GPIO / ADC
 *    AIN2    PA2        ADC_IN2    GPIO / ADC / USART2_TX
 *    AIN3    PA3        ADC_IN3    GPIO / ADC / USART2_RX
 *    AIN4    PA4        ADC_IN4    GPIO / ADC / SPI1_NSS(软件片选)
 *    AIN5    PA5        ADC_IN5    GPIO / ADC / SPI1_SCK
 *    AIN6    PA6        ADC_IN6    GPIO / ADC / SPI1_MISO
 *    AIN7    PA7        ADC_IN7    GPIO / ADC / SPI1_MOSI
 *
 *  支持的模式：
 *    ADC   12 位电压采集（0~4095，参考 VDD，默认 3300mV）
 *    DIN   数字输入（可配置内部上拉/下拉/浮空）
 *    DOUT  数字输出（推挽）
 *    SPI1  主机模式（固定 SCK/MISO/MOSI = AIN5/6/7，片选可用任一 AIN）
 *    SPI1  从机模式（固定 SCK/MISO/MOSI = AIN5/6/7，NSS 可任选一个 AIN）
 *    I2C   软件主机（可任选两个 AIN 作 SCL/SDA，开漏模拟 + 内部上拉）
 *    I2C   软件从机（可任选两个 AIN 作 SCL/SDA，EXTI 中断驱动）
 *    UART  USART2（固定 TX=AIN2、RX=AIN3，8N1，波特率可配）
 *
 *  仪表功能：
 *    逻辑分析仪  8 通道同时采样，1Hz~1MHz，最多 1024 点
 *    电压表      每通道多次采样统计 min/max/avg（mV 由上位机换算）
 *    频率计/计数器、软件 PWM、通断测试、继电器动作计数（v1.3）
 */
#ifndef __AIN_H
#define __AIN_H

#include "ch32x035.h"

#ifdef __cplusplus
extern "C" {
#endif

#define AIN_COUNT           8

/* 引脚模式 */
#define AIN_MODE_ADC        0
#define AIN_MODE_DIN        1
#define AIN_MODE_DOUT       2
#define AIN_MODE_SPI        3
#define AIN_MODE_I2C        4
#define AIN_MODE_UART       5

/* 数字输入上下拉 */
#define AIN_PULL_NONE       0
#define AIN_PULL_UP         1
#define AIN_PULL_DOWN       2

/* 返回值：0=成功，其余为协议错误码（2=参数错误，5=状态错误） */
#define AIN_OK              0
#define AIN_ERR_PARAM       2
#define AIN_ERR_STATE       5

/* 初始化：8 个引脚默认 ADC 模式，ADC1 就绪 */
void AIN_Init(void);

/* 基础信息 */
uint8_t  AIN_GetMode(uint8_t pin);
uint16_t AIN_GetVrefMv(void);
uint8_t  AIN_GetSampleTime(void);

/* 配置 ADC 参考电压（mV）与采样时间码（0~7，对应 4~11 周期） */
void AIN_SetVref(uint16_t mv);
uint8_t AIN_SetSampleTime(uint8_t code);

/* 设置引脚模式：仅 adc / din / dout（SPI/I2C/UART 由总线配置接口设置）
 *   arg：ADC=采样时间码(0~7)，DIN=上下拉(AIN_PULL_*)，DOUT=初始电平(0/1) */
uint8_t AIN_SetMode(uint8_t pin, uint8_t mode, uint8_t arg);

/* 数字输出（要求 pin 当前为 DOUT，否则返回 AIN_ERR_STATE） */
uint8_t AIN_Write(uint8_t pin, uint8_t value);

/* 读取引脚电平（输入/输出均返回实际电平） */
uint8_t AIN_ReadLevel(uint8_t pin);

/* 单通道 ADC：返回 12 位原始值；非 ADC 模式返回 0 */
uint16_t AIN_ReadAdc(uint8_t pin);
/* 原始值转 mV */
uint16_t AIN_AdcToMv(uint16_t raw);

/* 读取全部 8 路，打包 8 × 6 字节：
 *   [mode, level, raw_lo, raw_hi, mv_lo, mv_hi] */
void AIN_ReadAll(uint8_t *out48);

/* 按位图扫描 ADC，打包 8 × 2 字节原始值（未选/非 ADC 模式为 0） */
void AIN_AdcScan(uint8_t mask, uint8_t *out16);

/* ---------------- SPI1 主机 ---------------- */

/* prescaler：0~7 对应 48MHz/2、/4、/8 … /256
 * cpol/cpha：0/1；cs_pin：0~7 或 0xFF=不使用片选；cs_active：有效电平 0/1 */
uint8_t AIN_SpiConfig(uint8_t prescaler, uint8_t cpol, uint8_t cpha,
                      uint8_t cs_pin, uint8_t cs_active);
/* 全双工收发 len 字节（1~56） */
uint8_t AIN_SpiTransfer(const uint8_t *tx, uint8_t *rx, uint8_t len);

/* ---------------- 软件 I2C 主机 ---------------- */

/* scl/sda：0~7；khz：10~400（默认 100） */
uint8_t AIN_I2cConfig(uint8_t scl_pin, uint8_t sda_pin, uint16_t khz);
/* op：0=写，1=读，2=先写后读（寄存器读）
 *   addr 为 7 位地址；wr/wr_len 为写数据；rd_len 为读长度（返回数据放 rd） */
uint8_t AIN_I2cXfer(uint8_t addr, uint8_t op, const uint8_t *wr,
                    uint8_t wr_len, uint8_t *rd, uint8_t rd_len);

/* ---------------- USART2 ---------------- */

/* 固定 TX=AIN2(PA2)、RX=AIN3(PA3)，8N1；baud 1200~3000000 */
uint8_t AIN_UartConfig(uint32_t baud);
void    AIN_UartWrite(const uint8_t *buf, uint8_t len);
/* 从接收环形缓冲取出最多 max 字节，返回实际字节数 */
uint8_t AIN_UartRead(uint8_t *buf, uint8_t max);

/* ---------------- SPI1 从机 ---------------- */

/* 固定 SCK=AIN5(PA5)、MISO=AIN6(PA6)、MOSI=AIN7(PA7)；
 * 硬件 NSS 关闭（软件片选），nss_pin 仅用于检测帧边界：0~7 或 0xFF=不检测 */
uint8_t AIN_SpiSlaveConfig(uint8_t cpol, uint8_t cpha,
                           uint8_t nss_pin, uint8_t nss_active);
/* 预装待发送数据（1~56 字节），下一帧 NSS 有效时从第 1 字节开始移出 */
uint8_t AIN_SpiSlaveLoadTx(const uint8_t *buf, uint8_t len);
/* 读取已接收数据，返回实际字节数（读后清空） */
uint8_t AIN_SpiSlaveReadRx(uint8_t *buf, uint8_t max);
/* [0]=flags(bit0=溢出) [1]=rx_len [2]=tx_len [3]=tx_idx [4]=帧计数 */
void AIN_SpiSlaveStatus(uint8_t *out5);

/* ---------------- 软件 I2C 从机 ---------------- */

/* scl/sda：0~7 且不能相同；addr7 为 7 位从机地址 */
uint8_t AIN_I2cSlaveConfig(uint8_t scl_pin, uint8_t sda_pin, uint8_t addr7);
/* 预装主机读操作时返回的数据（1~56 字节），每次 START 从头开始 */
uint8_t AIN_I2cSlaveLoadTx(const uint8_t *buf, uint8_t len);
/* 读取主机写入的数据，返回实际字节数（读后清空） */
uint8_t AIN_I2cSlaveReadRx(uint8_t *buf, uint8_t max);
/* [0]=state [1]=rx_len [2]=tx_len [3]=tx_idx [4]=完成帧计数 */
void AIN_I2cSlaveStatus(uint8_t *out5);

/* ---------------- 频率计 / 计数器 / 软件 PWM / 通断测试（v1.3） ---------------- */

#define AIN_COUNTER_STOP    0
#define AIN_COUNTER_FREQ    1
#define AIN_COUNTER_COUNT   2

/* mode：0=停止，1=频率，2=累计计数；频率模式 gate_ms 为 10~10000ms */
uint8_t AIN_CounterConfig(uint8_t pin, uint8_t mode, uint16_t gate_ms);
/* 17 字节：[pin, mode, gate(u16), freq(u32), 最近闸门计数(u32), 累计计数(u32), done] */
void AIN_CounterRead(uint8_t pin, uint8_t *out17);

/* 1~500Hz、0~100%，最多同时 4 路；enable=0 输出低电平并停止 */
uint8_t AIN_PwmConfig(uint8_t pin, uint8_t enable, uint16_t freq_hz, uint8_t duty);
/* 3 字节：[pin, closed, level]，内部上拉后低电平视为对外导通 */
void AIN_ContinuityTest(uint8_t pin, uint8_t *out3);

/* TIM3 的 1ms 节拍钩子：推进频率闸门和软件 PWM 相位 */
void AIN_Tick1ms(void);

/* ---------------- 逻辑分析仪 ---------------- */

#define AIN_LA_MAX_LEN      1024

#define AIN_LA_IDLE         0
#define AIN_LA_RUNNING      1
#define AIN_LA_DONE         2

/* rate_hz：1~1000000；len：16~1024 */
uint8_t  AIN_LaConfig(uint32_t rate_hz, uint16_t len);
uint8_t  AIN_LaStart(void);
void     AIN_LaStop(void);
uint32_t AIN_LaRate(void);
uint16_t AIN_LaLength(void);
uint16_t AIN_LaCount(void);
uint8_t  AIN_LaState(void);
/* 读取 offset 起的 max 字节采样（每字节 = AIN7~AIN0 电平），返回实际字节数 */
uint8_t  AIN_LaRead(uint16_t offset, uint8_t *buf, uint8_t max);

/* ---------------- 电压表 ---------------- */

/* 对 mask 指定且处于 ADC 模式的通道各采样 samples(1~32) 次，
 * 每通道打包 6 字节：[min_lo, min_hi, max_lo, max_hi, avg_lo, avg_hi]（原始值） */
void AIN_VoltRead(uint8_t mask, uint8_t samples, uint8_t *out48);

#ifdef __cplusplus
}
#endif

#endif /* __AIN_H */
