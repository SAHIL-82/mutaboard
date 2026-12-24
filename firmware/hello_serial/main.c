/* M0: print one fixed message on USART2, then stop.
   Every address and bit below is listed with its page in datasheets/stm32f4.md.
   Page numbers are RM0090 Rev 23. */

#include <stdint.h>

/* A hardware register is a fixed memory address. "volatile" makes the compiler
   do every read and write, because the hardware can change the value itself. */
#define REG32(address) (*(volatile uint32_t *)(address))

#define RCC_BASE        0x40023800u              /* p. 65 */
#define RCC_APB1ENR     REG32(RCC_BASE + 0x40u)  /* p. 246 */
#define USART2EN        (1u << 17)               /* p. 248 */

#define USART2_BASE     0x40004400u                 /* p. 67 */
#define USART2_SR       REG32(USART2_BASE + 0x00u)  /* p. 1002 */
#define USART2_DR       REG32(USART2_BASE + 0x04u)  /* p. 1005 */
#define USART2_BRR      REG32(USART2_BASE + 0x08u)  /* p. 1005 */
#define USART2_CR1      REG32(USART2_BASE + 0x0Cu)  /* p. 1005 */

#define SR_TXE          (1u << 7)                /* p. 1003: ready for a byte */
#define SR_TC           (1u << 6)                /* p. 1003: last byte has left */
#define CR1_UE          (1u << 13)               /* p. 1006: USART on */
#define CR1_TE          (1u << 3)                /* p. 1007: transmitter on */

/* 115200 baud from the 16 MHz reset clock: divider 8.6875 (Table 137, p. 977).
   Whole part 8 goes in bits 15:4; fraction 0.6875 * 16 = 11 in bits 3:0. */
#define BRR_115200      ((8u << 4) | 11u)

/* Steps follow the transmitter procedure on p. 966. 8 data bits, no parity and
   1 stop bit are the reset values, so they need no code. */
static void usart2_init(void)
{
    RCC_APB1ENR |= USART2EN;
    USART2_CR1 = CR1_UE;
    USART2_BRR = BRR_115200;
    USART2_CR1 |= CR1_TE;
}

static void usart2_print(const char *text)
{
    while (*text != '\0') {
        while ((USART2_SR & SR_TXE) == 0) {
        }
        USART2_DR = (uint8_t)*text++;
    }
    while ((USART2_SR & SR_TC) == 0) {
    }
}

int main(void)
{
    usart2_init();
    usart2_print("MutaBoard M0: hello from STM32F4\n");
    return 0;
}
