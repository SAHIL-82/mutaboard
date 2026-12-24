# MutaBoard

MutaBoard runs STM32F4 firmware in Renode against variants of a sensor's hardware, and reports which
hardware problems the firmware handles and which ones the project's own tests miss.

**Status:** M0 (Setup), M1 (First flip) and M2 (Core tool) are complete. M3 (Rules and second sensor) is complete and waiting
for review. M4 has not started. Work on one milestone at a time, then stop for review. Do not commit or push until the user
has reviewed.

## Fixed Decisions

- Competition: Microsoft Imagine Cup 2027, Student Startup category, due 28 February 2027.
- Chip: STM32F4 family (Arm Cortex-M4) only.
- Simulator: Renode.
- Sensors, in build order: HMC5883L magnetometer, BMP280 pressure sensor, MPU-6050 motion sensor.
- Host code: Python 3 for the command line tool, runner, verdicts and reports.
- Sensor models: C# classes loaded by Renode (because Renode's built-in Python is Python 2).
- Firmware samples: C.
- Role of the language model: Drafts hardware facts from datasheets for a person to approve. It NEVER decides pass or fail.
- Development machine: MacBook M3 with 8 GB RAM, one Renode run at a time. Parallel runs happen on Azure.
- Working name: MutaBoard (no trademark search done).

## Scope Limits (Leave Out)

- No ESP32, Wi-Fi, Bluetooth, or any second chip family.
- No automatic code fixing.
- No formal proof with Z3.
- No automatic creation of new sensor models.
- No 3D chip graphics.
- No remote testing on a farm of real boards.
- First version scope: 1 chip family, 3 I2C sensors, 12 hardware changes (V1–V4, F1–F3, D1–D4, P1), 4 chip rules (R1–R4).
- Never copy code from Existing Work (Embedder, Wokwi agent skills, FirmAI, EmbedGym, LabWired, SEmu, svd-firmwareguard). Record every third-party library/tool and its licence in THIRD_PARTY.md.

## Verdict Rules

- Contract Met + Project tests Pass -> Handled (firmware copes with this hardware)
- Contract Broken + Project tests Fail -> Caught (a real problem that the tests found)
- Contract Broken + Project tests Pass -> Escaped (a real problem that the tests missed)
- Contract Met + Project tests Fail -> Test too strict (the test expects one exact part)
- Could not run or timed out + Any -> Inconclusive (left out of scores and listed separately)
- Robustness = (handled + too-strict) / all conclusive results.
- Escape rate = escaped / (caught + escaped). If nothing broke, show "no failures to catch", not 0%.
- Chip rule findings (R1–R4) appear beside the verdicts and never change the two scores.
- Only variants with `status: approved` count towards the scores.
- Draft variants still run and are listed, but they change neither the scores nor the exit code.
- Only the user approves a variant. Never set `status: approved` or `approved_by` without being told to.
- V1 is always the opposite of the reference part: lock on when the reference has no lock (`reference_part: clone`), lock off
  when `reference_part: genuine`. The runner does this, whatever `output_lock` says in `variants/V1.yaml`.
- V4 uses 2 output periods for the first result (133 ms at 15 Hz, datasheet p. 14). The reference uses 1 (67 ms, p. 18). The
  datasheet gives no maximum conversion time.
- A run is also inconclusive when a fault never happened during it, or when it ended too soon after the fault to judge.

## Engineering & Verification Rules (Apply in Every Session)

- Never state a register address, bit, or timing value from memory. Always read it from the datasheet/manual supplied by the user and record the exact document and page number in `datasheets/`.
- Never state a Renode class, platform file, or monitor command from memory. Always verify against the installed Renode version first.
- Never let a language model decide whether firmware passed.
- If anything in the specification is unclear or looks wrong, stop and ask instead of guessing.
- Never add features, chips, sensors, or cloud services outside the master specification.

## Project Test Rule

A project's `.robot` file must load its board from the Robot variable `${MUTABOARD_BOARD}`, with its normal board as the
default. The runner sets that variable to a changed board for each variant. `mutaboard validate` refuses tests without it.

```robot
*** Variables ***
${MUTABOARD_BOARD}    ${CURDIR}/board.resc

*** Test Cases ***
Heading Is Printed
    Execute Command           include "${MUTABOARD_BOARD}"
    Create Terminal Tester    sysbus.usart2    timeout=2
    Wait For Line On Uart     content=HEADING=45.0
```

## File Formats (Field Names Frozen at the End of M2)

The field names of the contract, the variant and the result are frozen. Do not rename, add or remove any. Text that has no
field in the result (titles, sources, reasons) goes to `results/work/details.json`, which is not a frozen format.

`variants/*.yaml` holds the changes for the HMC5883L. Every later sensor has its own folder with the same IDs and titles, like
`variants/bmp280/V4.yaml`, because each sensor needs its own source and its own approval.

Behaviour contract (`contract.yaml`):

```yaml
version: 1
name: compass-demo
firmware: build/compass.elf
board: stm32f4
sensor: {model: hmc5883l, reference_part: genuine, bus: i2c1}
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

Variant (`variants/<id>.yaml`):

```yaml
id: V3
title: Status register does not work
applies_to: [hmc5883l]
set: {status_register_works: false}
requires: either  # correct_value | safe_failure | either
source:
  kind: documentation  # datasheet | erratum | paper | documentation
  url: https://docs.paparazziuav.org/latest/module__mag_qmc5883l.html
  page: null
status: draft  # draft | approved
approved_by: null
```

Result (`results/result.json`):

```json
{
  "run_id": "2027-01-12T10-04-11Z",
  "firmware_sha256": "...",
  "renode_version": "...",
  "reference_run": "passed",
  "results": [
    {
      "variant": "V3",
      "scenario": "turn",
      "contract": "broken",
      "broken_expectation": "no_hang",
      "project_tests": "passed",
      "verdict": "escaped",
      "evidence": {"at_ms": 1500, "trace": "traces/V3-turn.log"}
    }
  ],
  "rule_findings": [],
  "scores": {"robustness": null, "escape_rate": null}
}
```

One entry of `rule_findings` (added in M3). One problem is one entry, however many runs it was seen in:

```json
{
  "rule": "R1",
  "level": "Error",
  "peripheral": "I2C1",
  "register": "CR2",
  "message": "I2C1 is used while its clock is off: bit 21 of RCC_APB1ENR is 0",
  "runs": ["reference-weather", "F2-weather"],
  "evidence": {"at_ms": 0, "pc": "0x080001E2", "trace": "traces/reference-weather.log"}
}
```

## Chip Rules (M3)

- R1 Error: a peripheral is used before its clock is enabled. R2 Warning: a read-modify-write clears interrupt flags that the
  code did not mean to clear. R3 Warning: a reserved bit is changed from its reset value. R4 Error: a read-only register is
  written.
- Findings never change a verdict, a score or the exit code. They are also reported when the reference run fails.
- Register facts come from `datasheets/STM32F407.svd` (ST's file, never edit it). Corrections go in
  `datasheets/stm32f4_svd_overrides.yaml`, and each one needs a page of RM0090.
- What the rules cannot see is listed in `datasheets/stm32f4.md`.

## CLI Commands

- `mutaboard validate contract.yaml` — Checks the contract and that all files exist
- `mutaboard variants --sensor hmc5883l` — Lists the variants and their sources
- `mutaboard run contract.yaml --out results/` — Runs the reference part, then every variant
- `mutaboard run contract.yaml --only V3` — Runs one variant
- `mutaboard report results/ --html` — Writes a readable report
- Exit codes: `0` = nothing escaped, `1` = at least one failure escaped, `2` = tool could not finish (this includes a failed
  reference run, and a run where every result is inconclusive).

## Working Commands

Run from the repository root:

```sh
pip install -e .                     # once: installs the `mutaboard` command
make -C firmware/compass             # build a sample before running it
mutaboard run firmware/compass/contract.yaml --out results/
mutaboard report results/ --html
make -C firmware/barometer           # the BMP280 sample. Run it with its own contract.yaml
make -C firmware/chip_rules          # six small programs: correct, and one for each chip rule mistake
make -C firmware/hello_serial        # build the ELF
renode --plain --disable-gui --console platforms/stm32f4_m0.resc -e quit </dev/null   # one headless run
cat firmware/hello_serial/build/serial.txt                                            # its serial output
pytest -v                            # all tests, about 7 minutes, one Renode process at a time
```

## Renode Facts Checked on This Machine (1.17.1)

- With `--disable-gui` alone, a script error leaves Renode waiting forever. Add `--console`, `-e quit` and a closed stdin so it prints the error and exits.
- Renode exits with status 0 even when a script command fails. Always check the output as well as the status.
- `CreateFileBackend` never overwrites: it renames an existing file to `<name>.1` first.
- `renode` is a shell script that starts .NET as a child. To stop it on a timeout, kill the whole process group.
- A failing script does not stop later `-e` commands. So the runner's scripts end with `echo "MUTABOARD RUN COMPLETE"`, and
  only that line proves that everything ran.
- Quote paths (`include "/a b/x.resc"`). A script path given directly on the command line breaks on a space.
- `log-timestamps-type = Virtual` in a `--config` file stamps every log line with simulated time.
- `sysbus LogAllPeripheralsAccess true` records register names, values and the program counter. Firmware that reads two
  registers in turn with no pause defeats the merging of repeated lines (533 MB for 3 s), so the runner stops at 200 MB.
- The `peripherals` command prints the start address of every peripheral. The recording only has names and offsets.
- Peripherals that `stm32f4.repl` does not simulate (SYSCFG, ADC, SDIO) are logged by `sysbus` in another format, with the
  full address.
- Renode does not check clock enables: firmware with a missing `RCC` line works. Only rule R1 finds that.
- `sysbus.cpu DisassembleBlock <address> <bytes>` prints the instructions. Rule R2 needs them.
- Writing `EXTI_SWIER` does not set `EXTI_PR`. A rising edge on a GPIO output pin does.
- A repeated log line is written once more with its count, like ` (3)`.
- `i2c1` in `stm32f4.repl` is `I2C.STM32F1_I2C`. A sensor object cannot refuse a transfer or hold `BUSY`, so F1, F2, V2 and
  F3 use `SetHookBeforePeripheralWrite` and `SetHookAfterPeripheralRead` from C#.
- Renode's Robot keywords read `NAME=text` as a named argument. Write `content=HEADING=45.0`.
- `renode-test` uses its own Robot Framework, passes `--variable NAME:value` on, and writes `robot_output.xml`.
- `platforms/cpus/stm32f4.repl` downloads an SVD file the first time it loads, then uses a local cache. A new machine needs internet access for its first run.
