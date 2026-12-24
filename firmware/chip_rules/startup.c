/* What runs before main(): the vector table and the reset code. */

#include <stdint.h>

/* These come from linker.ld. Only their addresses mean anything. */
extern uint32_t _stack_top;
extern uint32_t _data_load, _data_start, _data_end;
extern uint32_t _bss_start, _bss_end;

int main(void);

void Reset_Handler(void)
{
    /* Copy starting values of variables from flash to RAM. */
    uint32_t *from = &_data_load;
    for (uint32_t *to = &_data_start; to < &_data_end; to++) {
        *to = *from++;
    }

    /* C promises that all other global variables start at zero. */
    for (uint32_t *to = &_bss_start; to < &_bss_end; to++) {
        *to = 0;
    }

    main();

    /* There is nothing to return to, so stop here. */
    for (;;) {
    }
}

/* Any exception we do not expect stops here, where a debugger can see it. */
static void Default_Handler(void)
{
    for (;;) {
    }
}

/* Order and addresses: RM0090 Rev 23, Table 62, p. 374.
   Entry 0 is the starting stack pointer: RM0090 p. 70.
   This program uses no interrupts, so the table stops after the CPU's own exceptions. */
__attribute__((section(".isr_vector"), used))
static const uint32_t vector_table[16] = {
    (uint32_t)&_stack_top,       /* 0x00 starting stack pointer */
    (uint32_t)Reset_Handler,     /* 0x04 Reset */
    (uint32_t)Default_Handler,   /* 0x08 NMI */
    (uint32_t)Default_Handler,   /* 0x0C HardFault */
    (uint32_t)Default_Handler,   /* 0x10 MemManage */
    (uint32_t)Default_Handler,   /* 0x14 BusFault */
    (uint32_t)Default_Handler,   /* 0x18 UsageFault */
    0, 0, 0, 0,                  /* 0x1C to 0x2B reserved */
    (uint32_t)Default_Handler,   /* 0x2C SVCall */
    (uint32_t)Default_Handler,   /* 0x30 Debug Monitor */
    0,                           /* 0x34 reserved */
    (uint32_t)Default_Handler,   /* 0x38 PendSV */
    (uint32_t)Default_Handler,   /* 0x3C SysTick */
};
