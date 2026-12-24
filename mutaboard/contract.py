"""Read and check a behaviour contract (`contract.yaml`).

The field names are frozen at the end of milestone M2. See CLAUDE.md.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from mutaboard.variants import REFERENCE_PARTS

# What the first version can simulate. platforms/ holds one board for each entry.
BOARDS = {"stm32f4"}
BUSES = {"hmc5883l": {"i2c1"}, "bmp280": {"i2c1"}}
PORTS = {"usart1", "usart2", "usart3", "uart4", "uart5"}

# What a scenario may change about the sensor's surroundings.
STIMULI = {"hmc5883l": {"heading_deg"}, "bmp280": {"pressure_hpa", "temperature_c"}}

# The project's tests must load their board from this Robot Framework variable.
# The runner sets it, which is how the tests meet the changed hardware.
BOARD_VARIABLE = "MUTABOARD_BOARD"


class ContractError(Exception):
    """The contract cannot be used. The message lists every problem found."""


@dataclass(frozen=True)
class Contract:
    path: Path
    name: str
    firmware: Path
    tests: Path
    board: str
    sensor: dict
    observe: dict
    scenarios: list
    expect: dict


def load_contract(path):
    """Read a contract, check it, and return it. Raises ContractError."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ContractError(f"cannot read {path}: {error.strerror}") from error
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ContractError(f"{path} is not valid YAML: {error}") from error

    problems = _Checker(path.resolve().parent).check(data)
    if problems:
        raise ContractError(f"{path} has problems:\n" + "\n".join(f"  - {p}" for p in problems))

    folder = path.resolve().parent
    return Contract(
        path=path.resolve(),
        name=data["name"],
        firmware=(folder / data["firmware"]).resolve(),
        tests=(folder / data["tests"]).resolve(),
        board=data["board"],
        sensor=data["sensor"],
        observe=data["observe"],
        scenarios=data["scenarios"],
        expect=data["expect"],
    )


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class _Checker:
    """Collects every problem, so a user can fix them all at once."""

    def __init__(self, folder):
        self.folder = folder
        self.problems = []

    def check(self, data):
        fields = ["version", "name", "firmware", "board", "sensor", "tests", "observe",
                  "scenarios", "expect"]
        if not self._fields("the contract", data, fields):
            return self.problems

        self._one_of("version", data["version"], {1})
        self._text("name", data["name"])
        self._one_of("board", data["board"], BOARDS)
        self._file("firmware", data["firmware"], "Build the firmware first.")
        self._tests(data["tests"])
        model = self._sensor(data["sensor"])
        signals = self._observe(data["observe"])
        truths = self._scenarios(data["scenarios"], model)
        self._expect(data["expect"], signals, truths)
        return self.problems

    # ---- Small helpers. Each adds a problem and returns False if the value is wrong. ----

    def _problem(self, text):
        self.problems.append(text)
        return False

    def _fields(self, where, data, fields):
        if not isinstance(data, dict):
            return self._problem(f"{where} must have the fields {', '.join(fields)}")
        for name in fields:
            if name not in data:
                self._problem(f"{where}: the field {name} is missing")
        for name in data:
            if name not in fields:
                self._problem(f"{where}: unknown field {name}")
        return set(data) == set(fields)

    def _one_of(self, name, value, allowed):
        if not isinstance(value, (str, int)) or value not in allowed:
            choices = ", ".join(sorted(map(str, allowed)))
            return self._problem(f"{name}: {value!r} is not supported. Use one of: {choices}")
        return True

    def _text(self, name, value):
        if not isinstance(value, str) or not value.strip():
            return self._problem(f"{name} must be text")
        return True

    def _at_least(self, name, value, smallest):
        if not _is_number(value) or value < smallest:
            return self._problem(f"{name} must be a number, {smallest} or more")
        return True

    def _file(self, name, value, advice=""):
        if not self._text(name, value):
            return None
        path = self.folder / value
        if not path.is_file():
            self._problem(f"{name}: there is no file {path}. {advice}".rstrip())
            return None
        return path

    # ---- The parts of a contract ----

    def _tests(self, value):
        path = self._file("tests", value)
        if path and f"${{{BOARD_VARIABLE}}}" not in path.read_text(encoding="utf-8"):
            self._problem(
                f"tests: {path} never uses ${{{BOARD_VARIABLE}}}, so it would always test the "
                f'normal board. Load the board with: include "${{{BOARD_VARIABLE}}}"'
            )

    def _sensor(self, data):
        if not self._fields("sensor", data, ["model", "reference_part", "bus"]):
            return None
        model = data["model"]
        if not self._one_of("sensor model", model, set(REFERENCE_PARTS)):
            return None
        self._one_of("reference_part", data["reference_part"], set(REFERENCE_PARTS[model]))
        self._one_of("bus", data["bus"], BUSES[model])
        return model

    def _observe(self, data):
        if not isinstance(data, dict) or not data:
            self._problem("observe must name at least one signal")
            return set()
        for name, signal in data.items():
            if not self._fields(f"observe {name}", signal, ["from", "port", "pattern"]):
                continue
            self._one_of(f"observe {name}: from", signal["from"], {"uart"})
            self._one_of(f"observe {name}: port", signal["port"], PORTS)
            try:
                groups = re.compile(signal["pattern"]).groups
            except (re.error, TypeError) as error:
                self._problem(f"observe {name}: the pattern is not valid: {error}")
                continue
            if groups < 1:
                self._problem(f"observe {name}: the pattern needs a group, like (\\d+)")
        return set(data)

    def _scenarios(self, data, model):
        """Return the names whose true value is known from the start of every scenario."""
        if not isinstance(data, list) or not data:
            self._problem("scenarios must be a list with at least one scenario")
            return set()
        known, seen = None, set()
        for scenario in data:
            if not self._fields("a scenario", scenario, ["id", "run_ms", "steps"]):
                return set()
            name = f"scenario {scenario['id']}"
            # The id becomes part of a file name.
            if not re.fullmatch(r"[A-Za-z0-9_-]+", str(scenario["id"])):
                self._problem(f"{name}: use only letters, digits, - and _ in the id")
            if scenario["id"] in seen:
                self._problem(f"{name}: the id is used twice")
            seen.add(scenario["id"])
            at_start = self._steps(name, scenario, model)
            known = at_start if known is None else known & at_start
        return known

    def _steps(self, name, scenario, model):
        steps, run_ms = scenario["steps"], scenario["run_ms"]
        if not self._at_least(f"{name}: run_ms", run_ms, 1):
            return set()
        if not isinstance(steps, list) or not steps:
            self._problem(f"{name}: steps must be a list with at least one step")
            return set()
        at_start, previous = set(), -1
        for step in steps:
            if not self._fields(f"{name}: a step", step, ["at_ms", "set"]):
                return at_start
            if not self._at_least(f"{name}: at_ms", step["at_ms"], 0):
                return at_start
            if step["at_ms"] <= previous:
                self._problem(f"{name}: each at_ms must be later than the one before")
            if step["at_ms"] >= run_ms:
                self._problem(f"{name}: at_ms {step['at_ms']} is not before run_ms {run_ms}")
            previous = step["at_ms"]
            if not isinstance(step["set"], dict) or not step["set"]:
                self._problem(f"{name}: set must name something to change")
                continue
            for key, value in step["set"].items():
                if model:
                    self._one_of(f"{name}: set", key, STIMULI[model])
                if not _is_number(value):
                    self._problem(f"{name}: {key} must be a number")
                if step["at_ms"] == 0:
                    at_start.add(key)
        return at_start

    def _expect(self, data, signals, truths):
        if not self._fields("expect", data, ["correct_value", "safe_failure", "no_hang"]):
            return
        correct, safe, hang = data["correct_value"], data["safe_failure"], data["no_hang"]
        if self._fields("correct_value", correct, ["signal", "truth", "tolerance", "within_ms"]):
            self._one_of("correct_value: signal", correct["signal"], signals)
            if correct["truth"] not in truths:
                self._problem(
                    f"correct_value: every scenario must set {correct['truth']} at at_ms 0, "
                    "so that the right answer is known from the start"
                )
            self._at_least("correct_value: tolerance", correct["tolerance"], 0)
            self._at_least("correct_value: within_ms", correct["within_ms"], 0)
        if self._fields("safe_failure", safe, ["signal", "within_ms", "no_new"]):
            self._one_of("safe_failure: signal", safe["signal"], signals)
            self._one_of("safe_failure: no_new", safe["no_new"], signals)
            self._at_least("safe_failure: within_ms", safe["within_ms"], 0)
        if self._fields("no_hang", hang, ["max_silence_ms"]):
            self._at_least("no_hang: max_silence_ms", hang["max_silence_ms"], 1)
