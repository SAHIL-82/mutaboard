# STM32F4 facts used by the firmware

Every STM32F4 address, offset and bit in `firmware/` is listed here with the page it came from.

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

## I2C1 (compass samples, M1)

I2C1 base address: `0x4000 5400` (p. 67). Its clock switch is `I2C1EN`, bit 21 of `RCC_APB1ENR` (p. 246).

| Register | Offset | Bits used | Page |
|---|---|---|---|
| `I2C_CR1` control 1 | `0x00` | | 855 (27.6.1) |
| | | 0 `PE`: I2C on | 857 |
| | | 8 `START`, 9 `STOP`, 10 `ACK` | 856 |
| `I2C_CR2` control 2 | `0x04` | 5:0 `FREQ`: APB1 clock in MHz | 857, 858 |
| `I2C_DR` data | `0x10` | 7:0, the byte | 860 (27.6.5) |
| `I2C_SR1` status 1 | `0x14` | | 860 (27.6.6) |
| | | 0 `SB`: START sent | 863 |
| | | 1 `ADDR`: address sent and accepted | 863 |
| | | 2 `BTF`: byte transfer finished | 863 |
| | | 6 `RxNE`: a byte has arrived | 862 |
| | | 7 `TxE`: ready for the next byte | 862 |
| `I2C_SR2` status 2 | `0x18` | 1 `BUSY`: bus in use | 863, 864 |
| `I2C_CCR` clock | `0x1C` | 11:0 `CCR` | 865 (27.6.8) |
| `I2C_TRISE` rise time | `0x20` | 5:0 `TRISE` | 866 (27.6.9) |

- **Set-up order:** `CR2`, `CCR`, `TRISE`, then `PE` (p. 842). `CCR` and `TRISE` may only change while `PE` = 0
  (p. 865, 866).
- **100 kHz from 16 MHz:** one clock tick is 62.5 ns. SCL is high for `CCR` ticks and low for `CCR` ticks (p. 865), so
  5000 ns / 62.5 ns gives `CCR = 80`. The longest rise time is 1000 ns, so `TRISE = 1000 / 62.5 + 1 = 17` (p. 866).
- **Sending:** START, address, then bytes (p. 842 to 844, Figure 243). `ADDR` is cleared by reading `SR1` then `SR2`
  (p. 863).
- **Receiving:** clear `ACK` and set `STOP` before the last byte (p. 844). For a single byte, clear `ACK` before clearing
  `ADDR` (p. 844, 845). This has to happen before the byte finishes (p. 845), about 90 us at 100 kHz.
- **Between transfers:** wait for `BUSY` = 0, which the hardware clears when it sees the STOP (p. 864). `CR1` must not be
  written while a STOP is pending (p. 857).

## I2C faults (variants F1, F2 and F3, M2)

These facts are used by `models/HMC5883L.cs` and by the correct sample `firmware/compass`.

| Fact | Page |
|---|---|
| `AF`, bit 10 of `SR1`: set when no acknowledge is returned | 861 |
| `AF` is cleared by software writing 0, or when `PE` = 0. Reading does not clear it | 861 |
| After `AF`, software must send a STOP or a repeated START | 846 |
| `STOP` is cleared by hardware when the STOP has been sent | 856 |
| `BUSY`, bit 1 of `SR2`: set when SDA or SCL is low, cleared by a STOP, and still updated while `PE` = 0 | 864 |
| Setting `START` gives a START condition "when the BUSY bit is cleared" | 842 |
| `BUSY` can stay locked "due to a glitch on the bus". `SWRST` can end that | 855 |
| Before clearing `SWRST`, the lines must be released and the bus free | 855 |

- **F1 and F2:** an address that nobody answers sets `AF`. Renode does this itself for an empty address, so the model
  sends the firmware's address byte to an empty address.
- **F3:** from its start time `BUSY` always reads 1 and `SB` never sets, because of p. 842. The model treats the lines as
  held low, so `SWRST` does not help (p. 855). This is not a listed erratum of the STM32F405/407: ES0182 Rev 19,
  section 2.10 (p. 22 to 24), has no entry for a locked `BUSY` flag.
- **Two Renode differences that the model corrects while a fault is active:** Renode clears `AF` when `SR1` is read, and it
  can leave `STOP` set after a refused address.

## GPIO (pin recording test, M2)

`GPIOA` base: `0x4002 0000` (p. 65). `GPIOx_MODER` is at `0x00`, and `01` makes a pin an output (p. 283). `GPIOx_BSRR` is at
`0x18`: bits 15:0 set a pin and bits 31:16 reset it (p. 286).

## TIM2, the millisecond timer (compass samples, M1)

TIM2 base address: `0x4000 0000` (p. 67). Its clock switch is `TIM2EN`, bit 0 of `RCC_APB1ENR` (p. 249). Its clock is the
APB1 clock when the APB prescaler is 1 (p. 218), so 16 MHz after reset.

| Register | Offset | Bits used | Page |
|---|---|---|---|
| `TIM2_CR1` control | `0x00` | 0 `CEN`: count | 624 (18.4.1), 625 |
| `TIM2_EGR` events | `0x14` | 0 `UG`: load the prescaler now | 631 (18.4.6), 632 |
| `TIM2_CNT` counter, 32 bits | `0x24` | all | 638 (18.4.10) |
| `TIM2_PSC` prescaler | `0x28` | 15:0, divides by value + 1 | 638 (18.4.11) |

`PSC = 15999` gives 16 MHz / 16000 = 1000 counts per second.

## NOTE: GPIO pin setup is left out

`hello_serial` does **not** set up a GPIO pin for USART2. This was agreed for M0 because Renode records what the
USART sends without checking the pin.

**On a real board this firmware would print nothing.** After reset every pin is connected to alternate function 0
(p. 272), not to the USART. USART2 is alternate function 7 (p. 274). Which pin carries USART2 TX is listed in the
"Alternate function mapping" table of the chip's **datasheet**, not in RM0090 (p. 273). That datasheet has not been
supplied yet. Before using a real board, add the GPIO setup from it.

The M1 compass samples leave out the USART2 and I2C1 pins for the same reason, so they would not work on a real board yet.

## What a pass in Renode does not prove

- That the baud rate, the USART clock enable or the pins are right. They come from the manual, but Renode prints
  the message without checking them.
- That the I2C speed is right. Renode ignores `CCR`, `TRISE` and `ACK` (it logs "Unhandled write") and moves each byte
  in under a microsecond, not about 90.
- That the chip's errata are handled. Only the I2C section of the STM32F405/407 errata sheet (ES0182 Rev 19, section 2.10)
  has been read, and only to look for a locked `BUSY` flag.
