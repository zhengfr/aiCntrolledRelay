/********************************** (C) COPYRIGHT *******************************
 * File Name          : boot_main.c
 * @brief   AI 继电器 BOOT（0x0000~0x1FFF，8KB），USB HID 免驱在线升级。
 *
 *  职责：
 *    1. 上电先检查升级记录：APP 有效且无升级请求时，以"复位态"直接跳到 APP；
 *    2. 需要升级时才配置时钟/CSR/USB，以 PID 0x5761 枚举；
 *    3. 接收 HID 帧命令，只擦写 APP 区（0x2000~0xEFFF）；
 *    4. 全部数据 CRC32 校验通过后写入有效标记并重启。
 *
 *  升级命令（HID 报告负载帧：A5 5A | cmd | seq | len | data | sum8）：
 *    0x20 BEGIN  size(u32) + crc32(u32)  -> 擦除 APP 区
 *    0x21 DATA   seq(u8) + 54 字节数据   -> 写入并累计 CRC
 *    0x22 END                            -> 校验 CRC、写有效标记、重启
 *    0x23 ABORT                          -> 放弃本次升级
 *    0x24 REBOOT                         -> 直接重启回 APP
 *    0x01 PING                           -> "AIRELBOOT" + 版本
 *******************************************************************************/
#include "debug.h"
#include "usb_bulk.h"
#include "ch32x035_usbfs_device.h"
#include "boot_meta.h"
#include "fw_version.h"
#include <string.h>

/* BOOT 专用：显式配置 48MHz 时钟 */
extern void SystemInit_Clock(void);

/* startup 定义的中断向量基址，BOOT 升级模式下需要自己设置 mtvec */
extern uint32_t _vector_base;

#define BOOT_HID_REPORT_IN      0x01
#define BOOT_HID_REPORT_OUT     0x02
#define BOOT_REPORT_LEN         64
#define BOOT_MAX_DATA           56
#define BOOT_CHUNK              54          /* 每包固件数据字节数 */

#define CMD_PING                0x01
#define CMD_FW_BEGIN            0x20
#define CMD_FW_DATA             0x21
#define CMD_FW_END              0x22
#define CMD_FW_ABORT            0x23
#define CMD_REBOOT              0x24

#define ST_OK                   0x00
#define ST_ERR_CMD              0x01
#define ST_ERR_PARAM            0x02
#define ST_ERR_LEN              0x03
#define ST_ERR_SUM              0x04
#define ST_ERR_STATE            0x05
#define ST_ERR_FLASH            0x06
#define ST_ERR_CRC              0x07

#define BOOT_IDLE_TIMEOUT       10000U      /* 收到升级请求后等待 BEGIN 的时间 */

static volatile uint32_t tick_ms;

static uint32_t app_size;
static uint32_t app_crc_expected;
static uint32_t app_crc;
static uint32_t app_received;
static uint16_t expected_seq;
static uint8_t  updating;
static uint8_t  begun;              /* 已执行 BEGIN（APP 区已被擦除） */

static uint8_t  page_buf[256];
static uint16_t page_len;
static uint32_t page_base;

/* ---------------- 中断 ---------------- */

void NMI_Handler(void) __attribute__((interrupt("WCH-Interrupt-fast")));
void HardFault_Handler(void) __attribute__((interrupt("WCH-Interrupt-fast")));
void TIM3_IRQHandler(void) __attribute__((interrupt("WCH-Interrupt-fast")));

void NMI_Handler(void)
{
    while (1) { }
}

void HardFault_Handler(void)
{
    NVIC_SystemReset();
    while (1) { }
}

void TIM3_IRQHandler(void)
{
    if (TIM_GetITStatus(TIM3, TIM_IT_Update) != RESET) {
        TIM_ClearITPendingBit(TIM3, TIM_IT_Update);
        tick_ms++;
    }
}

/* ---------------- 工具 ---------------- */

static void timer_init(void)
{
    TIM_TimeBaseInitTypeDef t = {0};
    NVIC_InitTypeDef n = {0};

    RCC_APB1PeriphClockCmd(RCC_APB1Periph_TIM3, ENABLE);

    t.TIM_Period        = 999;
    t.TIM_Prescaler     = 47;           /* 48MHz / 48 = 1MHz */
    t.TIM_ClockDivision = TIM_CKD_DIV1;
    t.TIM_CounterMode   = TIM_CounterMode_Up;
    TIM_TimeBaseInit(TIM3, &t);

    TIM_ITConfig(TIM3, TIM_IT_Update, ENABLE);

    n.NVIC_IRQChannel                   = TIM3_IRQn;
    n.NVIC_IRQChannelPreemptionPriority = 1;
    n.NVIC_IRQChannelSubPriority        = 1;
    n.NVIC_IRQChannelCmd                = ENABLE;
    NVIC_Init(&n);

    TIM_Cmd(TIM3, ENABLE);
}

static uint32_t rd32le(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void boot_reply(uint8_t cmd, uint8_t seq, uint8_t status,
                       const uint8_t *data, uint8_t len)
{
    uint8_t rep[BOOT_REPORT_LEN];

    if (len > BOOT_MAX_DATA) len = BOOT_MAX_DATA;

    memset(rep, 0x00, sizeof(rep));
    rep[0] = BOOT_HID_REPORT_IN;
    rep[1] = 0xA5;
    rep[2] = 0x5A;
    rep[3] = (uint8_t)(cmd | 0x80);
    rep[4] = seq;
    rep[5] = len;
    rep[6] = status;
    if ((data != 0) && (len > 0)) memcpy(&rep[7], data, len);

    uint8_t sum = 0;
    for (uint8_t i = 1; i <= (uint8_t)(6 + len); i++) {
        sum = (uint8_t)(sum + rep[i]);
    }
    rep[7 + len] = sum;

    USB_IO_Write(rep, BOOT_REPORT_LEN);
}

static int app_looks_flashed(void)
{
    uint32_t w0 = *(volatile uint32_t *)BOOT_APP_ADDR;

    if ((w0 == 0xFFFFFFFFU) || (w0 == 0U)) return 0;
    return (w0 & 0x7FU) == 0x6FU;
}

/* 纯汇编跳转：不修改任何 CSR，保持复位态直接进入 APP */
static void jump_to_app(void)
{
    __asm__ volatile(
        "lui t0, 2\n"
        "jr t0\n"
    );
    __builtin_unreachable();
}

static void boot_hardware_init(void)
{
    uint32_t vec_base = (uint32_t)&_vector_base;

    SystemInit_Clock();

    __asm__ volatile("li t0, 0x1f; csrw 0xbc0, t0");
    __asm__ volatile("li t0, 0x3;  csrw 0x804, t0");
    __asm__ volatile("li t0, 0x88; csrw mstatus, t0");
    __asm__ volatile("csrw mtvec, %0" :: "r"(vec_base | 3U));

    NVIC_PriorityGroupConfig(NVIC_PriorityGroup_1);
    SystemCoreClockUpdate();
    Delay_Init();
    timer_init();
    USB_IO_Init();
}

/* ---------------- 升级流程 ---------------- */

static void do_begin(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint32_t size, crc;

    if (len < 8) { boot_reply(CMD_FW_BEGIN, seq, ST_ERR_LEN, 0, 0); return; }

    size = rd32le(d);
    crc  = rd32le(d + 4);

    if ((size == 0) || (size > BOOT_APP_MAX_SIZE)) {
        boot_reply(CMD_FW_BEGIN, seq, ST_ERR_PARAM, 0, 0);
        return;
    }

    /* 先作废旧记录，掉电中断时不会误跳转半成品 APP */
    BOOT_META_Write(0, 0, 0);
    BOOT_FlashEraseApp(size);

    app_size         = size;
    app_crc_expected = crc;
    app_crc          = 0;
    app_received     = 0;
    expected_seq     = 0;
    page_len         = 0;
    page_base        = 0;
    updating         = 1;
    begun            = 1;

    boot_reply(CMD_FW_BEGIN, seq, ST_OK, 0, 0);
}

static void do_data(uint8_t seq, const uint8_t *d, uint8_t len)
{
    uint8_t pkt_seq;
    uint8_t n;

    if (!updating) { boot_reply(CMD_FW_DATA, seq, ST_ERR_STATE, 0, 0); return; }
    if (len < 2)   { boot_reply(CMD_FW_DATA, seq, ST_ERR_LEN, 0, 0); return; }

    pkt_seq = d[0];
    n       = (uint8_t)(len - 1);

    /* 'K' 丢失后上位机重发同一包：已收过则直接确认 */
    if ((expected_seq > 0) && (pkt_seq == (uint8_t)(expected_seq - 1))) {
        boot_reply(CMD_FW_DATA, seq, ST_OK, 0, 0);
        return;
    }
    if (pkt_seq != (uint8_t)expected_seq) {
        boot_reply(CMD_FW_DATA, seq, ST_ERR_STATE, 0, 0);
        return;
    }
    if ((uint32_t)n > (app_size - app_received)) {
        boot_reply(CMD_FW_DATA, seq, ST_ERR_PARAM, 0, 0);
        return;
    }

    for (uint8_t i = 0; i < n; i++) {
        page_buf[page_len] = d[1 + i];
        page_len++;
        if (page_len >= 256) {
            if (!BOOT_FlashWrite256(page_base, page_buf)) {
                updating = 0;
                boot_reply(CMD_FW_DATA, seq, ST_ERR_FLASH, 0, 0);
                return;
            }
            page_base += 256;
            page_len = 0;
        }
    }

    app_crc = BOOT_CRC32_Update(app_crc, &d[1], n);
    app_received += n;
    expected_seq++;

    boot_reply(CMD_FW_DATA, seq, ST_OK, 0, 0);
}

static void do_end(uint8_t seq)
{
    if (!updating) { boot_reply(CMD_FW_END, seq, ST_ERR_STATE, 0, 0); return; }

    /* 补齐最后一页 */
    if (page_len > 0) {
        memset(&page_buf[page_len], 0xFF, (size_t)(256 - page_len));
        if (!BOOT_FlashWrite256(page_base, page_buf)) {
            updating = 0;
            boot_reply(CMD_FW_END, seq, ST_ERR_FLASH, 0, 0);
            return;
        }
        page_len = 0;
    }

    if ((app_received < app_size) || (app_crc != app_crc_expected)) {
        updating = 0;
        boot_reply(CMD_FW_END, seq, ST_ERR_CRC, 0, 0);
        return;
    }

    if (!BOOT_META_Write(app_size, app_crc, BOOT_FLAG_VALID)) {
        updating = 0;
        boot_reply(CMD_FW_END, seq, ST_ERR_FLASH, 0, 0);
        return;
    }

    updating = 0;
    boot_reply(CMD_FW_END, seq, ST_OK, 0, 0);
    Delay_Ms(100);
    NVIC_SystemReset();
}

static void do_reboot(uint8_t seq)
{
    boot_reply(CMD_REBOOT, seq, ST_OK, 0, 0);
    Delay_Ms(50);
    NVIC_SystemReset();
}

static void handle_frame(const uint8_t *f, uint8_t n)
{
    uint8_t cmd, seq, len, sum;

    if (n < 6) return;
    if ((f[0] != 0xA5) || (f[1] != 0x5A)) return;

    cmd = f[2];
    seq = f[3];
    len = f[4];

    if ((len > BOOT_MAX_DATA) || ((uint8_t)(len + 6) > n)) {
        boot_reply(cmd, seq, ST_ERR_LEN, 0, 0);
        return;
    }

    sum = 0;
    for (uint8_t i = 0; i < (uint8_t)(5 + len); i++) {
        sum = (uint8_t)(sum + f[i]);
    }
    if (sum != f[5 + len]) {
        boot_reply(cmd, seq, ST_ERR_SUM, 0, 0);
        return;
    }

    switch (cmd) {
    case CMD_PING: {
        uint8_t d[13];
        memcpy(d, "AIRELBOOT", 9);
        d[9]  = FW_VER_MAJOR;
        d[10] = FW_VER_MINOR;
        d[11] = FW_VER_PATCH;
        d[12] = FW_BUILD_NO;
        boot_reply(CMD_PING, seq, ST_OK, d, sizeof(d));
        break;
    }
    case CMD_FW_BEGIN: do_begin(seq, &f[5], len); break;
    case CMD_FW_DATA:  do_data(seq, &f[5], len);  break;
    case CMD_FW_END:   do_end(seq);               break;
    case CMD_FW_ABORT:
        updating = 0;
        boot_reply(CMD_FW_ABORT, seq, ST_OK, 0, 0);
        break;
    case CMD_REBOOT:   do_reboot(seq);            break;
    default:
        boot_reply(cmd, seq, ST_ERR_CMD, 0, 0);
        break;
    }
}

/* ---------------- 主程序 ---------------- */

int main(void)
{
    boot_meta_t meta;
    int have;
    int valid = 0;
    uint32_t t0;
    uint8_t rep[BOOT_REPORT_LEN];

    /* 路径 1：复位态下只读 META，判断是否直接跳 APP */
    have = BOOT_META_Get(&meta);
    if (have && (meta.flags & BOOT_FLAG_VALID) &&
        (meta.app_size > 0) && (meta.app_size <= BOOT_APP_MAX_SIZE) &&
        (BOOT_CRC32((const void *)BOOT_APP_ADDR, meta.app_size) == meta.app_crc)) {
        valid = 1;
    }
    if (valid && !(meta.flags & BOOT_FLAG_UPGRADE)) jump_to_app();
    if (!have && app_looks_flashed()) jump_to_app();
    if (have && !(meta.flags & BOOT_FLAG_UPGRADE) && (meta.app_size > 0) &&
        app_looks_flashed()) jump_to_app();

    /* 路径 2：留在 BOOT 升级。此时才配置时钟、CSR 和 USB。 */
    boot_hardware_init();

    updating  = 0;
    begun     = 0;
    page_len  = 0;
    page_base = 0;
    t0 = tick_ms;

    while (1) {
        /* 收到升级请求后长时间没有 BEGIN：回退到 APP（若仍可用）。
         * BEGIN 之后 APP 已被擦除，绝对不能回退，只能停留在 BOOT。 */
        if (valid && (meta.flags & BOOT_FLAG_UPGRADE) && !begun && !updating &&
            ((uint32_t)(tick_ms - t0) > BOOT_IDLE_TIMEOUT)) {
            BOOT_META_Write(meta.app_size, meta.app_crc, BOOT_FLAG_VALID);
            jump_to_app();
        }

        if (USB_IO_RxAvailable() < BOOT_REPORT_LEN) continue;

        if (USB_IO_Read(rep, BOOT_REPORT_LEN) != BOOT_REPORT_LEN) continue;
        if (rep[0] == BOOT_HID_REPORT_OUT) {
            handle_frame(&rep[1], (uint8_t)(BOOT_REPORT_LEN - 1));
        }
    }
}
