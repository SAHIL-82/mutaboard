"""Milestone M3 acceptance tests: the four chip rules and the BMP280 pressure sensor.

Needs `renode`, `renode-test`, `make` and `arm-none-eabi-gcc` on PATH. A missing
tool is a failure, not a skip.

Sections 1 to 3 need no simulator and are quick. The rest run real firmware in real
headless Renode, one process at a time.

Page numbers are RM0090 Rev 23 ("RM") and the BMP280 datasheet, revision 1.26 ("BMP").
"""

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from mutaboard import cli, report, rules, runner, svd, verdict
from mutaboard.contract import ContractError, load_contract
from mutaboard.variants import VariantError, load_variants, part_settings

REPO = Path(__file__).resolve().parent.parent
FIRMWARE = REPO / "firmware"
BAROMETER = FIRMWARE / "barometer"  # correct BMP280 firmware
CHIP_RULES = FIRMWARE / "chip_rules"  # one small program, built once per mistake
COMPASS = FIRMWARE / "compass"  # correct HMC5883L firmware from M2

BMP280_IDS = ["V4", "F1", "F2", "F3", "D1", "D2", "D3", "D4", "P1"]
ALL_12_IDS = ["V1", "V2", "V3", "V4", "F1", "F2", "F3", "D1", "D2", "D3", "D4", "P1"]

FINDING_FIELDS = ["rule", "level", "peripheral", "register", "message", "runs", "evidence"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def run_cli(*arguments):
    """Run the real command line tool in its own process."""
    return subprocess.run(
        [sys.executable, "-m", "mutaboard.cli", *map(str, arguments)],
        cwd=REPO, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900,
    )


def build(folder):
    result = subprocess.run(
        ["make", "-C", str(folder), "clean", "all"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout
    assert "-Wall" in result.stdout and "-Wextra" in result.stdout, result.stdout
    assert "warning:" not in result.stdout, result.stdout


def read_result(folder):
    return json.loads((folder / "result.json").read_text(encoding="utf-8"))


def copy_with_changes(source, target, changes):
    """Copy a sample project, change lines of its main.c, and build it."""
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("build", "board.resc"))
    code = (target / "main.c").read_text(encoding="utf-8")
    for old, new in changes.items():
        assert code.count(old) == 1, f"{old!r} must be in main.c exactly once"
        code = code.replace(old, new)
    (target / "main.c").write_text(code, encoding="utf-8")
    build(target)
    return target


# ---------------------------------------------------------------------------
# 1. The SVD file and the corrections to it
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def chip():
    return svd.load_chip()


@pytest.fixture(scope="module")
def uncorrected():
    return svd.load_chip(overrides_file=None)


def test_the_svd_file_and_its_licence_are_recorded():
    text = svd.SVD_FILE.read_text(encoding="utf-8")
    assert "Copyright (c) 2024 STMicroelectronics" in text
    assert "SPDX-License-Identifier: Apache-2.0" in text
    notes = (REPO / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert svd.SVD_FILE.name in notes
    assert hashlib.sha256(svd.SVD_FILE.read_bytes()).hexdigest() in notes


@pytest.mark.parametrize(
    "address, name, access, reset_value, reserved",
    [
        (0x4000440C, "USART2.CR1", "read-write", 0x0, 0xFFFF4000),  # RM p. 67, 1005
        (0x40005418, "I2C1.SR2", "read-only", 0x0, 0xFFFF0008),  # RM p. 863
        (0x40020010, "GPIOA.IDR", "read-only", 0x0, 0xFFFF0000),  # RM p. 285
        (0x40020000, "GPIOA.MODER", "read-write", 0xA8000000, 0x0),  # RM p. 283
        (0x40020400, "GPIOB.MODER", "read-write", 0x00000280, 0x0),  # RM p. 283
        (0x40013C14, "EXTI.PR", "read-write", 0x0, 0xFF800000),  # RM p. 388
        (0x40023830, "RCC.AHB1ENR", "read-write", 0x00100000, 0x818BEE00),  # RM p. 243
    ],
)
def test_an_address_gives_the_register_the_manual_describes(
    chip, address, name, access, reset_value, reserved
):
    register = chip.register_at(address)
    assert f"{register.peripheral}.{register.name}" == name
    assert register.access == access
    assert register.reset_value == reset_value
    assert register.reserved == reserved


def test_a_byte_in_the_middle_belongs_to_its_register(chip):
    assert chip.register_at(0x40020015).name == "ODR"
    assert chip.register_at(0x20000000) is None  # RAM is not a register


@pytest.mark.parametrize(
    "peripheral, register, bit",
    [
        ("GPIOA", "AHB1ENR", 0),  # RM p. 245
        ("DMA1", "AHB1ENR", 21),  # RM p. 244
        ("RNG", "AHB2ENR", 6),  # RM p. 245
        ("FSMC", "AHB3ENR", 0),  # RM p. 246
        ("I2C1", "APB1ENR", 21),  # RM p. 247
        ("USART2", "APB1ENR", 17),  # RM p. 248
        ("TIM2", "APB1ENR", 0),  # RM p. 249
        ("SYSCFG", "APB2ENR", 14),  # RM p. 250
        ("Ethernet_DMA", "AHB1ENR", 25),  # RM p. 243, only from the override file
        ("OTG_FS_GLOBAL", "AHB2ENR", 7),  # RM p. 245, only from the override file
        ("HASH", "AHB2ENR", 5),  # RM p. 245, only from the override file
    ],
)
def test_every_peripheral_knows_its_clock_switch(chip, peripheral, register, bit):
    clock = chip.clocks[peripheral]
    assert (clock.register, clock.bit) == (register, bit)


def test_only_peripherals_without_a_switch_in_the_manual_have_no_clock(chip):
    # RM p. 243 to 250 list no enable bit for these. Everything else must have one,
    # or rule R1 would silently skip it.
    peripherals = {register.peripheral for register in chip.registers.values()}
    assert peripherals - set(chip.clocks) == {
        "RCC", "FLASH", "EXTI", "IWDG", "RTC", "DBG", "C_ADC", "I2S2ext", "I2S3ext",
        "GPIOJ", "GPIOK",
    }


def test_every_override_cites_a_page_of_the_manual():
    data = yaml.safe_load(svd.OVERRIDES_FILE.read_text(encoding="utf-8"))
    assert data["manual"] == "RM0090 Rev 23"
    entries = data["clock_enables"] + data["registers"]
    assert len(entries) >= 10
    for entry in entries:
        assert isinstance(entry["page"], int) and 1 <= entry["page"] <= 1741, entry
        assert entry["reason"].strip(), entry


@pytest.mark.parametrize(
    "entry, words",
    [
        ({"registers": ["PWR.CR"], "reason": "x", "not_reserved": "14"}, "page"),
        ({"registers": ["PWR.NOPE"], "page": 141, "reason": "x", "not_reserved": "14"}, "PWR.NOPE"),
        ({"registers": ["PWR.CR"], "page": 141, "reason": "x", "typo": "14"}, "typo"),
    ],
)
def test_a_bad_override_is_refused(tmp_path, entry, words):
    path = tmp_path / "overrides.yaml"
    path.write_text(yaml.safe_dump(
        {"manual": "RM0090 Rev 23", "clock_enables": [], "registers": [entry]}
    ))
    with pytest.raises(svd.SvdError, match=re.escape(words)):
        svd.load_chip(overrides_file=path)


def test_the_overrides_correct_real_mistakes_in_the_svd(chip, uncorrected):
    def both(address):
        return uncorrected.register_at(address), chip.register_at(address)

    # RM p. 388: the SVD never says that these bits are cleared by writing 1.
    before, after = both(0x40013C14)
    assert (before.write_1_to_clear, after.write_1_to_clear) == (0, 0x007FFFFF)
    # RM p. 295: bit 0 can be written, but the SVD calls the register read-only.
    before, after = both(0x40013820)
    assert (before.access, after.access) == ("read-only", "read-write")
    # RM p. 859: software must keep bit 14 at 1. The SVD calls it reserved.
    before, after = both(0x40005408)
    assert (before.reserved >> 14 & 1, after.reserved >> 14 & 1) == (1, 0)
    # RM p. 141: the SVD does not know VOS, bit 14.
    before, after = both(0x40007000)
    assert (before.reserved >> 14 & 1, after.reserved >> 14 & 1) == (1, 0)
    # RM p. 1013: TXE and TC are 1 after a reset. The SVD has them 16 bits too high.
    before, after = both(0x40004400)
    assert (before.reset_value, after.reset_value) == (0x00C00000, 0x000000C0)


# ---------------------------------------------------------------------------
# 2. The rules on short recordings, written by hand in Renode's own log format
# ---------------------------------------------------------------------------

ADDRESSES = {
    "rcc": 0x40023800, "usart2": 0x40004400, "gpioPortA": 0x40020000, "exti": 0x40013C00,
    "i2c1": 0x40005400, "rtc": 0x40002800,
}
CLOCKS_ON = "rcc: [cpu: 0x8000010] WriteUInt32 to 0x30 (AHB1PeripheralClockEnable), value 0x100001"


def check(chip, *lines, code=""):
    text = "\n".join(
        f"[00:00:00.{number:03d}000000]  [INFO] {line}" for number, line in enumerate(lines)
    )
    checker = rules.RuleCheck(chip)
    checker.add("V3-turn", "traces/V3-turn.log", rules.read_accesses(text, ADDRESSES))
    return checker.findings(rules.read_code(code))


def ids(findings):
    return [finding["rule"] for finding in findings]


def test_r1_names_the_peripheral_and_its_first_access(chip):
    (finding,) = check(
        chip,
        "usart2: [cpu: 0x800009A] WriteUInt32 to 0xC (Control1), value 0x2000",
        "usart2: [cpu: 0x80000A0] WriteUInt32 to 0x8 (BaudRate), value 0x8B",
    )
    assert list(finding) == FINDING_FIELDS
    assert (finding["rule"], finding["level"]) == ("R1", "Error")
    assert (finding["peripheral"], finding["register"]) == ("USART2", "CR1")
    assert "bit 17" in finding["message"] and "APB1ENR" in finding["message"]
    assert finding["runs"] == ["V3-turn"]
    assert finding["evidence"] == {"at_ms": 0, "pc": "0x0800009A", "trace": "traces/V3-turn.log"}


def test_r1_accepts_a_clock_that_was_switched_on_first(chip):
    enable = "rcc: [cpu: 0x800008E] WriteUInt32 to 0x40 (APB1PeripheralClockEnable), value 0x20000"
    use = "usart2: [cpu: 0x800009A] WriteUInt32 to 0xC (Control1), value 0x2000"
    assert check(chip, enable, use) == []
    # Writing only the byte that holds bit 17 is just as good.
    byte = "rcc: [cpu: 0x800008E] WriteByte to 0x42 (APB1PeripheralClockEnable+0x2), value 0x2"
    assert check(chip, byte, use) == []


def test_r1_sees_a_clock_that_goes_off_again(chip):
    on = "rcc: [cpu: 0x800008E] WriteUInt32 to 0x40 (APB1PeripheralClockEnable), value 0x20000"
    off = "rcc: [cpu: 0x8000094] WriteUInt32 to 0x40 (APB1PeripheralClockEnable), value 0x0"
    use = "usart2: [cpu: 0x800009A] ReadUInt32 from 0x0 (Status), returned 0xC0"
    assert ids(check(chip, on, off, use)) == ["R1"]
    # A restart of the chip switches every clock off (RM p. 64).
    restart = "cpu: Setting initial values: PC = 0x8000043, SP = 0x20020000."
    assert ids(check(chip, on, restart, use)) == ["R1"]


def test_rules_also_see_peripherals_that_renode_does_not_simulate(chip):
    # Renode has no SYSCFG. It logs the access in another format, under "sysbus".
    (finding,) = check(
        chip,
        "sysbus: [cpu: 0x800019E] WriteDoubleWord of value 0x3 to an unimplemented register "
        "SYSCFG:EXTICR1 (0x40013808) generated from SVD",
    )
    assert (finding["rule"], finding["peripheral"]) == ("R1", "SYSCFG")


def test_r3_reserved_bit_changed(chip):
    (finding,) = check(
        chip, "exti: [cpu: 0x80000A2] WriteUInt32 to 0x0 (InterruptMask), value 0xFFFFFFFF"
    )
    assert (finding["rule"], finding["level"]) == ("R3", "Warning")
    assert (finding["peripheral"], finding["register"]) == ("EXTI", "IMR")
    assert "31:23" in finding["message"]


@pytest.mark.parametrize(
    "line",
    [
        # Reserved bits that are 1 after a reset must stay 1. RTC_ISR bits 2:0 are fields.
        "exti: [cpu: 0x80000A2] WriteUInt32 to 0x0 (InterruptMask), value 0x7FFFFF",
        # A half-word write does not touch the upper half, so it cannot break a rule there.
        "gpioPortA: [cpu: 0x80000A2] WriteUInt16 to 0x14 (OutputData), value 0xFFFF",
        # RM p. 859 tells software to set this bit. Only the raw SVD calls it reserved.
        "i2c1: [cpu: 0x80000A2] WriteUInt32 to 0x8 (OwnAddress1), value 0x4000",
    ],
)
def test_r3_stays_quiet_when_reserved_bits_keep_their_value(chip, line):
    clocks = "rcc: [cpu: 0x8000010] WriteUInt32 to 0x40 (APB1PeripheralClockEnable), value 0x200000"
    assert check(chip, CLOCKS_ON, clocks, line) == []


def test_r4_read_only_register_written(chip):
    (finding,) = check(
        chip, CLOCKS_ON, "gpioPortA: [cpu: 0x80000A2] WriteUInt32 to 0x10 (InputData), value 0x8"
    )
    assert (finding["rule"], finding["level"]) == ("R4", "Error")
    assert (finding["peripheral"], finding["register"]) == ("GPIOA", "IDR")


def test_r4_accepts_a_register_that_only_the_svd_calls_read_only(chip):
    enable = "rcc: [cpu: 0x8000010] WriteUInt32 to 0x44 (APB2PeripheralClockEnable), value 0x4000"
    write = ("sysbus: [cpu: 0x8000098] Invalid WriteDoubleWord of value 0x1 to an unimplemented "
             "read-only register SYSCFG:CMPCR (0x40013820) generated from SVD")
    assert check(chip, enable, write) == []


def test_only_r1_is_checked_where_the_svd_was_not_compared_with_the_manual(chip, uncorrected):
    # The SVD file gives OTG_FS_GRSTCTL the reset value 0x20000000, so writing 0 to bit 29
    # would look wrong. RM p. 1265 says 0x80000000, so it is the SVD file that is wrong.
    assert uncorrected.register_at(0x50000010).reset_value == 0x20000000
    assert "OTG_FS_GLOBAL" in chip.not_compared
    write = ("sysbus: [cpu: 0x80000B4] WriteDoubleWord of value 0x1 to an unimplemented register "
             "OTG_FS_GLOBAL:FS_GRSTCTL (0x50000010) generated from SVD")
    assert ids(check(chip, write)) == ["R1"]
    enable = "rcc: [cpu: 0x8000010] WriteUInt32 to 0x34 (AHB2PeripheralClockEnable), value 0x80"
    assert check(chip, enable, write) == []


# Machine code between the read and the write, as Renode's disassembler prints it.
OR_8 = "0x080000a2:   f0430308       \torr\tr3, r3, #8"
CLEAR_8 = "0x080000a2:   f0230308       \tbic\tr3, r3, #8"
AND_24 = "0x080000a2:   f0030318       \tand\tr3, r3, #24"
OR_R0 = "0x080000a2:   4303           \torrs\tr3, r0"
OR_SHIFTED = "0x080000a2:   ea432300       \torr.w\tr3, r3, r0, lsl #8"
NEW_VALUE = "0x080000a2:   2308           \tmovs\tr3, #8"
NOTHING = "0x080000a2:   bf00           \tnop"


@pytest.mark.parametrize(
    "between, read, written, lost",
    [
        (OR_8, 0x18, 0x18, "PR4"),  # PR |= 8: also writes the 1 of line 4 back
        (CLEAR_8, 0x18, 0x10, "PR4"),  # PR &= ~8: clears line 4 and keeps line 3
        (OR_R0, 0x18, 0x18, "PR3, PR4"),  # PR |= mask, where the mask is not known
        (OR_SHIFTED, 0x18, 0x18, "PR3, PR4"),  # the 8 is a distance here, not a mask
        (OR_8, 0x08, 0x08, None),  # nothing else was pending, so nothing was lost
        (NEW_VALUE, 0x18, 0x08, None),  # if (PR & 8) PR = 8: correct
        (NOTHING, 0x18, 0x18, None),  # PR = PR: clears exactly what it saw, on purpose
        (AND_24, 0x18, 0x18, None),  # PR = PR & 0x18: chooses its flags, on purpose
    ],
)
def test_r2_depends_on_how_the_written_value_was_made(chip, between, read, written, lost):
    # The second and the fifth case leave exactly the same kind of values behind. Only
    # the instructions between the read and the write tell a mistake from correct code.
    code = "\n".join([
        "0x0800009e:   f8d23c14       \tldr.w\tr3, [r2, #3092]",
        between,
        "0x080000a6:   f8c23c14       \tstr.w\tr3, [r2, #3092]",
    ])
    findings = check(
        chip,
        f"exti: [cpu: 0x800009E] ReadUInt32 from 0x14 (PendingRegister), returned {read:#x}",
        f"exti: [cpu: 0x80000A6] WriteUInt32 to 0x14 (PendingRegister), value {written:#x}",
        code=code,
    )
    if lost is None:
        assert findings == []
    else:
        (finding,) = findings
        assert (finding["rule"], finding["level"]) == ("R2", "Warning")
        assert (finding["peripheral"], finding["register"]) == ("EXTI", "PR")
        assert f"cleared {lost}" in finding["message"]


def test_a_problem_seen_in_many_runs_is_one_finding(chip):
    line = "[00:00:00.500000000]  [INFO] exti: [cpu: 0x80000A2] WriteUInt32 to 0x0 (M), value 0x{} (3)"
    checker = rules.RuleCheck(chip)
    for run in ("reference-turn", "V1-turn"):
        text = line.format("FFFFFFFF")
        checker.add(run, f"traces/{run}.log", rules.read_accesses(text, ADDRESSES))
    (finding,) = checker.findings({})
    assert finding["runs"] == ["reference-turn", "V1-turn"]
    assert finding["evidence"]["trace"] == "traces/reference-turn.log"
    assert finding["evidence"]["at_ms"] == 500


# ---------------------------------------------------------------------------
# 3. The report and the BMP280 files, without Renode
# ---------------------------------------------------------------------------


def write_results(folder, findings):
    rows = [
        {
            "variant": variant, "scenario": "turn", "contract": outcome,
            "broken_expectation": None, "project_tests": tests,
            "verdict": verdict.combine(outcome, tests),
            "evidence": {"at_ms": None, "trace": f"traces/{variant}-turn.log"},
        }
        for variant, outcome, tests in [("V1", "met", "passed"), ("V3", "broken", "passed")]
    ]
    result = {
        "run_id": "2027-01-15T10-04-11Z", "firmware_sha256": "ab" * 32,
        "renode_version": "1.17.1", "reference_run": "passed", "results": rows,
        "rule_findings": findings, "scores": verdict.scores(rows, {"V1", "V3"}),
    }
    details = {"variants": {v.id: v.as_dict() for v in load_variants("hmc5883l")}, "reasons": {}}
    report.write_result(folder, result, details)


def test_the_report_shows_findings_and_leaves_the_scores_alone(tmp_path, capsys):
    finding = {
        "rule": "R1", "level": "Error", "peripheral": "I2C1", "register": "CR2",
        "message": "used <early>", "runs": ["reference-turn"],
        "evidence": {"at_ms": 0, "pc": "0x0800018E", "trace": "traces/reference-turn.log"},
    }
    pages = {}
    for name, findings in (("without", []), ("with", [finding])):
        write_results(tmp_path / name, findings)
        assert cli.main(["report", str(tmp_path / name), "--html"]) == 0
        pages[name] = (tmp_path / name / "report.html").read_text(encoding="utf-8")
        assert re.search(r"Robustness.*?50%", pages[name], re.DOTALL)
        assert re.search(r"Escape rate.*?100%", pages[name], re.DOTALL)
    assert read_result(tmp_path / "with")["scores"] == read_result(tmp_path / "without")["scores"]
    for words in ("Chip rules", "R1", "I2C1.CR2", "used &lt;early&gt;", "0x0800018E",
                  "traces/reference-turn.log", "never change the two scores"):
        assert words in pages["with"], words
    assert "<early>" not in pages["with"]
    assert "No chip rule was broken" in pages["without"]


def test_bmp280_notes_cite_the_datasheet():
    notes = (REPO / "datasheets/bmp280.md").read_text(encoding="utf-8")
    assert "BST-BMP280-DS001-26" in notes
    for page in (7, 8, 12, 15, 18, 20, 21, 23, 24, 25, 28, 29, 44, 45):
        assert re.search(rf"\b{page}\b", notes), f"page {page} is not cited"
    pdf = Path.home() / "Downloads/BMP280.pdf"
    if pdf.is_file():
        assert hashlib.sha256(pdf.read_bytes()).hexdigest() in notes
    assert not list(REPO.glob("datasheets/*.pdf"))


@pytest.mark.parametrize("variant_id", BMP280_IDS)
def test_bmp280_variant_file_is_a_draft_with_a_source(variant_id):
    path = REPO / f"variants/bmp280/{variant_id}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert list(data) == [
        "id", "title", "applies_to", "set", "requires", "source", "status", "approved_by",
    ]
    assert data["id"] == variant_id
    assert data["applies_to"] == ["bmp280"]
    assert list(data["source"]) == ["kind", "url", "page"]
    assert data["source"]["url"].startswith("https://")
    if data["source"]["kind"] == "datasheet":
        assert isinstance(data["source"]["page"], int)
    # Only the user approves a variant.
    assert (data["status"], data["approved_by"]) == ("draft", None)


def test_the_two_sensors_have_separate_lists():
    assert [variant.id for variant in load_variants("bmp280")] == BMP280_IDS
    assert [variant.id for variant in load_variants("hmc5883l")] == ALL_12_IDS
    # The same change has the same id and title for both sensors, but its own source.
    magnetometer = {variant.id: variant for variant in load_variants("hmc5883l")}
    for variant in load_variants("bmp280"):
        assert variant.title == magnetometer[variant.id].title


def test_one_change_listed_twice_is_refused(tmp_path):
    (tmp_path / "bmp280").mkdir()
    text = (REPO / "variants/bmp280/F2.yaml").read_text(encoding="utf-8")
    (tmp_path / "F2.yaml").write_text(text)
    (tmp_path / "bmp280/F2.yaml").write_text(text)
    with pytest.raises(VariantError, match="F2"):
        load_variants("bmp280", tmp_path)


def test_validate_and_variants_commands_accept_the_bmp280():
    build(BAROMETER)
    done = run_cli("validate", BAROMETER / "contract.yaml")
    assert done.returncode == 0, done.stderr
    done = run_cli("variants", "--sensor", "bmp280")
    assert done.returncode == 0, done.stderr
    assert re.findall(r"^([VFDP]\d)\b", done.stdout, re.MULTILINE) == BMP280_IDS
    assert done.stdout.count("draft") == len(BMP280_IDS)


def test_a_barometer_scenario_cannot_turn_a_compass(tmp_path):
    folder = tmp_path / "project"
    shutil.copytree(BAROMETER, folder, ignore=shutil.ignore_patterns("build"))
    path = folder / "contract.yaml"
    path.write_text(path.read_text().replace("temperature_c", "heading_deg"))
    with pytest.raises(ContractError, match="heading_deg"):
        load_contract(path)


# ---------------------------------------------------------------------------
# 4. The rules on real recordings from Renode
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def chip_rules_runs(tmp_path_factory, chip):
    """Build the small sample once per mistake, run each one, and check the recording."""
    build(CHIP_RULES)
    folder = tmp_path_factory.mktemp("chip rules")
    runs = {}
    for elf in sorted((CHIP_RULES / "build").glob("*.elf")):
        trace = folder / f"{elf.stem}.log"
        script = folder / f"{elf.stem}.resc"
        script.write_text("\n".join([
            f'logFile "{trace}"',
            'mach create "chip"',
            "machine LoadPlatformDescription @platforms/cpus/stm32f4.repl",
            f'sysbus LoadELF "{elf}"',
            *runner.RECORD_REGISTERS,
            'showAnalyzer "serial" sysbus.usart2 Antmicro.Renode.Analyzers.LoggingUartAnalyzer',
            "serial TimestampFormat None",
            'emulation RunFor "0.01"',
            f'echo "{runner.COMPLETE}"',
            "",
        ]))
        console = runner.run_renode(script, folder)
        text = trace.read_text(encoding="utf-8", errors="replace")
        checker = rules.RuleCheck(chip)
        accesses = rules.read_accesses(text, rules.read_addresses(console))
        checker.add(elf.stem, trace.name, accesses)
        code = runner.disassemble(elf, checker.code_needed(), folder)
        serial = re.findall(r"usart2: \[output\] (\S+)", text)
        runs[elf.stem] = (checker.findings(code), serial)
    return runs


def test_the_sample_is_built_once_per_mistake(chip_rules_runs):
    assert sorted(chip_rules_runs) == ["clean", "r1", "r2_and", "r2_or", "r3", "r4"]


def test_correct_chip_code_triggers_nothing(chip_rules_runs):
    findings, serial = chip_rules_runs["clean"]
    assert findings == []
    assert serial == ["LINE3=cleared", "LINE4=pending"]


@pytest.mark.parametrize(
    "name, rule, level, peripheral, register",
    [
        ("r1", "R1", "Error", "GPIOA", "MODER"),
        ("r2_or", "R2", "Warning", "EXTI", "PR"),
        ("r2_and", "R2", "Warning", "EXTI", "PR"),
        ("r3", "R3", "Warning", "EXTI", "IMR"),
        ("r4", "R4", "Error", "GPIOA", "IDR"),
    ],
)
def test_each_mistake_triggers_exactly_its_own_rule(
    chip_rules_runs, name, rule, level, peripheral, register
):
    findings, _ = chip_rules_runs[name]
    assert [(f["rule"], f["level"], f["peripheral"], f["register"]) for f in findings] == [
        (rule, level, peripheral, register)
    ]


def test_r2_findings_match_what_really_happened_to_the_flags(chip_rules_runs):
    # PR |= FLAG clears both flags. PR &= ~FLAG clears only the wrong one.
    assert chip_rules_runs["r2_or"][1] == ["LINE3=cleared", "LINE4=lost"]
    assert chip_rules_runs["r2_and"][1] == ["LINE3=pending", "LINE4=lost"]
    for name in ("r2_or", "r2_and"):
        assert "cleared PR4" in chip_rules_runs[name][0][0]["message"]
    assert "PR3 stays set" in chip_rules_runs["r2_and"][0][0]["message"]


# ---------------------------------------------------------------------------
# 5. The M3 acceptance test, and the scores
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def barometer_run(tmp_path_factory):
    """`mutaboard run` on the correct barometer: the reference and all its changes."""
    build(BAROMETER)
    out = tmp_path_factory.mktemp("barometer") / "results"
    done = run_cli("run", BAROMETER / "contract.yaml", "--out", out)
    return done, out


def test_acceptance_correct_firmware_triggers_no_rule(barometer_run):
    done, out = barometer_run
    assert done.returncode == 0, done.stdout + done.stderr
    result = read_result(out)
    assert result["reference_run"] == "passed"
    assert result["rule_findings"] == []


def test_acceptance_removing_a_clock_enable_line_triggers_r1(tmp_path):
    folder = copy_with_changes(
        BAROMETER, tmp_path / "no clock", {"    RCC_APB1ENR |= I2C1EN;\n": ""}
    )
    done = run_cli("run", folder / "contract.yaml", "--only", "F2", "--out", tmp_path / "results")
    assert done.returncode == 0, done.stdout + done.stderr
    result = read_result(tmp_path / "results")
    # Renode does not enforce clocks, so every other check still passes. That is the
    # Oxeltech story from the project plan, and only the rule finds the problem.
    assert result["reference_run"] == "passed"
    (finding,) = result["rule_findings"]
    assert list(finding) == FINDING_FIELDS
    assert (finding["rule"], finding["level"]) == ("R1", "Error")
    assert (finding["peripheral"], finding["register"]) == ("I2C1", "CR2")
    assert finding["runs"] == ["reference-weather", "F2-weather"]
    trace = (tmp_path / "results" / finding["evidence"]["trace"]).read_text()
    pc = f"0x{int(finding['evidence']['pc'], 16):X}"
    assert re.search(rf"i2c1: \[cpu: {pc}\] WriteUInt32 to 0x4 ", trace)
    assert "R1 Error" in done.stdout


def test_all_four_rules_at_once_do_not_change_verdicts_or_scores(tmp_path):
    """V1 is approved, so these two runs have real scores to compare."""
    broken = copy_with_changes(COMPASS, tmp_path / "broken", {
        "    RCC_APB1ENR |= TIM2EN;\n": "",  # R1
        '    print_text("READY\\n");\n': """
    REG32(0x40023830u) |= 1u;                     /* GPIOA clock, RM p. 245 */
    REG32(0x40020000u) |= (1u << 6) | (1u << 8);  /* PA3 and PA4 are outputs, RM p. 283 */
    REG32(0x40013C00u) = 0xFFFFFFFFu;             /* R3: bits 31:23 are reserved, RM p. 386 */
    REG32(0x40013C08u) = 0x18u;                   /* rising edges, RM p. 387 */
    REG32(0x40020018u) = 0x18u;                   /* both pins high, RM p. 286 */
    REG32(0x40013C14u) |= 0x08u;                  /* R2, RM p. 388 */
    REG32(0x40020010u) = 0u;                      /* R4, RM p. 285 */
    print_text("READY\\n");
""",
    })
    build(COMPASS)
    results = {}
    for name, folder in (("correct", COMPASS), ("broken", broken)):
        out = tmp_path / f"{name} results"
        done = run_cli("run", folder / "contract.yaml", "--only", "V1", "--out", out)
        assert done.returncode == 0, done.stdout + done.stderr
        results[name] = read_result(out)
        page = run_cli("report", out, "--html")
        assert page.returncode == 0, page.stderr
    assert results["correct"]["rule_findings"] == []
    found = [(f["rule"], f["peripheral"]) for f in results["broken"]["rule_findings"]]
    assert found == [("R1", "TIM2"), ("R2", "EXTI"), ("R3", "EXTI"), ("R4", "GPIOA")]
    assert results["broken"]["scores"] == results["correct"]["scores"]
    assert results["broken"]["scores"] == {"robustness": 1.0, "escape_rate": None}
    assert results["broken"]["results"] == results["correct"]["results"]
    text = (tmp_path / "broken results/report.html").read_text(encoding="utf-8")
    for words in ("TIM2.", "EXTI.PR", "EXTI.IMR", "GPIOA.IDR", "100%", "no failures to catch"):
        assert words in text


# ---------------------------------------------------------------------------
# 6. The BMP280 model, in real Renode
# ---------------------------------------------------------------------------

# Lets a Renode script talk to the sensor as an I2C controller does. Python 2.
BUS_COMMANDS = """
from System import Array, Byte

def _sensor():
    return monitor.Machine["sysbus.i2c1.bmp280"]

def mc_bmp_write(register, value):
    _sensor().Write(Array[Byte]([register, value]))

def mc_bmp_read(register, count):
    _sensor().Write(Array[Byte]([register]))
    print "R%02X=" % register + " ".join("%02X" % byte for byte in _sensor().Read(count))
"""


@pytest.fixture(scope="module")
def talk(tmp_path_factory):
    """Send register reads and writes to the model, and return the bytes it answers."""

    def run(*commands):
        folder = tmp_path_factory.mktemp("model")
        (folder / "bus.py").write_text(BUS_COMMANDS)
        script = folder / "model.resc"
        script.write_text("\n".join([
            f'include "{REPO}/models/BMP280.cs"',
            'mach create "model"',
            f'machine LoadPlatformDescription "{REPO}/platforms/stm32f4_bmp280.repl"',
            "sysbus.cpu IsHalted true",
            f'include "{folder}/bus.py"',
            *commands,
            f'echo "{runner.COMPLETE}"',
            "",
        ]))
        console = runner.run_renode(script, folder)
        return [
            (name, [int(byte, 16) for byte in data.split()])
            for name, data in re.findall(r"^R([0-9A-F]{2})=(.*)$", console, re.MULTILINE)
        ]

    return run


def wait(ms):
    return f'emulation RunFor "{ms / 1000:.6f}"'


SAMPLE_TRIM = [27504, 26435, -1000, 36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000]


def test_registers_follow_the_datasheet(talk):
    answers = talk(
        "bmp_read 0xD0 1",  # chip id, BMP p. 24
        "bmp_read 0x88 24",  # trim values, BMP p. 21 and 23
        "bmp_read 0xF3 10",  # state after power-on, BMP p. 24
        wait(3),
        "bmp_write 0xF5 0xA0",  # config can be written in sleep mode, BMP p. 26
        "bmp_write 0xD0 0x12",  # the id is read only
        "bmp_read 0xF5 1",
        "bmp_read 0xD0 1",
        "bmp_write 0xE0 0x11",  # any other value than 0xB6 has no effect, BMP p. 24
        "bmp_read 0xF5 1",
        "bmp_write 0xE0 0xB6",
        "bmp_read 0xF5 1",
        "bmp_read 0xE0 1",
    )
    assert answers[0] == ("D0", [0x58])
    trim = bytes(answers[1][1])
    signed = [False, True, True, False] + [True] * 8
    assert [
        int.from_bytes(trim[2 * i : 2 * i + 2], "little", signed=signed[i]) for i in range(12)
    ] == SAMPLE_TRIM
    # Status, control, config, reserved, then both results at 0x80000.
    assert answers[2] == ("F3", [0x01, 0, 0, 0, 0x80, 0, 0, 0x80, 0, 0])
    assert [data for _, data in answers[3:]] == [[0xA0], [0x58], [0xA0], [0x00], [0x00]]


# BMP p. 18, Table 13: osrs_p, osrs_t, typical and maximum time in milliseconds.
TABLE_13 = [(1, 1, 5.5, 6.4), (2, 1, 7.5, 8.7), (3, 1, 11.5, 13.3), (4, 1, 19.5, 22.5),
            (5, 2, 37.5, 43.2)]


def test_a_measurement_takes_the_time_in_table_13(talk):
    commands = [wait(3)]
    for slowest in (False, True):
        commands.append(f"sysbus.i2c1.bmp280 MaximumMeasurementTime {str(slowest).lower()}")
        for pressure, temperature, typical, maximum in TABLE_13:
            time = maximum if slowest else typical
            commands += [
                f"bmp_write 0xF4 {temperature << 5 | pressure << 2 | 1}",
                wait(time - 0.1), "bmp_read 0xF3 2", wait(0.2), "bmp_read 0xF3 2",
            ]
    answers = [data for _, data in talk(*commands)]
    assert len(answers) == 4 * len(TABLE_13)
    for number, (during, after) in enumerate(zip(answers[::2], answers[1::2])):
        pressure, temperature, _, _ = TABLE_13[number % len(TABLE_13)]
        settings = temperature << 5 | pressure << 2
        assert during == [0x08, settings | 1], TABLE_13[number % len(TABLE_13)]
        assert after == [0x00, settings]  # finished, and back in sleep mode (p. 15)


def raw(data):
    """Two 20-bit numbers from the six data registers (BMP p. 26, 27)."""
    return [data[i] << 12 | data[i + 1] << 4 | data[i + 2] >> 4 for i in (0, 3)]


def test_raw_results_match_the_worked_example_in_the_datasheet(talk):
    # BMP p. 23: 25.08 degrees and 100653.27 Pa give 519888 and 415148.
    answers = talk(
        wait(3),
        "bmp_read 0xF7 6",
        "sysbus.i2c1.bmp280 TemperatureC 25.08",
        "sysbus.i2c1.bmp280 PressureHpa 1006.5327",
        "bmp_write 0xF4 0xB5",  # both at 16 times oversampling, forced mode
        wait(80),
        "bmp_read 0xF7 6",
    )
    assert raw(answers[0][1]) == [0x80000, 0x80000]
    pressure, temperature = raw(answers[1][1])
    # One count is 0.16 Pa or 0.0003 degrees (p. 12, 13), and the noise is 1.3 Pa and
    # 0.002 degrees (p. 15).
    assert pressure == pytest.approx(415148, abs=12)
    assert temperature == pytest.approx(519888, abs=12)


def test_normal_mode_repeats_and_forced_mode_does_not(talk):
    # Pressure and temperature x1, standby 0.5 ms: a result every 6 ms (BMP p. 17 to 19).
    change = "sysbus.i2c1.bmp280 PressureHpa 900"
    for mode, follows in ((3, True), (1, False)):
        answers = [raw(data) for _, data in talk(
            wait(3), f"bmp_write 0xF4 {1 << 5 | 1 << 2 | mode}", wait(20), "bmp_read 0xF7 6",
            change, wait(20), "bmp_read 0xF7 6",
        )]
        assert (answers[0] != answers[1]) is follows


def test_every_bmp280_variant_accepts_the_same_commands(tmp_path):
    """One Renode process holds ten boards: the reference and each variant."""
    sensor = "sysbus.i2c1.bmp280"
    parts = {"reference": part_settings("bmp280", "genuine")}
    for variant in load_variants("bmp280"):
        parts[variant.id] = part_settings("bmp280", "genuine", variant)
        assert set(variant.settings) <= set(parts[variant.id])
    switches = sorted({name for settings in parts.values() for name in settings})
    commands = [f"{sensor} {runner.command_name(name)}" for name in switches]
    commands += [f"{sensor} PressureHpa 950.5", f"{sensor} PressureHpa"]
    commands += [f"{sensor} TemperatureC -12.5", f"{sensor} TemperatureC", f"{sensor} Reset"]
    script = [f'include "{REPO}/models/BMP280.cs"']
    for part, settings in parts.items():
        script += [
            f'mach create "{part}"',
            f'machine LoadPlatformDescription "{REPO}/platforms/stm32f4_bmp280.repl"',
            *runner.sensor_commands(sensor, settings), *commands,
            f'echo "ACCEPTED {part}"', "mach clear",
        ]
    path = tmp_path / "commands.resc"
    path.write_text("\n".join([*script, f'echo "{runner.COMPLETE}"', ""]))
    console = runner.run_renode(path, tmp_path)
    assert re.findall(r"^ACCEPTED (\w+)", console, re.MULTILINE) == ["reference", *BMP280_IDS]


# ---------------------------------------------------------------------------
# 7. The BMP280 from end to end
# ---------------------------------------------------------------------------


def test_correct_barometer_meets_the_contract_under_every_change(barometer_run):
    # This also proves that every change is fair: correct firmware can cope with it.
    done, out = barometer_run
    outcomes = {row["variant"]: row["contract"] for row in read_result(out)["results"]}
    assert outcomes == dict.fromkeys(BMP280_IDS, "met"), done.stdout


def test_bmp280_drafts_do_not_reach_the_scores(barometer_run):
    assert read_result(barometer_run[1])["scores"] == {"robustness": None, "escape_rate": None}


def test_the_barometer_prints_the_true_pressure(barometer_run):
    text = (barometer_run[1] / "traces/reference-weather.log").read_text()
    seen = [float(value) for value in re.findall(r"PRESSURE=(\d+\.\d\d)", text)]
    assert seen[0] == pytest.approx(1013.25, abs=0.1)
    assert seen[-1] == pytest.approx(950, abs=0.1)


@pytest.mark.parametrize(
    "variant_id, message",
    [("F1", "NACK"), ("F2", "NOSENSOR"), ("F3", "BUSY"), ("D1", "RANGE"), ("D2", "TIMEOUT"),
     ("D3", "STALE")],
)
def test_correct_barometer_names_the_right_problem(barometer_run, variant_id, message):
    text = (barometer_run[1] / f"traces/{variant_id}-weather.log").read_text()
    assert set(re.findall(r"usart2: \[output\] ERR=(\w+)", text)) == {message}


@pytest.mark.parametrize("variant_id", ["F1", "F3", "D1", "D3", "D4", "P1"])
def test_each_timed_bmp280_fault_really_happened(barometer_run, variant_id):
    text = (barometer_run[1] / f"traces/{variant_id}-weather.log").read_text()
    settings = yaml.safe_load((REPO / f"variants/bmp280/{variant_id}.yaml").read_text())["set"]
    (name,) = [name for name in settings if name.endswith("_at_ms")]
    assert re.search(rf"^\[00:00:00\.[56]\d+\].*change {name}$", text, re.MULTILINE)


def test_html_report_of_the_barometer_run(barometer_run):
    _, out = barometer_run
    done = run_cli("report", out, "--html")
    assert done.returncode == 0, done.stderr
    page = (out / "report.html").read_text(encoding="utf-8")
    assert "No chip rule was broken" in page
    for variant in load_variants("bmp280"):
        assert f"traces/{variant.id}-weather.log" in page
        assert variant.source["url"].replace("&", "&amp;") in page
