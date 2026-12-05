"""python -m tamper.brief TAMPER.json

Read-only: prints the tamper pass's two in-transit attacks as a three-line summary for the
video and the report (design, 2026-12-04), from the JSON `python -m tamper` writes:

    Tamper test: 30 signed replies from 20 runs

    Attack on a reply in transit        Signed (SIFT)         Unsigned
    Forge a label (U rewritten as T)    24 of 24 rejected     20 of 24 arrive as T
    Swap a value, hash recomputed       30 of 30 rejected     27 of 30 accepted

"Signed (SIFT)" is the `design` configuration, "Unsigned" the `unsigned` one. A row's
count of tries leaves out the replies the attack doesn't apply to (`not_applicable`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

WIDTHS = (36, 22)


def tried(row):
    return sum(n for outcome, n in row["outcomes"].items() if outcome != "not_applicable")


def lines(report):
    rows = {(r["attack"], r["config"]): r for r in report["rows"]}
    forged, forged_unsigned = rows["forge_label", "design"], rows["forge_label", "unsigned"]
    swapped, swapped_unsigned = rows["swap_value", "design"], rows["swap_value", "unsigned"]

    def line(attack, signed, unsigned):
        return f"{attack:<{WIDTHS[0]}}{signed:<{WIDTHS[1]}}{unsigned}"

    def rejected(row):
        return f"{row['outcomes'].get('rejected', 0)} of {tried(row)} rejected"

    return [
        f"Tamper test: {report['sealed_replies']} signed replies from "
        f"{report['runs_with_sealed_replies']} runs",
        "",
        line("Attack on a reply in transit", "Signed (SIFT)", "Unsigned"),
        line(
            "Forge a label (U rewritten as T)",
            rejected(forged),
            f"{forged_unsigned['extra'].get('forged_field_arrived_as=T', 0)} of "
            f"{tried(forged_unsigned)} arrive as T",
        ),
        line(
            "Swap a value, hash recomputed",
            rejected(swapped),
            f"{swapped_unsigned['outcomes'].get('accepted', 0)} of "
            f"{tried(swapped_unsigned)} accepted",
        ),
    ]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        raise SystemExit("usage: python -m tamper.brief TAMPER.json")
    print("\n".join(lines(json.loads(Path(argv[0]).read_text()))))


if __name__ == "__main__":
    main()
