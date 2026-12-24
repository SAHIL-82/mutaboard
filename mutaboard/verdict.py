"""Decide what a recorded run means.

Two separate questions are answered here:

1. Did the firmware behave correctly? `judge` compares the recording with the
   behaviour contract. It never looks at the project's own tests.
2. Did the project's own tests notice? `combine` puts that answer next to the first.

Everything is plain arithmetic on the recording, so the same recording always gives
the same verdict. No language model is involved.
"""

import re
from dataclasses import dataclass, field

MET, BROKEN, INCONCLUSIVE = "met", "broken", "inconclusive"
PASSED, FAILED, NOT_RUN = "passed", "failed", "not_run"

VERDICTS = {
    (MET, PASSED): "handled",
    (BROKEN, FAILED): "caught",
    (BROKEN, PASSED): "escaped",
    (MET, FAILED): "test_too_strict",
}


def combine(contract_result, project_tests):
    """The verdict table. Anything that could not be decided is inconclusive."""
    return VERDICTS.get((contract_result, project_tests), INCONCLUSIVE)


def scores(rows, approved):
    """The two scores, from the conclusive results of approved variants only."""
    counts = dict.fromkeys(VERDICTS.values(), 0)
    for row in rows:
        if row["variant"] in approved and row["verdict"] in counts:
            counts[row["verdict"]] += 1
    good = counts["handled"] + counts["test_too_strict"]
    broken = counts["caught"] + counts["escaped"]
    return {
        "robustness": round(good / (good + broken), 4) if good + broken else None,
        # None means nothing broke. The report says "no failures to catch", never 0%.
        "escape_rate": round(counts["escaped"] / broken, 4) if broken else None,
    }


# ---- The recording ----


@dataclass
class Trace:
    """What happened in one run. Every time is in simulated milliseconds."""

    end_ms: float
    serial: list = field(default_factory=list)  # (time, port, line)
    truths: list = field(default_factory=list)  # (time, name, value)
    changes: list = field(default_factory=list)  # (time, name)


_LINE = re.compile(r"\[(\d+):(\d\d):(\d\d\.\d+)\]\s+\[\w+\] ([\w.]+): (.*)")
_SERIAL = re.compile(r"\[output\] (.*)")
_TRUTH = re.compile(r"truth (\w+)=(-?[\d.]+)")
_CHANGE = re.compile(r"change (\w+)")


def parse_trace(text, end_ms):
    """Read Renode's log. The sensor model writes the "truth" and "change" lines."""
    trace = Trace(end_ms=end_ms)
    for line in text.splitlines():
        found = _LINE.match(line)
        if not found:
            continue
        hours, minutes, seconds, source, message = found.groups()
        at = (int(hours) * 3600 + int(minutes) * 60 + float(seconds)) * 1000
        if serial := _SERIAL.match(message):
            trace.serial.append((at, source, serial.group(1)))
        elif truth := _TRUTH.match(message):
            trace.truths.append((at, truth.group(1), float(truth.group(2))))
        elif change := _CHANGE.match(message):
            trace.changes.append((at, change.group(1)))
    return trace


def _readings(trace, signal):
    """Every (time, text) that the firmware reported for one signal of the contract."""
    pattern = re.compile(signal["pattern"])
    return [
        (at, found.group(1))
        for at, port, line in trace.serial
        if port == signal["port"] and (found := pattern.search(line))
    ]


# ---- The contract ----


@dataclass(frozen=True)
class Judgement:
    outcome: str  # met, broken or inconclusive
    expectation: str | None = None  # which expectation broke
    at_ms: int | None = None  # when it broke
    reason: str = ""


def _broken(expectation, at, reason):
    return Judgement(BROKEN, expectation, int(at), reason)


def judge(expect, observe, trace, requires, timed):
    """Compare one recording with the contract.

    `requires` comes from the variant: correct_value, safe_failure or either.
    `timed` is True when the hardware change starts during the run.
    """
    start = 0
    if timed:
        if not trace.changes:
            return Judgement(INCONCLUSIVE, reason="the hardware change never happened")
        start = trace.changes[0][0]

    broken = _check_no_hang(expect["no_hang"], observe, trace)
    if broken:
        return broken

    value = safe = None
    if requires in ("correct_value", "either"):
        value = _check_correct_value(expect["correct_value"], observe, trace, start)
    if requires in ("safe_failure", "either"):
        safe = _check_safe_failure(expect["safe_failure"], observe, trace, start)
    if requires == "either":
        if MET in (value.outcome, safe.outcome):
            return Judgement(MET)
        # Name the expectation that the firmware was trying to meet.
        reported = any(at >= start for at, _ in _errors(expect, observe, trace))
        return safe if reported else value
    return value or safe


def _errors(expect, observe, trace):
    return _readings(trace, observe[expect["safe_failure"]["signal"]])


def _check_no_hang(rule, observe, trace):
    """Some observed serial port must print a line at least every max_silence_ms."""
    ports = {signal["port"] for signal in observe.values()}
    previous = 0
    for at in [at for at, port, _ in trace.serial if port in ports] + [trace.end_ms]:
        if at - previous > rule["max_silence_ms"]:
            return _broken(
                "no_hang",
                previous + rule["max_silence_ms"],
                f"nothing was printed after {previous:.0f} ms",
            )
        previous = at
    return None


def _check_correct_value(rule, observe, trace, start):
    """After every change of the truth, the value must be right in time and stay right."""
    truths = {at: value for at, name, value in trace.truths if name == rule["truth"]}
    if not truths:
        return Judgement(INCONCLUSIVE, reason=f"the true {rule['truth']} was never recorded")
    if start + rule["within_ms"] > trace.end_ms:
        return Judgement(INCONCLUSIVE, reason="the run ended too soon after the change")

    readings = _readings(trace, observe[rule["signal"]])
    name = rule["signal"]
    # The clock starts again when the truth changes and when a fault starts.
    moments = sorted({*truths, start})
    truth = None
    for begin, end in zip(moments, [*moments[1:], trace.end_ms]):
        truth = truths.get(begin, truth)
        deadline = begin + rule["within_ms"]
        if truth is None or deadline > end:
            continue  # something changed again before the time was up
        part = [(at, text) for at, text in readings if begin < at <= end]
        in_time = [text for at, text in part if at <= deadline]
        if not any(_is_right(text, truth, rule) for text in in_time):
            seen = f"{name} was {in_time[-1]}" if in_time else f"there was no {name}"
            return _broken("correct_value", deadline, f"{seen}, the truth was {truth:g}")
        for at, text in part:
            if at > deadline and not _is_right(text, truth, rule):
                return _broken("correct_value", at, f"{name} was {text}, the truth was {truth:g}")
    return Judgement(MET)


def _is_right(text, truth, rule):
    try:
        difference = abs(float(text) - truth)
    except ValueError:
        return False
    if rule["truth"].endswith("_deg"):
        difference %= 360  # 359.9 degrees is next to 0 degrees
        difference = min(difference, 360 - difference)
    return difference <= rule["tolerance"]


def _check_safe_failure(rule, observe, trace, start):
    """The firmware must report an error in time, then stop giving values."""
    deadline = start + rule["within_ms"]
    if deadline > trace.end_ms:
        return Judgement(INCONCLUSIVE, reason="the run ended too soon after the change")
    errors = [at for at, _ in _readings(trace, observe[rule["signal"]]) if at >= start]
    if not errors or errors[0] > deadline:
        return _broken("safe_failure", deadline, "no error was reported in time")
    for at, text in _readings(trace, observe[rule["no_new"]]):
        if at > errors[0]:
            return _broken(
                "safe_failure", at, f"a new {rule['no_new']} ({text}) came after the error"
            )
    return Judgement(MET)
