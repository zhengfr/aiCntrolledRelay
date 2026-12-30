/**
 * @file    fw_version.h
 * @brief   固件版本号。升级发布时只需改这里，版本会随固件一起被记录到
 *          META 区（0xF000/0xF400）并可通过协议 0x21 查询。
 */
#ifndef __FW_VERSION_H
#define __FW_VERSION_H

#define FW_VER_MAJOR   1
#define FW_VER_MINOR   4
#define FW_VER_PATCH   0

/* 内部构建号：每次发版递增，便于同一版本号的多次构建可区分 */
#define FW_BUILD_NO    1

/* 打包成 0x00MMmmpp 便于比较与记录 */
#define FW_VER_U32  (((uint32_t)FW_VER_MAJOR << 16) | \
                     ((uint32_t)FW_VER_MINOR << 8)  | \
                     ((uint32_t)FW_VER_PATCH))

#endif /* __FW_VERSION_H */
