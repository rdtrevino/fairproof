"""Local selection rate comparisons for binary decisions."""

import argparse
import csv
import json
from collections import Counter
from fractions import Fraction
from itertools import combinations
from pathlib import Path

import numpy as np
from scipy.stats import fisher_exact


def read_decisions(path, outcome, groups):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if not header or len(set(header)) != len(header) or "" in header:
            raise ValueError("expected a header with distinct, nonempty column names")
        for name in [outcome, *groups]:
            if name not in header:
                raise ValueError(f"missing column {name!r}")
        counts = Counter()
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError(f"line {reader.line_num}: wrong number of fields")
            record = dict(zip(header, row))
            selected = record[outcome].strip()
            if selected not in ("0", "1"):
                raise ValueError(f"line {reader.line_num}: outcome must be 0 or 1")
            values = tuple(record[name].strip() for name in groups)
            if not all(values):
                raise ValueError(f"line {reader.line_num}: missing group value")
            counts[values, int(selected)] += 1
        if not counts:
            raise ValueError("expected at least one decision")
        return counts


def ratio_interval(cell, reference, rng):
    def draw(counts):
        rejected, selected = counts
        return rng.beta(selected + 1, rejected + 1, size=50_000)

    ratios = draw(cell) / draw(reference)
    return np.quantile(ratios, [0.025, 0.975]).tolist()


def compare(columns, cells, suppressed, rng):
    # Sort before max so tied rates have a stable reference across file orders.
    keys = sorted(cells)
    rates = {
        key: Fraction(cells[key][1], sum(cells[key]))
        for key in keys if key not in suppressed
    }
    ref = max(rates, key=rates.get, default=None)
    for key in keys:
        group = dict(zip(columns, key))
        if key not in rates:
            yield {"group": group, "status": "suppressed"}
            continue

        cell = cells[key]
        ratio = rates[key] / rates[ref] if rates[ref] else None
        flag = ratio < Fraction(4, 5) if key != ref and ratio is not None else None
        p_value = interval = uncertainty = result = None
        if key != ref:
            p_value = float(fisher_exact([cell, cells[ref]], alternative="two-sided").pvalue)
            interval = ratio_interval(cell, cells[ref], rng)
            if interval[0] < 0.8 and interval[1] >= 1:
                uncertainty = "can't tell yet"
            if flag is not None:
                finding = "found" if flag else "did not find"
                result = f"on this data, these tests {finding} a gap of this size"

        yield {
            "group": group,
            "status": "reference" if key == ref else "comparison",
            "reference": dict(zip(columns, ref)),
            "count": sum(cell),
            "selected": cell[1],
            "rate": float(rates[key]),
            "impact_ratio": float(ratio) if ratio is not None else None,
            "four_fifths_flag": flag,
            "p_value": p_value,
            "interval": interval,
            "uncertainty": uncertainty,
            "result": result,
        }


def analyze(counts, groups, minimum):
    rng = np.random.default_rng(42)
    # Hide every subtotal containing a small full intersection, so no
    # published count depends on the decisions in that intersection.
    totals = Counter()
    for (values, _), n in counts.items():
        totals[values] += n
    small = {values for values, n in totals.items() if n < minimum}
    for size in range(1, len(groups) + 1):
        for indexes in combinations(range(len(groups)), size):
            columns = [groups[i] for i in indexes]
            cells = {}
            suppressed = set()
            for (values, selected), n in counts.items():
                key = tuple(values[i] for i in indexes)
                if values in small:
                    suppressed.add(key)
                cells.setdefault(key, [0, 0])[selected] += n
            yield from compare(columns, cells, suppressed, rng)


def label(group):
    return ", ".join(f"{k!r}={v!r}" for k, v in group.items())


def print_table(rows):
    table = [["Group", "N", "Selected", "Rate", "Reference", "Ratio",
              "<0.8", "Fisher p", "95% ratio interval", "Note"]]
    findings = {}
    for row in rows:
        group = label(row["group"])
        if row["status"] == "suppressed":
            table.append([group, *(["-"] * 8), "suppressed"])
            continue
        ratio, p, interval = row["impact_ratio"], row["p_value"], row["interval"]
        flag = {True: "yes", False: "no", None: "-"}[row["four_fifths_flag"]]
        if row["result"]:
            findings[flag] = row["result"]
        table.append([
            group, str(row["count"]), str(row["selected"]), f"{row['rate']:.2%}",
            label(row["reference"]), "-" if ratio is None else f"{ratio:.4g}", flag,
            "-" if p is None else f"{p:.4g}",
            "-" if interval is None else f"[{interval[0]:.4g}, {interval[1]:.4g}]",
            "reference" if row["status"] == "reference" else row["uncertainty"] or "",
        ])
    widths = [max(map(len, column)) for column in zip(*table)]
    for line in table:
        print("  ".join(v.ljust(w) for v, w in zip(line, widths)).rstrip())
    for flag, result in findings.items():
        print(f"<0.8 = {flag} means {result}.")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fairproof", description=__doc__)
    run = parser.add_subparsers(required=True).add_parser("run", help="compare groups")
    run.add_argument("csv", type=Path)
    run.add_argument("--outcome", required=True, help="binary column (1 selected, 0 otherwise)")
    run.add_argument("--group", action="append", required=True, help="repeat for intersections")
    run.add_argument("--min-cell", type=int, default=5, help="minimum group size (default 5)")
    run.add_argument("--json", action="store_true", help="print a JSON array")
    args = parser.parse_args(argv)
    if args.min_cell < 1:
        run.error("--min-cell must be at least 1")
    if len(set(args.group)) != len(args.group) or args.outcome in args.group:
        run.error("choose distinct outcome and group columns")
    try:
        counts = read_decisions(args.csv, args.outcome, args.group)
    except (OSError, csv.Error, ValueError) as exc:
        run.error(str(exc))
    rows = list(analyze(counts, args.group, args.min_cell))
    if args.json:
        print(json.dumps(rows, allow_nan=False, indent=2))
    else:
        print_table(rows)


if __name__ == "__main__":
    main()
