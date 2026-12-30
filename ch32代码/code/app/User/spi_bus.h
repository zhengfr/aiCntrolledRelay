/**
 * @file    spi_bus.h
 * @brief   硬件 SPI1 总线（LCD 与 W25Q80 共用）。
 *
 *  PA5=SCK / PA7=MOSI / PA6=MISO 使用 CH32 SPI1 外设，模式 0（CPOL=0,CPHA=1Edge）。
 *  LCD(PA4) 与 W25Q80(PA3) 各自用 GPIO 片选，同一时刻只选中一个。
 */
#ifndef __SPI_BUS_H
#define __SPI_BUS_H

#include "ch32x035.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 初始化 SPI1 硬件总线（可重复调用） */
void SPI_Bus_Init(void);

/* 全双工收发一个字节（LCD 只需发送时忽略返回值） */
uint8_t SPI_Bus_Transfer(uint8_t out);

/* 连续发送 len 字节 */
void SPI_Bus_Write(const uint8_t *buf, uint32_t len);

#ifdef __cplusplus
}
#endif

#endif /* __SPI_BUS_H */
