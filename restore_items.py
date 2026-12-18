import argparse
import datetime
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from add_days import PLAN_PATH, add_items, chess_lists, load_json


def main(argv=None):
    parser = argparse.ArgumentParser(description="Restore a day-close backup to its original reminder lists.")
    parser.add_argument("tsv")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    plan = load_json(PLAN_PATH, None)
    lists = chess_lists(plan)
    by_list = {}
    seen = set()
    with open(args.tsv, encoding="utf-8") as backup:
        for number, line in enumerate(backup, 1):
            row = line.rstrip("\n")
            if not row:
                continue
            fields = row.split("\t")
            if len(fields) not in (4, 5) or (len(fields) == 5 and not fields[4]):
                raise ValueError(f"invalid backup fields on row {number}")
            date, title, notes, list_name = fields[:4]
            datetime.date.fromisoformat(date)
            if list_name not in lists:
                raise ValueError(f"row {number} names a list outside the plan: {list_name!r}")
            if len(fields) == 5:
                if fields[4] in seen:
                    continue
                seen.add(fields[4])
            by_list.setdefault(list_name, []).append((date, title, notes.replace("\\n", "\n"), list_name))
            if not args.apply:
                print("\t".join(fields[:4]))
    if args.apply:
        for list_name, rows in by_list.items():
            add_items(plan, rows)
            print(f"restored {len(rows)} item(s) to {list_name}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
