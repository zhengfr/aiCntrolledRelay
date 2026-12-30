/********************************** (C) COPYRIGHT *******************************
 * File Name          : main.c
 * Description        : AI 控制继电器（CH32X033F8P6 + 8 路继电器）
 *
 *  上位机链路：USB Type-C -> HID 免驱（PID 0x5760）-> 64 字节报告协议
 *  输出控制  ：CH1~CH8，每路 1 个 IO 经 SS8050 驱动 1 个继电器
 *  通断控制  ：设备内部 1ms 定时引擎，支持吸合时间/断开时间/循环次数
 *  扩展接口  ：AIN0~AIN7 支持 ADC 采集、数字输入输出、SPI/I2C/UART
 *  固件升级  ：BOOT 位于 0x0000（8KB），APP 位于 0x2000，可在线升级
 *******************************************************************************/
#include "debug.h"
#include "usb_bulk.h"
#include "protocol.h"
#include "relay.h"
#include "ain.h"
#include "boot_meta.h"

/*********************************************************************
 * @fn      TIM3_1ms_Init
 * @brief   1ms 节拍：协议超时、通断定时引擎的时间基准。
 */
static void TIM3_1ms_Init(void)
{
    TIM_TimeBaseInitTypeDef TIM_TimeBaseInitStructure = {0};
    NVIC_InitTypeDef NVIC_InitStructure = {0};

    RCC_APB1PeriphClockCmd(RCC_APB1Periph_TIM3, ENABLE);

    TIM_TimeBaseInitStructure.TIM_Period        = 999;
    TIM_TimeBaseInitStructure.TIM_Prescaler     = 47;   /* 48MHz / 48 = 1MHz */
    TIM_TimeBaseInitStructure.TIM_ClockDivision = TIM_CKD_DIV1;
    TIM_TimeBaseInitStructure.TIM_CounterMode   = TIM_CounterMode_Up;
    TIM_TimeBaseInit(TIM3, &TIM_TimeBaseInitStructure);

    TIM_ITConfig(TIM3, TIM_IT_Update, ENABLE);

    NVIC_InitStructure.NVIC_IRQChannel                   = TIM3_IRQn;
    NVIC_InitStructure.NVIC_IRQChannelPreemptionPriority = 1;
    NVIC_InitStructure.NVIC_IRQChannelSubPriority        = 1;
    NVIC_InitStructure.NVIC_IRQChannelCmd                = ENABLE;
    NVIC_Init(&NVIC_InitStructure);

    TIM_Cmd(TIM3, ENABLE);
}

int main(void)
{
    NVIC_PriorityGroupConfig(NVIC_PriorityGroup_1);
    SystemCoreClockUpdate();
    Delay_Init();

    /* BOOT 跳转前用 __disable_irq() 关了全局中断，必须重新使能，
     * 否则 USB 中断永不触发、设备无法枚举。 */
    __enable_irq();

    /* 上电先把 8 路输出置为断开，避免误动作 */
    RELAY_Init();

    /* AIN0~AIN7 默认高阻模拟输入（ADC 模式） */
    AIN_Init();

    /* 记录当前固件版本/大小/CRC，供 BOOT 校验 */
    BOOT_META_SelfRegister();

    TIM3_1ms_Init();
    USB_IO_Init();
    PROTO_Init();

    while (1)
    {
        PROTO_Poll();
        RELAY_Tick(PROTO_Now());
    }
}
