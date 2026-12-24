/* A small program about chip registers, with no sensor. The Makefile builds it six times:

     build/clean.elf    correct
     build/r1.elf       GPIOA is used, but its clock is never switched on
     build/r2_or.elf    an interrupt flag is cleared with |=
     build/r2_and.elf   an interrupt flag is cleared with &= ~
     build/r3.elf       reserved bits are changed
     build/r4.elf       a read-only register is written

   Two pins go high. That sets the interrupt flags of lines 3 and 4. The program then
   clears the flag of line 3 only, and prints what became of both flags.

   Page numbers are RM0090 Rev 23. See datasheets/stm32f4.md. */

#include <stdint.h>

#define REG32(address) (*(volatile uint32_t *)(address))

#define RCC_AHB1ENR     REG32(0x40023800u + 0x30u)  /* p. 65, 243 */
#define RCC_APB1ENR     REG32(0x40023800u + 0x40u)  /* p. 246 */
#define GPIOAEN         (1u << 0)                   /* p. 245 */
#define USART2EN        (1u << 17)                  /* p. 248 */

#define GPIOA_MODER     REG32(0x40020000u + 0x00u)  /* p. 65, 283 */
#define GPIOA_IDR       REG32(0x40020000u + 0x10u)  /* p. 285: read-only */
#define GPIOA_BSRR      REG32(0x40020000u + 0x18u)  /* p. 286: writing 1 sets a pin */

#define EXTI_IMR        REG32(0x40013C00u + 0x00u)  /* p. 66, 386 */
#define EXTI_RTSR       REG32(0x40013C00u + 0x08u)  /* p. 387 */
#define EXTI_PR         REG32(0x40013C00u + 0x14u)  /* p. 388: writing 1 clears a flag */
#define LINE3           (1u << 3)
#define LINE4           (1u << 4)
#define ALL_LINES       0x007FFFFFu                 /* p. 386: lines 0 to 22 exist */

#define USART2_SR       REG32(0x40004400u + 0x00u)  /* p. 67, 1002 */
#define USART2_DR       REG32(0x40004400u + 0x04u)  /* p. 1005 */
#define USART2_BRR      REG32(0x40004400u + 0x08u)  /* p. 1005 */
#define USART2_CR1      REG32(0x40004400u + 0x0Cu)  /* p. 1005 */
#define USART_TXE       (1u << 7)                   /* p. 1003 */
#define USART_UE        (1u << 13)                  /* p. 1006 */
#define USART_TE        (1u << 3)                   /* p. 1007 */

static void print_text(const char *text)
{
    while (*text != '\0') {
        while ((USART2_SR & USART_TXE) == 0) {
        }
        USART2_DR = (uint8_t)*text++;
    }
}

/* Clear the flag of line 3, and nothing else. */
static void clear_line3(void)
{
#if defined(MISTAKE_R2_OR)
    /* Reads 1s for both lines and writes both back. Both flags are cleared. */
    EXTI_PR |= LINE3;
#elif defined(MISTAKE_R2_AND)
    /* Writes 0 for line 3, which does nothing, and 1 for line 4, which clears it. */
    EXTI_PR &= ~LINE3;
#else
    /* Correct: writes a single 1. The 0s leave the other flags alone. */
    EXTI_PR = LINE3;
#endif
}

int main(void)
{
#ifndef MISTAKE_R1
    RCC_AHB1ENR |= GPIOAEN;
#endif
    RCC_APB1ENR |= USART2EN;

    USART2_CR1 = USART_UE;
    USART2_BRR = (8u << 4) | 11u;  /* 115200 baud at 16 MHz, p. 977 */
    USART2_CR1 |= USART_TE;

    /* Pins 3 and 4 become outputs. An output pin still reaches its interrupt line (p. 278),
       and lines 3 and 4 listen to port A after a reset (p. 293). */
    GPIOA_MODER |= (1u << 6) | (1u << 8);
#ifdef MISTAKE_R3
    EXTI_IMR = 0xFFFFFFFFu;  /* also sets bits 31:23, which are reserved */
#else
    EXTI_IMR = ALL_LINES;
#endif
    EXTI_RTSR = LINE3 | LINE4;
    GPIOA_BSRR = LINE3 | LINE4;  /* both pins go high, so both flags are set */
#ifdef MISTAKE_R4
    GPIOA_IDR = 0;  /* only the pins themselves can change this register */
#endif

    if ((EXTI_PR & LINE3) != 0) {
        clear_line3();
    }
    uint32_t flags = EXTI_PR;
    print_text((flags & LINE3) != 0 ? "LINE3=pending\n" : "LINE3=cleared\n");
    print_text((flags & LINE4) != 0 ? "LINE4=pending\n" : "LINE4=lost\n");

    for (;;) {
    }
}
