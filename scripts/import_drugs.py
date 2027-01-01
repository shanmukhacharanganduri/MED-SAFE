import argparse
import csv
import json
import re
import sqlite3
import sys
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timezone
from fnmatch import fnmatch
from itertools import islice
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

import yaml

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.drug_catalog import AZ_SOURCE, CONFIDENCE, DATA_PATH, drug_key

RAW_DIR = DATA_PATH.parent / "raw"
MAPPING_PATH = DATA_PATH.with_name("mapping.yaml")
SCHEMA = Path(__file__).with_name("catalog_schema.sql")
REJECT_COLUMNS = ("source", "file", "row", "brand", "composition", "reason")
AMOUNT = r"\d+(?:[.,]\d+)?"
UNIT = r"(?:kg|mg|mcg|μg|ug|ng|g(?:ms?)?|mL|L|IU|units?|mmol|mEq|%(?:\s*[wv]\s*/\s*[wv])?)"
DOSE = re.compile(rf"\s*(?<![\d.,])({AMOUNT})\s*({UNIT})(?:\s*/\s*({AMOUNT})?\s*({UNIT}))?$", re.I)
NAME = re.compile(r"[\w\s.'’()\-‐‑–—]+")
AMBIGUOUS = re.compile(r"\band\b|\s\d+(?:[.,]\d+)?(?:\s|$)", re.I)
MISSING = {"na", "n/a", "none", "unknown", "not available", "not specified"}
NLEM_COMPONENT_MARKER = re.compile(r"\s*\([a-z]\)$", re.I)
NLEM_COTRIMOXAZOLE = re.compile(
    r"co-trimoxazole\s*\[(sulphamethoxazole\s*\(a\)\s*\+\s*trimethoprim\s*\(b\))\]", re.I
)
PARACETAMOL_SLASH_ALIAS = re.compile(r"paracetamol\s*/\s*acetaminophen", re.I)
SUSPECT_PIPERACILLIN = re.compile(r"\bpiperacillin\s*\(\s*4\s*mg\s*\)", re.I)
AZ_AUDIT = Path("qa") / "az-composition-screen.csv"
LOOKUP_COLUMNS = {"brand", "composition", "aliases", "source_file", "source_row", "verified_by", "verified_on"}
GRAM_UNITS = {"gm": "g", "gms": "g"}


@dataclass(frozen=True)
class Component:
    name: str
    value: float | None = None
    unit: str | None = None
    strength_text: str = ""


def strength(match: re.Match) -> tuple[float, str, str]:
    quantity, unit, denominator, denominator_unit = match.groups()
    unit = GRAM_UNITS.get(unit.casefold(), unit)
    if denominator_unit:
        denominator_unit = GRAM_UNITS.get(denominator_unit.casefold(), denominator_unit)
        unit += f"/{denominator + ' ' if denominator else ''}{denominator_unit}"
    if "," in quantity and len(quantity.split(",")[-1]) == 3:
        raise ValueError("Ambiguous numeric strength")
    return float(quantity.replace(",", ".")), unit, f"{quantity} {unit}"


def text(value: object) -> str:
    if value is None:
        return ""
    value = unicodedata.normalize("NFKC", str(value))
    return " ".join("".join(char for char in value if char.isspace()
                            or unicodedata.category(char) not in {"Cc", "Cf", "Cs"}).split())


def composition_parts(composition: str, separator: str, component_markers: bool = False,
                      names_only: bool = False, extra_separators: tuple[str, ...] = ()) -> list[Component]:
    ingredients = {}
    if component_markers:
        composition = composition.replace("*", "").replace("#", "").strip()
        if match := NLEM_COTRIMOXAZOLE.fullmatch(composition):
            composition = match[1]
    if extra_separators:
        separators = "|".join(map(re.escape, (separator, *extra_separators)))
        parts = re.split(separators, composition)
    else:
        parts = composition.split(separator)
    for part in parts:
        part = part.strip()
        if component_markers:
            part = NLEM_COMPONENT_MARKER.sub("", part.rstrip("*† "))
        before, separator_found, parenthesized = part.rpartition("(")
        enclosed = DOSE.fullmatch(parenthesized[:-1].strip()) if separator_found and part.endswith(")") else None
        amount = enclosed or DOSE.search(part)
        if enclosed:
            name = before.strip()
        else:
            name = part[:amount.start()].strip() if amount else part
        # The A-Z names-only source also uses "(NA)" after this exact alias.
        if PARACETAMOL_SLASH_ALIAS.fullmatch(name) or (
            names_only and PARACETAMOL_SLASH_ALIAS.fullmatch(name.removesuffix("(NA)").strip())
        ):
            name = "Paracetamol"
        if (not 2 <= len(name) <= 120 or not NAME.fullmatch(name) or not any(char.isalpha() for char in name)
                or AMBIGUOUS.search(name) or drug_key(name) in MISSING
                or re.search(r"\(\s*\d", name) or name.endswith("-") or name.count("(") != name.count(")")):
            raise ValueError("Unparseable active ingredient")
        key = drug_key(name)
        if key in ingredients:
            raise ValueError("Repeated ingredient in composition")
        ingredients[key] = Component(name, *strength(amount)) if amount and not names_only else Component(name)
    return list(ingredients.values())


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
        for field, labels in spec["columns"].items():
            if spec.get("names_only") and field not in LOOKUP_COLUMNS:
                continue
            indices[field] = positions = []
            for label in labels if isinstance(labels, list) else [labels]:
                key = text(label).casefold()
                if headers.count(key) != 1:
                    raise ValueError(f"Expected one column named {label!r}")
                positions.append(headers.index(key))
        for number, values in enumerate(with_rows, header_row + 1):
            if any(text(value) for value in values):
                mapped = {}
                for field, positions in indices.items():
                    cells = [text(values[index]) if index < len(values) else "" for index in positions]
                    mapped[field] = spec.get("separator", "+").join(filter(None, cells))
                yield number, mapped, len(values) == len(headers)
    finally:
        with_rows.close()


def import_row(values: dict[str, str], spec: dict) -> tuple[list[Component], list[str]]:
    brand = values.get("brand", "")
    row_separators = spec.get("row_separators", {}).get(values.get("source_row"), ())
    extra_separators = (*spec.get("extra_separators", ()), *row_separators)
    components = composition_parts(values.get("composition", ""), spec.get("separator", "+"),
                                   spec.get("component_markers", False), names_only=spec.get("names_only", False),
                                   extra_separators=extra_separators)
    if brand and (not 2 <= len(brand) <= 60 or not any(char.isalpha() for char in brand) or drug_key(brand) in MISSING):
        raise ValueError("Unparseable brand name")
    aliases = list(dict.fromkeys(text(alias) for alias in values.get("aliases", "").split("|") if text(alias)))
    if aliases and not (brand or len(components) == 1):
        raise ValueError("Aliases require a brand or one ingredient")
    if any(not 2 <= len(alias) <= 60 or not any(char.isalpha() for char in alias) for alias in aliases):
        raise ValueError("Unparseable spelling alias")
    if spec["confidence"] == "verified":
        if not values.get("verified_by") or not values.get("verified_on"):
            raise ValueError("Verified rows require a reviewer and a review date")
        stamp = values["verified_on"].removesuffix(" 00:00:00")
        values["verified_on"] = date.fromisoformat(stamp).isoformat()
    if values.get("atc_code") and (len(components) != 1 or not re.fullmatch(r"[A-Z]\d{2}[A-Z]{2}\d{2}", values["atc_code"])):
        raise ValueError("Expected one ingredient and a valid ingredient-level ATC code")
    if len(components) == 1 and components[0].value is None and (match := DOSE.fullmatch(values.get("strength", ""))):
        components[0] = Component(components[0].name, *strength(match))
    return components, aliases


def az_audit_rows(path: Path) -> dict[tuple[str, str], str]:
    evidence = {}
    if not path.is_file():
        return evidence
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            brand = text(row["brand"])
            parts = brand.split("+")
            named_components = (row["three_name_parts"] == "True" and len(parts) >= 3
                                and all(any(char.isalpha() for char in part) for part in parts))
            if named_components or row["three_strengths_in_name"] == "True":
                evidence[(drug_key(brand), text(row["source_composition"]))] = f"{path.name}, archive line {row['archive_line']}"
    return evidence


class CatalogWriter:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.ingredients = {}
        self.atc_codes = {}
        self.alphabet = set()
        self.imported_on = datetime.now(timezone.utc).date().isoformat()

    def write(self, values: dict[str, str], components: list[Component], aliases: list[str],
              source: str, source_file: str, confidence: str, missing_evidence: str = "") -> None:
        brand = values.get("brand", "")
        form = values.get("form", "")
        strengths = [component.strength_text for component in components]
        strength_text = values.get("strength") or (" + ".join(strengths) if all(strengths) else "")
        provenance = (source, source_file, self.imported_on, values.get("verified_by") or None,
                      values.get("verified_on") or None, confidence)
        standalone = not brand and len(components) == 1
        rank = (CONFIDENCE[confidence], standalone)
        linked = []
        for component in components:
            key = drug_key(component.name)
            existing = self.ingredients.get(key)
            if existing:
                ingredient_id, previous_rank = existing
            else:
                ingredient_id = self.db.execute("INSERT INTO ingredients (name_normalized, name_display) VALUES (?, ?)",
                                                (key, component.name)).lastrowid
                previous_rank = (-1, False)
            if rank > previous_rank:
                self.db.execute("INSERT OR REPLACE INTO ingredient_details VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                (ingredient_id, strength_text if standalone else "", form if standalone else "", *provenance))
                self.ingredients[key] = (ingredient_id, rank)
            if code := values.get("atc_code"):
                codes = self.atc_codes.setdefault(key, set())
                codes.add(code)
                self.db.execute("UPDATE ingredients SET atc_code = ? WHERE id = ?",
                                (code if len(codes) == 1 else None, ingredient_id))
            for name in {key, *(map(drug_key, aliases) if standalone else ())}:
                self.db.execute("INSERT OR IGNORE INTO ingredient_names VALUES (?, ?)", (name, ingredient_id))
                self.alphabet.update(name)
            linked.append((ingredient_id, component.value, component.unit))
        if not brand:
            return
        key = drug_key(brand)
        suspect = SUSPECT_PIPERACILLIN.search(values["composition"]) if source == AZ_SOURCE else None
        brand_id = self.db.execute("""INSERT INTO brands
            (brand_name, brand_normalized, manufacturer, form, strength_text, pack, source, source_file,
             imported_on, verified_by, verified_on, confidence, missing_ingredient_evidence, suspect_strength)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (brand, key, values.get("manufacturer", ""), form, strength_text, values.get("pack", ""), *provenance,
             missing_evidence, suspect[0] if suspect else "")).lastrowid
        self.db.executemany("INSERT INTO brand_ingredients VALUES (?, ?, ?, ?)",
                            ((brand_id, *ingredient) for ingredient in linked))
        for name in {key, *map(drug_key, aliases)}:
            self.db.execute("INSERT INTO brand_names VALUES (?, ?)", (name, brand_id))
            self.alphabet.update(name)


def build_catalog(raw_dir: Path, mapping: Path, output: Path, rejects: Path,
                  include_unverified: bool = False) -> dict:
    sources = yaml.safe_load(mapping.read_text(encoding="utf-8"))["sources"]
    for source, spec in sources.items():
        spec.setdefault("confidence", "unverified")
        if (spec["confidence"] not in CONFIDENCE or "composition" not in spec["columns"]
                or not spec.get("separator", "+").strip() or spec.get("header_row", 1) < 1):
            raise ValueError(f"Invalid import mapping for {source}")

    output.parent.mkdir(parents=True, exist_ok=True)
    rejects.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        with closing(sqlite3.connect(temp)) as db, db:
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
            stats = import_files(raw_dir, sources, rejects, include_unverified, CatalogWriter(db))
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return {**stats, "bytes": output.stat().st_size}


def import_files(raw_dir: Path, sources: dict, rejects: Path, include_unverified: bool,
                 catalog: CatalogWriter) -> dict:
    rows = 0
    rejected = 0
    excluded = 0
    sources_written = {}
    az_audit = az_audit_rows(raw_dir / AZ_AUDIT) if include_unverified else {}
    reviewed = {
        (drug_key(brand), frozenset(map(drug_key, review["listed_ingredients"]))): review["source"]
        for review in sources.get(AZ_SOURCE, {}).get("missing_ingredient_reviews", ())
        for brand in review["brands"]
    }
    with rejects.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(REJECT_COLUMNS)

        def reject(*fields: str) -> None:
            nonlocal rejected
            rejected += 1
            # The review file may be opened in a spreadsheet.
            writer.writerow([f"'{value}" if value.startswith(("=", "+", "-", "@")) else value for value in fields])

        for path in sorted(raw_dir.iterdir()):
            if (not path.is_file() or path.suffix.lower() not in {".csv", ".xlsx"}
                    or path.resolve() == rejects.resolve() or path.name.endswith("rejects.csv")):
                continue
            matched = [(source, spec) for source, spec in sources.items()
                       if any(fnmatch(path.name.casefold(), pattern.casefold()) for pattern in spec["files"])]
            if len(matched) != 1:
                reject("", path.name, "", "", "", "Expected exactly one source mapping")
                continue
            source, spec = matched[0]
            try:
                for number, values, valid_width in mapped_rows(path, spec):
                    confidence = spec["confidence"]
                    if confidence == "unverified" and not include_unverified:
                        excluded += 1
                        continue
                    try:
                        if not valid_width:
                            raise ValueError("Unexpected number of columns")
                        components, aliases = import_row(values, spec)
                    except ValueError as error:
                        reject(source, path.name, str(number), values.get("brand", ""),
                               values.get("composition", ""), str(error))
                        continue
                    missing_evidence = ""
                    if source == AZ_SOURCE and len(components) == 2:
                        brand_key = drug_key(values["brand"])
                        formula = frozenset(drug_key(component.name) for component in components)
                        missing_evidence = reviewed.get((brand_key, formula)) or az_audit.get(
                            (brand_key, values["composition"]), ""
                        )
                    catalog.write(values, components, aliases, source, values.get("source_file") or path.name,
                                  confidence, missing_evidence)
                    rows += 1
                    sources_written[source] = sources_written.get(source, 0) + 1
            except (ValueError, KeyError, OSError, csv.Error, BadZipFile) as error:
                reject(source, path.name, "", "", "", str(error))

    catalog.db.execute("INSERT INTO catalog_metadata VALUES ('alphabet', ?)", ("".join(sorted(catalog.alphabet)),))
    return {"rows": rows, "rejected": rejected, "excluded_unverified": excluded, "sources": sources_written}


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
