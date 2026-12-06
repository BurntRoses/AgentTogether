import csv
import math
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from statistics import mean


@dataclass
class Day:
    values: list = field(default_factory=list)
    missing: int = 0
    invalid: int = 0


def summarize(stream, out, err):
    rows = csv.reader(stream)
    if next(rows, None) != ["date", "value"]:
        raise ValueError("expected CSV header date,value")
    days = defaultdict(Day)
    errors = 0
    for row in rows:
        try:
            if len(row) != 2:
                raise ValueError("expected two columns")
            key, value = (cell.strip() for cell in row)
            try:
                if date.fromisoformat(key).isoformat() != key:
                    raise ValueError()
            except ValueError:
                raise ValueError("invalid date") from None
            day = days[key]
            if value.lower() in ("", "null"):
                day.missing += 1
                continue
            try:
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError()
            except ValueError:
                day.invalid += 1
                raise ValueError("expected finite number") from None
            day.values.append(number)
        except ValueError as exc:
            errors += 1
            print(f"line {rows.line_num}: {row!r}: {exc}", file=err)
    print("date,mean,valid,missing,invalid", file=out)
    for key, day in sorted(days.items()):
        average = mean(day.values) if day.values else ""
        print(key, average, len(day.values), day.missing, day.invalid, sep=",", file=out)
    print(f"invalid rows: {errors}", file=err)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("csv_path")
    args = parser.parse_args()
    try:
        with open(args.csv_path, newline="", encoding="utf-8") as stream:
            summarize(stream, sys.stdout, sys.stderr)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"{exc}\n")
