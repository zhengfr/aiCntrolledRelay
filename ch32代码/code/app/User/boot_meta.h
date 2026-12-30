/**
 * @file    boot_meta.h
 * @brief   BOOT/APP 共用的升级信息、CRC32 与内部 Flash 操作。
 *
 *  Flash 分区（共 62KB）：
 *    BOOT   0x0000 ~ 0x1FFF   8KB
 *    APP    0x2000 ~ 0xEFFF  52KB
 *    META_A 0xF000            1KB 升级记录 A
 *    META_B 0xF400            1KB 升级记录 B
 *
 *  META 采用 A/B 双记录 + 递增序号，掉电时至少保留一条完整记录。
 */
#ifndef __BOOT_META_H
#define __BOOT_META_H

#include "ch32x035.h"

#ifdef __cplusplus
extern "C" {
#endif

#define BOOT_APP_ADDR        0x00002000UL
#define BOOT_APP_MAX_SIZE    0x0000D000UL   /* 52KB（0x2000~0xEFFF，不覆盖 META） */
#define BOOT_META_A_ADDR     0x0000F000UL
#define BOOT_META_B_ADDR     0x0000F400UL
#define BOOT_META_PAGE_SIZE  256UL

#define BOOT_META_MAGIC      0x544F4F42UL   /* 'BOOT' */
#define BOOT_FLAG_VALID      0x00000001UL   /* APP 区内容有效 */
#define BOOT_FLAG_UPGRADE    0x00000002UL   /* APP 请求进入升级模式 */

typedef struct {
    uint32_t magic;
    uint32_t seq;
    uint32_t app_size;
    uint32_t app_crc;
    uint32_t flags;
    uint32_t fw_ver;        /* 固件版本 0x00MMmmpp */
    uint32_t fw_build;      /* 内部构建号 */
    uint32_t crc;           /* 上述字段的 CRC32 */
} __attribute__((packed)) boot_meta_t;

/* 读取最新一条有效记录；返回 1 表示找到。 */
int BOOT_META_Get(boot_meta_t *out);

/* 两条记录都不存在（从未写入过）时返回 1。 */
int BOOT_META_IsBlank(void);

/* 写入一条新记录（自动选择较旧的槽位并擦除）。 */
int BOOT_META_Write(uint32_t app_size, uint32_t app_crc, uint32_t flags);

/* APP 调用：记录升级请求（保留自身 size/crc）。 */
void BOOT_META_RequestUpgrade(void);

/* APP 启动时调用：按链接符号计算自身大小/CRC，必要时刷新升级记录。
 * 这样用 WCH-Link 直接烧录 APP 后，BOOT 的校验也能保持一致。 */
void BOOT_META_SelfRegister(void);

/* 读取 Flash 中记录的固件版本（0x00MMmmpp）；无有效记录返回 0xFFFFFFFF。 */
uint32_t BOOT_META_GetVer(void);

/* CRC32（标准多项式 0xEDB88320，可分段累加）。 */
uint32_t BOOT_CRC32_Update(uint32_t crc, const void *data, uint32_t len);
uint32_t BOOT_CRC32(const void *data, uint32_t len);

/* 擦除 APP 区前 size 字节（按 1KB 页）。 */
void BOOT_FlashEraseApp(uint32_t size);

/* 写入 256 字节到 APP 区（offset 必须 256 对齐）。 */
int BOOT_FlashWrite256(uint32_t offset, const uint8_t *data);

#ifdef __cplusplus
}
#endif

#endif /* __BOOT_META_H */
