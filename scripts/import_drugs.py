import argparse
import csv
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from fnmatch import fnmatch
from itertools import islice
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

import yaml

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.drug_catalog import CONFIDENCE, DATA_LIMIT, DATA_PATH, DrugRow, drug_key

RAW_DIR = DATA_PATH.parent / "raw"
MAPPING_PATH = DATA_PATH.with_name("mapping.yaml")
REJECT_COLUMNS = ("source", "file", "row", "brand", "composition", "reason")
AMOUNT = r"\d+(?:[.,]\d+)?"
UNIT = r"(?:kg|mg|mcg|μg|ug|ng|g|mL|L|IU|units?|mmol|mEq|%)"
DOSE = re.compile(rf"\s*(?<![\d.,])({AMOUNT})\s*({UNIT})(?:\s*/\s*({AMOUNT})?\s*({UNIT}))?$", re.I)
NAME = re.compile(r"[\w\s.'’()\-‐‑–—]+")
AMBIGUOUS = re.compile(r"\band\b|\s\d+(?:[.,]\d+)?(?:\s|$)", re.I)
MISSING = {"na", "n/a", "none", "unknown", "not available", "not specified"}


def text(value: object) -> str:
    if value is None:
        return ""
    value = unicodedata.normalize("NFKC", str(value))
    return " ".join("".join(char for char in value if char.isspace()
                            or unicodedata.category(char) not in {"Cc", "Cf", "Cs"}).split())


def composition_parts(composition: str, separator: str) -> tuple[list[str], str]:
    ingredients = {}
    strengths = []
    for part in composition.split(separator):
        part = part.strip()
        amount = DOSE.search(part)
        name = part[:amount.start()].strip() if amount else part
        if (not 2 <= len(name) <= 120 or not NAME.fullmatch(name) or not any(char.isalpha() for char in name)
                or AMBIGUOUS.search(name) or drug_key(name) in MISSING
                or name.endswith("-") or name.count("(") != name.count(")")):
            raise ValueError("Unparseable active ingredient")
        key = drug_key(name)
        if key in ingredients:
            raise ValueError("Repeated ingredient in composition")
        ingredients[key] = name
        if amount:
            quantity, unit, denominator, denominator_unit = amount.groups()
            strength = f"{quantity} {unit}"
            if denominator_unit:
                strength += f"/{denominator + ' ' if denominator else ''}{denominator_unit}"
            strengths.append(strength)
    return list(ingredients.values()), " + ".join(strengths) if len(strengths) == len(ingredients) else ""


def spreadsheet_rows(path: Path, sheet: str | None):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            yield from csv.reader(stream, strict=True)
        return

    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        yield from (workbook[sheet] if sheet else workbook.worksheets[0]).iter_rows(values_only=True)
    finally:
        workbook.close()


def mapped_rows(path: Path, spec: dict):
    header_row = spec.get("header_row", 1)
    with_rows = spreadsheet_rows(path, spec.get("sheet"))
    try:
        header = next(islice(with_rows, header_row - 1, None), None)
        if header is None:
            raise ValueError("Header row is missing")
        headers = [text(value).casefold() for value in header]
        indices = {}
        for field, label in spec["columns"].items():
            key = text(label).casefold()
            if headers.count(key) != 1:
                raise ValueError(f"Expected one column named {label!r}")
            indices[field] = headers.index(key)
        for number, values in enumerate(with_rows, header_row + 1):
            if any(text(value) for value in values):
                mapped = {field: text(values[index]) if index < len(values) else ""
                          for field, index in indices.items()}
                yield number, mapped, len(values) == len(headers)
    finally:
        with_rows.close()


def import_row(values: dict[str, str], source: str, spec: dict, imported_on: str) -> DrugRow:
    brand = values.get("brand", "")
    ingredients, inline_strength = composition_parts(values.get("composition", ""), spec.get("separator", "+"))
    if brand and (not 2 <= len(brand) <= 60 or not any(char.isalpha() for char in brand) or drug_key(brand) in MISSING):
        raise ValueError("Unparseable brand name")
    aliases = list(dict.fromkeys(text(alias) for alias in values.get("aliases", "").split("|") if text(alias)))
    if aliases and not (brand or len(ingredients) == 1):
        raise ValueError("Aliases require a brand or one ingredient")
    if any(not 2 <= len(alias) <= 60 or not any(char.isalpha() for char in alias) for alias in aliases):
        raise ValueError("Unparseable spelling alias")
    row = DrugRow(brand=brand, ingredients=ingredients, strength=values.get("strength") or inline_strength,
                  form=values.get("form", ""), source=source, confidence=spec["confidence"], imported_on=imported_on)
    if aliases:
        row["aliases"] = aliases
    return row


def build_catalog(raw_dir: Path, mapping: Path, output: Path, rejects: Path,
                  include_unverified: bool = False) -> dict[str, int]:
    sources = yaml.safe_load(mapping.read_text(encoding="utf-8"))["sources"]
    for source, spec in sources.items():
        spec.setdefault("confidence", "unverified")
        if (spec["confidence"] not in CONFIDENCE or "composition" not in spec["columns"]
                or not spec.get("separator", "+").strip() or spec.get("header_row", 1) < 1):
            raise ValueError(f"Invalid import mapping for {source}")

    imported_on = datetime.now(timezone.utc).date().isoformat()
    rows = {}
    rejected = 0
    excluded = 0
    rejects.parent.mkdir(parents=True, exist_ok=True)
    with rejects.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(REJECT_COLUMNS)

        def reject(*fields: str) -> None:
            nonlocal rejected
            rejected += 1
            # The review file may be opened in a spreadsheet.
            writer.writerow([f"'{value}" if value.startswith(("=", "+", "-", "@")) else value for value in fields])

        for path in sorted(raw_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() not in {".csv", ".xlsx"} or path.resolve() == rejects.resolve():
                continue
            matched = [(source, spec) for source, spec in sources.items()
                       if any(fnmatch(path.name.casefold(), pattern.casefold()) for pattern in spec["files"])]
            if len(matched) != 1:
                reject("", path.name, "", "", "", "Expected exactly one source mapping")
                continue
            source, spec = matched[0]
            try:
                for number, values, valid_width in mapped_rows(path, spec):
                    try:
                        if not valid_width:
                            raise ValueError("Unexpected number of columns")
                        row = import_row(values, source, spec, imported_on)
                    except ValueError as error:
                        reject(source, path.name, str(number), values.get("brand", ""),
                               values.get("composition", ""), str(error))
                        continue
                    if row["confidence"] == "unverified" and not include_unverified:
                        excluded += 1
                        continue
                    key = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                    rows.setdefault(key, row)
            except (ValueError, KeyError, OSError, csv.Error, BadZipFile) as error:
                reject(source, path.name, "", "", "", str(error))

    data = ("[" + ",".join(sorted(rows)) + "]\n").encode("utf-8")
    if len(data) >= DATA_LIMIT:
        raise ValueError("The drug lookup must be under 20 MB. Narrow the source files before rebuilding.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return {"rows": len(rows), "rejected": rejected, "excluded_unverified": excluded, "bytes": len(data)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the MedSafe India drug lookup from local spreadsheets.")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--mapping", type=Path, default=MAPPING_PATH)
    parser.add_argument("--output", type=Path, default=DATA_PATH)
    parser.add_argument("--rejects", type=Path, help="Defaults to rejects.csv inside the raw directory.")
    parser.add_argument("--include-unverified", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build_catalog(args.raw_dir, args.mapping, args.output,
                                   args.rejects or args.raw_dir / "rejects.csv", args.include_unverified)))


if __name__ == "__main__":
    main()
