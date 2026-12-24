"""Run firmware in headless Renode, on the reference part and then on each variant.

For every part, the runner does two separate things with the same unchanged ELF:

1. The contract run: play the contract's scenarios and record what happens.
2. The project's own tests: run them with `renode-test` on the same changed board.

The recordings of the contract runs are also checked against the four chip rules.

Renode processes run strictly one after another (the development Mac has 8 GB).
"""

import hashlib
import os
import re
import signal
import subprocess
import time
import xml.etree.ElementTree as ElementTree
from datetime import datetime, timezone
from pathlib import Path

from mutaboard import report, rules, svd, verdict
from mutaboard.contract import BOARD_VARIABLE
from mutaboard.variants import part_settings

ROOT = Path(__file__).resolve().parent.parent
PLATFORMS = ROOT / "platforms"
RENODE_TIMEOUT_S = 180  # real seconds for one Renode process
MAX_TRACE_BYTES = 200_000_000  # firmware that polls without a pause can fill a disk

# A script prints this as its last command. Renode exits with status 0 even when a
# script fails half-way, so this line is the only proof that everything ran.
COMPLETE = "MUTABOARD RUN COMPLETE"

# Record every register access, for the chip rules.
RECORD_REGISTERS = [
    "sysbus LogAllPeripheralsAccess true",
    "peripherals",  # prints where every peripheral starts, which the recording leaves out
]

# Stamp every log line with simulated time.
RENODE_CONFIG = "[general]\nlog-timestamps-type = Virtual\ncollapse-repeated-log-entries = True\n"


class CouldNotRun(Exception):
    """The simulation did not finish, so it says nothing about the firmware."""


# ---- Starting programs ----


def _start(command, folder, trace=None):
    """Run a program and return what it printed. Stops it if it runs or records too much."""
    try:
        process = subprocess.Popen(
            command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True,
        )
    except FileNotFoundError as error:
        raise CouldNotRun(f"{command[0]} is not installed or not on PATH") from error
    deadline = time.monotonic() + RENODE_TIMEOUT_S
    try:
        while True:
            try:
                output, _ = process.communicate(timeout=min(1, RENODE_TIMEOUT_S))
                return output
            except subprocess.TimeoutExpired:
                pass
            if time.monotonic() > deadline:
                raise CouldNotRun(f"{command[0]} did not finish in {RENODE_TIMEOUT_S} seconds")
            if trace and trace.exists() and trace.stat().st_size > MAX_TRACE_BYTES:
                raise CouldNotRun(f"the recording grew past {MAX_TRACE_BYTES:,} bytes")
    except BaseException:
        # `renode` is a shell script with children, so stop the whole group. This
        # also covers Ctrl-C, which must not leave a simulator running.
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise


def run_renode(script, folder, trace=None):
    """Run one Renode script with no window and return the console text."""
    config = Path(folder) / "renode.config"
    config.write_text(RENODE_CONFIG, encoding="utf-8")
    command = [
        "renode", "--plain", "--disable-gui", "--console", "--hide-log",
        "--config", str(config), "-e", f'include "{script}"', "-e", "quit",
    ]
    output = _start(command, folder, trace)
    if COMPLETE not in output.splitlines():
        raise CouldNotRun(f"Renode stopped before the end of the script:\n{output.strip()}")
    return output


# ---- Renode scripts ----


def command_name(setting):
    """output_lock -> OutputLock, the name of the switch in the C# model."""
    return "".join(word.capitalize() for word in setting.split("_"))


def sensor_commands(sensor, settings):
    commands = []
    for name, value in settings.items():
        text = str(value).lower() if isinstance(value, bool) else str(value)
        commands.append(f"{sensor} {command_name(name)} {text}")
    return commands


def _write_script(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([*lines, ""]), encoding="utf-8")
    return path


def _sensor_path(contract):
    return f"sysbus.{contract.sensor['bus']}.{contract.sensor['model']}"


def _board_script(contract, settings, path):
    """The changed hardware. The contract run and the project's tests both load it."""
    template = PLATFORMS / f"{contract.board}_{contract.sensor['model']}_board.resc"
    return _write_script(path, [
        "# Written by MutaBoard.",
        f'$elf="{contract.firmware}"',
        f'include "{template}"',
        *sensor_commands(_sensor_path(contract), settings),
    ])


def _scenario_script(contract, scenario, board, trace, path):
    """Load the board, switch the recording on, then play the scenario."""
    lines = [
        "# Written by MutaBoard.",
        f'logFile "{trace}"',
        f'include "{board}"',
        f'include "{PLATFORMS / "record_pins.py"}"',
        "record_pins",
        *RECORD_REGISTERS,
    ]
    for port in sorted({signal["port"] for signal in contract.observe.values()}):
        lines += [
            f'showAnalyzer "serial_{port}" sysbus.{port} '
            "Antmicro.Renode.Analyzers.LoggingUartAnalyzer",
            f"serial_{port} TimestampFormat None",
        ]
    now = 0
    for step in scenario["steps"]:
        lines += _run_for(step["at_ms"] - now)
        lines += sensor_commands(_sensor_path(contract), step["set"])
        now = step["at_ms"]
    lines += _run_for(scenario["run_ms"] - now)
    return _write_script(path, [*lines, f'echo "{COMPLETE}"'])


def disassemble(firmware, ranges, folder):
    """The instructions in these (start, length) ranges. Rule R2 needs them."""
    if not ranges:
        return {}  # nothing suspicious happened, so no extra Renode run
    script = _write_script(Path(folder) / "disassemble.resc", [
        "# Written by MutaBoard.",
        'mach create "code"',
        "machine LoadPlatformDescription @platforms/cpus/stm32f4.repl",
        f'sysbus LoadELF "{firmware}"',
        *(f"sysbus.cpu DisassembleBlock {start:#x} {length}" for start, length in ranges),
        f'echo "{COMPLETE}"',
    ])
    return rules.read_code(run_renode(script, folder))


def _run_for(ms):
    return [f'emulation RunFor "{ms / 1000:.6f}"'] if ms > 0 else []


# ---- One part ----


class _Run:
    """One `mutaboard run`: where its files go, and what is the same for every part."""

    def __init__(self, contract, out_dir):
        self.contract = contract
        self.out = Path(out_dir).resolve()
        self.work = self.out / "work"  # generated scripts and the output of renode-test
        self.traces = self.out / "traces"
        for folder in (self.work, self.traces):
            folder.mkdir(parents=True, exist_ok=True)
        # If this run is interrupted, an older result must not look like its result.
        for name in ("result.json", "report.html"):
            (self.out / name).unlink(missing_ok=True)
        self.renode_version = None
        self.rules = rules.RuleCheck(svd.load_chip())

    def board(self, name, settings):
        return _board_script(self.contract, settings, self.work / "boards" / f"{name}.resc")

    def play(self, name, board, scenario, requires, timed):
        """The contract run. Returns a Judgement and never sees the project's tests."""
        label = f"{name}-{scenario['id']}"
        trace = self.traces / f"{label}.log"
        trace.unlink(missing_ok=True)  # Renode would rename an old file, not replace it
        script = self.work / "scenarios" / f"{label}.resc"
        _scenario_script(self.contract, scenario, board, trace, script)
        try:
            console = run_renode(script, self.work, trace)
        except CouldNotRun as error:
            with trace.open("a", encoding="utf-8") as file:
                file.write(f"\nMutaBoard: {error}\n")
            return verdict.Judgement(verdict.INCONCLUSIVE, reason=str(error))
        found = re.search(r"Renode, version (.+)", console)
        self.renode_version = found.group(1).strip() if found else "unknown"
        text = trace.read_text(encoding="utf-8", errors="replace")
        self.rules.add(
            label, f"traces/{trace.name}", rules.read_accesses(text, rules.read_addresses(console))
        )
        recording = verdict.parse_trace(text, scenario["run_ms"])
        return verdict.judge(
            self.contract.expect, self.contract.observe, recording, requires, timed
        )

    def rule_findings(self):
        """What the chip rules found in all recordings so far."""
        code = disassemble(self.contract.firmware, self.rules.code_needed(), self.work)
        return self.rules.findings(code)

    def project_tests(self, name, board):
        """The project's own tests on the same board. Returns passed, failed or not_run."""
        folder = self.work / "project-tests" / name
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / "robot_output.xml"
        output.unlink(missing_ok=True)  # an old result must never count
        try:
            console = _start(
                [
                    "renode-test", str(self.contract.tests),
                    "--variable", f"{BOARD_VARIABLE}:{board}",
                    "--variable", "CREATE_SNAPSHOT_ON_FAIL:False",
                    "--robot-framework-remote-server-port", "0",
                    "--results-dir", str(folder),
                ],
                self.contract.path.parent,
            )
            (folder / "console.txt").write_text(console, encoding="utf-8")
            total = ElementTree.parse(output).find("statistics/total/stat")
            passed, failed = int(total.get("pass")), int(total.get("fail"))
        except (CouldNotRun, OSError, ElementTree.ParseError, AttributeError):
            return verdict.NOT_RUN
        if failed:
            return verdict.FAILED
        return verdict.PASSED if passed else verdict.NOT_RUN


# ---- The whole run ----


def run(contract, variants, out_dir, say=print):
    """Run the reference part, then every variant. Writes and returns the result."""
    this = _Run(contract, out_dir)
    model, reference_part = contract.sensor["model"], contract.sensor["reference_part"]
    result = {
        "run_id": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ"),
        "firmware_sha256": _sha256(contract.firmware),
        "renode_version": None,
        "reference_run": "failed",
        "results": [],
        "rule_findings": [],
        "scores": {"robustness": None, "escape_rate": None},
    }
    details = {"variants": {v.id: v.as_dict() for v in variants}, "reasons": {}}

    problem = _reference_problem(this, part_settings(model, reference_part))
    result["renode_version"] = this.renode_version
    if problem:
        details["reasons"]["reference"] = problem
        say(f"reference: failed. {problem}")
        _add_rule_findings(this, result, say)
        report.write_result(this.out, result, details)
        return result
    result["reference_run"] = "passed"
    say("reference: passed")

    for variant in variants:
        board = this.board(variant.id, part_settings(model, reference_part, variant))
        judged = {
            scenario["id"]: this.play(
                variant.id, board, scenario, variant.requires, variant.is_timed
            )
            for scenario in contract.scenarios
        }
        # The project's tests do not know about scenarios, so they run once per variant.
        conclusive = any(j.outcome != verdict.INCONCLUSIVE for j in judged.values())
        tests = this.project_tests(variant.id, board) if conclusive else verdict.NOT_RUN
        for scenario_id, judgement in judged.items():
            row = _row(variant.id, scenario_id, judgement, tests)
            result["results"].append(row)
            if judgement.reason:
                details["reasons"][f"{variant.id}-{scenario_id}"] = judgement.reason
            say(_summary(variant, row, judgement))

    if _sha256(contract.firmware) != result["firmware_sha256"]:
        raise CouldNotRun("the firmware file changed during the run, so the results are mixed")
    approved = {variant.id for variant in variants if variant.is_approved}
    result["scores"] = verdict.scores(result["results"], approved)
    _add_rule_findings(this, result, say)
    report.write_result(this.out, result, details)
    return result


def _add_rule_findings(this, result, say):
    """The findings stand beside the verdicts. They never change a verdict or a score."""
    result["rule_findings"] = this.rule_findings()
    for finding in result["rule_findings"]:
        say(f"{finding['rule']} {finding['level']}: {finding['message']} "
            f"[{finding['evidence']['pc']}]")


def _reference_problem(this, settings):
    """Why the reference part cannot be used, or None when it is fine."""
    board = this.board("reference", settings)
    for scenario in this.contract.scenarios:
        judged = this.play("reference", board, scenario, "correct_value", timed=False)
        if judged.outcome != verdict.MET:
            return f"The contract is {judged.outcome} in scenario {scenario['id']}: {judged.reason}"
    tests = this.project_tests("reference", board)
    if tests != verdict.PASSED:
        return f"The project's own tests have the result {tests} on the reference part."
    return None


def _row(variant_id, scenario_id, judgement, tests):
    return {
        "variant": variant_id,
        "scenario": scenario_id,
        "contract": judgement.outcome,
        "broken_expectation": judgement.expectation,
        "project_tests": tests,
        "verdict": verdict.combine(judgement.outcome, tests),
        "evidence": {
            "at_ms": judgement.at_ms,
            "trace": f"traces/{variant_id}-{scenario_id}.log",
        },
    }


def _summary(variant, row, judgement):
    text = f"{variant.id} {row['scenario']}: {report.VERDICT_NAMES[row['verdict']]}"
    if judgement.expectation:
        text += f". {judgement.expectation} broke at {judgement.at_ms} ms"
    if judgement.reason:
        text += f" ({judgement.reason.splitlines()[0]})"
    return text if variant.is_approved else f"{text} [draft, not scored]"


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
