import argparse
import csv
import json
import sys
from collections import Counter
from collections.abc import Iterable
from contextlib import closing, nullcontext
from itertools import groupby
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.drug_catalog import CONFIDENCE, DATA_PATH, DrugCatalog, drug_key, incomplete_row


def report(catalog: DrugCatalog, names: Iterable[str] = (), rejected_names: Iterable[str] = ()) -> dict:
    by_confidence = Counter()
    usable = set()
    unresolved = Counter()
    ingredient_count = 0
    if catalog.available:
        with closing(catalog.connect()) as db:
            ingredient_count = db.execute("SELECT COUNT(*) FROM ingredients").fetchone()[0]
            records = db.execute("""
                SELECT b.*, bi.ingredient_id
                FROM brands b LEFT JOIN brand_ingredients bi ON bi.brand_id = b.id
                ORDER BY b.brand_normalized, b.id, bi.ingredient_id
            """)
            for key, entries in groupby(records, key=lambda row: row["brand_normalized"]):
                formulas = set()
                levels = set()
                complete = True
                for _, product in groupby(entries, key=lambda row: row["id"]):
                    rows = list(product)
                    levels.add(rows[0]["confidence"])
                    complete = complete and not incomplete_row(rows[0])
                    formulas.add(tuple(row["ingredient_id"] for row in rows if row["ingredient_id"] is not None))
                by_confidence[max(levels, key=CONFIDENCE.__getitem__)] += 1
                if complete and len(formulas) == 1 and next(iter(formulas)):
                    usable.add(key)
                else:
                    unresolved[key] += 1
    for value in rejected_names:
        if (key := drug_key(value)) and key not in usable:
            unresolved[key] += 1
    counts = Counter(key for name in names if (key := drug_key(name)))
    unresolved_queries = {}
    for key, count in counts.items():
        match = catalog.resolve_details(key)
        if not match.ingredients or match.incomplete:
            unresolved_queries[key] = count
    unresolved.update(unresolved_queries)
    total_brands = sum(by_confidence.values())
    checked = sum(counts.values())
    resolved = checked - sum(unresolved_queries.values())
    return {
        "total_brands": total_brands,
        "total_ingredients": ingredient_count,
        "brands_by_confidence": {level: by_confidence[level] for level in CONFIDENCE},
        "brands_with_resolved_ingredient": len(usable),
        "percent_brands_resolved": round(100 * len(usable) / total_brands, 2) if total_brands else None,
        "names_checked": checked,
        "names_resolved": resolved,
        "percent_resolved": round(100 * resolved / checked, 2) if checked else None,
        "top_unresolved": [{"name": name, "count": count}
                           for name, count in sorted(unresolved.items(), key=lambda item: (-item[1], item[0]))[:50]],
    }


def read_names(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix.lower() == ".csv":
            rows = csv.DictReader(stream)
            if "name" not in (rows.fieldnames or []):
                raise ValueError("Coverage CSV must have a name column.")
            yield from (row["name"] or "" for row in rows)
        else:
            yield from stream


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure exact local drug-name coverage.")
    parser.add_argument("--data", type=Path, default=DATA_PATH)
    parser.add_argument("--names", type=Path, help="Text list or CSV of names to evaluate.")
    parser.add_argument("--rejects", type=Path, default=DATA_PATH.parent / "raw" / "rejects.csv")
    args = parser.parse_args()
    with args.rejects.open(encoding="utf-8-sig", newline="") if args.rejects.is_file() else nullcontext(()) as stream:
        rejected = (row["brand"] for row in csv.DictReader(stream))
        print(json.dumps(report(DrugCatalog(args.data), read_names(args.names) if args.names else (), rejected),
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
