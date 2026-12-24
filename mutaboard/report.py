"""Write the result file and the readable report."""

import json
from html import escape
from pathlib import Path

VERDICT_NAMES = {
    "handled": "Handled",
    "caught": "Caught",
    "escaped": "Escaped",
    "test_too_strict": "Test too strict",
    "inconclusive": "Inconclusive",
}

VERDICT_MEANINGS = {
    "handled": "the firmware copes with this hardware",
    "caught": "a real problem that the project's tests found",
    "escaped": "a real problem that the project's tests missed",
    "test_too_strict": "the firmware behaved, but the test expects one exact part",
    "inconclusive": "could not be decided, so it is left out of the scores",
}

NOTHING_BROKE = "no failures to catch"


class ReportError(Exception):
    """There is no usable result to report on."""


def write_result(folder, result, details):
    """Write result.json, and next to it the texts that its frozen format has no field for."""
    folder = Path(folder)
    (folder / "work").mkdir(parents=True, exist_ok=True)
    for path, data in ((folder / "result.json", result), (folder / "work/details.json", details)):
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def read_result(folder):
    folder = Path(folder)
    try:
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        details = json.loads((folder / "work/details.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReportError(f"cannot read {folder / 'result.json'} and its details: {error}") from error
    return result, details


def _percent(value, if_none):
    return if_none if value is None else f"{value * 100:.0f}%"


def _score_texts(result):
    robustness, escape_rate = result["scores"]["robustness"], result["scores"]["escape_rate"]
    # With no conclusive approved result there is no score at all. Otherwise a missing
    # escape rate means that nothing broke.
    no_failures = "not measured" if robustness is None else NOTHING_BROKE
    return _percent(robustness, "not measured"), _percent(escape_rate, no_failures)


def summary(result):
    """The scores as plain text, for the terminal."""
    if result["reference_run"] != "passed":
        return "The reference run failed, so no variant was run."
    robustness, escape_rate = _score_texts(result)
    return f"Robustness: {robustness}\nEscape rate: {escape_rate}"


STYLE = """
body { font: 16px/1.5 system-ui, sans-serif; color: #1c1c1c; background: #fff;
       max-width: 70rem; margin: 2rem auto; padding: 0 1rem; }
h1 { margin-bottom: 0; }
h2 { margin-top: 2.5rem; }
.quiet { color: #595959; }
.scores { display: flex; flex-wrap: wrap; gap: 3rem; margin: 1.5rem 0; }
.scores dt { color: #595959; }
.scores dd { margin: 0; font-size: 2rem; font-weight: 600; }
.table { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; vertical-align: top; padding: .6rem .8rem .6rem 0;
         border-bottom: 1px solid #ddd; }
.verdict { font-weight: 600; white-space: nowrap; }
.register { white-space: nowrap; }
.escaped, .error { color: #b00020; }
.caught, .warning { color: #8a4b00; }
.handled { color: #1b6e2c; }
code { overflow-wrap: anywhere; }
"""


def write_html(folder):
    """Write report.html and return its path."""
    folder = Path(folder)
    result, details = read_result(folder)
    path = folder / "report.html"
    path.write_text(_page(result, details), encoding="utf-8")
    return path


def _page(result, details):
    variants, reasons = details["variants"], details["reasons"]
    body = [
        "<h1>MutaBoard report</h1>",
        f'<p class="quiet">Run {escape(result["run_id"])}, '
        f'Renode {escape(str(result["renode_version"]))}<br>'
        f'Firmware SHA-256 <code>{escape(result["firmware_sha256"])}</code></p>',
    ]
    if result["reference_run"] != "passed":
        body += [
            "<h2>The reference run failed</h2>",
            "<p>The firmware has to work on the reference part first, so no variant was run.</p>",
            f"<p>{escape(reasons.get('reference', ''))}</p>",
        ]
    else:
        robustness, escape_rate = _score_texts(result)
        body.append(
            '<dl class="scores">'
            f"<div><dt>Robustness</dt><dd>{robustness}</dd></div>"
            f"<div><dt>Escape rate</dt><dd>{escape_rate}</dd></div></dl>"
            '<p class="quiet">Robustness is the share of hardware changes that the firmware '
            "coped with. Escape rate is the share of the failures that the project&#x27;s own tests "
            "missed. Only approved variants count.</p>"
        )
        groups = {"scored": [], "draft": [], "inconclusive": []}
        for row in result["results"]:
            status = variants[row["variant"]]["status"]
            undecided = row["verdict"] == "inconclusive"
            groups["inconclusive" if undecided else "scored" if status == "approved" else "draft"
                   ].append(row)
        titles = {
            "scored": "Approved variants",
            "draft": "Draft variants, not scored",
            "inconclusive": "Inconclusive, not scored",
        }
        for name, rows in groups.items():
            if rows:
                body.append(f"<h2>{titles[name]}</h2>")
                body.append(_table(rows, variants, reasons))
        body.append(_key(result["results"]))
    body.append(_rule_findings(result["rule_findings"]))
    body.append(
        "<h2>Limits</h2><ul>"
        "<li>A result is only as realistic as the sensor model and the contract.</li>"
        "<li>Renode models I2C as data transfers, not voltages. This does not test wiring or "
        "signal quality.</li>"
        "<li>Passing MutaBoard does not prove that firmware is correct.</li></ul>"
    )
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>MutaBoard report</title><style>{STYLE}</style></head>\n<body>\n"
        + "\n".join(body)
        + "\n</body></html>\n"
    )


def _table(rows, variants, reasons):
    lines = [
        '<div class="table"><table><thead><tr><th>Hardware change</th><th>Verdict</th>'
        "<th>Contract</th><th>Project&#x27;s tests</th><th>Evidence</th><th>Source</th></tr>"
        "</thead><tbody>"
    ]
    for row in rows:
        variant = variants[row["variant"]]
        reason = reasons.get(f"{row['variant']}-{row['scenario']}", "")
        contract = row["contract"]
        if row["broken_expectation"]:
            contract += f": {row['broken_expectation']} at {row['evidence']['at_ms']} ms"
        source = variant["source"]
        page = f", page {source['page']}" if source["page"] is not None else ""
        draft = ' <span class="quiet">(draft)</span>' if variant["status"] == "draft" else ""
        trace, url = escape(row["evidence"]["trace"]), escape(source["url"])
        lines.append(
            f"<tr><td><strong>{escape(row['variant'])}</strong> {escape(variant['title'])}{draft}"
            f'<br><span class="quiet">scenario {escape(row["scenario"])}</span></td>'
            f'<td class="verdict {row["verdict"]}">{VERDICT_NAMES[row["verdict"]]}</td>'
            f"<td>{escape(contract)}"
            + (f'<br><span class="quiet">{escape(reason)}</span>' if reason else "")
            + f"</td><td>{escape(row['project_tests'].replace('_', ' '))}</td>"
            f'<td><a href="{trace}">trace</a></td>'
            f'<td><a href="{url}">{escape(source["kind"])}</a>{page}</td></tr>'
        )
    return "\n".join([*lines, "</tbody></table></div>"])


RULES = {
    "R1": "a peripheral is used before its clock is enabled",
    "R2": "a read-modify-write clears interrupt flags that the code did not mean to clear",
    "R3": "a reserved bit is changed from its reset value",
    "R4": "a read-only register is written",
}


def _rule_findings(findings):
    lines = [
        "<h2>Chip rules</h2>",
        '<p class="quiet">Checked on every recorded register access of the contract runs. These '
        "findings never change the two scores.</p>",
    ]
    if not findings:
        return "\n".join([*lines, "<p>No chip rule was broken in these runs.</p>"])
    lines.append(
        '<div class="table"><table><thead><tr><th>Rule</th><th>Register</th><th>What happened</th>'
        "<th>Evidence</th><th>Seen in</th></tr></thead><tbody>"
    )
    for finding in findings:
        evidence, level = finding["evidence"], finding["level"]
        lines.append(
            f"<tr><td><strong>{escape(finding['rule'])}</strong> "
            f'<span class="{escape(level.lower())}">{escape(level)}</span>'
            f'<br><span class="quiet">{escape(RULES[finding["rule"]])}</span></td>'
            f'<td class="register"><code>{escape(finding["peripheral"])}.'
            f"{escape(finding['register'])}</code></td>"
            f"<td>{escape(finding['message'])}</td>"
            f'<td><a href="{escape(evidence["trace"])}">trace</a> at {evidence["at_ms"]} ms'
            f"<br>code at <code>{escape(evidence['pc'])}</code></td>"
            f"<td>{escape(', '.join(finding['runs']))}</td></tr>"
        )
    return "\n".join([*lines, "</tbody></table></div>"])


def _key(rows):
    used = {row["verdict"] for row in rows}
    items = "".join(
        f"<li><strong>{VERDICT_NAMES[name]}</strong>: {escape(meaning)}</li>"
        for name, meaning in VERDICT_MEANINGS.items()
        if name in used
    )
    return f"<h2>What the verdicts mean</h2><ul>{items}</ul>"
