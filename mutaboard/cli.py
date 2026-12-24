"""The `mutaboard` command line tool."""

import argparse
import sys
from pathlib import Path

from mutaboard import report, runner, svd
from mutaboard.contract import ContractError, load_contract
from mutaboard.variants import VariantError, load_variants

NOTHING_ESCAPED = 0
SOMETHING_ESCAPED = 1
COULD_NOT_FINISH = 2


def main(arguments=None):
    options = _parser().parse_args(arguments)
    try:
        return options.command(options)
    except (ContractError, VariantError, report.ReportError, runner.CouldNotRun, svd.SvdError,
            OSError) as error:
        print(f"mutaboard: {error}", file=sys.stderr)
        return COULD_NOT_FINISH


def _parser():
    parser = argparse.ArgumentParser(
        prog="mutaboard", description="Tests firmware against hardware that behaves differently."
    )
    commands = parser.add_subparsers(required=True, metavar="command")

    validate = commands.add_parser("validate", help="check a contract and the files it names")
    validate.add_argument("contract")
    validate.set_defaults(command=_validate)

    variants = commands.add_parser("variants", help="list the hardware changes and their sources")
    variants.add_argument("--sensor", required=True)
    variants.set_defaults(command=_variants)

    run = commands.add_parser("run", help="run the reference part, then every variant")
    run.add_argument("contract")
    run.add_argument("--out", default="results", help="folder for the results (default: results)")
    run.add_argument("--only", metavar="ID", help="run one variant, for example V3")
    run.set_defaults(command=_run)

    write = commands.add_parser("report", help="show the scores of a run")
    write.add_argument("results")
    write.add_argument("--html", action="store_true", help="also write report.html")
    write.set_defaults(command=_report)
    return parser


def _validate(options):
    contract = load_contract(options.contract)
    print(f"{contract.name}: OK. The contract is valid and all its files exist.")
    return NOTHING_ESCAPED


def _variants(options):
    for variant in load_variants(options.sensor):
        page = variant.source["page"]
        print(f"{variant.id}  {variant.status:8}  {variant.title}")
        print(f"    {variant.source['kind']}: {variant.source['url']}"
              + (f" page {page}" if page is not None else ""))
    return NOTHING_ESCAPED


def _run(options):
    contract = load_contract(options.contract)
    sensor = contract.sensor["model"]
    variants = load_variants(sensor)
    if options.only:
        variants = [variant for variant in variants if variant.id == options.only]
        if not variants:
            raise VariantError(f"there is no variant {options.only} for the sensor {sensor}")

    def say(text):
        print(text, flush=True)  # a full run takes minutes, so show each line at once

    result = runner.run(contract, variants, Path(options.out), say)
    if result["reference_run"] != "passed":
        print("mutaboard: the firmware does not work on the reference part, so no variant was run",
              file=sys.stderr)
        return COULD_NOT_FINISH
    print(report.summary(result))
    return _exit_code(result, {variant.id for variant in variants if variant.is_approved})


def _exit_code(result, approved):
    """Drafts are listed, but they never fail a build."""
    verdicts = {row["variant"]: set() for row in result["results"]}
    for row in result["results"]:
        verdicts[row["variant"]].add(row["verdict"])
    if any("escaped" in found for name, found in verdicts.items() if name in approved):
        return SOMETHING_ESCAPED
    if all(found == {"inconclusive"} for found in verdicts.values()):
        print("mutaboard: every result is inconclusive", file=sys.stderr)
        return COULD_NOT_FINISH
    return NOTHING_ESCAPED


def _report(options):
    result, _ = report.read_result(options.results)
    print(report.summary(result))
    if options.html:
        print(f"Wrote {report.write_html(options.results)}")
    return NOTHING_ESCAPED


if __name__ == "__main__":
    sys.exit(main())
