/**
 * @file    protocol.c
 * @brief   HID 帧协议实现（APP 模式）。
 *
 *  每个 HID OUT 报告为 64 字节，主循环按报告整包取出解析，因此不存在
 *  跨包帧；解析失败只丢弃当前报告，不会影响下一包。
 */
#include "protocol.h"
#include "usb_bulk.h"
#include "relay.h"
#include "ain.h"
#include "boot_meta.h"
#include "fw_version.h"

#include <string.h>

static volatile uint32_t now_ms;

/* ---------------- 工具 ---------------- */

static void put_u16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v & 0xFF);
    p[1] = (uint8_t)(v >> 8);
}

static void put_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xFF);
    p[1] = (uint8_t)((v >> 8) & 0xFF);
    p[2] = (uint8_t)((v >> 16) & 0xFF);
    p[3] = (uint8_t)((v >> 24) & 0xFF);
}

static uint32_t get_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t get_u16(const uint8_t *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

/* 发送一个 64 字节 HID IN 报告 */
static void reply(uint8_t cmd, uint8_t seq, uint8_t status,
                  const uint8_t *data, uint8_t len)
{
    uint8_t rep[PROTO_REPORT_LEN];

    if (len > PROTO_MAX_DATA) len = PROTO_MAX_DATA;

    memset(rep, 0x00, sizeof(rep));
    rep[0] = PROTO_HID_REPORT_IN;
    rep[1] = 0xA5;
    rep[2] = 0x5A;
    rep[3] = (uint8_t)(cmd | 0x80);
    rep[4] = seq;
    rep[5] = len;
    rep[6] = status;
    if ((data != 0) && (len > 0)) {
        memcpy(&rep[7], data, len);
    }

    uint8_t sum = 0;
    for (uint8_t i = 1; i <= (uint8_t)(6 + len); i++) {
        sum = (uint8_t)(sum + rep[i]);
    }
    rep[7 + len] = sum;

    USB_IO_Write(rep, PROTO_REPORT_LEN);
}

/* ---------------- 命令处理 ---------------- */

static void cmd_ping(uint8_t seq)
{
    uint8_t d[12];
    const char *name = "AIRELAY8";
    memcpy(d, name, 8);
    d[8]  = FW_VER_MAJOR;
    d[9]  = FW_VER_MINOR;
    d[10] = FW_VER_PATCH;
    d[11] = FW_BUILD_NO;
    reply(PROTO_CMD_PING, seq, PROTO_OK, d, sizeof(d));
}

static void cmd_info(uint8_t seq)
{
    uint8_t d[11];

    d[0] = RELAY_CH_COUNT;
    d[1] = FW_VER_MAJOR;
    d[2] = FW_VER_MINOR;
    d[3] = FW_VER_PATCH;
    d[4] = FW_BUILD_NO;
    put_u32(&d[5], now_ms / 1000U);
    d[9]  = RELAY_Mask();
    d[10] = RELAY_ActiveMask();

    reply(PROTO_CMD_INFO, seq, PROTO_OK, d, sizeof(d));
}

static void cmd_get_status(uint8_t seq)
{
    uint8_t d[2];
    d[0] = RELAY_Mask();
    d[1] = RELAY_ActiveMask();
    reply(PROTO_CMD_GET_STATUS, seq, PROTO_OK, d, sizeof(d));
}

static void cmd_relay_stats(uint8_t seq)
{
    uint8_t d[RELAY_CH_COUNT * 4 + 4];

    for (uint8_t i = 0; i < RELAY_CH_COUNT; i++) {
        put_u32(&d[i * 4], RELAY_OnCount((uint8_t)(i + 1)));
    }
    put_u32(&d[RELAY_CH_COUNT * 4], now_ms / 1000U);
    reply(PROTO_CMD_RELAY_STATS, seq, PROTO_OK, d, sizeof(d));
}

static void cmd_set_ch(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 2) { reply(PROTO_CMD_SET_CH, seq, PROTO_ERR_LEN, 0, 0); return; }
    if ((d[0] < 1) || (d[0] > RELAY_CH_COUNT)) {
        reply(PROTO_CMD_SET_CH, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }
    RELAY_Set(d[0], (uint8_t)(d[1] ? 1 : 0));
    reply(PROTO_CMD_SET_CH, seq, PROTO_OK, 0, 0);
}

static void cmd_set_all(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 1) { reply(PROTO_CMD_SET_ALL, seq, PROTO_ERR_LEN, 0, 0); return; }
    RELAY_SetAll(d[0]);
    reply(PROTO_CMD_SET_ALL, seq, PROTO_OK, 0, 0);
}

static void cmd_toggle(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 1) { reply(PROTO_CMD_TOGGLE, seq, PROTO_ERR_LEN, 0, 0); return; }
    if ((d[0] < 1) || (d[0] > RELAY_CH_COUNT)) {
        reply(PROTO_CMD_TOGGLE, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }
    RELAY_Toggle(d[0]);
    reply(PROTO_CMD_TOGGLE, seq, PROTO_OK, 0, 0);
}

static void cmd_set_cycle(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 12) { reply(PROTO_CMD_SET_CYCLE, seq, PROTO_ERR_LEN, 0, 0); return; }
    if ((d[0] < 1) || (d[0] > RELAY_CH_COUNT)) {
        reply(PROTO_CMD_SET_CYCLE, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }

    uint32_t on_ms  = get_u32(&d[2]);
    uint32_t off_ms = get_u32(&d[6]);
    uint16_t repeat = get_u16(&d[10]);

    if ((on_ms < 1) || (on_ms > 3600000U) || (off_ms > 3600000U)) {
        reply(PROTO_CMD_SET_CYCLE, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }

    RELAY_CycleStart(d[0], (uint8_t)(d[1] ? 1 : 0), on_ms, off_ms, repeat);
    reply(PROTO_CMD_SET_CYCLE, seq, PROTO_OK, 0, 0);
}

static void cmd_stop_cycle(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 1) { reply(PROTO_CMD_STOP_CYCLE, seq, PROTO_ERR_LEN, 0, 0); return; }
    if (d[0] > RELAY_CH_COUNT) {
        reply(PROTO_CMD_STOP_CYCLE, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }
    RELAY_CycleStop(d[0]);
    reply(PROTO_CMD_STOP_CYCLE, seq, PROTO_OK, 0, 0);
}

static void cmd_get_ch(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[20];
    uint32_t left = 0;

    if (len < 1) { reply(PROTO_CMD_GET_CH, seq, PROTO_ERR_LEN, 0, 0); return; }
    if ((d[0] < 1) || (d[0] > RELAY_CH_COUNT)) {
        reply(PROTO_CMD_GET_CH, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }

    const relay_ch_t *c = RELAY_Info(d[0]);

    if (c->active && ((int32_t)(c->deadline - now_ms) > 0)) {
        left = c->deadline - now_ms;
    }

    out[0] = d[0];
    out[1] = c->state;
    out[2] = c->active;
    out[3] = c->phase;
    put_u32(&out[4], c->on_ms);
    put_u32(&out[8], c->off_ms);
    put_u16(&out[12], c->repeat);
    put_u16(&out[14], c->remain);
    put_u32(&out[16], left);

    reply(PROTO_CMD_GET_CH, seq, PROTO_OK, out, sizeof(out));
}

static void cmd_all_off(uint8_t seq)
{
    RELAY_AllOff();
    reply(PROTO_CMD_ALL_OFF, seq, PROTO_OK, 0, 0);
}

static void cmd_enter_boot(uint8_t seq)
{
    reply(PROTO_CMD_ENTER_BOOT, seq, PROTO_OK, 0, 0);
    Delay_Ms(80);                        /* 等应答发完 */
    RELAY_AllOff();
    BOOT_META_RequestUpgrade();          /* BOOT 见升级标记后枚举 0x5761 */
    NVIC_SystemReset();
}

/* ---------------- AIN 扩展接口 ---------------- */

static void cmd_ain_info(uint8_t seq)
{
    uint8_t d[12];

    d[0] = AIN_COUNT;
    d[1] = 12;                           /* ADC 分辨率 */
    put_u16(&d[2], AIN_GetVrefMv());
    for (uint8_t i = 0; i < AIN_COUNT; i++) {
        d[4 + i] = AIN_GetMode(i);
    }
    reply(PROTO_CMD_AIN_INFO, seq, PROTO_OK, d, sizeof(d));
}

static void cmd_ain_read_all(uint8_t seq)
{
    uint8_t d[48];

    AIN_ReadAll(d);
    reply(PROTO_CMD_AIN_READ_ALL, seq, PROTO_OK, d, sizeof(d));
}

static void cmd_ain_set_mode(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 2) { reply(PROTO_CMD_AIN_SET_MODE, seq, PROTO_ERR_LEN, 0, 0); return; }
    if (d[0] >= AIN_COUNT) {
        reply(PROTO_CMD_AIN_SET_MODE, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }

    uint8_t status = AIN_SetMode(d[0], d[1], (uint8_t)((len >= 3) ? d[2] : 0));
    reply(PROTO_CMD_AIN_SET_MODE, seq, (uint8_t)(status ? status : PROTO_OK),
          0, 0);
}

static void cmd_ain_write(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 2) { reply(PROTO_CMD_AIN_WRITE, seq, PROTO_ERR_LEN, 0, 0); return; }
    if (d[0] >= AIN_COUNT) {
        reply(PROTO_CMD_AIN_WRITE, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }

    uint8_t status = AIN_Write(d[0], (uint8_t)(d[1] ? 1 : 0));
    reply(PROTO_CMD_AIN_WRITE, seq,
          (uint8_t)(status ? status : PROTO_OK), 0, 0);
}

static void cmd_ain_adc(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[17];

    if (len < 1) { reply(PROTO_CMD_AIN_ADC, seq, PROTO_ERR_LEN, 0, 0); return; }

    out[0] = d[0];
    AIN_AdcScan(d[0], &out[1]);
    reply(PROTO_CMD_AIN_ADC, seq, PROTO_OK, out, sizeof(out));
}

static void cmd_spi_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 5) { reply(PROTO_CMD_SPI_CFG, seq, PROTO_ERR_LEN, 0, 0); return; }

    uint8_t status = AIN_SpiConfig(d[0], d[1], d[2], d[3], d[4]);
    reply(PROTO_CMD_SPI_CFG, seq,
          (uint8_t)(status ? PROTO_ERR_PARAM : PROTO_OK), 0, 0);
}

static void cmd_spi_xfer(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t rx[PROTO_MAX_DATA];

    if ((len < 1) || (len > PROTO_MAX_DATA)) {
        reply(PROTO_CMD_SPI_XFER, seq, PROTO_ERR_LEN, 0, 0);
        return;
    }

    uint8_t status = AIN_SpiTransfer(d, rx, len);
    if (status) {
        reply(PROTO_CMD_SPI_XFER, seq, PROTO_ERR_STATE, 0, 0);
        return;
    }
    reply(PROTO_CMD_SPI_XFER, seq, PROTO_OK, rx, len);
}

static void cmd_i2c_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 4) { reply(PROTO_CMD_I2C_CFG, seq, PROTO_ERR_LEN, 0, 0); return; }

    uint8_t status = AIN_I2cConfig(d[0], d[1], get_u16(&d[2]));
    reply(PROTO_CMD_I2C_CFG, seq,
          (uint8_t)(status ? PROTO_ERR_PARAM : PROTO_OK), 0, 0);
}

static void cmd_i2c_xfer(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t rd[PROTO_MAX_DATA];

    /* [addr, op, wr_len, wr..., rd_len] */
    if (len < 4) { reply(PROTO_CMD_I2C_XFER, seq, PROTO_ERR_LEN, 0, 0); return; }

    uint8_t addr   = d[0];
    uint8_t op     = d[1];
    uint8_t wr_len = d[2];

    if (((uint16_t)wr_len + 4U) > (uint16_t)len) {
        reply(PROTO_CMD_I2C_XFER, seq, PROTO_ERR_LEN, 0, 0);
        return;
    }

    uint8_t rd_len = d[3 + wr_len];

    if ((op > 2) || (wr_len > PROTO_MAX_DATA) || (rd_len > PROTO_MAX_DATA)) {
        reply(PROTO_CMD_I2C_XFER, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }

    uint8_t status = AIN_I2cXfer(addr, op, &d[3], wr_len, rd, rd_len);
    if (status) {
        reply(PROTO_CMD_I2C_XFER, seq, PROTO_ERR_STATE, 0, 0);
        return;
    }
    reply(PROTO_CMD_I2C_XFER, seq, PROTO_OK, rd, rd_len);
}

static void cmd_uart_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 4) { reply(PROTO_CMD_UART_CFG, seq, PROTO_ERR_LEN, 0, 0); return; }

    uint8_t status = AIN_UartConfig(get_u32(d));
    reply(PROTO_CMD_UART_CFG, seq,
          (uint8_t)(status ? PROTO_ERR_PARAM : PROTO_OK), 0, 0);
}

static void cmd_uart_tx(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if ((len < 1) || (len > PROTO_MAX_DATA)) {
        reply(PROTO_CMD_UART_TX, seq, PROTO_ERR_LEN, 0, 0);
        return;
    }

    AIN_UartWrite(d, len);
    reply(PROTO_CMD_UART_TX, seq, PROTO_OK, 0, 0);
}

static void cmd_uart_rx(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[PROTO_MAX_DATA + 1];
    uint8_t max = PROTO_MAX_DATA - 1;       /* 首字节为长度，数据最多 55 */

    if ((len >= 1) && (d[0] > 0)) {
        max = (d[0] > (PROTO_MAX_DATA - 1)) ? (PROTO_MAX_DATA - 1) : d[0];
    }

    out[0] = AIN_UartRead(&out[1], max);
    reply(PROTO_CMD_UART_RX, seq, PROTO_OK, out, (uint8_t)(out[0] + 1));
}

static void cmd_adc_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 3) { reply(PROTO_CMD_ADC_CFG, seq, PROTO_ERR_LEN, 0, 0); return; }

    AIN_SetVref(get_u16(d));
    if (AIN_SetSampleTime(d[2]) != AIN_OK) {
        reply(PROTO_CMD_ADC_CFG, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }
    reply(PROTO_CMD_ADC_CFG, seq, PROTO_OK, 0, 0);
}

/* ---------------- AIN 从机 / 仪表 ---------------- */

static void cmd_la_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 6) { reply(PROTO_CMD_LA_CFG, seq, PROTO_ERR_LEN, 0, 0); return; }

    uint8_t status = AIN_LaConfig(get_u32(d), get_u16(&d[4]));
    reply(PROTO_CMD_LA_CFG, seq,
          (uint8_t)(status ? PROTO_ERR_PARAM : PROTO_OK), 0, 0);
}

static void cmd_la_start(uint8_t seq)
{
    uint8_t status = AIN_LaStart();
    reply(PROTO_CMD_LA_START, seq,
          (uint8_t)(status ? PROTO_ERR_STATE : PROTO_OK), 0, 0);
}

static void cmd_la_stop(uint8_t seq)
{
    AIN_LaStop();
    reply(PROTO_CMD_LA_STOP, seq, PROTO_OK, 0, 0);
}

static void cmd_la_status(uint8_t seq)
{
    uint8_t d[10];

    d[0] = AIN_LaState();
    d[1] = 0;                            /* 保留：采样位宽固定 8 位 */
    put_u32(&d[2], AIN_LaRate());
    put_u16(&d[6], AIN_LaCount());
    put_u16(&d[8], AIN_LaLength());

    reply(PROTO_CMD_LA_STATUS, seq, PROTO_OK, d, sizeof(d));
}

static void cmd_la_read(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[PROTO_MAX_DATA];

    if (len < 3) { reply(PROTO_CMD_LA_READ, seq, PROTO_ERR_LEN, 0, 0); return; }

    uint16_t offset = get_u16(d);
    uint8_t  max    = d[2];

    if (max > (PROTO_MAX_DATA - 3)) max = PROTO_MAX_DATA - 3;

    out[0] = (uint8_t)(offset & 0xFF);
    out[1] = (uint8_t)(offset >> 8);
    out[2] = AIN_LaRead(offset, &out[3], max);

    reply(PROTO_CMD_LA_READ, seq, PROTO_OK, out,
          (uint8_t)(out[2] + 3));
}

static void cmd_volt_read(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[50];

    if (len < 2) { reply(PROTO_CMD_VOLT_READ, seq, PROTO_ERR_LEN, 0, 0); return; }

    out[0] = d[0];
    out[1] = (uint8_t)((d[1] < 1) ? 1 : ((d[1] > 32) ? 32 : d[1]));
    AIN_VoltRead(d[0], out[1], &out[2]);

    reply(PROTO_CMD_VOLT_READ, seq, PROTO_OK, out, sizeof(out));
}

static void cmd_spi_slave_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 4) {
        reply(PROTO_CMD_SPI_SLAVE_CFG, seq, PROTO_ERR_LEN, 0, 0);
        return;
    }

    uint8_t status = AIN_SpiSlaveConfig(d[0], d[1], d[2], d[3]);
    reply(PROTO_CMD_SPI_SLAVE_CFG, seq,
          (uint8_t)(status ? PROTO_ERR_PARAM : PROTO_OK), 0, 0);
}

static void cmd_spi_slave_data(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[PROTO_MAX_DATA];

    if (len < 1) {
        reply(PROTO_CMD_SPI_SLAVE_DATA, seq, PROTO_ERR_LEN, 0, 0);
        return;
    }

    if (d[0] == 0) {                     /* 装 TX */
        uint8_t status = AIN_SpiSlaveLoadTx(&d[1], (uint8_t)(len - 1));
        reply(PROTO_CMD_SPI_SLAVE_DATA, seq,
              (uint8_t)(status ? PROTO_ERR_PARAM : PROTO_OK), 0, 0);
    } else if (d[0] == 1) {               /* 读 RX */
        out[0] = AIN_SpiSlaveReadRx(&out[1], PROTO_MAX_DATA - 1);
        reply(PROTO_CMD_SPI_SLAVE_DATA, seq, PROTO_OK, out,
              (uint8_t)(out[0] + 1));
    } else {                             /* 状态 */
        AIN_SpiSlaveStatus(out);
        reply(PROTO_CMD_SPI_SLAVE_DATA, seq, PROTO_OK, out, 5);
    }
}

static void cmd_i2c_slave_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 3) {
        reply(PROTO_CMD_I2C_SLAVE_CFG, seq, PROTO_ERR_LEN, 0, 0);
        return;
    }

    uint8_t status = AIN_I2cSlaveConfig(d[0], d[1], d[2]);
    reply(PROTO_CMD_I2C_SLAVE_CFG, seq,
          (uint8_t)(status ? PROTO_ERR_PARAM : PROTO_OK), 0, 0);
}

static void cmd_i2c_slave_data(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[PROTO_MAX_DATA];

    if (len < 1) {
        reply(PROTO_CMD_I2C_SLAVE_DATA, seq, PROTO_ERR_LEN, 0, 0);
        return;
    }

    if (d[0] == 0) {
        uint8_t status = AIN_I2cSlaveLoadTx(&d[1], (uint8_t)(len - 1));
        reply(PROTO_CMD_I2C_SLAVE_DATA, seq,
              (uint8_t)(status ? PROTO_ERR_PARAM : PROTO_OK), 0, 0);
    } else if (d[0] == 1) {
        out[0] = AIN_I2cSlaveReadRx(&out[1], PROTO_MAX_DATA - 1);
        reply(PROTO_CMD_I2C_SLAVE_DATA, seq, PROTO_OK, out,
              (uint8_t)(out[0] + 1));
    } else {
        AIN_I2cSlaveStatus(out);
        reply(PROTO_CMD_I2C_SLAVE_DATA, seq, PROTO_OK, out, 5);
    }
}

/* ---------------- v1.3 计数 / PWM / 通断测试 ---------------- */

static void cmd_counter_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 4) { reply(PROTO_CMD_COUNTER_CFG, seq, PROTO_ERR_LEN, 0, 0); return; }

    uint8_t status = AIN_CounterConfig(d[0], d[1], get_u16(&d[2]));
    reply(PROTO_CMD_COUNTER_CFG, seq, (uint8_t)(status ? status : PROTO_OK), 0, 0);
}

static void cmd_counter_read(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[17];

    if (len < 1) { reply(PROTO_CMD_COUNTER_READ, seq, PROTO_ERR_LEN, 0, 0); return; }
    if (d[0] >= AIN_COUNT) {
        reply(PROTO_CMD_COUNTER_READ, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }

    AIN_CounterRead(d[0], out);
    reply(PROTO_CMD_COUNTER_READ, seq, PROTO_OK, out, sizeof(out));
}

static void cmd_pwm_cfg(uint8_t seq, const uint8_t *d, uint8_t len)
{
    if (len < 5) { reply(PROTO_CMD_PWM_CFG, seq, PROTO_ERR_LEN, 0, 0); return; }

    uint8_t status = AIN_PwmConfig(d[0], d[1], get_u16(&d[2]), d[4]);
    reply(PROTO_CMD_PWM_CFG, seq, (uint8_t)(status ? status : PROTO_OK), 0, 0);
}

static void cmd_cont_test(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t out[3];

    if (len < 1) { reply(PROTO_CMD_CONT_TEST, seq, PROTO_ERR_LEN, 0, 0); return; }
    if (d[0] >= AIN_COUNT) {
        reply(PROTO_CMD_CONT_TEST, seq, PROTO_ERR_PARAM, 0, 0);
        return;
    }

    AIN_ContinuityTest(d[0], out);
    reply(PROTO_CMD_CONT_TEST, seq, PROTO_OK, out, sizeof(out));
}

/* ---------------- 帧解析 ---------------- */

static void handle_frame(const uint8_t *f, uint8_t n)
{
    uint8_t cmd, seq, len, sum;

    if (n < 6) return;
    if ((f[0] != 0xA5) || (f[1] != 0x5A)) return;

    cmd = f[2];
    seq = f[3];
    len = f[4];

    if ((len > PROTO_MAX_DATA) || ((uint8_t)(len + 6) > n)) {
        reply(cmd, seq, PROTO_ERR_LEN, 0, 0);
        return;
    }

    sum = 0;
    for (uint8_t i = 0; i < (uint8_t)(5 + len); i++) {
        sum = (uint8_t)(sum + f[i]);
    }
    if (sum != f[5 + len]) {
        reply(cmd, seq, PROTO_ERR_CHECKSUM, 0, 0);
        return;
    }

    switch (cmd) {
    case PROTO_CMD_PING:        cmd_ping(seq); break;
    case PROTO_CMD_INFO:        cmd_info(seq); break;
    case PROTO_CMD_GET_STATUS:  cmd_get_status(seq); break;
    case PROTO_CMD_SET_CH:      cmd_set_ch(seq, &f[5], len); break;
    case PROTO_CMD_SET_ALL:     cmd_set_all(seq, &f[5], len); break;
    case PROTO_CMD_TOGGLE:      cmd_toggle(seq, &f[5], len); break;
    case PROTO_CMD_SET_CYCLE:   cmd_set_cycle(seq, &f[5], len); break;
    case PROTO_CMD_STOP_CYCLE:  cmd_stop_cycle(seq, &f[5], len); break;
    case PROTO_CMD_GET_CH:      cmd_get_ch(seq, &f[5], len); break;
    case PROTO_CMD_ALL_OFF:     cmd_all_off(seq); break;
    case PROTO_CMD_ENTER_BOOT:  cmd_enter_boot(seq); break;
    case PROTO_CMD_RELAY_STATS: cmd_relay_stats(seq); break;

    case PROTO_CMD_AIN_INFO:     cmd_ain_info(seq); break;
    case PROTO_CMD_AIN_READ_ALL: cmd_ain_read_all(seq); break;
    case PROTO_CMD_AIN_SET_MODE: cmd_ain_set_mode(seq, &f[5], len); break;
    case PROTO_CMD_AIN_WRITE:    cmd_ain_write(seq, &f[5], len); break;
    case PROTO_CMD_AIN_ADC:      cmd_ain_adc(seq, &f[5], len); break;
    case PROTO_CMD_SPI_CFG:      cmd_spi_cfg(seq, &f[5], len); break;
    case PROTO_CMD_SPI_XFER:     cmd_spi_xfer(seq, &f[5], len); break;
    case PROTO_CMD_I2C_CFG:      cmd_i2c_cfg(seq, &f[5], len); break;
    case PROTO_CMD_I2C_XFER:     cmd_i2c_xfer(seq, &f[5], len); break;
    case PROTO_CMD_UART_CFG:     cmd_uart_cfg(seq, &f[5], len); break;
    case PROTO_CMD_UART_TX:      cmd_uart_tx(seq, &f[5], len); break;
    case PROTO_CMD_UART_RX:      cmd_uart_rx(seq, &f[5], len); break;
    case PROTO_CMD_ADC_CFG:      cmd_adc_cfg(seq, &f[5], len); break;

    case PROTO_CMD_LA_CFG:        cmd_la_cfg(seq, &f[5], len); break;
    case PROTO_CMD_LA_START:      cmd_la_start(seq); break;
    case PROTO_CMD_LA_STOP:       cmd_la_stop(seq); break;
    case PROTO_CMD_LA_STATUS:     cmd_la_status(seq); break;
    case PROTO_CMD_LA_READ:       cmd_la_read(seq, &f[5], len); break;
    case PROTO_CMD_VOLT_READ:     cmd_volt_read(seq, &f[5], len); break;
    case PROTO_CMD_SPI_SLAVE_CFG: cmd_spi_slave_cfg(seq, &f[5], len); break;
    case PROTO_CMD_SPI_SLAVE_DATA: cmd_spi_slave_data(seq, &f[5], len); break;
    case PROTO_CMD_I2C_SLAVE_CFG: cmd_i2c_slave_cfg(seq, &f[5], len); break;
    case PROTO_CMD_I2C_SLAVE_DATA: cmd_i2c_slave_data(seq, &f[5], len); break;
    case PROTO_CMD_COUNTER_CFG:   cmd_counter_cfg(seq, &f[5], len); break;
    case PROTO_CMD_COUNTER_READ:  cmd_counter_read(seq, &f[5], len); break;
    case PROTO_CMD_PWM_CFG:       cmd_pwm_cfg(seq, &f[5], len); break;
    case PROTO_CMD_CONT_TEST:     cmd_cont_test(seq, &f[5], len); break;

    default:
        reply(cmd, seq, PROTO_ERR_CMD, 0, 0);
        break;
    }
}

/* ---------------- 公共接口 ---------------- */

void PROTO_Init(void)
{
    now_ms = 0;
}

void PROTO_Poll(void)
{
    uint8_t rep[PROTO_REPORT_LEN];

    while (USB_IO_RxAvailable() >= PROTO_REPORT_LEN) {
        if (USB_IO_Read(rep, PROTO_REPORT_LEN) != PROTO_REPORT_LEN) break;
        if (rep[0] == PROTO_HID_REPORT_OUT) {
            handle_frame(&rep[1], (uint8_t)(PROTO_REPORT_LEN - 1));
        }
    }
}

void PROTO_TimeTick(void)
{
    now_ms++;
}

uint32_t PROTO_Now(void)
{
    return now_ms;
}

