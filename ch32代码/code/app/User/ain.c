/**
 * @file    ain.c
 * @brief   AIN0~AIN7 多功能扩展接口实现（ADC / 数字 IO / SPI / 软件 I2C / UART）。
 */
#include "ain.h"
#include "debug.h"
#include "ch32x035_adc.h"
#include "ch32x035_gpio.h"
#include "ch32x035_rcc.h"
#include "ch32x035_spi.h"
#include "ch32x035_usart.h"
#include "ch32x035_misc.h"
#include "ch32x035_exti.h"
#include "ch32x035_tim.h"

/* ---------------- 引脚表 ---------------- */

static GPIO_TypeDef *const ain_port[AIN_COUNT] = {
    GPIOA, GPIOA, GPIOA, GPIOA, GPIOA, GPIOA, GPIOA, GPIOA
};

static const uint16_t ain_pin[AIN_COUNT] = {
    GPIO_Pin_0, GPIO_Pin_1, GPIO_Pin_2, GPIO_Pin_3,
    GPIO_Pin_4, GPIO_Pin_5, GPIO_Pin_6, GPIO_Pin_7
};

#define AIN_CS_NONE     0xFF

/* ---------------- 状态 ---------------- */

static uint8_t  ain_mode[AIN_COUNT];
static uint16_t ain_vref_mv = 3300;
static uint8_t  ain_sample  = 7;        /* 11 周期 */

/* 释放引脚上挂接的从机中断（定义在从机实现之后） */
static void slave_release_pin(uint8_t pin);

/* v1.3 功能状态：计数变量由 EXTI 与 TIM3 中断访问 */
typedef struct {
    volatile uint32_t total;
    volatile uint32_t window;
    volatile uint32_t freq_hz;
    volatile uint32_t last_count;
    volatile uint16_t gate_ms;
    volatile uint16_t elapsed_ms;
    volatile uint8_t  done;
    volatile uint8_t  mode;
} counter_state_t;

typedef struct {
    volatile uint16_t period_ms;
    volatile uint16_t on_ms;
    volatile uint16_t phase_ms;
    volatile uint8_t  enabled;
} pwm_state_t;

#define AIN_PWM_MAX         4

static counter_state_t counter_state[AIN_COUNT];
static pwm_state_t     pwm_state[AIN_COUNT];
static uint8_t         pwm_active_count;

static void counter_stop(uint8_t pin);
static void pwm_stop(uint8_t pin);

/* ---------------- GPIO 基础 ---------------- */

static void gpio_input(uint8_t pin, uint8_t pull)
{
    GPIO_InitTypeDef g = {0};

    g.GPIO_Pin   = ain_pin[pin];
    g.GPIO_Speed = GPIO_Speed_50MHz;
    if (pull == AIN_PULL_UP) {
        g.GPIO_Mode = GPIO_Mode_IPU;
    } else if (pull == AIN_PULL_DOWN) {
        g.GPIO_Mode = GPIO_Mode_IPD;
    } else {
        g.GPIO_Mode = GPIO_Mode_IN_FLOATING;
    }
    GPIO_Init(ain_port[pin], &g);
}

static void gpio_output(uint8_t pin, uint8_t level)
{
    GPIO_InitTypeDef g = {0};

    if (level) {
        GPIO_SetBits(ain_port[pin], ain_pin[pin]);
    } else {
        GPIO_ResetBits(ain_port[pin], ain_pin[pin]);
    }

    g.GPIO_Pin   = ain_pin[pin];
    g.GPIO_Mode  = GPIO_Mode_Out_PP;
    g.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(ain_port[pin], &g);
}

static void gpio_analog(uint8_t pin)
{
    GPIO_InitTypeDef g = {0};

    g.GPIO_Pin   = ain_pin[pin];
    g.GPIO_Mode  = GPIO_Mode_AIN;
    g.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(ain_port[pin], &g);
}

/* ---------------- ADC ---------------- */

static void adc_init(void)
{
    ADC_InitTypeDef a = {0};

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_ADC1, ENABLE);

    ADC_CLKConfig(ADC1, ADC_CLK_Div4);      /* 48MHz / 4 = 12MHz */

    a.ADC_Mode              = ADC_Mode_Independent;
    a.ADC_ScanConvMode      = DISABLE;
    a.ADC_ContinuousConvMode = DISABLE;
    a.ADC_ExternalTrigConv  = ADC_ExternalTrigConv_None;
    a.ADC_DataAlign         = ADC_DataAlign_Right;
    a.ADC_NbrOfChannel      = 1;
    a.ADC_OutputBuffer      = 0;
    a.ADC_Pga               = 0;
    ADC_Init(ADC1, &a);

    ADC_Cmd(ADC1, ENABLE);
    Delay_Ms(1);                            /* ADC 上电稳定 */
}

uint16_t AIN_GetVrefMv(void)
{
    return ain_vref_mv;
}

uint8_t AIN_GetSampleTime(void)
{
    return ain_sample;
}

void AIN_SetVref(uint16_t mv)
{
    if (mv < 1000)  mv = 1000;
    if (mv > 5000)  mv = 5000;
    ain_vref_mv = mv;
}

uint8_t AIN_SetSampleTime(uint8_t code)
{
    if (code > 7) return AIN_ERR_PARAM;
    ain_sample = code;
    return AIN_OK;
}

uint16_t AIN_AdcToMv(uint16_t raw)
{
    return (uint16_t)(((uint32_t)raw * ain_vref_mv) / 4095U);
}

uint16_t AIN_ReadAdc(uint8_t pin)
{
    uint32_t guard = 20000;

    if (pin >= AIN_COUNT) return 0;

    ADC_RegularChannelConfig(ADC1, (uint8_t)(ADC_Channel_0 + pin), 1,
                             (uint8_t)(ADC_SampleTime_4Cycles + ain_sample));
    ADC_ClearFlag(ADC1, ADC_FLAG_EOC);
    ADC_SoftwareStartConvCmd(ADC1, ENABLE);

    while ((ADC_GetFlagStatus(ADC1, ADC_FLAG_EOC) == RESET) && (guard > 0)) {
        guard--;
    }
    if (guard == 0) return 0;

    return ADC_GetConversionValue(ADC1) & 0x0FFFU;
}

/* ---------------- 初始化 / 模式 ---------------- */

void AIN_Init(void)
{
    GPIO_InitTypeDef g = {0};

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA, ENABLE);

    /* 上电默认全部高阻模拟输入，避免影响外部电路 */
    g.GPIO_Pin   = GPIO_Pin_0 | GPIO_Pin_1 | GPIO_Pin_2 | GPIO_Pin_3 |
                   GPIO_Pin_4 | GPIO_Pin_5 | GPIO_Pin_6 | GPIO_Pin_7;
    g.GPIO_Mode  = GPIO_Mode_AIN;
    g.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(GPIOA, &g);

    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        ain_mode[i] = AIN_MODE_ADC;
    }

    ain_vref_mv = 3300;
    ain_sample  = 7;

    adc_init();
}

uint8_t AIN_GetMode(uint8_t pin)
{
    if (pin >= AIN_COUNT) return AIN_MODE_ADC;
    return ain_mode[pin];
}

uint8_t AIN_SetMode(uint8_t pin, uint8_t mode, uint8_t arg)
{
    if ((pin >= AIN_COUNT) || (mode > AIN_MODE_DOUT)) return AIN_ERR_PARAM;

    /* 普通模式接管引脚前，先停止计数与软件 PWM */
    counter_stop(pin);
    pwm_stop(pin);
    slave_release_pin(pin);

    switch (mode) {
    case AIN_MODE_ADC:
        gpio_analog(pin);
        break;
    case AIN_MODE_DIN:
        if (arg > AIN_PULL_DOWN) return AIN_ERR_PARAM;
        gpio_input(pin, arg);
        break;
    case AIN_MODE_DOUT:
        gpio_output(pin, (uint8_t)(arg ? 1 : 0));
        break;
    default:
        return AIN_ERR_PARAM;
    }

    ain_mode[pin] = mode;
    return AIN_OK;
}

uint8_t AIN_Write(uint8_t pin, uint8_t value)
{
    if (pin >= AIN_COUNT) return AIN_ERR_PARAM;
    if (ain_mode[pin] != AIN_MODE_DOUT) return AIN_ERR_STATE;

    if (value) {
        GPIO_SetBits(ain_port[pin], ain_pin[pin]);
    } else {
        GPIO_ResetBits(ain_port[pin], ain_pin[pin]);
    }
    return AIN_OK;
}

uint8_t AIN_ReadLevel(uint8_t pin)
{
    if (pin >= AIN_COUNT) return 0;
    return (uint8_t)(GPIO_ReadInputDataBit(ain_port[pin], ain_pin[pin]) ? 1 : 0);
}

void AIN_ReadAll(uint8_t *out48)
{
    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        uint8_t  mode = ain_mode[i];
        uint8_t  level = 0;
        uint16_t raw = 0;
        uint16_t mv = 0;

        if (mode == AIN_MODE_ADC) {
            raw = AIN_ReadAdc(i);
            mv  = AIN_AdcToMv(raw);
        } else {
            level = AIN_ReadLevel(i);
        }

        out48[i * 6 + 0] = mode;
        out48[i * 6 + 1] = level;
        out48[i * 6 + 2] = (uint8_t)(raw & 0xFF);
        out48[i * 6 + 3] = (uint8_t)(raw >> 8);
        out48[i * 6 + 4] = (uint8_t)(mv & 0xFF);
        out48[i * 6 + 5] = (uint8_t)(mv >> 8);
    }
}

void AIN_AdcScan(uint8_t mask, uint8_t *out16)
{
    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        uint16_t raw = 0;

        if ((mask & (1U << i)) && (ain_mode[i] == AIN_MODE_ADC)) {
            raw = AIN_ReadAdc(i);
        }
        out16[i * 2 + 0] = (uint8_t)(raw & 0xFF);
        out16[i * 2 + 1] = (uint8_t)(raw >> 8);
    }
}

/* ---------------- SPI1 主机 ---------------- */

static uint8_t spi_ready    = 0;
static uint8_t spi_cs_pin   = AIN_CS_NONE;
static uint8_t spi_cs_active = 0;

uint8_t AIN_SpiConfig(uint8_t prescaler, uint8_t cpol, uint8_t cpha,
                      uint8_t cs_pin, uint8_t cs_active)
{
    GPIO_InitTypeDef g = {0};
    SPI_InitTypeDef  s = {0};

    static const uint16_t presc_table[8] = {
        SPI_BaudRatePrescaler_2,   SPI_BaudRatePrescaler_4,
        SPI_BaudRatePrescaler_8,   SPI_BaudRatePrescaler_16,
        SPI_BaudRatePrescaler_32,  SPI_BaudRatePrescaler_64,
        SPI_BaudRatePrescaler_128, SPI_BaudRatePrescaler_256,
    };

    if ((prescaler > 7) || (cpol > 1) || (cpha > 1) || (cs_active > 1)) {
        return AIN_ERR_PARAM;
    }
    /* AIN5/6/7 固定为 SCK/MISO/MOSI，片选只能用 AIN0~AIN4 或不用 */
    if (!((cs_pin == AIN_CS_NONE) || (cs_pin <= 4))) {
        return AIN_ERR_PARAM;
    }

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA | RCC_APB2Periph_SPI1, ENABLE);

    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        slave_release_pin(i);
    }
    for (uint8_t i = 4; i < AIN_COUNT; i++) {
        counter_stop(i);
        pwm_stop(i);
    }
    if (cs_pin != AIN_CS_NONE) {
        counter_stop(cs_pin);
        pwm_stop(cs_pin);
    }

    /* PA5=SCK、PA7=MOSI 复用推挽；PA6=MISO 浮空输入 */
    g.GPIO_Pin   = GPIO_Pin_5 | GPIO_Pin_7;
    g.GPIO_Mode  = GPIO_Mode_AF_PP;
    g.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(GPIOA, &g);

    g.GPIO_Pin  = GPIO_Pin_6;
    g.GPIO_Mode = GPIO_Mode_IN_FLOATING;
    GPIO_Init(GPIOA, &g);

    s.SPI_Direction         = SPI_Direction_2Lines_FullDuplex;
    s.SPI_Mode              = SPI_Mode_Master;
    s.SPI_DataSize          = SPI_DataSize_8b;
    s.SPI_CPOL              = cpol ? SPI_CPOL_High : SPI_CPOL_Low;
    s.SPI_CPHA              = cpha ? SPI_CPHA_2Edge : SPI_CPHA_1Edge;
    s.SPI_NSS               = SPI_NSS_Soft;
    s.SPI_BaudRatePrescaler = presc_table[prescaler];
    s.SPI_FirstBit          = SPI_FirstBit_MSB;
    s.SPI_CRCPolynomial     = 7;

    SPI_Cmd(SPI1, DISABLE);
    SPI_Init(SPI1, &s);
    SPI_Cmd(SPI1, ENABLE);

    for (uint8_t i = 4; i < 8; i++) {
        ain_mode[i] = AIN_MODE_SPI;
    }

    spi_cs_pin    = cs_pin;
    spi_cs_active = cs_active;
    if (cs_pin != AIN_CS_NONE) {
        gpio_output(cs_pin, (uint8_t)(cs_active ? 0 : 1));
        ain_mode[cs_pin] = AIN_MODE_DOUT;
    }

    spi_ready = 1;
    return AIN_OK;
}

uint8_t AIN_SpiTransfer(const uint8_t *tx, uint8_t *rx, uint8_t len)
{
    if (!spi_ready) return AIN_ERR_STATE;
    if ((len == 0) || (tx == 0) || (rx == 0)) return AIN_ERR_PARAM;

    if (spi_cs_pin != AIN_CS_NONE) {
        if (spi_cs_active) {
            GPIO_SetBits(ain_port[spi_cs_pin], ain_pin[spi_cs_pin]);
        } else {
            GPIO_ResetBits(ain_port[spi_cs_pin], ain_pin[spi_cs_pin]);
        }
    }

    for (uint8_t i = 0; i < len; i++) {
        uint32_t guard = 20000;

        while ((SPI_I2S_GetFlagStatus(SPI1, SPI_I2S_FLAG_TXE) == RESET) &&
               (guard > 0)) {
            guard--;
        }
        if (guard == 0) break;

        SPI_I2S_SendData(SPI1, tx[i]);

        guard = 20000;
        while ((SPI_I2S_GetFlagStatus(SPI1, SPI_I2S_FLAG_RXNE) == RESET) &&
               (guard > 0)) {
            guard--;
        }
        if (guard == 0) {
            rx[i] = 0;
            break;
        }
        rx[i] = (uint8_t)SPI_I2S_ReceiveData(SPI1);
    }

    if (spi_cs_pin != AIN_CS_NONE) {
        if (spi_cs_active) {
            GPIO_ResetBits(ain_port[spi_cs_pin], ain_pin[spi_cs_pin]);
        } else {
            GPIO_SetBits(ain_port[spi_cs_pin], ain_pin[spi_cs_pin]);
        }
    }

    return AIN_OK;
}

/* ---------------- 软件 I2C 主机 ---------------- */

static uint8_t  i2c_scl_pin = 0;
static uint8_t  i2c_sda_pin = 1;
static uint16_t i2c_half_us = 5;
static uint8_t  i2c_ready   = 0;

static void i2c_delay(void)
{
    Delay_Us(i2c_half_us);
}

/* 开漏模拟：低=推挽输出 0；释放=上拉输入 */
static void i2c_low(uint8_t pin)
{
    gpio_output(pin, 0);
}

static void i2c_release(uint8_t pin)
{
    gpio_input(pin, AIN_PULL_UP);
}

static uint8_t i2c_level(uint8_t pin)
{
    return (uint8_t)(GPIO_ReadInputDataBit(ain_port[pin], ain_pin[pin]) ? 1 : 0);
}

static void i2c_start(void)
{
    i2c_release(i2c_sda_pin);
    i2c_release(i2c_scl_pin);
    i2c_delay();
    i2c_low(i2c_sda_pin);
    i2c_delay();
    i2c_low(i2c_scl_pin);
    i2c_delay();
}

static void i2c_stop(void)
{
    i2c_low(i2c_sda_pin);
    i2c_delay();
    i2c_release(i2c_scl_pin);
    i2c_delay();
    i2c_release(i2c_sda_pin);
    i2c_delay();
}

/* 返回 0=收到 ACK，1=NACK */
static uint8_t i2c_write_byte(uint8_t b)
{
    uint8_t ack;

    for (uint8_t i = 0; i < 8; i++) {
        if (b & 0x80) {
            i2c_release(i2c_sda_pin);
        } else {
            i2c_low(i2c_sda_pin);
        }
        b = (uint8_t)(b << 1);
        i2c_delay();
        i2c_release(i2c_scl_pin);
        i2c_delay();
        i2c_low(i2c_scl_pin);
        i2c_delay();
    }

    i2c_release(i2c_sda_pin);       /* 释放 SDA，读从机应答 */
    i2c_delay();
    i2c_release(i2c_scl_pin);
    i2c_delay();
    ack = (uint8_t)(i2c_level(i2c_sda_pin) ? 1 : 0);
    i2c_low(i2c_scl_pin);
    i2c_delay();

    return ack;
}

/* ack=1 时主机应答（继续读），0 时 NACK（最后一字节） */
static uint8_t i2c_read_byte(uint8_t ack)
{
    uint8_t v = 0;

    i2c_release(i2c_sda_pin);
    for (uint8_t i = 0; i < 8; i++) {
        v = (uint8_t)(v << 1);
        i2c_release(i2c_scl_pin);
        i2c_delay();
        v |= i2c_level(i2c_sda_pin);
        i2c_low(i2c_scl_pin);
        i2c_delay();
    }

    if (ack) {
        i2c_low(i2c_sda_pin);
    } else {
        i2c_release(i2c_sda_pin);
    }
    i2c_delay();
    i2c_release(i2c_scl_pin);
    i2c_delay();
    i2c_low(i2c_scl_pin);
    i2c_delay();

    return v;
}

uint8_t AIN_I2cConfig(uint8_t scl_pin, uint8_t sda_pin, uint16_t khz)
{
    if ((scl_pin >= AIN_COUNT) || (sda_pin >= AIN_COUNT) ||
        (scl_pin == sda_pin)) {
        return AIN_ERR_PARAM;
    }
    if (khz < 10)  khz = 10;
    if (khz > 400) khz = 400;

    slave_release_pin(scl_pin);
    slave_release_pin(sda_pin);
    counter_stop(scl_pin);
    counter_stop(sda_pin);
    pwm_stop(scl_pin);
    pwm_stop(sda_pin);

    i2c_scl_pin = scl_pin;
    i2c_sda_pin = sda_pin;
    i2c_half_us = (uint16_t)(500 / khz);
    if (i2c_half_us < 1) i2c_half_us = 1;

    i2c_release(scl_pin);
    i2c_release(sda_pin);

    ain_mode[scl_pin] = AIN_MODE_I2C;
    ain_mode[sda_pin] = AIN_MODE_I2C;

    i2c_ready = 1;
    return AIN_OK;
}

uint8_t AIN_I2cXfer(uint8_t addr, uint8_t op, const uint8_t *wr,
                    uint8_t wr_len, uint8_t *rd, uint8_t rd_len)
{
    if (!i2c_ready) return AIN_ERR_STATE;
    if ((addr > 0x7F) || (op > 2)) return AIN_ERR_PARAM;
    if ((op != 1) && (wr_len > 0) && (wr == 0)) return AIN_ERR_PARAM;
    if ((op != 0) && (rd_len > 0) && (rd == 0)) return AIN_ERR_PARAM;

    i2c_start();

    if (op == 1) {
        /* 纯读：直接发读地址 */
        if (i2c_write_byte((uint8_t)((addr << 1) | 1)) != 0) {
            i2c_stop();
            return AIN_ERR_STATE;
        }
    } else {
        if (i2c_write_byte((uint8_t)((addr << 1) | 0)) != 0) {
            i2c_stop();
            return AIN_ERR_STATE;
        }
        for (uint8_t i = 0; i < wr_len; i++) {
            if (i2c_write_byte(wr[i]) != 0) {
                i2c_stop();
                return AIN_ERR_STATE;
            }
        }
        if (op == 2) {
            i2c_start();
            if (i2c_write_byte((uint8_t)((addr << 1) | 1)) != 0) {
                i2c_stop();
                return AIN_ERR_STATE;
            }
        }
    }

    if (op != 0) {
        for (uint8_t i = 0; i < rd_len; i++) {
            rd[i] = i2c_read_byte((uint8_t)((i + 1) < rd_len));
        }
    }

    i2c_stop();
    return AIN_OK;
}

/* ---------------- USART2 ---------------- */

#define UART_RX_SIZE    256

static volatile uint8_t  uart_buf[UART_RX_SIZE];
static volatile uint16_t uart_head;
static volatile uint16_t uart_tail;
static uint8_t uart_ready = 0;

static void uart_push(uint8_t b)
{
    uint16_t next = (uint16_t)((uart_head + 1) % UART_RX_SIZE);

    if (next != uart_tail) {
        uart_buf[uart_head] = b;
        uart_head = next;
    }
}

void USART2_IRQHandler(void) __attribute__((interrupt("WCH-Interrupt-fast")));

void USART2_IRQHandler(void)
{
    if (USART_GetITStatus(USART2, USART_IT_RXNE) != RESET) {
        uart_push((uint8_t)USART_ReceiveData(USART2));
    }
    if (USART_GetFlagStatus(USART2, USART_FLAG_ORE) != RESET) {
        (void)USART_ReceiveData(USART2);
    }
}

uint8_t AIN_UartConfig(uint32_t baud)
{
    GPIO_InitTypeDef  g = {0};
    USART_InitTypeDef u = {0};
    NVIC_InitTypeDef  n = {0};

    if ((baud < 1200) || (baud > 3000000)) return AIN_ERR_PARAM;

    RCC_APB1PeriphClockCmd(RCC_APB1Periph_USART2, ENABLE);
    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA, ENABLE);

    slave_release_pin(2);
    slave_release_pin(3);
    counter_stop(2);
    counter_stop(3);
    pwm_stop(2);
    pwm_stop(3);

    /* TX = PA2 (AIN2)，RX = PA3 (AIN3) */
    g.GPIO_Pin   = GPIO_Pin_2;
    g.GPIO_Mode  = GPIO_Mode_AF_PP;
    g.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(GPIOA, &g);

    g.GPIO_Pin  = GPIO_Pin_3;
    g.GPIO_Mode = GPIO_Mode_IN_FLOATING;
    GPIO_Init(GPIOA, &g);

    u.USART_BaudRate            = baud;
    u.USART_WordLength          = USART_WordLength_8b;
    u.USART_StopBits            = USART_StopBits_1;
    u.USART_Parity              = USART_Parity_No;
    u.USART_Mode                = USART_Mode_Rx | USART_Mode_Tx;
    u.USART_HardwareFlowControl = USART_HardwareFlowControl_None;
    USART_Init(USART2, &u);

    uart_head = 0;
    uart_tail = 0;

    USART_ITConfig(USART2, USART_IT_RXNE, ENABLE);

    n.NVIC_IRQChannel                   = USART2_IRQn;
    n.NVIC_IRQChannelPreemptionPriority = 2;
    n.NVIC_IRQChannelSubPriority        = 0;
    n.NVIC_IRQChannelCmd                = ENABLE;
    NVIC_Init(&n);

    USART_Cmd(USART2, ENABLE);

    ain_mode[2] = AIN_MODE_UART;
    ain_mode[3] = AIN_MODE_UART;
    uart_ready = 1;
    return AIN_OK;
}

void AIN_UartWrite(const uint8_t *buf, uint8_t len)
{
    if (!uart_ready || (buf == 0)) return;

    for (uint8_t i = 0; i < len; i++) {
        uint32_t guard = 100000;

        while ((USART_GetFlagStatus(USART2, USART_FLAG_TXE) == RESET) &&
               (guard > 0)) {
            guard--;
        }
        if (guard == 0) return;
        USART_SendData(USART2, buf[i]);
    }
}

uint8_t AIN_UartRead(uint8_t *buf, uint8_t max)
{
    uint8_t n = 0;

    if (buf == 0) return 0;

    while ((n < max) && (uart_tail != uart_head)) {
        buf[n] = uart_buf[uart_tail];
        uart_tail = (uint16_t)((uart_tail + 1) % UART_RX_SIZE);
        n++;
    }
    return n;
}

/* ---------------- 共享 EXTI（软件片选 / 软件 I2C 从机） ---------------- */

static uint32_t exti_line_of(uint8_t pin)
{
    return (uint32_t)1U << pin;
}

static void exti_attach(uint8_t pin, uint32_t trigger)
{
    EXTI_InitTypeDef e = {0};
    NVIC_InitTypeDef n = {0};

    GPIO_EXTILineConfig(GPIO_PortSourceGPIOA, (uint16_t)pin);

    e.EXTI_Line    = exti_line_of(pin);
    e.EXTI_Mode    = EXTI_Mode_Interrupt;
    e.EXTI_Trigger = trigger;
    e.EXTI_LineCmd = ENABLE;
    EXTI_Init(&e);

    n.NVIC_IRQChannel                   = EXTI7_0_IRQn;
    n.NVIC_IRQChannelPreemptionPriority = 1;
    n.NVIC_IRQChannelSubPriority        = 0;
    n.NVIC_IRQChannelCmd                = ENABLE;
    NVIC_Init(&n);
}

static void exti_detach(uint8_t pin)
{
    EXTI_InitTypeDef e = {0};

    e.EXTI_Line    = exti_line_of(pin);
    e.EXTI_Mode    = EXTI_Mode_Interrupt;
    e.EXTI_Trigger = EXTI_Trigger_Rising_Falling;
    e.EXTI_LineCmd = DISABLE;
    EXTI_Init(&e);
    EXTI_ClearITPendingBit(exti_line_of(pin));
}

/* ---------------- 频率计 / 脉冲计数器（v1.3） ---------------- */

static void counter_stop(uint8_t pin)
{
    counter_state_t *c = &counter_state[pin];

    /* 先停计数再摘中断，避免残留边沿进入新配置 */
    if (c->mode != AIN_COUNTER_STOP) {
        c->mode = AIN_COUNTER_STOP;
        exti_detach(pin);
    }
    c->gate_ms    = 0;
    c->elapsed_ms = 0;
    c->window     = 0;
    c->freq_hz    = 0;
    c->done       = 0;
}

uint8_t AIN_CounterConfig(uint8_t pin, uint8_t mode, uint16_t gate_ms)
{
    counter_state_t *c;

    if ((pin >= AIN_COUNT) || (mode > AIN_COUNTER_COUNT)) return AIN_ERR_PARAM;
    if ((mode == AIN_COUNTER_FREQ) &&
        ((gate_ms < 10) || (gate_ms > 10000))) return AIN_ERR_PARAM;

    /* 新配置独占引脚；停止旧计数和 PWM，但停止命令保留累计值 */
    slave_release_pin(pin);
    pwm_stop(pin);
    counter_stop(pin);

    if (mode == AIN_COUNTER_STOP) {
        gpio_input(pin, AIN_PULL_NONE);
        ain_mode[pin] = AIN_MODE_DIN;
        return AIN_OK;
    }

    c = &counter_state[pin];
    c->total       = 0;
    c->last_count  = 0;
    c->window      = 0;
    c->freq_hz     = 0;
    c->elapsed_ms  = 0;
    c->done        = 0;
    c->gate_ms     = (mode == AIN_COUNTER_FREQ) ? gate_ms : 0;

    gpio_input(pin, AIN_PULL_NONE);
    ain_mode[pin] = AIN_MODE_DIN;
    c->mode = mode;
    EXTI_ClearITPendingBit(exti_line_of(pin));
    exti_attach(pin, EXTI_Trigger_Rising);
    return AIN_OK;
}

void AIN_CounterRead(uint8_t pin, uint8_t *out17)
{
    uint8_t  mode, done;
    uint16_t gate_ms;
    uint32_t freq_hz, last_count, total;
    counter_state_t *c;

    if ((pin >= AIN_COUNT) || (out17 == 0)) return;
    c = &counter_state[pin];

    /* 先取一致快照，u32 在 rv32 上单次读写原子 */
    __disable_irq();
    mode       = c->mode;
    gate_ms    = c->gate_ms;
    freq_hz    = c->freq_hz;
    last_count = c->last_count;
    total      = c->total;
    done       = c->done;
    c->done    = 0;
    __enable_irq();

    out17[0]  = pin;
    out17[1]  = mode;
    out17[2]  = (uint8_t)(gate_ms & 0xFF);
    out17[3]  = (uint8_t)(gate_ms >> 8);
    out17[4]  = (uint8_t)(freq_hz & 0xFF);
    out17[5]  = (uint8_t)((freq_hz >> 8) & 0xFF);
    out17[6]  = (uint8_t)((freq_hz >> 16) & 0xFF);
    out17[7]  = (uint8_t)(freq_hz >> 24);
    out17[8]  = (uint8_t)(last_count & 0xFF);
    out17[9]  = (uint8_t)((last_count >> 8) & 0xFF);
    out17[10] = (uint8_t)((last_count >> 16) & 0xFF);
    out17[11] = (uint8_t)(last_count >> 24);
    out17[12] = (uint8_t)(total & 0xFF);
    out17[13] = (uint8_t)((total >> 8) & 0xFF);
    out17[14] = (uint8_t)((total >> 16) & 0xFF);
    out17[15] = (uint8_t)(total >> 24);
    out17[16] = done;
}

/* ---------------- 软件 PWM / 方波（v1.3） ---------------- */

static void pwm_stop(uint8_t pin)
{
    pwm_state_t *p = &pwm_state[pin];

    if (!p->enabled) return;
    p->enabled = 0;
    if (pwm_active_count > 0) pwm_active_count--;
    p->period_ms = 0;
    p->on_ms     = 0;
    p->phase_ms  = 0;
}

uint8_t AIN_PwmConfig(uint8_t pin, uint8_t enable, uint16_t freq_hz, uint8_t duty)
{
    pwm_state_t *p;
    uint16_t period_ms, on_ms;

    if ((pin >= AIN_COUNT) || (enable > 1)) return AIN_ERR_PARAM;
    if (enable && (((freq_hz < 1) || (freq_hz > 500)) || (duty > 100))) {
        return AIN_ERR_PARAM;
    }
    if (enable && !pwm_state[pin].enabled &&
        (pwm_active_count >= AIN_PWM_MAX)) return AIN_ERR_STATE;

    slave_release_pin(pin);
    counter_stop(pin);
    pwm_stop(pin);

    if (!enable) {
        gpio_output(pin, 0);
        ain_mode[pin] = AIN_MODE_DOUT;
        return AIN_OK;
    }

    period_ms = (uint16_t)(1000U / freq_hz);
    if (period_ms < 2) period_ms = 2;
    on_ms = (uint16_t)(((uint32_t)period_ms * duty) / 100U);

    p = &pwm_state[pin];
    p->period_ms = period_ms;
    p->on_ms     = on_ms;
    p->phase_ms  = 0;
    gpio_output(pin, (uint8_t)(on_ms ? 1 : 0));
    ain_mode[pin] = AIN_MODE_DOUT;
    pwm_active_count++;
    p->enabled = 1;                /* 参数就绪后再开放节拍更新 */
    return AIN_OK;
}

/* ---------------- 通断测试与 1ms 钩子（v1.3） ---------------- */

void AIN_ContinuityTest(uint8_t pin, uint8_t *out3)
{
    uint8_t level;

    if ((pin >= AIN_COUNT) || (out3 == 0)) return;
    (void)AIN_SetMode(pin, AIN_MODE_DIN, AIN_PULL_UP);
    Delay_Ms(2);
    level = AIN_ReadLevel(pin);

    out3[0] = pin;
    out3[1] = (uint8_t)(level == 0);
    out3[2] = level;
}

void AIN_Tick1ms(void)
{
    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        counter_state_t *c = &counter_state[i];
        pwm_state_t *p = &pwm_state[i];

        if (c->mode == AIN_COUNTER_FREQ) {
            c->elapsed_ms++;
            if (c->elapsed_ms >= c->gate_ms) {
                uint32_t count = c->window;

                c->last_count = count;
                c->freq_hz    = (count * 1000U) / c->gate_ms;
                c->window     = 0;
                c->elapsed_ms = 0;
                c->done       = 1;
            }
        }

        if (p->enabled) {
            p->phase_ms++;
            if (p->phase_ms >= p->period_ms) p->phase_ms = 0;
            if (p->phase_ms < p->on_ms) {
                GPIO_SetBits(ain_port[i], ain_pin[i]);
            } else {
                GPIO_ResetBits(ain_port[i], ain_pin[i]);
            }
        }
    }
}

/* ---------------- SPI1 从机（软件片选） ---------------- */

#define SPIS_BUF_SIZE   64

static volatile uint8_t  spis_tx[SPIS_BUF_SIZE];
static volatile uint8_t  spis_rx[SPIS_BUF_SIZE];
static volatile uint8_t  spis_tx_len;
static volatile uint8_t  spis_tx_idx;
static volatile uint8_t  spis_rx_len;
static volatile uint8_t  spis_ovr;
static volatile uint8_t  spis_frames;
static volatile uint8_t  spis_ready;
static uint8_t           spis_nss_pin   = AIN_CS_NONE;
static uint8_t           spis_nss_active;

static void spis_reset_frame(void)
{
    spis_rx_len = 0;
    spis_tx_idx = 0;
    if (spis_tx_len > 0) {
        /* 预装第一字节，后续在 RXNE 中断里续传 */
        SPI_I2S_SendData(SPI1, spis_tx[0]);
        spis_tx_idx = 1;
    }
}

static void spis_rx_push(uint8_t v)
{
    if (spis_rx_len < SPIS_BUF_SIZE) {
        spis_rx[spis_rx_len++] = v;
    } else {
        spis_ovr = 1;
    }
}

void SPI1_IRQHandler(void) __attribute__((interrupt("WCH-Interrupt-fast")));

void SPI1_IRQHandler(void)
{
    if (SPI_I2S_GetITStatus(SPI1, SPI_I2S_IT_RXNE) != RESET) {
        spis_rx_push((uint8_t)SPI_I2S_ReceiveData(SPI1));

        /* 从机发送靠接收节拍驱动：收到一字节即装载下一字节 */
        if (spis_tx_idx < spis_tx_len) {
            SPI_I2S_SendData(SPI1, spis_tx[spis_tx_idx]);
            spis_tx_idx++;
        } else {
            SPI_I2S_SendData(SPI1, 0xFF);
        }
    }

    if (SPI_I2S_GetFlagStatus(SPI1, SPI_I2S_FLAG_OVR) != RESET) {
        spis_ovr = 1;
        (void)SPI1->DATAR;
        (void)SPI1->STATR;
    }
}

uint8_t AIN_SpiSlaveConfig(uint8_t cpol, uint8_t cpha,
                           uint8_t nss_pin, uint8_t nss_active)
{
    GPIO_InitTypeDef g = {0};
    SPI_InitTypeDef  s = {0};
    NVIC_InitTypeDef n = {0};

    if ((cpol > 1) || (cpha > 1) || (nss_active > 1)) return AIN_ERR_PARAM;
    if (!((nss_pin == AIN_CS_NONE) || (nss_pin <= 4))) return AIN_ERR_PARAM;

    /* 若之前在跑 SPI 主机，先关闭再切从机 */
    spi_ready = 0;

    if (spis_nss_pin != AIN_CS_NONE) {
        exti_detach(spis_nss_pin);
        spis_nss_pin = AIN_CS_NONE;
    }
    for (uint8_t i = 5; i < AIN_COUNT; i++) {
        counter_stop(i);
        pwm_stop(i);
    }
    if (nss_pin != AIN_CS_NONE) {
        counter_stop(nss_pin);
        pwm_stop(nss_pin);
    }

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA | RCC_APB2Periph_SPI1, ENABLE);

    /* PA5=SCK、PA7=MOSI 为输入；PA6=MISO 为复用推挽输出 */
    g.GPIO_Pin   = GPIO_Pin_5 | GPIO_Pin_7;
    g.GPIO_Mode  = GPIO_Mode_IN_FLOATING;
    g.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(GPIOA, &g);

    g.GPIO_Pin   = GPIO_Pin_6;
    g.GPIO_Mode  = GPIO_Mode_AF_PP;
    g.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(GPIOA, &g);

    s.SPI_Direction         = SPI_Direction_2Lines_FullDuplex;
    s.SPI_Mode              = SPI_Mode_Slave;
    s.SPI_DataSize          = SPI_DataSize_8b;
    s.SPI_CPOL              = cpol ? SPI_CPOL_High : SPI_CPOL_Low;
    s.SPI_CPHA              = cpha ? SPI_CPHA_2Edge : SPI_CPHA_1Edge;
    s.SPI_NSS               = SPI_NSS_Soft;
    s.SPI_BaudRatePrescaler = SPI_BaudRatePrescaler_2;
    s.SPI_FirstBit          = SPI_FirstBit_MSB;
    s.SPI_CRCPolynomial     = 7;

    SPI_Cmd(SPI1, DISABLE);
    SPI_Init(SPI1, &s);
    SPI_I2S_ITConfig(SPI1, SPI_I2S_IT_RXNE, ENABLE);
    SPI_Cmd(SPI1, ENABLE);

    spis_tx_len = 0;
    spis_tx_idx = 0;
    spis_rx_len = 0;
    spis_ovr    = 0;
    spis_frames = 0;

    spis_nss_pin    = nss_pin;
    spis_nss_active = nss_active;

    if (nss_pin != AIN_CS_NONE) {
        gpio_input(nss_pin, AIN_PULL_UP);
        exti_attach(nss_pin, EXTI_Trigger_Rising_Falling);
        ain_mode[nss_pin] = AIN_MODE_SPI;
    }

    for (uint8_t i = 4; i < 8; i++) {
        ain_mode[i] = AIN_MODE_SPI;
    }

    n.NVIC_IRQChannel                   = SPI1_IRQn;
    n.NVIC_IRQChannelPreemptionPriority = 1;
    n.NVIC_IRQChannelSubPriority        = 0;
    n.NVIC_IRQChannelCmd                = ENABLE;
    NVIC_Init(&n);

    spis_ready = 1;
    return AIN_OK;
}

uint8_t AIN_SpiSlaveLoadTx(const uint8_t *buf, uint8_t len)
{
    if (!spis_ready) return AIN_ERR_STATE;
    if ((buf == 0) || (len == 0) || (len > SPIS_BUF_SIZE)) return AIN_ERR_PARAM;

    for (uint8_t i = 0; i < len; i++) {
        spis_tx[i] = buf[i];
    }
    spis_tx_len = len;
    spis_tx_idx = 0;
    return AIN_OK;
}

uint8_t AIN_SpiSlaveReadRx(uint8_t *buf, uint8_t max)
{
    uint8_t n = 0;

    if (!spis_ready || (buf == 0)) return 0;

    while ((n < max) && (n < spis_rx_len)) {
        buf[n] = spis_rx[n];
        n++;
    }
    spis_rx_len = 0;
    spis_ovr    = 0;
    return n;
}

void AIN_SpiSlaveStatus(uint8_t *out5)
{
    if (out5 == 0) return;

    out5[0] = (uint8_t)(spis_ovr ? 1 : 0);
    out5[1] = spis_rx_len;
    out5[2] = spis_tx_len;
    out5[3] = spis_tx_idx;
    out5[4] = spis_frames;
}

/* ---------------- 软件 I2C 从机 ---------------- */

#define I2CS_BUF_SIZE   64

#define I2CS_IDLE       0
#define I2CS_ADDR       1
#define I2CS_RX         2
#define I2CS_ACK        3
#define I2CS_TX         4
#define I2CS_ACKIN      5

static volatile uint8_t  i2cs_state;
static volatile uint8_t  i2cs_bit;
static volatile uint8_t  i2cs_shift;
static volatile uint8_t  i2cs_out;
static volatile uint8_t  i2cs_match;
static volatile uint8_t  i2cs_rw;
static volatile uint8_t  i2cs_ack;
static volatile uint8_t  i2cs_rx[I2CS_BUF_SIZE];
static volatile uint8_t  i2cs_rx_len;
static volatile uint8_t  i2cs_tx[I2CS_BUF_SIZE];
static volatile uint8_t  i2cs_tx_len;
static volatile uint8_t  i2cs_tx_idx;
static volatile uint8_t  i2cs_frames;
static volatile uint8_t  i2cs_ready;
static uint8_t           i2cs_scl_pin = 0;
static uint8_t           i2cs_sda_pin = 1;
static uint8_t           i2cs_addr    = 0x20;

static void i2cs_drive(uint8_t value)
{
    if (value) {
        i2c_release(i2cs_sda_pin);
    } else {
        i2c_low(i2cs_sda_pin);
    }
}

static uint8_t i2cs_pop(void)
{
    if (i2cs_tx_idx < i2cs_tx_len) {
        return i2cs_tx[i2cs_tx_idx++];
    }
    return 0xFF;
}

static void i2cs_on_scl(void)
{
    uint8_t scl = i2c_level(i2cs_scl_pin);

    if (i2cs_state == I2CS_IDLE) return;

    if (scl) {
        /* 上升沿采样 */
        if ((i2cs_state == I2CS_ADDR) || (i2cs_state == I2CS_RX)) {
            if (i2cs_bit < 8) {
                i2cs_shift = (uint8_t)((i2cs_shift << 1) |
                                       (i2c_level(i2cs_sda_pin) ? 1 : 0));
                i2cs_bit++;
                if ((i2cs_bit == 8) && (i2cs_state == I2CS_RX)) {
                    if (i2cs_rx_len < I2CS_BUF_SIZE) {
                        i2cs_rx[i2cs_rx_len++] = i2cs_shift;
                    }
                }
            }
        } else if (i2cs_state == I2CS_ACKIN) {
            i2cs_ack = (uint8_t)(i2c_level(i2cs_sda_pin) ? 1 : 0);
        }
        return;
    }

    /* 下降沿驱动输出 */
    switch (i2cs_state) {
    case I2CS_ADDR:
    case I2CS_RX:
        if (i2cs_bit >= 8) {
            if (i2cs_state == I2CS_ADDR) {
                i2cs_match = (uint8_t)(((i2cs_shift >> 1) == i2cs_addr) ? 1 : 0);
                i2cs_rw    = (uint8_t)(i2cs_shift & 1);
            }
            i2cs_drive(i2cs_match ? 0 : 1);
            i2cs_state = I2CS_ACK;
        }
        break;

    case I2CS_ACK:
        i2cs_drive(1);
        i2cs_bit   = 0;
        i2cs_shift = 0;
        if (!i2cs_match) {
            i2cs_state = I2CS_IDLE;
        } else if (i2cs_rw) {
            i2cs_out   = i2cs_pop();
            i2cs_state = I2CS_TX;
            i2cs_drive((uint8_t)(i2cs_out & 0x80));
        } else {
            i2cs_state = I2CS_RX;
        }
        break;

    case I2CS_TX:
        i2cs_bit++;
        if (i2cs_bit < 8) {
            i2cs_out = (uint8_t)(i2cs_out << 1);
            i2cs_drive((uint8_t)(i2cs_out & 0x80));
        } else {
            i2cs_drive(1);
            i2cs_state = I2CS_ACKIN;
        }
        break;

    case I2CS_ACKIN:
        if (i2cs_ack) {
            i2cs_state = I2CS_IDLE;
        } else {
            i2cs_bit   = 0;
            i2cs_out   = i2cs_pop();
            i2cs_state = I2CS_TX;
            i2cs_drive((uint8_t)(i2cs_out & 0x80));
        }
        break;

    default:
        break;
    }
}

static void i2cs_on_sda(void)
{
    uint8_t sda;

    if (!i2c_level(i2cs_scl_pin)) return;    /* SCL 低时的 SDA 变化是数据 */

    sda = i2c_level(i2cs_sda_pin);

    if (sda) {
        /* STOP */
        i2cs_state = I2CS_IDLE;
        i2cs_frames++;
    } else {
        /* START / 重复 START */
        i2cs_state = I2CS_ADDR;
        i2cs_bit   = 0;
        i2cs_shift = 0;
        i2cs_out   = 0xFF;
        i2cs_match = 0;
        i2cs_rw    = 0;
        i2cs_ack   = 0;
        i2cs_tx_idx = 0;
        i2cs_rx_len = 0;
    }
}

uint8_t AIN_I2cSlaveConfig(uint8_t scl_pin, uint8_t sda_pin, uint8_t addr7)
{
    if ((scl_pin >= AIN_COUNT) || (sda_pin >= AIN_COUNT) ||
        (scl_pin == sda_pin) || (addr7 > 0x7F)) {
        return AIN_ERR_PARAM;
    }

    if (i2cs_ready) {
        exti_detach(i2cs_scl_pin);
        exti_detach(i2cs_sda_pin);
    }
    counter_stop(scl_pin);
    counter_stop(sda_pin);
    pwm_stop(scl_pin);
    pwm_stop(sda_pin);

    i2c_ready    = 0;                    /* 从机与软件 I2C 主机互斥 */
    i2cs_ready   = 0;
    i2cs_scl_pin = scl_pin;
    i2cs_sda_pin = sda_pin;
    i2cs_addr    = addr7;

    i2cs_state  = I2CS_IDLE;
    i2cs_bit    = 0;
    i2cs_shift  = 0;
    i2cs_out    = 0xFF;
    i2cs_match  = 0;
    i2cs_rw     = 0;
    i2cs_ack    = 0;
    i2cs_rx_len = 0;
    i2cs_tx_len = 0;
    i2cs_tx_idx = 0;
    i2cs_frames = 0;

    i2c_release(scl_pin);
    i2c_release(sda_pin);

    ain_mode[scl_pin] = AIN_MODE_I2C;
    ain_mode[sda_pin] = AIN_MODE_I2C;

    exti_attach(scl_pin, EXTI_Trigger_Rising_Falling);
    exti_attach(sda_pin, EXTI_Trigger_Rising_Falling);

    i2cs_ready = 1;
    return AIN_OK;
}

uint8_t AIN_I2cSlaveLoadTx(const uint8_t *buf, uint8_t len)
{
    if (!i2cs_ready) return AIN_ERR_STATE;
    if ((buf == 0) || (len == 0) || (len > I2CS_BUF_SIZE)) return AIN_ERR_PARAM;

    for (uint8_t i = 0; i < len; i++) {
        i2cs_tx[i] = buf[i];
    }
    i2cs_tx_len = len;
    i2cs_tx_idx = 0;
    return AIN_OK;
}

uint8_t AIN_I2cSlaveReadRx(uint8_t *buf, uint8_t max)
{
    uint8_t n = 0;

    if (!i2cs_ready || (buf == 0)) return 0;

    while ((n < max) && (n < i2cs_rx_len)) {
        buf[n] = i2cs_rx[n];
        n++;
    }
    i2cs_rx_len = 0;
    return n;
}

void AIN_I2cSlaveStatus(uint8_t *out5)
{
    if (out5 == 0) return;

    out5[0] = i2cs_state;
    out5[1] = i2cs_rx_len;
    out5[2] = i2cs_tx_len;
    out5[3] = i2cs_tx_idx;
    out5[4] = i2cs_frames;
}

/* ---------------- 共享 EXTI 中断 ---------------- */

/* 引脚被重新配置为普通模式时，解除从机对它的中断绑定 */
static void slave_release_pin(uint8_t pin)
{
    if (i2cs_ready && ((pin == i2cs_scl_pin) || (pin == i2cs_sda_pin))) {
        i2cs_ready = 0;
        i2cs_state = I2CS_IDLE;
        exti_detach(i2cs_scl_pin);
        exti_detach(i2cs_sda_pin);
    }
    if (spis_ready && (pin == spis_nss_pin) && (pin != AIN_CS_NONE)) {
        exti_detach(spis_nss_pin);
        spis_nss_pin = AIN_CS_NONE;
    }
}

void EXTI7_0_IRQHandler(void) __attribute__((interrupt("WCH-Interrupt-fast")));

void EXTI7_0_IRQHandler(void)
{
    /* 频率计与累计计数只挂上升沿，和其它从机共用本中断 */
    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        uint32_t line = exti_line_of(i);

        if ((counter_state[i].mode != AIN_COUNTER_STOP) &&
            (EXTI_GetITStatus(line) != RESET)) {
            EXTI_ClearITPendingBit(line);
            counter_state[i].total++;
            if (counter_state[i].mode == AIN_COUNTER_FREQ) {
                counter_state[i].window++;
            }
        }
    }

    if (i2cs_ready) {
        uint32_t scl_line = exti_line_of(i2cs_scl_pin);
        uint32_t sda_line = exti_line_of(i2cs_sda_pin);

        if (EXTI_GetITStatus(scl_line) != RESET) {
            EXTI_ClearITPendingBit(scl_line);
            i2cs_on_scl();
        }
        if (EXTI_GetITStatus(sda_line) != RESET) {
            EXTI_ClearITPendingBit(sda_line);
            i2cs_on_sda();
        }
    }

    if (spis_ready && (spis_nss_pin != AIN_CS_NONE)) {
        uint32_t line = exti_line_of(spis_nss_pin);

        if (EXTI_GetITStatus(line) != RESET) {
            EXTI_ClearITPendingBit(line);
            if (i2c_level(spis_nss_pin) == spis_nss_active) {
                spis_reset_frame();       /* 片选有效：新的一帧开始 */
            } else {
                spis_frames++;            /* 片选释放：帧结束 */
            }
        }
    }
}

/* ---------------- 逻辑分析仪 ---------------- */

#define LA_FAST_MIN_HZ      100000UL

static uint8_t  la_buf[AIN_LA_MAX_LEN];
static uint16_t la_len   = 1024;
static volatile uint16_t la_count;
static volatile uint8_t  la_state;
static uint32_t la_rate   = 1000;
static uint8_t  la_restore_mask;

static void la_timer_setup(uint32_t hz)
{
    TIM_TimeBaseInitTypeDef t = {0};
    uint32_t ticks = 48000000UL / hz;
    uint32_t p     = 1;

    if (ticks < 1) ticks = 1;
    while ((ticks / p) > 65536UL) p++;
    if ((ticks / p) < 1) {
        p = ticks;
    }

    RCC_APB1PeriphClockCmd(RCC_APB1Periph_TIM2, ENABLE);

    TIM_TimeBaseStructInit(&t);
    t.TIM_Period        = (uint16_t)((ticks / p) - 1);
    t.TIM_Prescaler     = (uint16_t)(p - 1);
    t.TIM_ClockDivision = TIM_CKD_DIV1;
    t.TIM_CounterMode   = TIM_CounterMode_Up;
    TIM_TimeBaseInit(TIM2, &t);

    TIM_ClearFlag(TIM2, TIM_FLAG_Update);
}

static void la_restore_pins(void)
{
    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        if ((la_restore_mask & (1U << i)) && (ain_mode[i] == AIN_MODE_DIN)) {
            gpio_analog(i);
            ain_mode[i] = AIN_MODE_ADC;
        }
    }
    la_restore_mask = 0;
}

static void la_finish(void)
{
    TIM_Cmd(TIM2, DISABLE);
    TIM_ITConfig(TIM2, TIM_IT_Update, DISABLE);
    la_state = AIN_LA_DONE;
    la_restore_pins();
}

uint8_t AIN_LaConfig(uint32_t rate_hz, uint16_t len)
{
    if ((rate_hz < 1) || (rate_hz > 1000000UL)) return AIN_ERR_PARAM;
    if ((len < 16) || (len > AIN_LA_MAX_LEN)) return AIN_ERR_PARAM;

    AIN_LaStop();
    la_rate = rate_hz;
    la_len  = len;
    la_count = 0;
    return AIN_OK;
}

void TIM2_UP_IRQHandler(void) __attribute__((interrupt("WCH-Interrupt-fast")));

void TIM2_UP_IRQHandler(void)
{
    if (TIM_GetITStatus(TIM2, TIM_IT_Update) != RESET) {
        TIM_ClearITPendingBit(TIM2, TIM_IT_Update);

        if (la_state == AIN_LA_RUNNING) {
            la_buf[la_count] = (uint8_t)(GPIOA->INDR & 0x00FFU);
            la_count++;
            if (la_count >= la_len) {
                la_finish();
            }
        }
    }
}

uint8_t AIN_LaStart(void)
{
    NVIC_InitTypeDef n = {0};

    if (la_state == AIN_LA_RUNNING) return AIN_ERR_STATE;

    la_count        = 0;
    la_restore_mask = 0;

    /* ADC 模式的引脚自动切成浮空数字输入，否则数字锁存恒为 0 */
    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        if (ain_mode[i] == AIN_MODE_ADC) {
            gpio_input(i, AIN_PULL_NONE);
            ain_mode[i] = AIN_MODE_DIN;
            la_restore_mask |= (uint8_t)(1U << i);
        }
    }

    la_timer_setup(la_rate);
    la_state = AIN_LA_RUNNING;

    if (la_rate > LA_FAST_MIN_HZ) {
        /* 高速档：忙等待轮询定时器标志，避免 1MHz 中断开销 */
        TIM_Cmd(TIM2, ENABLE);
        while (la_count < la_len) {
            while (TIM_GetFlagStatus(TIM2, TIM_FLAG_Update) == RESET) {
            }
            TIM_ClearFlag(TIM2, TIM_FLAG_Update);
            la_buf[la_count] = (uint8_t)(GPIOA->INDR & 0x00FFU);
            la_count++;
        }
        la_finish();
    } else {
        TIM_ITConfig(TIM2, TIM_IT_Update, ENABLE);
        n.NVIC_IRQChannel                   = TIM2_UP_IRQn;
        n.NVIC_IRQChannelPreemptionPriority = 1;
        n.NVIC_IRQChannelSubPriority        = 0;
        n.NVIC_IRQChannelCmd                = ENABLE;
        NVIC_Init(&n);
        TIM_Cmd(TIM2, ENABLE);
    }

    return AIN_OK;
}

void AIN_LaStop(void)
{
    TIM_Cmd(TIM2, DISABLE);
    TIM_ITConfig(TIM2, TIM_IT_Update, DISABLE);

    if (la_state == AIN_LA_RUNNING) {
        la_state = AIN_LA_IDLE;
    }
    la_restore_pins();
}

uint32_t AIN_LaRate(void)
{
    return la_rate;
}

uint16_t AIN_LaLength(void)
{
    return la_len;
}

uint16_t AIN_LaCount(void)
{
    return la_count;
}

uint8_t AIN_LaState(void)
{
    return la_state;
}

uint8_t AIN_LaRead(uint16_t offset, uint8_t *buf, uint8_t max)
{
    uint8_t n = 0;

    if (buf == 0) return 0;
    if (offset >= la_count) return 0;

    while ((n < max) && ((uint16_t)(offset + n) < la_count)) {
        buf[n] = la_buf[offset + n];
        n++;
    }
    return n;
}

/* ---------------- 电压表 ---------------- */

void AIN_VoltRead(uint8_t mask, uint8_t samples, uint8_t *out48)
{
    if (out48 == 0) return;
    if (samples < 1)  samples = 1;
    if (samples > 32) samples = 32;

    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        uint16_t vmin = 0xFFFF;
        uint16_t vmax = 0;
        uint32_t sum  = 0;

        if ((mask & (1U << i)) && (ain_mode[i] == AIN_MODE_ADC)) {
            for (uint8_t k = 0; k < samples; k++) {
                uint16_t raw = AIN_ReadAdc(i);

                if (raw < vmin) vmin = raw;
                if (raw > vmax) vmax = raw;
                sum += raw;
            }
        } else {
            vmin = 0;
            vmax = 0;
            sum  = 0;
        }

        uint16_t avg = (uint16_t)(sum / samples);

        out48[i * 6 + 0] = (uint8_t)(vmin & 0xFF);
        out48[i * 6 + 1] = (uint8_t)(vmin >> 8);
        out48[i * 6 + 2] = (uint8_t)(vmax & 0xFF);
        out48[i * 6 + 3] = (uint8_t)(vmax >> 8);
        out48[i * 6 + 4] = (uint8_t)(avg & 0xFF);
        out48[i * 6 + 5] = (uint8_t)(avg >> 8);
    }
}
