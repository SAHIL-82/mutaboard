/* Memory layout for the STM32F405/407. Addresses: datasheets/stm32f4.md. */

ENTRY(Reset_Handler)

MEMORY
{
    FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 1024K  /* RM0090 p. 71, 75 */
    RAM   (rw) : ORIGIN = 0x20000000, LENGTH = 128K   /* SRAM1 + SRAM2, RM0090 p. 71 */
}

/* The stack starts at the end of RAM and grows down. */
_stack_top = ORIGIN(RAM) + LENGTH(RAM);

SECTIONS
{
    /* The CPU reads the vector table first, so it must be at the start of flash. */
    .isr_vector :
    {
        KEEP(*(.isr_vector))
    } > FLASH

    /* Code and constants stay in flash. */
    .text :
    {
        *(.text .text.*)
        *(.rodata .rodata.*)
        . = ALIGN(4);
    } > FLASH

    /* Variables with a starting value: used in RAM, but stored in flash.
       Reset_Handler copies them across. */
    .data :
    {
        . = ALIGN(4);
        _data_start = .;
        *(.data .data.*)
        . = ALIGN(4);
        _data_end = .;
    } > RAM AT > FLASH
    _data_load = LOADADDR(.data);

    /* Variables that start at zero. Reset_Handler clears them. */
    .bss (NOLOAD) :
    {
        . = ALIGN(4);
        _bss_start = .;
        *(.bss .bss.*)
        *(COMMON)
        . = ALIGN(4);
        _bss_end = .;
    } > RAM
}
