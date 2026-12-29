# MutaBoard

MutaBoard runs STM32F4 firmware in [Renode](https://renode.io) against variants of a sensor's hardware, and reports which
hardware problems the firmware handles and which ones the project's own tests miss.

A firmware test suite usually runs against one part that behaves well. Real boards get similar parts, slow parts and faulty
parts. MutaBoard changes the simulated sensor, runs the same unchanged ELF file, and checks two things separately:

1. Did the firmware still do what its **behaviour contract** says?
2. Did the **project's own tests** notice?

A language model never decides whether firmware passed. Verdicts are plain arithmetic on the recorded run.

> **Status:** early development (version 0.0.0). Milestones M0 to M2 are complete, M3 is waiting for review and M4 has not
> started. "MutaBoard" is a working name.

## Verdicts

| Contract | Project tests | Verdict | Meaning |
|---|---|---|---|
| Met | Pass | **Handled** | The firmware copes with this hardware |
| Broken | Fail | **Caught** | A real problem that the tests found |
| Broken | Pass | **Escaped** | A real problem that the tests missed |
| Met | Fail | **Test too strict** | The test expects one exact part |
| Could not run or timed out | Any | **Inconclusive** | Listed separately, left out of the scores |

- **Robustness** = (handled + too strict) / all conclusive results.
- **Escape rate** = escaped / (caught + escaped). If nothing broke, the report says "no failures to catch".
- Only variants that a person has **approved** count towards the scores. Draft variants still run and are listed, but they
  change neither the scores nor the exit code.

## Supported hardware

- **Chip:** STM32F4 (Arm Cortex-M4)
- **Sensors:** HMC5883L magnetometer and BMP280 pressure sensor, both on `i2c1`. MPU-6050 is planned.

## Requirements

| Tool | Version used in development |
|---|---|
| Renode, with `renode` and `renode-test` on `PATH` | 1.17.1 |
| `arm-none-eabi-gcc` | 16.1.0 |
| Python (3.11 or newer) | 3.13.0 |
| GNU Make | 3.81 |

Development happens on macOS. Renode needs internet access the first time it loads the STM32F4 platform, because it downloads
an SVD file and then caches it.

## Quick start

From the repository root:

```sh
pip install -e .
make -C firmware/compass
mutaboard run firmware/compass/contract.yaml --out results/
mutaboard report results/ --html
```

The install must be editable (`-e`), because the tool reads `platforms/`, `variants/`, `models/` and `datasheets/` from the
repository.

## Commands

| Command | What it does |
|---|---|
| `mutaboard validate contract.yaml` | Checks the contract and that all its files exist |
| `mutaboard variants --sensor hmc5883l` | Lists the variants and their sources |
| `mutaboard run contract.yaml --out results/` | Runs the reference part, then every variant |
| `mutaboard run contract.yaml --only V3` | Runs the reference part, then one variant |
| `mutaboard report results/ --html` | Writes a readable report |

Exit codes of `run`:

| Code | Meaning |
|---|---|
| `0` | No approved variant escaped |
| `1` | At least one failure escaped |
| `2` | The tool could not finish. This includes a failed reference run, and a run where every result is inconclusive |

The firmware must first work on the reference part. If it does not, no variant is run.

## Testing your own firmware

You need three things: an ELF file, a behaviour contract and a Robot Framework test file.

### The behaviour contract

`contract.yaml` says what correct behaviour means. All times are simulated time.

```yaml
version: 1
name: compass-demo
firmware: build/compass.elf
board: stm32f4
sensor: {model: hmc5883l, reference_part: genuine, bus: i2c1}  # genuine | clone
tests: tests/compass.robot
observe:
  heading: {from: uart, port: usart2, pattern: 'HEADING=(\d+\.\d)'}
  error: {from: uart, port: usart2, pattern: 'ERR=(\w+)'}
scenarios:
  - id: turn
    run_ms: 3000
    steps:
      - {at_ms: 0, set: {heading_deg: 0}}
      - {at_ms: 1000, set: {heading_deg: 90}}
expect:
  correct_value: {signal: heading, truth: heading_deg, tolerance: 5, within_ms: 500}
  safe_failure: {signal: error, within_ms: 1000, no_new: heading}
  no_hang: {max_silence_ms: 1500}
```

A scenario can set `heading_deg` for the HMC5883L, and `pressure_hpa` and `temperature_c` for the BMP280.

### The project tests

The `.robot` file must load its board from the variable `${MUTABOARD_BOARD}`, with the normal board as the default. MutaBoard
sets that variable to a changed board for each variant, and `mutaboard validate` refuses tests without it.

```robot
*** Variables ***
${MUTABOARD_BOARD}    ${CURDIR}/board.resc

*** Test Cases ***
Heading Is Printed
    Execute Command           include "${MUTABOARD_BOARD}"
    Create Terminal Tester    sysbus.usart2    timeout=2
    Wait For Line On Uart     content=HEADING=45.0
```

Renode's Robot keywords read `NAME=text` as a named argument, so write `content=HEADING=45.0`.

## Hardware variants

| ID | Change | HMC5883L | BMP280 |
|---|---|:---:|:---:|
| V1 | Output lock differs from the reference part | yes | |
| V2 | Similar part at another address with another register map | yes | |
| V3 | Status register does not work | yes | |
| V4 | Conversion takes the slowest time the datasheet allows | yes | yes |
| F1 | One transfer is refused (NACK) | yes | yes |
| F2 | Sensor missing | yes | yes |
| F3 | I2C controller stays busy | yes | yes |
| D1 | Reading is out of range | yes | yes |
| D2 | Data-ready flag never sets | yes | yes |
| D3 | Reading freezes at an old value | yes | yes |
| D4 | Input jumps across a threshold | yes | yes |
| P1 | Sensor resets while running and loses its settings | yes | yes |

Each variant is a YAML file in `variants/` (HMC5883L) or `variants/bmp280/`, with the source that justifies it. At present
only the HMC5883L **V1** and **V3** are approved. All others are drafts, so a BMP280 run has no scored results yet.

## Chip rules

Every contract run also records all register accesses and checks four rules. Findings appear beside the verdicts and never
change a verdict, a score or the exit code.

| Rule | Level | Reports |
|---|---|---|
| R1 | Error | A peripheral is used before its clock is enabled |
| R2 | Warning | A read-modify-write clears interrupt flags that the code did not mean to clear |
| R3 | Warning | A reserved bit is changed from its reset value |
| R4 | Error | A read-only register is written |

The rules have blind spots. They are listed in [`datasheets/stm32f4.md`](datasheets/stm32f4.md).

## Output

`mutaboard run` writes to the output folder:

| Path | Contents |
|---|---|
| `result.json` | Verdicts, rule findings and scores |
| `report.html` | Readable report, written by `mutaboard report --html` |
| `traces/` | One recording for each variant and scenario |
| `work/` | Generated Renode scripts, project test output and details such as reasons and sources |

## Sample firmware

| Folder | What it is |
|---|---|
| `firmware/compass` | Correct HMC5883L firmware |
| `firmware/compass_two_axis` | Bug on purpose: reads only X and Y, so the output stays locked on some parts (V1) |
| `firmware/compass_poll_forever` | Bug on purpose: waits for "data ready" with no time limit, so it hangs (V3) |
| `firmware/barometer` | Correct BMP280 firmware |
| `firmware/chip_rules` | One small program built six times: correct, and with each chip rule mistake |
| `firmware/hello_serial` | Prints one message on USART2 |

The samples are for simulation only. They leave out GPIO pin setup, so they would not work on a real board.

## Running the tests

```sh
pip install -e ".[dev]"
pytest -v
```

The tests need all the tools listed under Requirements and take about 7 minutes. They run one Renode process at a time.

## Repository layout

| Folder | Contents |
|---|---|
| `mutaboard/` | Command line tool, runner, verdicts, reports and chip rules (Python) |
| `models/` | Sensor models loaded by Renode (C#) |
| `platforms/` | Renode board descriptions and scripts |
| `variants/` | Hardware changes and their sources |
| `datasheets/` | Register and timing facts with page numbers, and ST's SVD file |
| `firmware/` | Sample projects (C) |
| `tests/` | Acceptance tests for each milestone |

## Third-party software

Every third-party tool, library and file is listed with its licence in [THIRD_PARTY.md](THIRD_PARTY.md). Datasheets and
manuals are copyrighted, so they are cited by document and page and are not stored here.
