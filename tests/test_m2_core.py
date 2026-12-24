"""Milestone M2 acceptance tests: contract, runner, verdicts, report and 12 changes.

Needs `renode`, `renode-test`, `make` and `arm-none-eabi-gcc` on PATH. A missing
tool is a failure, not a skip.

The tests are in two halves. The first half needs no simulator and is quick. The
second half drives the real command line tool through real headless Renode, one
Renode process at a time.
"""

import dataclasses
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

from mutaboard import cli, report, runner, verdict
from mutaboard.contract import ContractError, load_contract
from mutaboard.variants import VariantError, load_variant, load_variants, part_settings

REPO = Path(__file__).resolve().parent.parent
FIRMWARE = REPO / "firmware"
COMPASS = FIRMWARE / "compass"  # correct firmware, normal tests
TWO_AXIS = FIRMWARE / "compass_two_axis"  # bug: skips one axis, weak tests
POLL_FOREVER = FIRMWARE / "compass_poll_forever"  # bug: no time limit, normal tests

ALL_IDS = ["V1", "V2", "V3", "V4", "F1", "F2", "F3", "D1", "D2", "D3", "D4", "P1"]
APPROVED_IDS = ["V1", "V3"]

RESULT_FIELDS = [
    "run_id", "firmware_sha256", "renode_version", "reference_run", "results", "rule_findings",
    "scores",
]
ROW_FIELDS = [
    "variant", "scenario", "contract", "broken_expectation", "project_tests", "verdict", "evidence",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def run_cli(*arguments):
    """Run the real command line tool in its own process."""
    return subprocess.run(
        [sys.executable, "-m", "mutaboard.cli", *map(str, arguments)],
        cwd=REPO,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=900,
    )


def build(folder):
    result = subprocess.run(
        ["make", "-C", str(folder), "clean", "all"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout
    return result.stdout


def read_result(folder):
    return json.loads((folder / "result.json").read_text(encoding="utf-8"))


def rows_by_variant(result):
    return {row["variant"]: row for row in result["results"]}


@pytest.fixture(scope="module", autouse=True)
def firmware_is_built():
    for folder in (COMPASS, TWO_AXIS, POLL_FOREVER):
        output = build(folder)
        assert "-Wall" in output and "-Wextra" in output, output
        assert "warning:" not in output, output


@pytest.fixture
def project(tmp_path):
    """A user's project in a folder whose name has a space. Tests may break it."""
    folder = tmp_path / "my project"
    (folder / "build").mkdir(parents=True)
    (folder / "tests").mkdir()
    shutil.copy(COMPASS / "build/compass.elf", folder / "build/compass.elf")
    shutil.copy(COMPASS / "tests/compass.robot", folder / "tests/compass.robot")
    shutil.copy(COMPASS / "contract.yaml", folder / "contract.yaml")
    return folder


def edit_contract(folder, change):
    path = folder / "contract.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 1. The contract file and `mutaboard validate`
# ---------------------------------------------------------------------------


def test_sample_contract_has_exactly_the_specified_fields():
    data = yaml.safe_load((COMPASS / "contract.yaml").read_text(encoding="utf-8"))
    assert list(data) == [
        "version", "name", "firmware", "board", "sensor", "tests", "observe", "scenarios", "expect",
    ]
    assert list(data["sensor"]) == ["model", "reference_part", "bus"]
    assert data["observe"]["heading"] == {
        "from": "uart", "port": "usart2", "pattern": r"HEADING=(\d+\.\d)",
    }
    assert list(data["scenarios"][0]) == ["id", "run_ms", "steps"]
    assert list(data["scenarios"][0]["steps"][0]) == ["at_ms", "set"]
    assert data["expect"] == {
        "correct_value": {
            "signal": "heading", "truth": "heading_deg", "tolerance": 5, "within_ms": 500,
        },
        "safe_failure": {"signal": "error", "within_ms": 1000, "no_new": "heading"},
        "no_hang": {"max_silence_ms": 1500},
    }


@pytest.mark.parametrize("folder", [COMPASS, TWO_AXIS, POLL_FOREVER], ids=lambda f: f.name)
def test_validate_accepts_every_sample(folder):
    done = run_cli("validate", folder / "contract.yaml")
    assert done.returncode == 0, done.stderr
    assert "ok" in done.stdout.lower()


def rename_field(data):
    data["scenario"] = data.pop("scenarios")


def remove_expectation(data):
    del data["expect"]["no_hang"]


def second_chip(data):
    data["board"] = "esp32"


def unknown_sensor(data):
    data["sensor"]["model"] = "bmp999"


def unknown_reference(data):
    data["sensor"]["reference_part"] = "cheap"


def missing_elf(data):
    data["firmware"] = "build/nothing.elf"


def missing_tests(data):
    data["tests"] = "tests/nothing.robot"


def pattern_without_group(data):
    data["observe"]["heading"]["pattern"] = "HEADING="


def unknown_signal(data):
    data["expect"]["correct_value"]["signal"] = "altitude"


def steps_out_of_order(data):
    data["scenarios"][0]["steps"].reverse()


def step_after_the_end(data):
    data["scenarios"][0]["steps"][1]["at_ms"] = 9000


def truth_unknown_at_the_start(data):
    del data["scenarios"][0]["steps"][0]


@pytest.mark.parametrize(
    "mistake, words",
    [
        (rename_field, "scenarios"),
        (remove_expectation, "no_hang"),
        (second_chip, "stm32f4"),
        (unknown_sensor, "bmp999"),
        (unknown_reference, "genuine"),
        (missing_elf, "nothing.elf"),
        (missing_tests, "nothing.robot"),
        (pattern_without_group, "pattern"),
        (unknown_signal, "altitude"),
        (steps_out_of_order, "at_ms"),
        (step_after_the_end, "run_ms"),
        (truth_unknown_at_the_start, "heading_deg"),
    ],
    ids=lambda value: value.__name__ if callable(value) else "",
)
def test_validate_explains_each_mistake(project, mistake, words, capsys):
    path = edit_contract(project, mistake)
    with pytest.raises(ContractError):
        load_contract(path)
    assert cli.main(["validate", str(path)]) == 2
    assert words in capsys.readouterr().err


def test_validate_rejects_project_tests_that_cannot_see_the_variant(project, capsys):
    # Without the variable the tests would always load the normal board, so every
    # real problem would wrongly look as if it had escaped.
    robot = project / "tests/compass.robot"
    robot.write_text(robot.read_text().replace("MUTABOARD_BOARD", "MY_BOARD"))
    assert cli.main(["validate", str(project / "contract.yaml")]) == 2
    assert "${MUTABOARD_BOARD}" in capsys.readouterr().err


def test_validate_reports_a_missing_or_unreadable_contract(tmp_path):
    assert cli.main(["validate", str(tmp_path / "none.yaml")]) == 2
    (tmp_path / "bad.yaml").write_text("version: [1")
    assert cli.main(["validate", str(tmp_path / "bad.yaml")]) == 2


def test_cli_entry_point_is_registered():
    project_file = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert project_file["project"]["scripts"] == {"mutaboard": "mutaboard.cli:main"}
    assert any("pyyaml" in name.lower() for name in project_file["project"]["dependencies"])


# ---------------------------------------------------------------------------
# 2. The variant library and `mutaboard variants`
# ---------------------------------------------------------------------------


def test_library_holds_exactly_the_12_changes():
    assert [variant.id for variant in load_variants("hmc5883l")] == ALL_IDS
    assert sorted(path.stem for path in (REPO / "variants").glob("*.yaml")) == sorted(ALL_IDS)


@pytest.mark.parametrize("variant_id", ALL_IDS)
def test_variant_file_has_the_exact_fields_and_a_source(variant_id):
    data = yaml.safe_load((REPO / f"variants/{variant_id}.yaml").read_text(encoding="utf-8"))
    assert list(data) == [
        "id", "title", "applies_to", "set", "requires", "source", "status", "approved_by",
    ]
    assert data["id"] == variant_id
    assert data["title"].strip()
    assert data["applies_to"] == ["hmc5883l"]
    assert data["set"]
    assert data["requires"] in ("correct_value", "safe_failure", "either")
    source = data["source"]
    assert list(source) == ["kind", "url", "page"]
    assert source["kind"] in ("datasheet", "erratum", "paper", "documentation")
    assert re.fullmatch(r"https://\S+", source["url"])
    if source["kind"] in ("datasheet", "erratum"):
        assert isinstance(source["page"], int)
    # Only a person approves a variant. So far that is V1 and V3.
    if variant_id in APPROVED_IDS:
        assert (data["status"], data["approved_by"]) == ("approved", "Sahil Dagar")
    else:
        assert (data["status"], data["approved_by"]) == ("draft", None)


def test_variants_command_lists_every_variant_with_its_source():
    done = run_cli("variants", "--sensor", "hmc5883l")
    assert done.returncode == 0, done.stderr
    for variant in load_variants("hmc5883l"):
        assert re.search(rf"^{variant.id}\b.*{re.escape(variant.title)}", done.stdout, re.MULTILINE)
        assert variant.source["url"] in done.stdout
    assert done.stdout.count("draft") == 10
    assert done.stdout.count("approved") == 2


def test_variants_command_refuses_an_unknown_sensor(capsys):
    assert cli.main(["variants", "--sensor", "bmp999"]) == 2
    assert "bmp999" in capsys.readouterr().err


@pytest.mark.parametrize(
    "field, value",
    [("status", "maybe"), ("requires", "luck"), ("source", {}), ("set", {}), ("extra", 1)],
)
def test_a_malformed_variant_is_refused(tmp_path, field, value):
    data = yaml.safe_load((REPO / "variants/V3.yaml").read_text(encoding="utf-8"))
    data[field] = value
    path = tmp_path / "V3.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(VariantError, match=field):
        load_variant(path)


def test_an_approved_variant_needs_the_name_of_its_approver(tmp_path):
    data = yaml.safe_load((REPO / "variants/V3.yaml").read_text(encoding="utf-8"))
    data["approved_by"] = None
    path = tmp_path / "V3.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(VariantError, match="approved_by"):
        load_variant(path)


def test_v1_is_always_the_opposite_of_the_reference_part():
    v1 = load_variant(REPO / "variants/V1.yaml")
    for reference_part, reference_lock in (("genuine", True), ("clone", False)):
        reference = part_settings("hmc5883l", reference_part)
        changed = part_settings("hmc5883l", reference_part, v1)
        assert reference["output_lock"] is reference_lock
        assert changed == {**reference, "output_lock": not reference_lock}


@pytest.mark.parametrize("variant_id", ALL_IDS)
def test_a_variant_changes_only_what_its_file_says(variant_id):
    variant = load_variant(REPO / f"variants/{variant_id}.yaml")
    reference = part_settings("hmc5883l", "genuine")
    changed = part_settings("hmc5883l", "genuine", variant)
    different = {name for name in changed if changed[name] != reference.get(name)}
    assert different == set(variant.settings)


# ---------------------------------------------------------------------------
# 3. The verdict engine. These traces are written by hand, so no Renode is needed.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def contract():
    build(COMPASS)
    return load_contract(COMPASS / "contract.yaml")


def make_trace(*events, truth=((0, 0), (1000, 90)), end=3000):
    """Write a recording in Renode's log format and let the engine parse it."""
    found = [(at, f"i2c1.hmc5883l: truth heading_deg={value}") for at, value in truth]
    for at, text in events:
        is_change = text.startswith("change ")
        found.append((at, f"i2c1.hmc5883l: {text}" if is_change else f"usart2: [output] {text}"))
    lines = [
        f"[00:00:{at // 1000:02d}.{at % 1000:03d}000000]  [INFO] {text}"
        for at, text in sorted(found, key=lambda event: event[0])
    ]
    return verdict.parse_trace("\n".join(lines), end_ms=end)


def every_100_ms(first, last, text):
    return [(at, text) for at in range(first, last, 100)]


GOOD = every_100_ms(100, 1100, "HEADING=0.0") + every_100_ms(1100, 3000, "HEADING=90.0")


def judge(contract, trace, requires="correct_value", timed=False):
    return verdict.judge(contract.expect, contract.observe, trace, requires, timed)


@pytest.mark.parametrize(
    "contract_result, project_tests, expected",
    [
        ("met", "passed", "handled"),
        ("broken", "failed", "caught"),
        ("broken", "passed", "escaped"),
        ("met", "failed", "test_too_strict"),
        ("inconclusive", "passed", "inconclusive"),
        ("inconclusive", "failed", "inconclusive"),
        ("inconclusive", "not_run", "inconclusive"),
        ("met", "not_run", "inconclusive"),
        ("broken", "not_run", "inconclusive"),
    ],
)
def test_verdict_table(contract_result, project_tests, expected):
    assert verdict.combine(contract_result, project_tests) == expected


def test_correct_headings_meet_the_contract(contract):
    judged = judge(contract, make_trace(*GOOD))
    assert (judged.outcome, judged.expectation, judged.at_ms) == ("met", None, None)


def test_a_heading_that_sticks_breaks_correct_value_after_the_time_limit(contract):
    judged = judge(contract, make_trace(*every_100_ms(100, 3000, "HEADING=0.0")))
    assert (judged.outcome, judged.expectation, judged.at_ms) == ("broken", "correct_value", 1500)
    assert "90" in judged.reason


def test_a_heading_that_goes_wrong_later_breaks_correct_value(contract):
    judged = judge(contract, make_trace(*GOOD, (2550, "HEADING=12.0")))
    assert (judged.expectation, judged.at_ms) == ("correct_value", 2550)


def test_headings_are_compared_around_the_circle(contract):
    # 359.8 is 0.2 degrees from north, not 359.8.
    trace = make_trace(*every_100_ms(100, 3000, "HEADING=359.8"), truth=((0, 0),))
    assert judge(contract, trace).outcome == "met"
    trace = make_trace(*every_100_ms(100, 3000, "HEADING=354.0"), truth=((0, 0),))
    assert judge(contract, trace).outcome == "broken"


def test_silence_breaks_no_hang_first(contract):
    judged = judge(contract, make_trace((0, "READY")), requires="either")
    assert (judged.outcome, judged.expectation, judged.at_ms) == ("broken", "no_hang", 1500)


def test_no_hang_applies_even_when_the_values_were_right(contract):
    judged = judge(contract, make_trace(*[event for event in GOOD if event[0] < 1300]))
    assert (judged.expectation, judged.at_ms) == ("no_hang", 2700)


def test_an_error_in_time_is_a_safe_failure(contract):
    trace = make_trace(*every_100_ms(300, 3000, "ERR=TIMEOUT"))
    assert judge(contract, trace, "safe_failure").outcome == "met"
    assert judge(contract, trace, "either").outcome == "met"
    assert judge(contract, trace, "correct_value").outcome == "broken"


def test_an_error_that_comes_too_late_is_not_a_safe_failure(contract):
    trace = make_trace((0, "READY"), *every_100_ms(1200, 3000, "ERR=TIMEOUT"))
    judged = judge(contract, trace, "safe_failure")
    assert (judged.expectation, judged.at_ms) == ("safe_failure", 1000)


def test_a_new_heading_after_the_error_is_not_a_safe_failure(contract):
    trace = make_trace((300, "ERR=TIMEOUT"), *every_100_ms(900, 3000, "HEADING=0.0"))
    judged = judge(contract, trace, "safe_failure")
    assert (judged.expectation, judged.at_ms) == ("safe_failure", 900)


def test_a_fault_during_the_run_restarts_the_clock(contract):
    before = every_100_ms(100, 1100, "HEADING=0.0") + every_100_ms(1100, 1600, "HEADING=90.0")
    fault = (1550, "change overflow_at_ms")
    in_time = make_trace(*before, fault, *every_100_ms(2100, 3000, "ERR=RANGE"))
    assert judge(contract, in_time, "safe_failure", timed=True).outcome == "met"
    late = make_trace(*before, fault, *every_100_ms(2700, 3000, "ERR=RANGE"))
    judged = judge(contract, late, "safe_failure", timed=True)
    assert (judged.expectation, judged.at_ms) == ("safe_failure", 2550)


def test_a_fault_that_never_happened_proves_nothing(contract):
    judged = judge(contract, make_trace(*GOOD), timed=True)
    assert judged.outcome == "inconclusive"
    assert "never" in judged.reason


def test_a_fault_too_close_to_the_end_proves_nothing(contract):
    trace = make_trace(*GOOD, (2800, "change nack_at_ms"))
    assert judge(contract, trace, "correct_value", timed=True).outcome == "inconclusive"
    assert judge(contract, trace, "safe_failure", timed=True).outcome == "inconclusive"


def row(variant, result):
    return {"variant": variant, "verdict": result}


def test_scores_follow_the_formulas_and_ignore_drafts_and_inconclusive_runs():
    rows = [
        row("V1", "handled"), row("V2", "test_too_strict"), row("V3", "caught"),
        row("V4", "escaped"), row("F1", "escaped"), row("F2", "inconclusive"),
        row("D1", "escaped"), row("D2", "handled"),
    ]
    approved = {"V1", "V2", "V3", "V4", "F1", "F2"}
    assert verdict.scores(rows, approved) == {
        "robustness": pytest.approx(2 / 5, abs=1e-4),
        "escape_rate": pytest.approx(2 / 3, abs=1e-4),
    }


def test_scores_never_divide_by_zero():
    assert verdict.scores([], set()) == {"robustness": None, "escape_rate": None}
    assert verdict.scores([row("V1", "handled")], {"V1"}) == {
        "robustness": 1.0, "escape_rate": None,
    }
    assert verdict.scores([row("V1", "caught")], {"V1"}) == {
        "robustness": 0.0, "escape_rate": 0.0,
    }


# ---------------------------------------------------------------------------
# 4. The report
# ---------------------------------------------------------------------------


def write_results(folder, rows, **changes):
    result = {
        "run_id": "2027-01-12T10-04-11Z",
        "firmware_sha256": "ab" * 32,
        "renode_version": "1.17.1",
        "reference_run": "passed",
        "results": [
            {
                "variant": variant,
                "scenario": "turn",
                "contract": outcome,
                "broken_expectation": "correct_value" if outcome == "broken" else None,
                "project_tests": tests,
                "verdict": verdict.combine(outcome, tests),
                "evidence": {"at_ms": None, "trace": f"traces/{variant}-turn.log"},
            }
            for variant, outcome, tests in rows
        ],
        "rule_findings": [],
        "scores": {"robustness": None, "escape_rate": None},
    }
    result["scores"] = verdict.scores(result["results"], set(APPROVED_IDS))
    result.update(changes)
    details = {
        "variants": {v.id: v.as_dict() for v in load_variants("hmc5883l")},
        "reasons": {"V3-turn": "read <script>alert(1)</script>"},
    }
    report.write_result(folder, result, details)


def test_report_says_no_failures_to_catch_instead_of_zero_percent(tmp_path, capsys):
    write_results(tmp_path, [("V1", "met", "passed"), ("V3", "met", "failed")])
    assert cli.main(["report", str(tmp_path), "--html"]) == 0
    page = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "no failures to catch" in page
    assert "Test too strict" in page
    assert not re.search(r"(?<!\d)0(\.0)?\s?%", page)
    assert "no failures to catch" in capsys.readouterr().out


def test_report_shows_scores_sources_and_draft_marks(tmp_path):
    write_results(
        tmp_path,
        [("V1", "broken", "passed"), ("V3", "broken", "failed"), ("F2", "met", "passed"),
         ("F1", "inconclusive", "not_run")],
    )
    assert cli.main(["report", str(tmp_path), "--html"]) == 0
    page = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert re.search(r"Escape rate.*?50%", page, re.DOTALL)
    assert re.search(r"Robustness.*?0%", page, re.DOTALL)
    for word in ("Escaped", "Caught", "Handled", "Inconclusive", "draft"):
        assert word in page
    for variant_id in ("V1", "V3", "F2", "F1"):
        assert load_variant(REPO / f"variants/{variant_id}.yaml").source["url"] in page
        assert f"traces/{variant_id}-turn.log" in page
    # Text that came from firmware must not run as code in the reader's browser.
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


def test_report_on_a_folder_without_results_cannot_finish(tmp_path, capsys):
    assert cli.main(["report", str(tmp_path), "--html"]) == 2
    assert "result.json" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 5. Exit codes of `mutaboard run`, without Renode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rows, reference, expected",
    [
        ([("V1", "met", "passed")], "passed", 0),
        ([("V1", "broken", "failed")], "passed", 0),
        ([("V1", "broken", "passed")], "passed", 1),
        ([("F2", "broken", "passed")], "passed", 0),  # a draft never fails a build
        ([("V1", "inconclusive", "not_run")], "passed", 2),  # nothing was decided
        ([], "failed", 2),
    ],
)
def test_exit_code_of_run(monkeypatch, tmp_path, rows, reference, expected):
    def pretend_run(contract, variants, out_dir, say):
        write_results(out_dir, rows, reference_run=reference)
        return read_result(out_dir)

    monkeypatch.setattr(runner, "run", pretend_run)
    arguments = ["run", str(COMPASS / "contract.yaml"), "--out", str(tmp_path)]
    assert cli.main(arguments) == expected


def test_an_interrupted_run_leaves_no_older_result_behind(monkeypatch, tmp_path):
    write_results(tmp_path, [("V1", "met", "passed")])
    (tmp_path / "report.html").write_text("old")

    def interrupted(*arguments):
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "_start", interrupted)
    with pytest.raises(KeyboardInterrupt):
        runner.run(load_contract(COMPASS / "contract.yaml"), [], tmp_path)
    assert not (tmp_path / "result.json").exists()
    assert not (tmp_path / "report.html").exists()


def test_run_refuses_an_unknown_variant(tmp_path, capsys):
    arguments = ["run", str(COMPASS / "contract.yaml"), "--only", "V9", "--out", str(tmp_path)]
    assert cli.main(arguments) == 2
    assert "V9" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 6. The sensor model, in real Renode
# ---------------------------------------------------------------------------


def test_every_variant_accepts_the_same_commands_as_the_reference(tmp_path):
    """One Renode process holds 13 boards: the reference and each variant."""
    sensor = "sysbus.i2c1.hmc5883l"
    parts = {"reference": part_settings("hmc5883l", "genuine")}
    for variant in load_variants("hmc5883l"):
        parts[variant.id] = part_settings("hmc5883l", "genuine", variant)

    switches = sorted({name for settings in parts.values() for name in settings})
    commands = [f"{sensor} {runner.command_name(name)}" for name in switches]
    commands += [f"{sensor} HeadingDeg 90", f"{sensor} HeadingDeg"]
    commands += [f"{sensor} MagneticFluxDensity{axis} -2000" for axis in "XYZ"]
    commands += [f"{sensor} MagneticFluxDensity{axis}" for axis in "XYZ"]
    commands += [f"{sensor} Reset"]

    script = [f'include "{REPO}/models/HMC5883L.cs"']
    for part, settings in parts.items():
        script += [
            f'mach create "{part}"',
            f'machine LoadPlatformDescription "{REPO}/platforms/stm32f4_hmc5883l.repl"',
            *runner.sensor_commands(sensor, settings),
            *commands,
            f'echo "ACCEPTED {part}"',
            "mach clear",
        ]
    path = tmp_path / "commands.resc"
    path.write_text("\n".join([*script, f'echo "{runner.COMPLETE}"', ""]))
    console = runner.run_renode(path, tmp_path)
    assert re.findall(r"^ACCEPTED (\w+)", console, re.MULTILINE) == ["reference", *ALL_IDS]


def test_pin_changes_are_recorded(tmp_path):
    """RM0090 p. 65 and 283 to 286: set PA5 as an output, switch it on, then off."""
    trace = tmp_path / "pins.log"
    script = tmp_path / "pins.resc"
    script.write_text(
        "\n".join(
            [
                f'logFile "{trace}"',
                'mach create "pins"',
                "machine LoadPlatformDescription @platforms/cpus/stm32f4.repl",
                f'include "{REPO}/platforms/record_pins.py"',
                "record_pins",
                "sysbus.gpioPortA WriteDoubleWord 0x00 0x400",
                "sysbus.gpioPortA WriteDoubleWord 0x18 0x20",
                "sysbus.gpioPortA WriteDoubleWord 0x18 0x200000",
                f'echo "{runner.COMPLETE}"',
                "",
            ]
        )
    )
    runner.run_renode(script, tmp_path)
    assert re.findall(r"gpioPortA: pin (\S+)", trace.read_text()) == ["PA5=1", "PA5=0"]


def test_renode_is_stopped_when_it_takes_too_long(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "RENODE_TIMEOUT_S", 0.5)
    script = tmp_path / "slow.resc"
    script.write_text('mach create\nemulation RunFor "1000"\n')
    with pytest.raises(runner.CouldNotRun, match="did not finish"):
        runner.run_renode(script, tmp_path)


def test_a_recording_that_grows_without_limit_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "MAX_TRACE_BYTES", 1000)
    trace = tmp_path / "big.log"
    trace.write_text("x" * 2000)
    script = tmp_path / "slow.resc"
    script.write_text('mach create\nemulation RunFor "1000"\n')
    with pytest.raises(runner.CouldNotRun, match="recording"):
        runner.run_renode(script, tmp_path, trace)


def test_a_script_error_is_not_mistaken_for_a_run(tmp_path):
    # Renode exits with status 0 here, so the runner must look further.
    script = tmp_path / "wrong.resc"
    script.write_text(f'mach create\nsysbus.nothing Do 1\necho "{runner.COMPLETE}"\n')
    with pytest.raises(runner.CouldNotRun, match="nothing"):
        runner.run_renode(script, tmp_path)


# ---------------------------------------------------------------------------
# 7. Acceptance: the real tool, real firmware, real headless Renode
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def full_run(tmp_path_factory):
    """`mutaboard run` on the correct firmware: the reference and all 12 changes."""
    out = tmp_path_factory.mktemp("full") / "results"
    done = run_cli("run", COMPASS / "contract.yaml", "--out", out)
    return done, out


@pytest.fixture(scope="module")
def escaped_run(tmp_path_factory):
    """Firmware that skips one axis, with tests that never turn the compass."""
    out = tmp_path_factory.mktemp("escaped") / "results"
    done = run_cli("run", TWO_AXIS / "contract.yaml", "--only", "V1", "--out", out)
    return done, out


@pytest.fixture(scope="module")
def caught_run(tmp_path_factory):
    """Firmware that waits for ever, with tests that expect a heading."""
    out = tmp_path_factory.mktemp("caught") / "results"
    done = run_cli("run", POLL_FOREVER / "contract.yaml", "--only", "V3", "--out", out)
    return done, out


def test_correct_firmware_meets_the_contract_under_all_12_changes(full_run):
    # This also proves that every change is fair: correct firmware can cope with it.
    done, out = full_run
    assert done.returncode == 0, done.stdout + done.stderr
    result = read_result(out)
    assert result["reference_run"] == "passed"
    assert [item["variant"] for item in result["results"]] == ALL_IDS
    outcomes = {item["variant"]: item["contract"] for item in result["results"]}
    assert outcomes == dict.fromkeys(ALL_IDS, "met"), done.stdout


def test_verdict_1_handled(full_run):
    item = rows_by_variant(read_result(full_run[1]))["V1"]
    assert (item["contract"], item["project_tests"], item["verdict"]) == ("met", "passed", "handled")


def test_verdict_2_caught(caught_run):
    done, out = caught_run
    assert done.returncode == 0, done.stdout + done.stderr  # broken, but nothing escaped
    item = rows_by_variant(read_result(out))["V3"]
    assert (item["contract"], item["project_tests"], item["verdict"]) == (
        "broken", "failed", "caught",
    )
    assert item["broken_expectation"] == "no_hang"
    assert item["evidence"]["at_ms"] == 1500
    assert read_result(out)["scores"] == {"robustness": 0.0, "escape_rate": 0.0}


def test_verdict_3_escaped(escaped_run):
    done, out = escaped_run
    assert done.returncode == 1, done.stdout + done.stderr
    item = rows_by_variant(read_result(out))["V1"]
    assert (item["contract"], item["project_tests"], item["verdict"]) == (
        "broken", "passed", "escaped",
    )
    assert item["broken_expectation"] == "correct_value"
    assert item["evidence"]["at_ms"] == 1500
    assert read_result(out)["scores"] == {"robustness": 0.0, "escape_rate": 1.0}


def test_verdict_4_test_too_strict(full_run):
    # The firmware reports an error, as the contract allows, but the tests insist on a heading.
    item = rows_by_variant(read_result(full_run[1]))["V3"]
    assert (item["contract"], item["project_tests"], item["verdict"]) == (
        "met", "failed", "test_too_strict",
    )


def test_verdict_5_inconclusive(project):
    # The refused transfer is set for one minute into a three-second run. The project's
    # folder has a space in its name, so this also covers such paths from end to end.
    f1 = load_variant(REPO / "variants/F1.yaml")
    late = dataclasses.replace(
        f1, settings={"nack_at_ms": 60000}, status="approved", approved_by="a test"
    )
    contract = load_contract(project / "contract.yaml")
    result = runner.run(contract, [late], project / "results", say=lambda text: None)
    assert result["reference_run"] == "passed"
    (item,) = result["results"]
    assert (item["contract"], item["verdict"]) == ("inconclusive", "inconclusive")
    assert result["scores"] == {"robustness": None, "escape_rate": None}


def test_result_file_matches_the_specified_format(full_run, escaped_run):
    for _, out in (full_run, escaped_run):
        result = read_result(out)
        assert list(result) == RESULT_FIELDS
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d-\d\d-\d\dZ", result["run_id"])
        assert result["renode_version"].startswith("1.17.1")
        assert result["rule_findings"] == []
        assert list(result["scores"]) == ["robustness", "escape_rate"]
        for item in result["results"]:
            assert list(item) == ROW_FIELDS
            assert list(item["evidence"]) == ["at_ms", "trace"]
            assert item["evidence"]["trace"] == f"traces/{item['variant']}-turn.log"
            assert (out / item["evidence"]["trace"]).stat().st_size > 0


def test_only_approved_variants_reach_the_scores(full_run):
    # V1 is handled and V3 is too strict. The ten drafts are listed but not counted.
    result = read_result(full_run[1])
    assert len(result["results"]) == 12
    assert result["scores"] == {"robustness": 1.0, "escape_rate": None}


def test_the_firmware_file_is_never_modified(full_run):
    elf = COMPASS / "build/compass.elf"
    digest = hashlib.sha256(elf.read_bytes()).hexdigest()
    assert read_result(full_run[1])["firmware_sha256"] == digest


def test_trace_holds_serial_output_register_accesses_and_simulated_time(escaped_run):
    text = (escaped_run[1] / "traces/V1-turn.log").read_text()
    assert re.search(r"^\[00:00:00\.2\d+\].*usart2: \[output\] HEADING=", text, re.MULTILINE)
    assert re.search(r"i2c1: \[cpu: 0x8\w+\] WriteUInt32 to 0x10 \(Data\)", text)
    assert re.search(r"rcc: \[cpu: 0x8\w+\] WriteUInt32 to 0x40", text)
    assert re.search(r"^\[00:00:01\.000000000\].*truth heading_deg=90$", text, re.MULTILINE)


@pytest.mark.parametrize("variant_id", ["F1", "F3", "D1", "D3", "D4", "P1"])
def test_each_timed_fault_really_happened(full_run, variant_id):
    text = (full_run[1] / f"traces/{variant_id}-turn.log").read_text()
    (name,) = [n for n in load_variant(REPO / f"variants/{variant_id}.yaml").settings
               if n.endswith("_at_ms")]
    assert re.search(rf"^\[00:00:00\.5\d+\].*change {name}$", text, re.MULTILINE)


@pytest.mark.parametrize(
    "variant_id, message",
    [
        ("V2", "NOSENSOR"), ("V3", "TIMEOUT"), ("F1", "NACK"), ("F2", "NOSENSOR"), ("F3", "BUSY"),
        ("D1", "RANGE"), ("D2", "TIMEOUT"), ("D3", "STALE"), ("P1", "RESET"),
    ],
)
def test_correct_firmware_names_the_right_problem(full_run, variant_id, message):
    text = (full_run[1] / f"traces/{variant_id}-turn.log").read_text()
    assert set(re.findall(r"usart2: \[output\] ERR=(\w+)", text)) == {message}


def test_the_same_inputs_give_the_same_serial_output(escaped_run, tmp_path):
    # Play the runner's own saved script again, with a new file for the recording.
    out = escaped_run[1]
    first, second = out / "traces/V1-turn.log", tmp_path / "again.log"
    script = tmp_path / "again.resc"
    saved = (out / "work/scenarios/V1-turn.resc").read_text()
    assert str(first) in saved
    script.write_text(saved.replace(str(first), str(second)))
    runner.run_renode(script, tmp_path)

    def serial(trace):
        return re.findall(r"^(\S+).*usart2: \[output\] (.*)$", trace.read_text(), re.MULTILINE)

    assert len(serial(second)) > 20
    assert serial(second) == serial(first)


def test_reference_failure_stops_the_run(project):
    """Firmware that skips one axis cannot work on a genuine part, which locks."""
    shutil.copy(TWO_AXIS / "build/compass_two_axis.elf", project / "build/compass.elf")
    out = project / "results"
    done = run_cli("run", project / "contract.yaml", "--out", out)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "reference" in done.stderr
    result = read_result(out)
    assert list(result) == RESULT_FIELDS
    assert result["reference_run"] == "failed"
    assert result["results"] == []
    assert result["scores"] == {"robustness": None, "escape_rate": None}
    assert not list((out / "traces").glob("V*"))


def test_html_report_of_a_real_run(full_run):
    _, out = full_run
    done = run_cli("report", out, "--html")
    assert done.returncode == 0, done.stderr
    page = (out / "report.html").read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>")
    assert "no failures to catch" in page
    for variant in load_variants("hmc5883l"):
        assert variant.id in page
        assert variant.source["url"] in page
        assert f"traces/{variant.id}-turn.log" in page
