import argparse
import csv
import json
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.drug_catalog import CONFIDENCE, DATA_PATH, DrugCatalog, drug_key


def report(catalog: DrugCatalog, names: Iterable[str]) -> dict:
    brands = {}
    ingredients = set()
    for row in catalog.rows:
        ingredients.update(map(drug_key, row["ingredients"]))
        if row["brand"]:
            key = drug_key(row["brand"])
            existing = brands.get(key, "unverified")
            brands[key] = max((existing, row["confidence"]), key=CONFIDENCE.__getitem__)

    counts = Counter(key for name in names if (key := drug_key(name)))
    unresolved = [(name, count) for name, count in counts.items() if not catalog.resolve(name)]
    unresolved.sort(key=lambda item: (-item[1], item[0]))
    by_confidence = Counter(brands.values())
    checked = sum(counts.values())
    resolved = checked - sum(count for _, count in unresolved)
    return {
        "total_brands": len(brands),
        "total_ingredients": len(ingredients),
        "brands_by_confidence": {level: by_confidence[level] for level in CONFIDENCE},
        "names_checked": checked,
        "names_resolved": resolved,
        "percent_resolved": round(100 * resolved / checked, 2) if checked else None,
        "top_unresolved": [{"name": name, "count": count} for name, count in unresolved[:50]],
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
    args = parser.parse_args()
    print(json.dumps(report(DrugCatalog.load(args.data), read_names(args.names) if args.names else ()),
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
