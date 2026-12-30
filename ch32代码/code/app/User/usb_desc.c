/********************************** (C) COPYRIGHT *******************************
 * File Name          : usb_desc.c
 * @brief   USB HID 免驱设备描述符（AI 控制多路 USB 通断开关）。
 *
 *  接口：HID（class 3），Report ID 0x01=IN、0x02=OUT，负载各 63 字节；
 *  EP1 IN / EP2 OUT 均为 1ms 轮询的 Interrupt 端点。
 *******************************************************************************/

#include "usb_desc.h"

/* Device Descriptor */
const uint8_t MyDevDescr[] =
{
    0x12,       // bLength
    0x01,       // bDescriptorType (Device)
    0x00, 0x02, // bcdUSB 2.00
    0x00,       // bDeviceClass（HID 类在接口描述符中声明）
    0x00,       // bDeviceSubClass
    0x00,       // bDeviceProtocol
    DEF_USBD_UEP0_SIZE,   // bMaxPacketSize0 64
    (uint8_t)DEF_USB_VID, (uint8_t)(DEF_USB_VID >> 8),  // idVendor  0x0483
    (uint8_t)DEF_USB_PID, (uint8_t)(DEF_USB_PID >> 8),  // idProduct 0x5760/0x5761
    DEF_IC_PRG_VER, 0x01, // bcdDevice 2.01
    0x01,       // iManufacturer
    0x02,       // iProduct
    0x03,       // iSerialNumber
    0x01,       // bNumConfigurations 1
};

/* HID Report Descriptor：厂商自定义 Usage Page 0xFF00
 *   Report ID 0x01：Input  63 字节（设备 -> 主机）
 *   Report ID 0x02：Output 63 字节（主机 -> 设备） */
const uint8_t MyReportDescr[] =
{
    0x06, 0x00, 0xFF,   /* Usage Page (Vendor Defined 0xFF00) */
    0x09, 0x01,         /* Usage (0x01) */
    0xA1, 0x01,         /* Collection (Application) */
    0x15, 0x00,         /* Logical Minimum (0) */
    0x26, 0xFF, 0x00,   /* Logical Maximum (255) */
    0x75, 0x08,         /* Report Size (8) */
    0x95, 0x3F,         /* Report Count (63) */

    0x85, 0x01,         /* Report ID (1) */
    0x09, 0x02,         /* Usage (0x02) */
    0x81, 0x02,         /* Input (Data,Var,Abs) */

    0x85, 0x02,         /* Report ID (2) */
    0x09, 0x03,         /* Usage (0x03) */
    0x91, 0x02,         /* Output (Data,Var,Abs) */

    0xC0                /* End Collection */
};

/* 编译期校验报告描述符长度与头文件一致 */
typedef char _report_desc_len_check[
    (sizeof(MyReportDescr) == DEF_USBD_REPORT_DESC_LEN) ? 1 : -1];

/* Configuration Descriptor: 1 个 HID 接口，EP1 IN + EP2 OUT，100 mA
 * 总长度 = 9 + 9 + 9 + 7 + 7 = 41 (0x29) */
const uint8_t MyCfgDescr[] =
{
    0x09, 0x02, 0x29, 0x00, 0x01, 0x01, 0x00, 0x80, 0xFA,

    /* Interface 0: HID, 2 endpoints */
    0x09, 0x04, 0x00, 0x00, 0x02, 0x03, 0x00, 0x00, 0x00,

    /* HID Descriptor: bcdHID 1.11, 1 个报告描述符 */
    0x09, 0x21, 0x11, 0x01, 0x00, 0x01, 0x22,
    (uint8_t)(DEF_USBD_REPORT_DESC_LEN & 0xFF),
    (uint8_t)(DEF_USBD_REPORT_DESC_LEN >> 8),

    /* EP1 IN Interrupt 64B, 1ms */
    0x07, 0x05, 0x81, 0x03, 0x40, 0x00, 0x01,

    /* EP2 OUT Interrupt 64B, 1ms */
    0x07, 0x05, 0x02, 0x03, 0x40, 0x00, 0x01,
};

/* Language Descriptor: en-US */
const uint8_t MyLangDescr[] =
{
    0x04, 0x03, 0x09, 0x04
};

/* Manufacturer: "AI Control" */
const uint8_t MyManuInfo[] =
{
    0x16, 0x03,
    'A', 0, 'I', 0, ' ', 0, 'C', 0, 'o', 0, 'n', 0, 't', 0, 'r', 0, 'o', 0, 'l', 0
};

/* Product */
#ifdef BOOT_BUILD
const uint8_t MyProdInfo[] =
{
    0x24, 0x03,
    'A', 0, 'I', 0, ' ', 0, 'R', 0, 'e', 0, 'l', 0, 'a', 0, 'y', 0,
    ' ', 0, '8', 0, 'C', 0, 'H', 0, ' ', 0, 'B', 0, 'O', 0, 'O', 0, 'T', 0
};
#else
const uint8_t MyProdInfo[] =
{
    0x1A, 0x03,
    'A', 0, 'I', 0, ' ', 0, 'R', 0, 'e', 0, 'l', 0, 'a', 0, 'y', 0,
    ' ', 0, '8', 0, 'C', 0, 'H', 0
};
#endif

/* Serial Number: "AIRELAY8-0001" */
const uint8_t MySerNumInfo[] =
{
    0x1C, 0x03,
    'A', 0, 'I', 0, 'R', 0, 'E', 0, 'L', 0, 'A', 0, 'Y', 0, '8', 0,
    '-', 0, '0', 0, '0', 0, '0', 0, '1', 0
};
