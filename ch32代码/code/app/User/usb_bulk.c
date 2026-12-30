/**
 * @file    usb_bulk.c
 * @brief   USBFS HID 收发环形缓冲实现。
 *
 *  端点分配（与描述符一致）:
 *    EP0  控制端点 64B
 *    EP1  IN  数据端点 64B  —— 设备 -> 上位机（Report ID 0x01）
 *    EP2  OUT 数据端点 64B  —— 上位机 -> 设备（Report ID 0x02）
 *
 *  环形缓冲为单生产者/单消费者模型，读写指针各自只在一个上下文修改，
 *  无需在读写时关中断。HID 每次报告 64 字节，接收缓冲留 8 个报告余量。
 */
#include "usb_bulk.h"
#include "ch32x035_usbfs_device.h"

/* ---------------- 缓冲区 ---------------- */

#define IO_RX_RING_SIZE     512     /* 必须为 2 的幂 */
#define IO_TX_RING_SIZE     512     /* 必须为 2 的幂 */

static volatile uint8_t  rx_ring[IO_RX_RING_SIZE];
static volatile uint16_t rx_w = 0;
static volatile uint16_t rx_r = 0;

static volatile uint8_t  tx_ring[IO_TX_RING_SIZE];
static volatile uint16_t tx_w = 0;
static volatile uint16_t tx_r = 0;

static uint8_t ep1_stage[64];

/* ---------------- 初始化 ---------------- */

void USB_IO_Init(void)
{
    USBFS_RCC_Init();
    USBFS_Device_Init(ENABLE, PWR_VDD_SupplyVoltage());
}

uint8_t USB_IO_Ready(void)
{
    return USBFS_DevEnumStatus;
}

/* ---------------- 接收 ---------------- */

uint16_t USB_IO_RxAvailable(void)
{
    return (uint16_t)((rx_w - rx_r) & (IO_RX_RING_SIZE - 1));
}

/* EP2 接收流控：主循环处理慢时置 NAK 让主机重发，避免丢报告 */
#define IO_RX_NAK_LEVEL    448
#define IO_RX_ACK_LEVEL    256

/* 调用者负责与 USB 中断的互斥（中断上下文中可直接调用） */
static void io_rx_flow_update(void)
{
    uint16_t used = USB_IO_RxAvailable();
    uint16_t res;

    if (used >= IO_RX_NAK_LEVEL) {
        res = USBFS_UEP_R_RES_NAK;
    } else if (used <= IO_RX_ACK_LEVEL) {
        res = USBFS_UEP_R_RES_ACK;
    } else {
        return;
    }

    USBFSD->UEP2_CTRL_H =
        (uint16_t)((USBFSD->UEP2_CTRL_H & ~USBFS_UEP_R_RES_MASK) | res);
}

uint16_t USB_IO_Read(uint8_t *buf, uint16_t len)
{
    uint16_t n = 0;
    while ((n < len) && (rx_r != rx_w)) {
        buf[n++] = rx_ring[rx_r];
        rx_r = (uint16_t)((rx_r + 1) & (IO_RX_RING_SIZE - 1));
    }

    if (n) {
        __disable_irq();
        io_rx_flow_update();
        __enable_irq();
    }
    return n;
}

int USB_IO_ReadByte(void)
{
    if (rx_r == rx_w) return -1;
    uint8_t b = rx_ring[rx_r];
    rx_r = (uint16_t)((rx_r + 1) & (IO_RX_RING_SIZE - 1));

    __disable_irq();
    io_rx_flow_update();
    __enable_irq();

    return (int)b;
}

void USB_IO_RxPushISR(const uint8_t *buf, uint16_t len)
{
    for (uint16_t i = 0; i < len; i++) {
        uint16_t next = (uint16_t)((rx_w + 1) & (IO_RX_RING_SIZE - 1));
        if (next == rx_r) {
            io_rx_flow_update();
            return;             /* 环形缓冲已满，丢弃剩余数据 */
        }
        rx_ring[rx_w] = buf[i];
        rx_w = next;
    }
    io_rx_flow_update();
}

/* ---------------- 发送 ---------------- */

/* 在中断上下文中启动一次 EP1 IN 传输（调用者需保证不可重入） */
void USB_IO_TxKickISR(void)
{
    if (!USBFS_DevEnumStatus) return;
    if (USBFS_Endp_Busy[DEF_UEP1]) return;

    uint16_t avail = (uint16_t)((tx_w - tx_r) & (IO_TX_RING_SIZE - 1));
    if (avail == 0) return;

    uint16_t n = (avail > sizeof(ep1_stage)) ? sizeof(ep1_stage) : avail;
    for (uint16_t i = 0; i < n; i++) {
        ep1_stage[i] = tx_ring[tx_r];
        tx_r = (uint16_t)((tx_r + 1) & (IO_TX_RING_SIZE - 1));
    }
    USBFS_Endp_DataUp(DEF_UEP1, ep1_stage, n, DEF_UEP_CPY_LOAD);
}

/* 主循环上下文中的安全入口 */
static void io_tx_kick(void)
{
    __disable_irq();
    USB_IO_TxKickISR();
    __enable_irq();
}

void USB_IO_Write(const uint8_t *buf, uint16_t len)
{
    __disable_irq();
    for (uint16_t i = 0; i < len; i++) {
        uint16_t next = (uint16_t)((tx_w + 1) & (IO_TX_RING_SIZE - 1));
        if (next == tx_r) break;    /* 缓冲满则丢弃多余字节 */
        tx_ring[tx_w] = buf[i];
        tx_w = next;
    }
    __enable_irq();

    io_tx_kick();
}

/* ---------------- 复位 ---------------- */

void USB_IO_ResetISR(void)
{
    rx_r = rx_w = 0;
    tx_r = tx_w = 0;
}
