"""Milestone M0 acceptance tests.

Needs `renode`, `make` and `arm-none-eabi-gcc` on PATH. A missing tool is a
failure, not a skip: M0 is only done when the real tools really ran.
"""

import os
import signal
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FIRMWARE = REPO / "firmware" / "hello_serial"
ELF = FIRMWARE / "build" / "hello_serial.elf"
SERIAL_OUT = FIRMWARE / "build" / "serial.txt"

EXPECTED_SERIAL = b"MutaBoard M0: hello from STM32F4\n"

# The single headless command, run from the repository root.
#   --disable-gui  never open a window
#   --console      report script errors here (otherwise Renode waits forever)
#   -e quit        runs after the script, so Renode exits even if it failed
RENODE_COMMAND = [
    "renode",
    "--plain",
    "--disable-gui",
    "--console",
    "platforms/stm32f4_m0.resc",
    "-e",
    "quit",
]
RENODE_TIMEOUT_S = 60


def build_firmware():
    return subprocess.run(
        ["make", "-C", str(FIRMWARE), "clean", "all"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )


def run_headless():
    """Run the firmware once in Renode and return the raw serial bytes."""
    # Remove the old file so a run that prints nothing cannot pass on stale data.
    SERIAL_OUT.unlink(missing_ok=True)

    # `renode` is a shell script that starts .NET as a child process, so it gets
    # its own process group: on a timeout the whole group must be stopped.
    process = subprocess.Popen(
        RENODE_COMMAND,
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

    assert process.returncode == 0, log
    # Renode exits 0 even when a script command fails, so also check the output.
    assert SERIAL_OUT.is_file(), f"Renode wrote no serial output:\n{log}"
    return SERIAL_OUT.read_bytes()


@pytest.mark.parametrize(
    "name", ["CLAUDE.md", "THIRD_PARTY.md", "datasheets/stm32f4.md"]
)
def test_project_document_exists_and_is_not_empty(name):
    path = REPO / name
    assert path.is_file(), f"{name} is missing"
    assert path.read_text(encoding="utf-8").strip(), f"{name} is empty"


def test_firmware_builds_without_warnings():
    result = build_firmware()
    assert result.returncode == 0, result.stdout
    assert "-Wall" in result.stdout and "-Wextra" in result.stdout, result.stdout
    assert "warning:" not in result.stdout, result.stdout
    assert ELF.is_file()


def test_m0_acceptance_two_headless_runs_are_identical():
    build = build_firmware()
    assert build.returncode == 0, build.stdout

    first = run_headless()
    second = run_headless()

    assert first == EXPECTED_SERIAL
    assert first == second
