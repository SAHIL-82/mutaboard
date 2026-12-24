# Third-Party Tools and Libraries

Everything external that MutaBoard uses so far, with the version installed on the development machine.
One file is copied into this repository: ST's SVD file, listed below. Update this file whenever a tool or library is added or
upgraded.

## Files in this repository

| File | Version | Licence | Used for |
|---|---|---|---|
| `datasheets/STM32F407.svd` | 1.7, copyright 2024 STMicroelectronics | Apache-2.0 | Names, addresses, access and reset values of the STM32F405/407 registers, for the chip rules |

- **Source:** <https://github.com/modm-io/cmsis-svd-stm32>, file `stm32f4/STM32F407.svd`, commit
  `c28b017f945eafbe1a4292b47a1cff830a95731b`. That project collects the SVD files from ST's website. Its README says that only
  line endings and trailing spaces were changed.
- **SHA-256:** `6232de36a4a4b87de56e59b8d73456fa99067775bd12ffc5c1258a091d4d568c`
- **Licence:** the notice is at the top of the file itself and must stay there. The full text is at
  <https://www.apache.org/licenses/LICENSE-2.0>.
- **Changes:** none. Corrections are in `datasheets/stm32f4_svd_overrides.yaml`, which is our own work.

## Simulator

| Name | Version | Licence | Used for |
|---|---|---|---|
| [Renode](https://renode.io) | 1.17.1 (build 1.17.1+20261126gite91f8232b) | MIT; its bundled libraries have their own licences, in Renode's `licenses` folder | Simulating the STM32F4 |
| .NET (`dotnet@10` from Homebrew) | SDK 10.0.405, runtime 10.0.16 | MIT | Runs Renode |

Renode's own `platforms/cpus/stm32f4.repl` is loaded from the Renode installation, not copied here. The first
time it loads, Renode downloads `STM32F40x.svd.gz` from `dl.antmicro.com`. That is an older file (version 1.5) with no licence
text in it, so do not add it to this repository. MutaBoard reads its own copy of ST's newer file instead.

## Project tests (`renode-test`)

`renode-test` comes with Renode and runs a project's `.robot` files. These packages are inside Renode's own Python
environment (`libexec/venv`), so MutaBoard does not install them.

| Name | Version | Licence | Used for |
|---|---|---|---|
| Robot Framework | 6.1 | Apache-2.0 | Running `.robot` files |
| robotframework-retryfailed | 0.2.0 | Apache-2.0 | Needed by `renode-test` |
| psutil | 5.9.3 | BSD-3-Clause | Needed by `renode-test` |
| PyYAML | 6.0.3 | MIT | Needed by `renode-test` |
| construct | 2.10.68 | MIT | In the same environment |
| pyelftools | 0.30 | Public domain | In the same environment |
| pycparser | 3.12 | BSD-3-Clause | In the same environment |
| certifi | 2026.11.20 | MPL-2.0 | In the same environment |

## Firmware build

| Name | Version | Licence | Used for |
|---|---|---|---|
| arm-none-eabi-gcc (Homebrew) | 16.1.0 | GPL-3.0-or-later WITH GCC-exception-3.1 | Compiling the C firmware |
| libgcc, part of arm-none-eabi-gcc | 16.1.0 | GPL-3.0-or-later WITH GCC-exception-3.1 | 64-bit division in `firmware/barometer`. The exception allows linking it into any program |
| arm-none-eabi-binutils (Homebrew) | 2.46.0 | GPL-3.0-or-later | Assembling and linking |
| GNU Make (from macOS) | 3.81 | GPL-2.0-or-later | Running the firmware build |

## Python

| Name | Version | Licence | Used for |
|---|---|---|---|
| Python | 3.13.0 | PSF-2.0 | Host code and tests |
| pytest | 9.1.1 | MIT | Test runner |
| pluggy | 1.6.0 | MIT | Needed by pytest |
| iniconfig | 2.3.0 | MIT | Needed by pytest |
| packaging | 25.0 | Apache-2.0 OR BSD-2-Clause | Needed by pytest |
| Pygments | 2.19.2 | BSD-2-Clause | Needed by pytest |
| PyYAML | 6.0.3 | MIT | Reading contract and variant files. The only library the `mutaboard` tool needs |
| setuptools | 82.0.1 | MIT | Build backend named in `pyproject.toml` |

## Formulas

The BMP280 compensation formulas come from the Bosch datasheet BST-BMP280-DS001-26 (p. 22 and 44), which prints them for use "at
the user's risk". They were written anew for this project in `firmware/barometer/main.c` and `models/BMP280.cs`. Bosch's driver
code was not used.
