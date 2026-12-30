/**
 * @file    relay.h
 * @brief   8 路继电器控制（AI 控制继电器，SCH_Schematic1_2026-12-11）。
 *
 *  硬件（原理图 SCH_Schematic1_2026-12-11，AI 控制继电器 V1.0）：
 *
 *    通道  继电器   控制网络   MCU 引脚   输出端子
 *    CH1   RELAY1   IO5        PA11       U5
 *    CH2   RELAY2   IO6        PA10       U2
 *    CH3   RELAY3   IO4        PA9        U8
 *    CH4   RELAY4   IO3        PC18       U11
 *    CH5   RELAY5   IO7        PC3        U17
 *    CH6   RELAY6   IO1        PC19       U14
 *    CH7   RELAY7   IO8        PB7        U20
 *    CH8   RELAY8   IO2        PB1        U23
 *
 *  每路 1 个 IO 经 1k 基极电阻驱动 SS8050 NPN 三极管（基极另有 1k 下拉），
 *  三极管集电极接继电器线圈，线圈另一端接 5V，并带 1N4007 续流二极管与
 *  LED 指示。IO 输出高电平 = 继电器吸合（COM 与 NO 导通）。
 *  上电默认 8 路全部断开。
 */
#ifndef __RELAY_H
#define __RELAY_H

#include "ch32x035.h"

#ifdef __cplusplus
extern "C" {
#endif

#define RELAY_CH_COUNT      8

/* 单路状态 */
typedef struct {
    uint8_t  state;         /* 当前输出状态：0=断开 1=吸合 */
    uint8_t  active;        /* 定时任务是否运行中 */
    uint8_t  phase;         /* 当前相位：0=断开相位 1=吸合相位 */
    uint8_t  infinite;      /* 1=无限循环 */
    uint32_t on_ms;         /* 吸合时间 */
    uint32_t off_ms;        /* 断开时间 */
    uint16_t repeat;        /* 设定的循环次数（吸合脉冲数），0=无限 */
    uint16_t remain;        /* 剩余吸合次数 */
    uint32_t phase_start;   /* 当前相位开始时刻 */
    uint32_t deadline;      /* 当前相位结束时刻 */
    uint32_t on_count;      /* 断开 -> 吸合累计次数 */
} relay_ch_t;

/* 初始化 8 路 GPIO，全部输出低（继电器断开） */
void RELAY_Init(void);

/* 立即控制：ch 从 1 开始 */
void RELAY_Set(uint8_t ch, uint8_t on);
uint8_t RELAY_Get(uint8_t ch);
/* 吸合次数：ch=1~8，越界返回 0 */
uint32_t RELAY_OnCount(uint8_t ch);
void RELAY_SetAll(uint8_t mask);
void RELAY_Toggle(uint8_t ch);
void RELAY_AllOff(void);

/* 当前吸合位图：bit0=CH1 ... bit7=CH8 */
uint8_t RELAY_Mask(void);
/* 定时任务运行位图 */
uint8_t RELAY_ActiveMask(void);

/* 启动通断循环：
 *   start_on  启动瞬间是否先吸合
 *   on_ms     吸合时间（1ms ~ 3600000ms）
 *   off_ms    断开时间（0ms ~ 3600000ms）
 *   repeat    循环次数（吸合脉冲数），0 = 无限循环
 */
void RELAY_CycleStart(uint8_t ch, uint8_t start_on,
                      uint32_t on_ms, uint32_t off_ms, uint16_t repeat);

/* 停止定时：ch=0 表示全部；保持当前输出状态 */
void RELAY_CycleStop(uint8_t ch);

/* 1ms 节拍调用（now 为系统毫秒计数） */
void RELAY_Tick(uint32_t now_ms);

/* 读取某路状态（ch 从 1 开始）；越界返回 0 */
const relay_ch_t *RELAY_Info(uint8_t ch);

#ifdef __cplusplus
}
#endif

#endif /* __RELAY_H */
