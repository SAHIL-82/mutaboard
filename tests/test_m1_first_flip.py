"""Milestone M1 acceptance tests: one hardware change flips each buggy firmware.

Needs `renode`, `make` and `arm-none-eabi-gcc` on PATH. A missing tool is a
failure, not a skip.
"""

import functools
import os
import re
import signal
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
RENODE_TIMEOUT_S = 60

TWO_AXIS = "compass_two_axis"
POLL_FOREVER = "compass_poll_forever"

# The scenario in platforms/stm32f4_hmc5883l.resc: the heading changes from the
# first value to the second after 1 s, and the run ends after 3 s.
HEADING_BEFORE = 45
HEADING_AFTER = 135
TOLERANCE_DEG = 1.0

# Settings of the sensor model. The reference is the clone on the bench, which
# has no output lock. V1 is a part that locks, as the HMC5883L datasheet says.
REFERENCE = {"OutputLock": False, "StatusRegisterWorks": True}
V1 = {"OutputLock": True, "StatusRegisterWorks": True}
V3 = {"OutputLock": False, "StatusRegisterWorks": False}


def renode(*commands):
    """Run monitor commands in headless Renode and return its log."""
    command = ["renode", "--plain", "--disable-gui", "--console"]
    for item in (*commands, "quit"):
        command += ["-e", item]
    process = subprocess.Popen(
        command,
        cwd=REPO,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        log, _ = process.communicate(timeout=RENODE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        log, _ = process.communicate()
        pytest.fail(f"Renode did not exit within {RENODE_TIMEOUT_S} s:\n{log}")
    # Renode exits 0 even when a command fails, so look for the error text too.
    assert process.returncode == 0, log
    assert "error" not in log.lower(), log
    return log


@functools.cache
def build(name):
    result = subprocess.run(
        ["make", "-C", str(REPO / "firmware" / name), "clean", "all"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout
    return result.stdout


@functools.cache
def run_scenario(firmware, output_lock, status_register_works):
    """Run the two-heading scenario once and return the firmware's serial lines."""
    build(firmware)
    folder = REPO / "firmware" / firmware / "build"
    serial = folder / f"serial-{output_lock}-{status_register_works}.txt"
    serial.unlink(missing_ok=True)
    log = renode(
        f"$elf=@{folder / (firmware + '.elf')}; "
        f"$serial_out=@{serial}; "
        f"$output_lock={str(output_lock).lower()}; "
        f"$status_register_works={str(status_register_works).lower()}; "
        f"$heading_before={HEADING_BEFORE}; "
        f"$heading_after={HEADING_AFTER}; "
        "include @platforms/stm32f4_hmc5883l.resc"
    )
    assert serial.is_file(), f"Renode wrote no serial output:\n{log}"
    # The run may stop in the middle of a line, so keep only finished lines.
    return serial.read_text().split("\n")[:-1]


def lines_for(firmware, part):
    return run_scenario(firmware, part["OutputLock"], part["StatusRegisterWorks"])


def headings(lines):
    found = [re.fullmatch(r"HEADING=(\d+\.\d)", line) for line in lines]
    return [float(match.group(1)) for match in found if match]


def near(expected):
    return pytest.approx(expected, abs=TOLERANCE_DEG)


# 1. Documents and variant files


def test_hmc5883l_datasheet_notes_exist():
    assert (REPO / "datasheets/hmc5883l.md").read_text(encoding="utf-8").strip()


@pytest.mark.parametrize(
    "variant_id, setting, requires, kind",
    [
        ("V1", {"output_lock": True}, "correct_value", "paper"),
        ("V3", {"status_register_works": False}, "either", "documentation"),
    ],
)
def test_variant_file_has_the_required_fields(variant_id, setting, requires, kind):
    text = (REPO / "variants" / f"{variant_id}.yaml").read_text(encoding="utf-8")
    variant = yaml.safe_load(text)
    assert list(variant) == [
        "id", "title", "applies_to", "set", "requires", "source", "status", "approved_by",
    ]
    assert list(variant["source"]) == ["kind", "url", "page"]
    assert variant["id"] == variant_id
    assert variant["title"].strip()
    assert variant["applies_to"] == ["hmc5883l"]
    assert variant["set"] == setting
    assert variant["requires"] == requires
    assert variant["source"]["kind"] == kind
    assert variant["source"]["url"].startswith("https://")
    # Approved by the user at the start of M2.
    assert variant["status"] == "approved"
    assert variant["approved_by"] == "Sahil Dagar"


# 2. Firmware builds


@pytest.mark.parametrize("name", [TWO_AXIS, POLL_FOREVER])
def test_firmware_builds_without_warnings(name):
    output = build(name)
    assert "-Wall" in output and "-Wextra" in output, output
    assert "warning:" not in output, output
    assert (REPO / "firmware" / name / "build" / f"{name}.elf").is_file()


# 3. The sensor model


@pytest.mark.parametrize("part", [REFERENCE, V1, V3], ids=["reference", "V1", "V3"])
def test_model_accepts_the_same_commands_in_every_mode(part, tmp_path):
    sensor = "sysbus.i2c1.hmc5883l"
    settings = {
        **part,
        "HeadingDeg": 90,
        "MagneticFluxDensityX": 1000,
        "MagneticFluxDensityY": -2000,
        "MagneticFluxDensityZ": 3000,
    }
    script = tmp_path / "commands.resc"
    script.write_text(
        "\n".join(
            [
                f"include @{REPO}/models/HMC5883L.cs",
                "mach create",
                f"machine LoadPlatformDescription @{REPO}/platforms/stm32f4_hmc5883l.repl",
                *(f"{sensor} {name} {str(value).lower()}" for name, value in settings.items()),
                *(f'echo "{name}:"\n{sensor} {name}' for name in settings),
                f"{sensor} Reset",
                'echo "ALL COMMANDS ACCEPTED"',
            ]
        )
    )
    log = renode(f"include @{script}")
    assert "ALL COMMANDS ACCEPTED" in log, log
    for name, value in settings.items():
        shown = re.search(rf"^{name}:\s*\n(\S+)", log, re.MULTILINE)
        assert shown, f"{name} was not printed:\n{log}"
        if isinstance(value, bool):
            assert shown.group(1) == str(value), log
        else:
            # Renode prints whole numbers as 32-bit hex, so -2000 is 0xFFFFF830.
            assert int(shown.group(1), 0) == value % 2**32, log


# 4. Acceptance test A: the output lock (V1)


def test_a_two_axis_firmware_follows_the_heading_on_the_no_lock_reference():
    seen = headings(lines_for(TWO_AXIS, REFERENCE))
    assert seen[0] == near(HEADING_BEFORE)
    assert seen[-1] == near(HEADING_AFTER)


def test_a_two_axis_firmware_sticks_at_the_first_heading_under_v1():
    seen = headings(lines_for(TWO_AXIS, V1))
    # It keeps printing, so this is a wrong value and not a hang.
    assert len(seen) == len(headings(lines_for(TWO_AXIS, REFERENCE)))
    assert seen == [near(HEADING_BEFORE)] * len(seen)


def test_a_control_reading_all_axes_releases_the_lock_under_v1():
    seen = headings(lines_for(POLL_FOREVER, V1))
    assert seen[0] == near(HEADING_BEFORE)
    assert seen[-1] == near(HEADING_AFTER)


# 5. Acceptance test B: the status register (V3)


def test_b_polling_firmware_prints_headings_on_the_reference():
    lines = lines_for(POLL_FOREVER, REFERENCE)
    assert lines[0] == "READY"
    seen = headings(lines)
    assert seen[0] == near(HEADING_BEFORE)
    assert seen[-1] == near(HEADING_AFTER)


def test_b_polling_firmware_hangs_under_v3():
    # READY shows that it started and set up the sensor before it got stuck.
    assert lines_for(POLL_FOREVER, V3) == ["READY"]


def test_b_control_firmware_that_ignores_the_status_register_survives_v3():
    seen = headings(lines_for(TWO_AXIS, V3))
    assert seen[-1] == near(HEADING_AFTER)
