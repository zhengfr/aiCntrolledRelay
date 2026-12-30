/**
 * @file    lcd_st7735s.c
 * @brief   0.96 寸 80x160 ST7735S SPI TFT 驱动实现。
 *
 *  SPI 时序完全参考 BOE 原厂工程
 *  (0.96寸TFT\单屏-插接8P短排-NT096BE-C08-03\TFT-096-BOE-ST7735S-4WSPI)：
 *    4 线 SPI 由 GPIO 模拟：SCL 空闲低电平，先放 SDA 再拉高 SCL（模式 0，MSB first）
 *    每个字节结束把 SCL 拉低。
 *
 *  引脚: PA5=SCL, PA7=SDA, PA4=CS, PA0=DC, PA1=RST（PA6 供 W25Q80 MISO）
 */
#include "lcd_st7735s.h"
#include "spi_bus.h"
#include "debug.h"

/* ---------------- 引脚 ---------------- */

#define PIN_CS    GPIO_Pin_4
#define PIN_DC    GPIO_Pin_0
#define PIN_RST   GPIO_Pin_1

#define LCD_CS_LOW()    (GPIOA->BCR  = PIN_CS)
#define LCD_CS_HIGH()   (GPIOA->BSHR = PIN_CS)
#define LCD_DC_CMD()    (GPIOA->BCR  = PIN_DC)
#define LCD_DC_DATA()   (GPIOA->BSHR = PIN_DC)
#define LCD_RST_LOW()   (GPIOA->BCR  = PIN_RST)
#define LCD_RST_HIGH()  (GPIOA->BSHR = PIN_RST)

/* MADCTL：MX|MV|RGB，横向 160x80（列偏移 24 落在 RASET 上） */
#define LCD_MADCTL      0x68

/* ---------------- SPI（硬件 SPI1） ---------------- */

static inline void lcd_send_byte(uint8_t b)
{
    (void)SPI_Bus_Transfer(b);
}

/* 单独一个命令/参数字节，每字节独立翻转 CS（参考工程写法） */
static void lcd_write_cmd(uint8_t cmd)
{
    LCD_CS_LOW();
    LCD_DC_CMD();
    lcd_send_byte(cmd);
    LCD_CS_HIGH();
}

static void lcd_write_data(uint8_t data)
{
    LCD_CS_LOW();
    LCD_DC_DATA();
    lcd_send_byte(data);
    LCD_CS_HIGH();
}

static void lcd_write_data_list(const uint8_t *data, uint16_t len)
{
    for (uint16_t i = 0; i < len; i++) {
        lcd_write_data(data[i]);
    }
}

/* ---------------- 初始化 ---------------- */

static void lcd_gpio_init(void)
{
    GPIO_InitTypeDef GPIO_InitStructure = {0};

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA, ENABLE);

    /* PA4=CS / PA0=DC / PA1=RST 推挽输出；SCK/MOSI/MISO 交给 SPI1 硬件 */
    GPIO_InitStructure.GPIO_Pin   = PIN_CS | PIN_DC | PIN_RST;
    GPIO_InitStructure.GPIO_Mode  = GPIO_Mode_Out_PP;
    GPIO_InitStructure.GPIO_Speed = GPIO_Speed_50MHz;
    GPIO_Init(GPIOA, &GPIO_InitStructure);

    SPI_Bus_Init();

    LCD_CS_HIGH();
    LCD_DC_DATA();
    LCD_RST_HIGH();
}

void LCD_Init(void)
{
    /* BOE 原厂工程初始化序列 */
    static const uint8_t b1[] = {0x05, 0x3C, 0x3C};
    static const uint8_t b2[] = {0x05, 0x3C, 0x3C};
    static const uint8_t b3[] = {0x05, 0x3C, 0x3C, 0x05, 0x3C, 0x3C};
    static const uint8_t b4[] = {0x03};
    static const uint8_t c0[] = {0x0E, 0x0E, 0x04};
    static const uint8_t c1[] = {0xC0};
    static const uint8_t c2[] = {0x0D, 0x00};
    static const uint8_t c3[] = {0x8D, 0x2A};
    static const uint8_t c4[] = {0x8D, 0xEE};
    static const uint8_t c5[] = {0x04};
    static const uint8_t e0[] = {
        0x05, 0x1A, 0x0B, 0x15, 0x3D, 0x38, 0x2E, 0x30,
        0x2D, 0x28, 0x30, 0x3B, 0x00, 0x01, 0x02, 0x10
    };
    static const uint8_t e1[] = {
        0x05, 0x1A, 0x0B, 0x15, 0x36, 0x2E, 0x28, 0x2B,
        0x2B, 0x28, 0x30, 0x3B, 0x00, 0x01, 0x02, 0x10
    };

    lcd_gpio_init();

    /* 复位：低 100ms -> 高 100ms */
    LCD_RST_LOW();
    Delay_Ms(100);
    LCD_RST_HIGH();
    Delay_Ms(100);

    lcd_write_cmd(0x11);            /* Sleep Out */
    Delay_Ms(120);

    lcd_write_cmd(0x36);            /* Memory Data Access Control */
    lcd_write_data(0xC0);           /* Y/X 反转，RGB */

    lcd_write_cmd(0xB1);            /* Frame Rate */
    lcd_write_data_list(b1, sizeof(b1));

    lcd_write_cmd(0xB2);
    lcd_write_data_list(b2, sizeof(b2));

    lcd_write_cmd(0xB3);
    lcd_write_data_list(b3, sizeof(b3));

    lcd_write_cmd(0xB4);            /* Dot inversion */
    lcd_write_data_list(b4, sizeof(b4));

    lcd_write_cmd(0xC0);            /* Power Sequence */
    lcd_write_data_list(c0, sizeof(c0));

    lcd_write_cmd(0xC1);
    lcd_write_data_list(c1, sizeof(c1));

    lcd_write_cmd(0xC2);
    lcd_write_data_list(c2, sizeof(c2));

    lcd_write_cmd(0xC3);
    lcd_write_data_list(c3, sizeof(c3));

    lcd_write_cmd(0xC4);
    lcd_write_data_list(c4, sizeof(c4));

    lcd_write_cmd(0xC5);            /* VCOM */
    lcd_write_data_list(c5, sizeof(c5));

    lcd_write_cmd(0x36);            /* 最终方向：横向 160x80 */
    lcd_write_data(LCD_MADCTL);

    lcd_write_cmd(0x3A);            /* 16bit/pixel RGB565 */
    lcd_write_data(0x05);

    lcd_write_cmd(0xE0);            /* Gamma */
    lcd_write_data_list(e0, sizeof(e0));

    lcd_write_cmd(0xE1);
    lcd_write_data_list(e1, sizeof(e1));

    lcd_write_cmd(0x20);            /* Display Inversion Off */
    lcd_write_cmd(0x11);            /* Sleep Out */
    Delay_Ms(120);
    lcd_write_cmd(0x29);            /* Display On */
    Delay_Ms(20);

    LCD_Fill(0x0000);
}

/* ---------------- 窗口与像素写入 ---------------- */

void LCD_SetFullWindow(void)
{
    const uint16_t x1 = LCD_WIDTH - 1;                    /* 159 */
    const uint16_t y0 = LCD_COL_OFFSET;                   /* 24  */
    const uint16_t y1 = LCD_COL_OFFSET + LCD_HEIGHT - 1;  /* 103 */

    lcd_write_cmd(0x2A);                                  /* CASET */
    lcd_write_data(0x00);
    lcd_write_data(0x00);
    lcd_write_data((uint8_t)(x1 >> 8));
    lcd_write_data((uint8_t)x1);

    lcd_write_cmd(0x2B);                                  /* RASET */
    lcd_write_data((uint8_t)(y0 >> 8));
    lcd_write_data((uint8_t)y0);
    lcd_write_data((uint8_t)(y1 >> 8));
    lcd_write_data((uint8_t)y1);

    lcd_write_cmd(0x2C);                                  /* RAMWR */
}

void LCD_WritePixels(const uint8_t *buf, uint32_t len)
{
    if (buf == 0 || len == 0) return;

    LCD_CS_LOW();
    LCD_DC_DATA();
    SPI_Bus_Write(buf, len);
    LCD_CS_HIGH();
}

void LCD_Fill(uint16_t color)
{
    uint8_t hi = (uint8_t)(color >> 8);
    uint8_t lo = (uint8_t)(color & 0xFF);
    uint32_t total = (uint32_t)LCD_WIDTH * LCD_HEIGHT;

    LCD_SetFullWindow();

    LCD_CS_LOW();
    LCD_DC_DATA();
    for (uint32_t i = 0; i < total; i++) {
        (void)SPI_Bus_Transfer(hi);
        (void)SPI_Bus_Transfer(lo);
    }
    LCD_CS_HIGH();
}
