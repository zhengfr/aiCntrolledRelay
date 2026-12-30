/**
 * @file    relay.c
 * @brief   8 路继电器 GPIO 驱动 + 通断时间引擎实现。
 */
#include "relay.h"

/* ---------------- 引脚映射（与原理图一致） ---------------- */

typedef struct {
    GPIO_TypeDef *port;
    uint32_t      pin;
} relay_pin_t;

static const relay_pin_t relay_pins[RELAY_CH_COUNT] = {
    { GPIOA, GPIO_Pin_11 },   /* CH1 RELAY1 IO5  U5  */
    { GPIOA, GPIO_Pin_10 },   /* CH2 RELAY2 IO6  U2  */
    { GPIOA, GPIO_Pin_9  },   /* CH3 RELAY3 IO4  U8  */
    { GPIOC, GPIO_Pin_18 },   /* CH4 RELAY4 IO3  U11 */
    { GPIOC, GPIO_Pin_3  },   /* CH5 RELAY5 IO7  U17 */
    { GPIOC, GPIO_Pin_19 },   /* CH6 RELAY6 IO1  U14 */
    { GPIOB, GPIO_Pin_7  },   /* CH7 RELAY7 IO8  U20 */
    { GPIOB, GPIO_Pin_1  },   /* CH8 RELAY8 IO2  U23 */
};

#define RELAY_ON_MS_MIN     1U
#define RELAY_ON_MS_MAX     3600000U
#define RELAY_OFF_MS_MAX    3600000U

static relay_ch_t ch_state[RELAY_CH_COUNT];

/* ---------------- GPIO ---------------- */

static void coil_write(uint8_t idx, uint8_t on)
{
    if (on) {
        GPIO_SetBits(relay_pins[idx].port, relay_pins[idx].pin);
    } else {
        GPIO_ResetBits(relay_pins[idx].port, relay_pins[idx].pin);
    }
}

void RELAY_Init(void)
{
    GPIO_InitTypeDef gpio = {0};

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_AFIO |
                           RCC_APB2Periph_GPIOA |
                           RCC_APB2Periph_GPIOB |
                           RCC_APB2Periph_GPIOC, ENABLE);
    GPIO_PinRemapConfig(GPIO_Remap_SWJ_Disable, ENABLE);                       

    gpio.GPIO_Mode  = GPIO_Mode_Out_PP;
    gpio.GPIO_Speed = GPIO_Speed_50MHz;

    for (uint8_t i = 0; i < RELAY_CH_COUNT; i++) {
        gpio.GPIO_Pin = relay_pins[i].pin;
        GPIO_Init(relay_pins[i].port, &gpio);

        ch_state[i].state   = 0;
        ch_state[i].active  = 0;
        ch_state[i].phase   = 0;
        ch_state[i].infinite = 0;
        ch_state[i].on_ms   = 500;
        ch_state[i].off_ms  = 500;
        ch_state[i].repeat  = 0;
        ch_state[i].remain  = 0;
        ch_state[i].phase_start = 0;
        ch_state[i].deadline = 0;
        ch_state[i].on_count = 0;

        coil_write(i, 0);       /* 上电全部断开，避免误吸合 */
    }
}

/* ---------------- 立即控制 ---------------- */

void RELAY_Set(uint8_t ch, uint8_t on)
{
    if ((ch < 1) || (ch > RELAY_CH_COUNT)) return;

    relay_ch_t *c = &ch_state[ch - 1];
    c->active = 0;              /* 手动控制取消该路定时任务 */
    if (on && !c->state) c->on_count++;
    c->state  = on ? 1U : 0U;
    coil_write((uint8_t)(ch - 1), c->state);
}

uint8_t RELAY_Get(uint8_t ch)
{
    if ((ch < 1) || (ch > RELAY_CH_COUNT)) return 0;
    return ch_state[ch - 1].state;
}

uint32_t RELAY_OnCount(uint8_t ch)
{
    if ((ch < 1) || (ch > RELAY_CH_COUNT)) return 0;
    return ch_state[ch - 1].on_count;
}

void RELAY_SetAll(uint8_t mask)
{
    for (uint8_t i = 0; i < RELAY_CH_COUNT; i++) {
        RELAY_Set((uint8_t)(i + 1), (uint8_t)((mask >> i) & 0x01U));
    }
}

void RELAY_Toggle(uint8_t ch)
{
    if ((ch < 1) || (ch > RELAY_CH_COUNT)) return;
    RELAY_Set(ch, (uint8_t)!ch_state[ch - 1].state);
}

void RELAY_AllOff(void)
{
    for (uint8_t i = 0; i < RELAY_CH_COUNT; i++) {
        ch_state[i].active = 0;
        ch_state[i].state  = 0;
        coil_write(i, 0);
    }
}

uint8_t RELAY_Mask(void)
{
    uint8_t m = 0;
    for (uint8_t i = 0; i < RELAY_CH_COUNT; i++) {
        if (ch_state[i].state) m |= (uint8_t)(1U << i);
    }
    return m;
}

uint8_t RELAY_ActiveMask(void)
{
    uint8_t m = 0;
    for (uint8_t i = 0; i < RELAY_CH_COUNT; i++) {
        if (ch_state[i].active) m |= (uint8_t)(1U << i);
    }
    return m;
}

/* ---------------- 定时引擎 ---------------- */

void RELAY_CycleStart(uint8_t ch, uint8_t start_on,
                      uint32_t on_ms, uint32_t off_ms, uint16_t repeat)
{
    if ((ch < 1) || (ch > RELAY_CH_COUNT)) return;

    if (on_ms < RELAY_ON_MS_MIN)  on_ms = RELAY_ON_MS_MIN;
    if (on_ms > RELAY_ON_MS_MAX)  on_ms = RELAY_ON_MS_MAX;
    if (off_ms > RELAY_OFF_MS_MAX) off_ms = RELAY_OFF_MS_MAX;

    relay_ch_t *c = &ch_state[ch - 1];

    c->on_ms       = on_ms;
    c->off_ms      = off_ms;
    c->repeat      = repeat;
    c->infinite    = (repeat == 0) ? 1U : 0U;
    c->remain      = repeat;
    c->phase       = start_on ? 1U : 0U;
    if (c->phase && !c->state) c->on_count++;
    c->state       = c->phase;
    c->active      = 1;
    c->phase_start = 0;         /* 由第一次 Tick 设定基准 */
    c->deadline    = 0;

    coil_write((uint8_t)(ch - 1), c->state);
}

void RELAY_CycleStop(uint8_t ch)
{
    if (ch == 0) {
        for (uint8_t i = 0; i < RELAY_CH_COUNT; i++) {
            ch_state[i].active = 0;
        }
        return;
    }
    if (ch > RELAY_CH_COUNT) return;
    ch_state[ch - 1].active = 0;
}

void RELAY_Tick(uint32_t now_ms)
{
    for (uint8_t i = 0; i < RELAY_CH_COUNT; i++) {
        relay_ch_t *c = &ch_state[i];

        if (!c->active) continue;

        /* 首次 Tick：以当前时刻建立基准 */
        if (c->deadline == 0) {
            c->phase_start = now_ms;
            c->deadline    = now_ms + (c->phase ? c->on_ms : c->off_ms);
            continue;
        }

        if ((int32_t)(now_ms - c->deadline) < 0) continue;

        if (c->phase) {
            /* 导通相位结束 -> 断开 */
            c->phase = 0;
            c->state = 0;
            coil_write(i, 0);
            c->phase_start = c->deadline;

            if (!c->infinite) {
                if (c->remain > 0) c->remain--;
                if (c->remain == 0) {
                    c->active = 0;
                    continue;
                }
            }
            c->deadline += c->off_ms;
        } else {
            /* 断开相位结束 -> 导通 */
            c->phase = 1;
            c->on_count++;
            c->state = 1;
            coil_write(i, 1);
            c->phase_start = c->deadline;
            c->deadline += c->on_ms;
        }

        /* 处理严重滞后（例如长时间关中断），重新对齐节拍 */
        if ((int32_t)(now_ms - c->deadline) > 1000) {
            c->phase_start = now_ms;
            c->deadline    = now_ms + (c->phase ? c->on_ms : c->off_ms);
        }
    }
}

const relay_ch_t *RELAY_Info(uint8_t ch)
{
    if ((ch < 1) || (ch > RELAY_CH_COUNT)) return 0;
    return &ch_state[ch - 1];
}
