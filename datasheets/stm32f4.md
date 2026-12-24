# STM32F4 facts used by the firmware

Every address, offset and bit in `firmware/hello_serial/` is listed here with the page it came from.

**Source:** STMicroelectronics RM0090 Rev 23 (November 2026), "STM32F405/415, STM32F407/417, STM32F427/437 and
STM32F429/439 advanced Arm-based 32-bit MCUs, Reference manual".
SHA-256 of the PDF used: `2c60e4e199a2d7a093f6e04e05f2fb9184f2ab55918c0a33c5222a5ce2cfc9df`.
The PDF is copyrighted, so it is not in this repository.

Page numbers are the ones printed at the bottom of each page. On every page cited here they match the PDF
page number. Where the manual treats chips separately, this file uses the **STM32F405/407** sections.

## Memory (`linker.ld`)

| Fact | Value | Page |
|---|---|---|
| Main flash | `0x0800 0000` to `0x080F FFFF` (1 MB) | 71 (Table 3), 75 (Table 5) |
| SRAM1 | `0x2000 0000` to `0x2001 BFFF` (112 KB) | 71 (Table 3) |
| SRAM2, directly after SRAM1 | `0x2001 C000` to `0x2001 FFFF` (16 KB) | 71 (Table 3) |
| Flash also appears at `0x0000 0000` when booting from flash | 1 MB alias | 71 (Table 3) |

The linker script uses 1024 KB of flash and 128 KB of RAM (SRAM1 + SRAM2). Renode's `stm32f4.repl` provides
more (2 MB and 256 KB), so the linker script keeps to the smaller size of the real chip.

## Start-up (`startup.c`)

| Fact | Value | Page |
|---|---|---|
| CPU reads the starting stack pointer from | `0x0000 0000` | 70 |
| CPU then starts from the address stored at | `0x0000 0004` (Reset) | 70, 374 (Table 62) |
| Order of the exception vectors, NMI to SysTick | `0x0000 0008` to `0x0000 003C` | 374 (Table 62) |

## Clock

| Fact | Value | Page |
|---|---|---|
| HSI internal oscillator | 16 MHz | 219 (7.2.2) |
| System clock after reset | HSI | 221 (7.2.6) |
| `RCC_CFGR` reset value | `0x0000 0000` | 229 (7.3.3) |
| AHB prescaler `HPRE` = 0 | not divided | 231 |
| APB1 prescaler `PPRE1` = 0 | not divided | 230 |

USART2 is on APB1, so its clock after reset is 16 MHz.

| Register | Address | Bit used | Page |
|---|---|---|---|
| RCC base | `0x4002 3800` | | 65 |
| `RCC_APB1ENR` | base + `0x40` | | 246 (7.3.13) |
| `USART2EN`, USART2 clock enable | | 17 | 246 (diagram), 248 |

## USART2 (`main.c`)

USART2 base address: `0x4000 4400` (p. 67).

| Register | Offset | Bits used | Page |
|---|---|---|---|
| `USART_SR` status | `0x00` | | 1002 (30.6.1) |
| | | 7 `TXE`: ready for the next byte | 1003 |
| | | 6 `TC`: transmission complete | 1003 |
| `USART_DR` data | `0x04` | 8:0, the byte to send | 1005 (30.6.2) |
| `USART_BRR` baud rate | `0x08` | 15:4 whole part, 3:0 fraction | 1005 (30.6.3) |
| `USART_CR1` control | `0x0C` | | 1005 (30.6.4) |
| | | 13 `UE`: USART enable | 1006 |
| | | 12 `M` = 0 at reset: 8 data bits | 1006 |
| | | 10 `PCE` = 0 at reset: no parity | 1006 |
| | | 3 `TE`: transmitter enable | 1007 |

- **Order of the steps:** the transmitter procedure on p. 966. One stop bit is the default (p. 965).
- **Access size:** these registers must be accessed as 16-bit or 32-bit values (p. 1002).
- **Baud rate:** 115200 baud at 16 MHz with 16x oversampling needs a divider of 8.6875, an error of 0.08%
  (Table 137, p. 977). The encoding method is on p. 974: whole part 8, fraction 0.6875 x 16 = 11 (`0xB`), so
  `USART_BRR = 0x8B`.

## NOTE: GPIO pin setup is left out of M0

`hello_serial` does **not** set up a GPIO pin for USART2. This was agreed for M0 because Renode records what the
USART sends without checking the pin.

**On a real board this firmware would print nothing.** After reset every pin is connected to alternate function 0
(p. 272), not to the USART. USART2 is alternate function 7 (p. 274). Which pin carries USART2 TX is listed in the
"Alternate function mapping" table of the chip's **datasheet**, not in RM0090 (p. 273). That datasheet has not been
supplied yet. Before using a real board, add the GPIO setup from it.

## What an M0 pass in Renode does not prove

- That the baud rate, the USART clock enable or the pins are right. They come from the manual, but Renode prints
  the message without checking them.
- That the chip's errata are handled. The STM32F40x/41x errata sheet has not been read.
