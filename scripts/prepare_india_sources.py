"""Extract only the supplied A-Z CSV and two inspected government PDF layouts."""

import argparse
import csv
import io
import json
import re
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

import pdfplumber

from scripts.import_drugs import RAW_DIR, text

ARCHIVE_MEMBER = "A_Z_medicines_dataset_of_India.csv"
ARCHIVE_COLUMNS = ("name", "short_composition1", "short_composition2")
NPPA_COLUMNS = (68, 103, 225, 307, 387, 540, 617)
NPPA_HEADERS = {"S.No.", "Company", "Drug", "Strength", "Brand", "Pack"}
NLEM_NUMBER = re.compile(r"\d+(?:\.\d+)+")


def archive_rows(path: Path):
    # Select one known member and never unpack arbitrary archive paths.
    with ZipFile(path) as zipped, zipped.open(ARCHIVE_MEMBER) as member:
        with io.TextIOWrapper(member, encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            if not set(ARCHIVE_COLUMNS) <= set(reader.fieldnames or ()):
                raise ValueError("The A-Z archive is missing a name or composition column")
            for row in reader:
                if None in row or any(row[column] is None for column in ARCHIVE_COLUMNS):
                    raise ValueError(f"Unexpected row width in the A-Z archive at line {reader.line_num}")
                yield tuple(row[column] for column in ARCHIVE_COLUMNS)


def nppa_rows(path: Path):
    previous = 0
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            words = page.extract_words()
            if not NPPA_HEADERS <= {word["text"] for word in words if word["top"] < 115}:
                raise ValueError(f"NPPA page {page.page_number}: unrecognized columns")
            # The notice has a fixed column grid. Its border strokes are sometimes
            # doubled, so collapse neighboring lines before assigning words to rows.
            boundaries = []
            for y in sorted(edge["top"] for edge in page.edges if edge["orientation"] == "h"
                            and edge["x0"] <= 70 and edge["x1"] >= 101):
                if not boundaries or y - boundaries[-1] > 1.5:
                    boundaries.append(y)
            cells = defaultdict(list)
            for word in words:
                row = bisect_right(boundaries, (word["top"] + word["bottom"]) / 2) - 1
                col = bisect_right(NPPA_COLUMNS, (word["x0"] + word["x1"]) / 2) - 1
                if 0 <= row < len(boundaries) - 1 and col in (0, 2, 4):
                    cells[row, col].append(word["text"])
            for row in range(len(boundaries) - 1):
                serial = " ".join(cells[row, 0])
                if not serial.isdecimal():
                    continue
                if int(serial) != previous + 1:
                    raise ValueError(f"NPPA page {page.page_number}: unexpected gap or repeated serial at {serial}")
                previous = int(serial)
                drug, brand = (text(" ".join(cells[row, col])) for col in (2, 4))
                yield brand, drug, path.name, serial, page.page_number


def nlem_rows(path: Path):
    english = False
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            if not english:
                page_text = page.extract_text() or ""
                english = "National List of Essential Medicines (NLEM) 2022" in page_text
                if not english:
                    continue
            for table in page.extract_tables():
                for row in table:
                    if len(row) == 4 and NLEM_NUMBER.fullmatch(text(row[0])) and text(row[1]):
                        yield (text(row[1]), path.name, text(row[0]), page.page_number)
    if not english:
        raise ValueError("NLEM English schedule was not found")


def write_extract(path: Path, headers: tuple[str, ...], rows) -> int:
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        intermediate = Path(stream.name)
    try:
        count = 0
        with intermediate.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(headers)
            for row in rows:
                writer.writerow(row)
                count += 1
        if not count:
            raise ValueError(f"No data rows found for {path.name}")
        intermediate.replace(path)
        return count
    finally:
        intermediate.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--archive", default="archive (4).zip")
    parser.add_argument("--nppa", default="revised-mrp-information-18-11-2026.pdf")
    parser.add_argument("--nlem", default="nlem-2022pdf-0cd1d2b28855bf30128875ab19fc5304.pdf")
    args = parser.parse_args()
    counts = {}
    for given in (args.archive, args.nppa, args.nlem):
        if Path(given).name != given:
            parser.error("Use filenames inside the raw directory")
    if (archive := args.raw_dir / args.archive).is_file():
        counts[ARCHIVE_MEMBER] = write_extract(args.raw_dir / ARCHIVE_MEMBER, ARCHIVE_COLUMNS, archive_rows(archive))
    if (nppa := args.raw_dir / args.nppa).is_file():
        counts["nppa-reviewed-layout.csv"] = write_extract(args.raw_dir / "nppa-reviewed-layout.csv",
            ("Brand", "Composition", "Source file", "Serial", "Page"),
            nppa_rows(nppa))
    if (nlem := args.raw_dir / args.nlem).is_file():
        counts["nlem-2022-layout.csv"] = write_extract(args.raw_dir / "nlem-2022-layout.csv",
            ("Ingredient", "Source file", "Section", "Page"), nlem_rows(nlem))
    if not counts:
        parser.error("No matching supplied documents found in the raw directory")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
