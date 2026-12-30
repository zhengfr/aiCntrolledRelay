/********************************** (C) COPYRIGHT *******************************
 * File Name          : ch32x035_it.c
 * Description        : Main Interrupt Service Routines.
 *******************************************************************************/
#include "ch32x035_it.h"
#include "ch32x035.h"
#include "protocol.h"
#include "ain.h"

void NMI_Handler(void) __attribute__((interrupt("WCH-Interrupt-fast")));
void HardFault_Handler(void) __attribute__((interrupt("WCH-Interrupt-fast")));
void TIM3_IRQHandler(void) __attribute__((interrupt("WCH-Interrupt-fast")));

/*********************************************************************
 * @fn      NMI_Handler
 * @brief   This function handles NMI exception.
 */
void NMI_Handler(void)
{
    while (1)
    {
    }
}

/*********************************************************************
 * @fn      HardFault_Handler
 * @brief   This function handles Hard Fault exception.
 */
void HardFault_Handler(void)
{
    NVIC_SystemReset();
    while (1)
    {
    }
}

/*********************************************************************
 * @fn      TIM3_IRQHandler
 * @brief   1ms 系统节拍：协议计时、继电器定时及 AIN 软件功能基准。
 */
void TIM3_IRQHandler(void)
{
    if (TIM_GetITStatus(TIM3, TIM_IT_Update) != RESET)
    {
        TIM_ClearITPendingBit(TIM3, TIM_IT_Update);
        PROTO_TimeTick();
        AIN_Tick1ms();
    }
}
