/**
 * @file    lcd_st7735s.h
 * @brief   0.96 寸 80x160 ST7735S SPI TFT 驱动。
 *
 *  原理图/规格书引脚（FPC-05F-8PH20 / GMT096-03）:
 *    FPC1-8 CS   -> PA4
 *    FPC1-7 VDD  -> 3.3V
 *    FPC1-6 SCL  -> PA5 (GPIO 模拟 SPI)
 *    FPC1-5 SDA  -> PA7 (GPIO 模拟 SPI)
 *    FPC1-4 D/C  -> PA0
 *    FPC1-3 RST  -> PA1
 *    FPC1-2 GND
 *    FPC1-1 LEDA -> R2 5.1Ω -> VCC
 *
 *  面板原生为 80(列)x160(行)，上位机协议是 160x80 横向图像。
 *  这里通过 MADCTL.MV=1（行列交换）把逻辑坐标变为 160x80：
 *    CASET(0..159) -> 物理行(0..159)
 *    RASET(24..103)-> 物理列(24..103)
 *  像素按 160x80 逐行顺序写入即可，无需帧缓存。
 */
#ifndef __LCD_ST7735S_H
#define __LCD_ST7735S_H

#include "ch32x035.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 逻辑显示分辨率（与上位机协议一致） */
#define LCD_WIDTH        160
#define LCD_HEIGHT       80

/* 面板原生分辨率 */
#define LCD_PANEL_WIDTH  80
#define LCD_PANEL_HEIGHT 160

/* 物理列偏移（ST7735S 132 列 RAM 中可见区起始） */
#define LCD_COL_OFFSET   24

/* ---------------- 公共接口 ---------------- */

void LCD_Init(void);

/* 打开整屏写窗口，之后可直接连续写入 160*80 个 RGB565 像素 */
void LCD_SetFullWindow(void);

/* 向当前窗口顺序写入 RGB565 数据（高字节在前） */
void LCD_WritePixels(const uint8_t *buf, uint32_t len);

/* 整屏填充单色 */
void LCD_Fill(uint16_t color);

#ifdef __cplusplus
}
#endif

#endif /* __LCD_ST7735S_H */
