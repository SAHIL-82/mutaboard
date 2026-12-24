# MutaBoard

MutaBoard runs STM32F4 firmware in Renode against variants of a sensor's hardware, and reports which
hardware problems the firmware handles and which ones the project's own tests miss.

**Status:** Milestone M0 (Setup). Work on one milestone at a time, then stop for review. Do not commit or
push until the user has reviewed.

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

## Engineering & Verification Rules (Apply in Every Session)

- Never state a register address, bit, or timing value from memory. Always read it from the datasheet/manual supplied by the user and record the exact document and page number in `datasheets/`.
- Never state a Renode class, platform file, or monitor command from memory. Always verify against the installed Renode version first.
- Never let a language model decide whether firmware passed.
- If anything in the specification is unclear or looks wrong, stop and ask instead of guessing.
- Never add features, chips, sensors, or cloud services outside the master specification.

## Reference File Formats (Do Not Implement Until M2, Do Not Rename Fields)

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

## CLI Commands (Do Not Implement Until M2)

- `mutaboard validate contract.yaml` — Checks the contract and that all files exist
- `mutaboard variants --sensor hmc5883l` — Lists the variants and their sources
- `mutaboard run contract.yaml --out results/` — Runs the reference part, then every variant
- `mutaboard run contract.yaml --only V3` — Runs one variant
- `mutaboard report results/ --html` — Writes a readable report
- Exit codes: `0` = nothing escaped, `1` = at least one failure escaped, `2` = tool could not finish.

## Working Commands (M0)

Run from the repository root:

```sh
make -C firmware/hello_serial        # build the ELF
renode --plain --disable-gui --console platforms/stm32f4_m0.resc -e quit </dev/null   # one headless run
cat firmware/hello_serial/build/serial.txt                                            # its serial output
pytest -v                            # all tests
```

## Renode Facts Checked on This Machine (1.17.1)

- With `--disable-gui` alone, a script error leaves Renode waiting forever. Add `--console`, `-e quit` and a closed stdin so it prints the error and exits.
- Renode exits with status 0 even when a script command fails. Always check the output as well as the status.
- `CreateFileBackend` never overwrites: it renames an existing file to `<name>.1` first.
- `renode` is a shell script that starts .NET as a child. To stop it on a timeout, kill the whole process group.
- `platforms/cpus/stm32f4.repl` downloads an SVD file the first time it loads, then uses a local cache. A new machine needs internet access for its first run.
