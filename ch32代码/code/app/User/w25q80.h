/**
 * @file    w25q80.h
 * @brief   W25Q80DV SPI NOR Flash 驱动（与 LCD 共用 SCK/MOSI）。
 *
 *  引脚（原理图 SCH_Schematic1）:
 *    PA3 = FLASH_CS  (低有效)
 *    PA5 = SCK
 *    PA6 = MISO
 *    PA7 = MOSI
 *
 *  注意：SCK/MOSI 由 GPIO 模拟 SPI，与 LCD 共用。
 */
#ifndef __W25Q80_H
#define __W25Q80_H

#include "ch32x035.h"

#ifdef __cplusplus
extern "C" {
#endif

void     W25Q_Init(void);

uint32_t W25Q_JedecID(void);
uint8_t  W25Q_ReadStatus(void);

void     W25Q_Read(uint32_t addr, uint8_t *buf, uint32_t len);
void     W25Q_PageProgram(uint32_t addr, const uint8_t *buf, uint16_t len);
void     W25Q_SectorErase(uint32_t addr);      /* 4KB   */
void     W25Q_BlockErase64(uint32_t addr);     /* 64KB  */
void     W25Q_WaitBusy(void);

#ifdef __cplusplus
}
#endif

#endif /* __W25Q80_H */
