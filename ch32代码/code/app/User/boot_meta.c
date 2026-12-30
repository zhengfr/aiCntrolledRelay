/**
 * @file    boot_meta.c
 * @brief   升级记录（A/B 双槽）、CRC32 与 APP 区擦写实现。
 *
 *  仅使用 CH32 内部 Flash 前 62KB，META 位于 0xF000/0xF400。
 *  写入顺序：擦除较旧槽位 -> 以 256 字节页编程写入新记录。
 */
#include "boot_meta.h"
#include "fw_version.h"
#include <string.h>

#define META_CRC_LEN    (sizeof(boot_meta_t) - sizeof(uint32_t))

static uint8_t meta_page_buf[256] __attribute__((aligned(4)));
static uint8_t app_page_buf[256] __attribute__((aligned(4)));

/* ---------------- CRC32 ---------------- */

uint32_t BOOT_CRC32_Update(uint32_t crc, const void *data, uint32_t len)
{
    const uint8_t *p = (const uint8_t *)data;

    crc = ~crc;
    while (len--) {
        crc ^= *p++;
        for (uint8_t i = 0; i < 8; i++) {
            if (crc & 1U) {
                crc = (crc >> 1) ^ 0xEDB88320UL;
            } else {
                crc >>= 1;
            }
        }
    }
    return ~crc;
}

uint32_t BOOT_CRC32(const void *data, uint32_t len)
{
    return BOOT_CRC32_Update(0U, data, len);
}

/* ---------------- META 读写 ---------------- */

static int meta_load(uint32_t addr, boot_meta_t *out)
{
    const boot_meta_t *p = (const boot_meta_t *)addr;

    *out = *p;
    if (out->magic != BOOT_META_MAGIC) return 0;
    if (out->crc != BOOT_CRC32(out, META_CRC_LEN)) return 0;
    return 1;
}

int BOOT_META_Get(boot_meta_t *out)
{
    boot_meta_t a, b;
    int va = meta_load(BOOT_META_A_ADDR, &a);
    int vb = meta_load(BOOT_META_B_ADDR, &b);

    if (!va && !vb) return 0;
    if (va && (!vb || a.seq >= b.seq)) {
        *out = a;
    } else {
        *out = b;
    }
    return 1;
}

int BOOT_META_IsBlank(void)
{
    return (*(const uint32_t *)BOOT_META_A_ADDR != BOOT_META_MAGIC) &&
           (*(const uint32_t *)BOOT_META_B_ADDR != BOOT_META_MAGIC);
}

static void meta_program(uint32_t addr, const boot_meta_t *m)
{
    uint32_t fa = FLASH_BASE + addr;      /* Flash 编程必须使用 0x08000000 别名段 */

    memset(meta_page_buf, 0xFF, sizeof(meta_page_buf));
    memcpy(meta_page_buf, m, sizeof(*m));

    /* 擦写期间关中断：Flash 操作时取指会被挂起，中断里执行代码会出错 */
    __disable_irq();
    FLASH_Unlock();
    FLASH_ErasePage(fa);
    FLASH_Lock();
    FLASH_ROM_WRITE(fa, (uint32_t *)meta_page_buf, 256);
    __enable_irq();
}

int BOOT_META_Write(uint32_t app_size, uint32_t app_crc, uint32_t flags)
{
    boot_meta_t a, b, m;
    int va = meta_load(BOOT_META_A_ADDR, &a);
    int vb = meta_load(BOOT_META_B_ADDR, &b);
    uint32_t seq;
    uint32_t target;

    if (!va && !vb) {
        seq    = 1;
        target = BOOT_META_A_ADDR;
    } else if (va && (!vb || a.seq >= b.seq)) {
        seq    = a.seq + 1;
        target = BOOT_META_B_ADDR;          /* 覆盖较旧的 B */
    } else {
        seq    = b.seq + 1;
        target = BOOT_META_A_ADDR;          /* 覆盖较旧的 A */
    }

    m.magic    = BOOT_META_MAGIC;
    m.seq      = seq;
    m.app_size = app_size;
    m.app_crc  = app_crc;
    m.flags    = flags;
    m.fw_ver   = FW_VER_U32;
    m.fw_build = FW_BUILD_NO;
    m.crc      = BOOT_CRC32(&m, META_CRC_LEN);

    meta_program(target, &m);

    /* 回读校验 */
    {
        boot_meta_t chk;
        if (!meta_load(target, &chk)) return 0;
        if ((chk.seq != seq) || (chk.flags != flags) ||
            (chk.app_size != app_size) || (chk.app_crc != app_crc) ||
            (chk.fw_ver != FW_VER_U32)) {
            return 0;
        }
    }
    return 1;
}

uint32_t BOOT_META_GetVer(void)
{
    boot_meta_t m;

    if (!BOOT_META_Get(&m)) return 0xFFFFFFFFUL;
    return m.fw_ver;
}

void BOOT_META_RequestUpgrade(void)
{
    boot_meta_t m;
    uint32_t size  = 0;
    uint32_t crc   = 0;
    uint32_t flags = 0;

    if (BOOT_META_Get(&m)) {
        size = m.app_size;
        crc  = m.app_crc;
        if (m.flags & BOOT_FLAG_VALID) {
            flags = BOOT_FLAG_VALID;
        }
    }
    BOOT_META_Write(size, crc, flags | BOOT_FLAG_UPGRADE);
}

/* ---------------- APP 自注册 ---------------- */

#ifndef BOOT_BUILD     /* BOOT 不需要自注册，省掉约 300 字节代码 */

/* .data 在 Flash 中的结束地址即 objcopy 生成的 bin 末尾 */
extern uint32_t _sinit[];
extern uint32_t _data_vma[];
extern uint32_t _data_lma[];
extern uint32_t _edata[];

static uint32_t app_bin_size(void)
{
    uint32_t base = (uint32_t)_sinit;          /* 固件起始地址（APP 位于 0x2000） */
    uint32_t end  = (uint32_t)_data_lma +
                    ((uint32_t)_edata - (uint32_t)_data_vma);

    if (end <= base) return 0;
    return end - base;
}

void BOOT_META_SelfRegister(void)
{
    uint32_t size = app_bin_size();
    uint32_t crc;
    boot_meta_t m;

    if ((size == 0) || (size > BOOT_APP_MAX_SIZE)) return;

    crc = BOOT_CRC32((const void *)_sinit, size);

    if (BOOT_META_Get(&m) &&
        (m.app_size == size) && (m.app_crc == crc) &&
        (m.fw_ver == FW_VER_U32) &&
        (m.flags & BOOT_FLAG_VALID)) {
        return;                     /* 版本/内容未变，避免每次启动都擦写 Flash */
    }

    BOOT_META_Write(size, crc, BOOT_FLAG_VALID);
}

#endif /* !BOOT_BUILD */

/* ---------------- APP 区擦写 ---------------- */

void BOOT_FlashEraseApp(uint32_t size)
{
    uint32_t pages = (size + BOOT_META_PAGE_SIZE - 1) / BOOT_META_PAGE_SIZE;
    uint32_t max_pages = BOOT_APP_MAX_SIZE / BOOT_META_PAGE_SIZE;

    if (pages > max_pages) pages = max_pages;
    if (pages == 0) return;

    __disable_irq();
    FLASH_Unlock();
    for (uint32_t i = 0; i < pages; i++) {
        FLASH_ErasePage(FLASH_BASE + BOOT_APP_ADDR + i * BOOT_META_PAGE_SIZE);
    }
    FLASH_Lock();
    __enable_irq();
}

int BOOT_FlashWrite256(uint32_t offset, const uint8_t *data)
{
    if ((offset & 0xFFU) || (offset >= BOOT_APP_MAX_SIZE)) return 0;

    memcpy(app_page_buf, data, 256);

    __disable_irq();
    if (FLASH_ROM_WRITE(FLASH_BASE + BOOT_APP_ADDR + offset,
                        (uint32_t *)app_page_buf, 256) != FLASH_COMPLETE) {
        __enable_irq();
        return 0;
    }
    __enable_irq();
    return 1;
}
