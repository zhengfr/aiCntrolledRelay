/********************************** (C) COPYRIGHT *******************************
 * File Name          : usb_desc.h
 * @brief   USB HID 免驱设备描述符（AI 控制多路 USB 通断开关）。
 *
 *  同一份源码同时用于 APP 与 BOOT，通过 BOOT_BUILD 宏区分 PID 与产品名：
 *    APP  : PID 0x5760  "AI Relay 8CH"
 *    BOOT : PID 0x5761  "AI Relay 8CH BOOT"
 *
 *  HID 接口（class 3）由 Windows/Linux/macOS 系统自带驱动直接枚举，
 *  无需 inf、无需 WinUSB、无需串口驱动。
 *
 *  端点分配：
 *    EP1 IN  Interrupt 64B  设备 -> 主机（Report ID 0x01）
 *    EP2 OUT Interrupt 64B  主机 -> 设备（Report ID 0x02）
 *  两个报告的负载均为 63 字节（首字节是 Report ID）。
 *******************************************************************************/

#ifndef USER_USB_DESC_H_
#define USER_USB_DESC_H_

#include "debug.h"

/******************************************************************************/
/* usb device info */
#define DEF_USB_VID                  0x0483
#ifdef BOOT_BUILD
#define DEF_USB_PID                  0x5761
#else
#define DEF_USB_PID                  0x5760
#endif
#define DEF_IC_PRG_VER               0x01          /* bcdDevice = 1.01 */

#define DEF_USB_HID_REPORT_ID_IN     0x01
#define DEF_USB_HID_REPORT_ID_OUT    0x02
#define DEF_USB_HID_REPORT_PAYLOAD   63            /* 去掉 Report ID 后的负载 */

/******************************************************************************/
/* usb device endpoint size define */
#define DEF_USBD_UEP0_SIZE           64            /* EP0 最大包长 */
#define DEF_USBD_FS_PACK_SIZE        64            /* FS 端点最大包长 */
#define DEF_USBD_ENDP1_SIZE          DEF_USBD_FS_PACK_SIZE
#define DEF_USBD_ENDP2_SIZE          DEF_USBD_FS_PACK_SIZE
#define DEF_USBD_ENDP3_SIZE          DEF_USBD_FS_PACK_SIZE
#define DEF_USBD_ENDP4_SIZE          DEF_USBD_FS_PACK_SIZE
#define DEF_USBD_ENDP5_SIZE          DEF_USBD_FS_PACK_SIZE
#define DEF_USBD_ENDP6_SIZE          DEF_USBD_FS_PACK_SIZE
#define DEF_USBD_ENDP7_SIZE          DEF_USBD_FS_PACK_SIZE

/******************************************************************************/
/* usb device Descriptor length */
#define DEF_USBD_DEVICE_DESC_LEN     ((uint8_t)MyDevDescr[0])
#define DEF_USBD_CONFIG_DESC_LEN     ((uint16_t)MyCfgDescr[2] + (uint16_t)(MyCfgDescr[3] << 8))
#define DEF_USBD_REPORT_DESC_LEN     29            /* MyReportDescr 实际字节数 */
#define DEF_USBD_LANG_DESC_LEN       ((uint16_t)MyLangDescr[0])
#define DEF_USBD_MANU_DESC_LEN       ((uint16_t)MyManuInfo[0])
#define DEF_USBD_PROD_DESC_LEN       ((uint16_t)MyProdInfo[0])
#define DEF_USBD_SN_DESC_LEN         ((uint16_t)MySerNumInfo[0])

/******************************************************************************/
/* external variables */
extern const uint8_t MyDevDescr[ ];
extern const uint8_t MyCfgDescr[ ];
extern const uint8_t MyReportDescr[ ];
extern const uint8_t MyLangDescr[ ];
extern const uint8_t MyManuInfo[ ];
extern const uint8_t MyProdInfo[ ];
extern const uint8_t MySerNumInfo[ ];

#endif /* USER_USB_DESC_H_ */
