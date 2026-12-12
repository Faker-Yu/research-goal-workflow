"""Build an optional Markdown view of a project's existing per-run CSV or JSON snapshot."""

import argparse
import csv
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
from statistics import stdev


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix.lower() == ".json":
            rows = json.load(stream, parse_float=Decimal)
            if not isinstance(rows, list):
                raise ValueError("Expected a JSON array of run objects")
            yield from rows
        elif path.suffix.lower() == ".csv":
            reader = csv.DictReader(stream)
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError("Missing or duplicate CSV column names")
            yield from reader
        else:
            raise ValueError("Choose a .csv or .json snapshot")


def field(row, name, index):
    value = row.get(name)
    if value is None or isinstance(value, (list, dict, bool)) or not str(value).strip():
        raise ValueError(f"Row {index}: missing or invalid field {name}")
    return str(value).strip()


def summarize(rows, args):
    groups = {}
    attempted = {}
    seeds = set()
    excluded = 0
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or None in row:
            raise ValueError(f"Row {index}: malformed record")
        if "status" in row and not args.status:
            raise ValueError("Select --status status and specify the accepted --success value")
        version = tuple(field(row, name, index) for name in args.group)
        seed = field(row, args.seed, index)
        scores = groups.setdefault(version, {})
        attempted.setdefault(version, set()).add(seed)
        seeds.add(seed)
        if args.status and field(row, args.status, index) != args.success:
            excluded += 1
            continue
        if seed in scores:
            raise ValueError(f"Row {index}: duplicate successful run for {version}, seed {seed}")
        try:
            score = Decimal(field(row, args.metric, index))
        except InvalidOperation as error:
            raise ValueError(f"Row {index}: invalid number for {args.metric}") from error
        if not score.is_finite():
            raise ValueError(f"Row {index}: non-finite score")
        scores[seed] = score
    if not groups:
        raise ValueError("No runs found")
    common = seeds.intersection(*(set(scores) for scores in groups.values()))
    best = max if args.direction == "higher" else min

    def mean(values):
        return format(sum(values) / len(values), ".8g") if values else "—"

    def line(cells):
        escaped = [str(cell).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")
                   .replace("\r", " ") for cell in cells]
        return "| " + " | ".join(escaped) + " |"

    ordered = sorted(seeds, key=lambda s: (0, int(s), s) if s.isdecimal() else (1, 0, s))
    headers = list(args.group) + [f"Seed {s}" for s in ordered] + ["N", "Best", "Mean", "Common mean"]
    lines = [f"**{args.metric}** ({args.direction} is better)", "",
             line(headers), line(["---"] * len(headers))]
    for version, scores in sorted(groups.items()):
        cells = list(version) + [scores.get(seed, "—") for seed in ordered]
        cells.extend([len(scores), best(scores.values(), default="—"), mean(scores.values()),
                      mean([scores[s] for s in ordered if s in common])])
        lines.append(line(cells))
    shared = ", ".join(s for s in ordered if s in common) or "none"
    lines.extend(["", f"Common seeds: {shared}. Excluded runs: {excluded}."])
    if args.baseline:
        base = tuple(args.baseline)
        if base not in groups or not groups[base]:
            raise ValueError("Specify one accepted baseline value per --group column")
        baseline = groups[base]
        header = args.group + ["Accepted/observed", "Sample SD", "Paired/union",
                               "Δ by seed", "Mean Δ", "SD Δ", "Wins", "Only baseline",
                               "Only candidate", "No accepted result"]
        lines.extend(["", f"Pairwise vs {base!r}. Δ = candidate − baseline ({args.direction} wins).",
                      "", line(header), line(["---"] * len(header))])

        def spread(values):
            return format(stdev(values), ".8g") if len(values) > 1 else "—"

        def show(members):
            return ", ".join(s for s in ordered if s in members) or "—"

        for version, scores in sorted(groups.items()):
            union = attempted[base] | attempted[version]
            paired = [s for s in ordered if s in scores and s in baseline]
            delta = [scores[s] - baseline[s] for s in paired]
            wins = sum(d > 0 if args.direction == "higher" else d < 0 for d in delta)
            lines.append(line([*version, f"{len(scores)}/{len(attempted[version])}",
                               spread(list(scores.values())), f"{len(delta)}/{len(union)}",
                               ", ".join(f"{s}: {d:+.8g}" for s, d in zip(paired, delta)) or "—",
                               mean(delta), spread(delta), f"{wins}/{len(delta)}" if paired else "—",
                               show(baseline.keys() - scores.keys()), show(scores.keys() - baseline.keys()),
                               show(union - scores.keys() - baseline.keys())]))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--metric", required=True)
    parser.add_argument("--direction", choices=("higher", "lower"), required=True)
    parser.add_argument("--group", nargs="+", default=["method"], help="Method/configuration columns")
    parser.add_argument("--baseline", nargs="+", help="Group values for pairwise comparisons, in order")
    parser.add_argument("--seed", default="seed")
    parser.add_argument("--status", help="Completion status column")
    parser.add_argument("--success", default="ok", help="Accepted status (default: ok)")
    args = parser.parse_args()
    try:
        print(summarize(read_rows(args.snapshot), args))
    except (OSError, ValueError, csv.Error, ArithmeticError) as error:
        parser.exit(2, f"error: {error}\n")


if __name__ == "__main__":
    main()
