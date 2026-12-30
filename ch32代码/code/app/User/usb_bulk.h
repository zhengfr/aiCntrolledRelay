/**
 * @file    usb_bulk.h
 * @brief   USB HID 收发接口（EP2 OUT / EP1 IN，64 字节报告）。
 *
 *  设备以标准 HID 类枚举，Windows 7/10/11、Linux、macOS 系统自带驱动即可
 *  访问，无需 inf、WinUSB 或串口驱动。上位机通过 Report ID 区分方向：
 *    0x02  主机 -> 设备（EP2 OUT）
 *    0x01  设备 -> 主机（EP1 IN）
 *  负载 63 字节，协议帧见 protocol.h。
 */
#ifndef __USB_BULK_H
#define __USB_BULK_H

#include "ch32x035.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 初始化 USBFS 设备并开始枚举 */
void USB_IO_Init(void);

/* 设备是否已完成枚举、可收发数据 */
uint8_t USB_IO_Ready(void);

/* 接收：主循环调用 */
uint16_t USB_IO_RxAvailable(void);
uint16_t USB_IO_Read(uint8_t *buf, uint16_t len);
int      USB_IO_ReadByte(void);          /* 无数据返回 -1 */

/* 发送：写入发送环形缓冲并尝试启动一次 IN 传输 */
void USB_IO_Write(const uint8_t *buf, uint16_t len);

/* ---- 以下函数仅供 USBFS 中断服务程序调用 ---- */
void USB_IO_RxPushISR(const uint8_t *buf, uint16_t len);
void USB_IO_TxKickISR(void);
void USB_IO_ResetISR(void);

#ifdef __cplusplus
}
#endif

#endif /* __USB_BULK_H */
