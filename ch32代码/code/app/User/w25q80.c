/**
 * @file    w25q80.c
 * @brief   W25Q80DV SPI NOR Flash 驱动实现。
 */
#include "w25q80.h"
#include "spi_bus.h"
#include "debug.h"

/* 指令 */
#define CMD_WRITE_ENABLE     0x06
#define CMD_READ_STATUS1     0x05
#define CMD_READ_DATA        0x03
#define CMD_PAGE_PROGRAM     0x02
#define CMD_SECTOR_ERASE     0x20
#define CMD_BLOCK_ERASE_64K  0xD8
#define CMD_JEDEC_ID         0x9F

/* 访问 Flash 时必须保证 LCD 未被选中 */
#define LCD_CS_PORT   GPIOA
#define LCD_CS_PIN    GPIO_Pin_4

#define FLASH_CS_LOW()    (GPIOA->BCR  = GPIO_Pin_3)
#define FLASH_CS_HIGH()   (GPIOA->BSHR = GPIO_Pin_3)

/* ---------------- 底层（硬件 SPI1，与 LCD 共用） ---------------- */

static uint8_t spi_rw(uint8_t data)
{
    return SPI_Bus_Transfer(data);
}

static void spi_send(const uint8_t *buf, uint32_t len)
{
    for (uint32_t i = 0; i < len; i++) {
        spi_rw(buf[i]);
    }
}

static void send_addr(uint32_t addr)
{
    spi_rw((uint8_t)(addr >> 16));
    spi_rw((uint8_t)(addr >> 8));
    spi_rw((uint8_t)addr);
}

/* ---------------- 公共接口 ---------------- */

void W25Q_Init(void)
{
    GPIO_InitTypeDef GPIO_InitStructure = {0};

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA, ENABLE);

    /* 仅 PA3=CS 用 GPIO，SCK/MOSI/MISO 由 SPI1 硬件驱动 */
    GPIO_InitStructure.GPIO_Pin   = GPIO_Pin_3;
    GPIO_InitStructure.GPIO_Mode  = GPIO_Mode_Out_PP;
    GPIO_InitStructure.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(GPIOA, &GPIO_InitStructure);

    SPI_Bus_Init();

    FLASH_CS_HIGH();
    GPIO_SetBits(LCD_CS_PORT, LCD_CS_PIN);   /* 保证 LCD 不选中 */
}

void W25Q_WaitBusy(void)
{
    FLASH_CS_LOW();
    spi_rw(CMD_READ_STATUS1);
    while (spi_rw(0xFF) & 0x01) {
        /* 等待擦除/写入完成 */
    }
    FLASH_CS_HIGH();
}

uint8_t W25Q_ReadStatus(void)
{
    uint8_t status;
    FLASH_CS_LOW();
    spi_rw(CMD_READ_STATUS1);
    status = spi_rw(0xFF);
    FLASH_CS_HIGH();
    return status;
}

uint32_t W25Q_JedecID(void)
{
    uint32_t id;
    FLASH_CS_LOW();
    spi_rw(CMD_JEDEC_ID);
    id  = (uint32_t)spi_rw(0xFF) << 16;
    id |= (uint32_t)spi_rw(0xFF) << 8;
    id |= (uint32_t)spi_rw(0xFF);
    FLASH_CS_HIGH();
    return id;
}

void W25Q_Read(uint32_t addr, uint8_t *buf, uint32_t len)
{
    FLASH_CS_LOW();
    spi_rw(CMD_READ_DATA);
    send_addr(addr);
    for (uint32_t i = 0; i < len; i++) {
        buf[i] = spi_rw(0xFF);
    }
    FLASH_CS_HIGH();
}

static void write_enable(void)
{
    FLASH_CS_LOW();
    spi_rw(CMD_WRITE_ENABLE);
    FLASH_CS_HIGH();
}

void W25Q_PageProgram(uint32_t addr, const uint8_t *buf, uint16_t len)
{
    if (len == 0) return;
    if (len > 256) len = 256;

    write_enable();

    FLASH_CS_LOW();
    spi_rw(CMD_PAGE_PROGRAM);
    send_addr(addr);
    spi_send(buf, len);
    FLASH_CS_HIGH();

    W25Q_WaitBusy();
}

void W25Q_SectorErase(uint32_t addr)
{
    write_enable();

    FLASH_CS_LOW();
    spi_rw(CMD_SECTOR_ERASE);
    send_addr(addr);
    FLASH_CS_HIGH();

    W25Q_WaitBusy();
}

void W25Q_BlockErase64(uint32_t addr)
{
    write_enable();

    FLASH_CS_LOW();
    spi_rw(CMD_BLOCK_ERASE_64K);
    send_addr(addr);
    FLASH_CS_HIGH();

    W25Q_WaitBusy();
}
