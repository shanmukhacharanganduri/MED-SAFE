import sqlite3
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict

from .excerpts import normalized

DATA_PATH = Path(__file__).with_name("data") / "drugs.sqlite"
CONFIDENCE = {"unverified": 0, "official": 1, "verified": 2}
AZ_SOURCE = "A-Z Medicines dataset"
AZ_SOURCE_NOTE = "Source may omit ingredients. Check the pack."


class SearchResult(TypedDict):
    name: str
    type: str
    ingredients: list[str]
    strength: str
    form: str
    source: str
    confidence: str
    ingredientListIncomplete: NotRequired[bool]
    suspectStrength: NotRequired[str]
    sourceNote: NotRequired[str]


@dataclass(frozen=True)
class CatalogMatch:
    ingredients: tuple[str, ...] | None
    incomplete: bool = False
    suspect_strengths: tuple[str, ...] = ()
    az_source: bool = False


def incomplete_row(row: sqlite3.Row) -> bool:
    return "missing_ingredient_evidence" in row.keys() and bool(row["missing_ingredient_evidence"])


def drug_key(value: str) -> str:
    return normalized(unicodedata.normalize("NFKC", value))


def brand_formula_key(name: str, ingredients: list[str]) -> tuple[str, frozenset[str]]:
    return drug_key(name), frozenset(map(drug_key, ingredients))


def typo_candidates(query: str, alphabet: str) -> list[str]:
    if len(query) < 4:
        return []
    values = set()
    for index in range(len(query) + 1):
        before, after = query[:index], query[index:]
        if after:
            values.add(before + after[1:])
        if len(after) >= 2:
            values.add(before + after[1] + after[0] + after[2:])
        for char in alphabet:
            values.add(before + char + after)
            if after:
                values.add(before + char + after[1:])
    return sorted(values - {query})


class DrugCatalog:
    def __init__(self, path: Path = DATA_PATH):
        self.path = path.resolve()
        self.available = self.path.is_file()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def resolve(self, name: str) -> tuple[str, ...] | None:
        """None permits FDA fallback. An empty tuple means an unusable local match."""
        return self.resolve_details(name).ingredients

    def resolve_details(self, name: str) -> CatalogMatch:
        if not self.available:
            return CatalogMatch(None)
        key = drug_key(name)
        with closing(self.connect()) as db:
            brands = db.execute("""
                SELECT b.*, i.name_display
                FROM brand_names bn
                JOIN brands b ON b.id = bn.brand_id
                JOIN brand_ingredients bi ON bi.brand_id = bn.brand_id
                JOIN ingredients i ON i.id = bi.ingredient_id
                WHERE bn.name_normalized = ? ORDER BY bn.brand_id, bi.rowid
            """, (key,)).fetchall()
            if brands:
                warnings = tuple(dict.fromkeys(row["suspect_strength"] for row in brands
                                               if "suspect_strength" in row.keys() and row["suspect_strength"]))
                incomplete = any(incomplete_row(row) for row in brands)
                by_product = {}
                for row in brands:
                    by_product.setdefault(row["id"], []).append(row["name_display"])
                formulas = {frozenset(map(drug_key, values)) for values in by_product.values()}
                ingredients = ()
                if len(formulas) == 1 or incomplete:
                    # If flagged records disagree, only ingredients common to every formula are known.
                    shared = frozenset.intersection(*formulas)
                    ingredients = tuple(item for item in next(iter(by_product.values())) if drug_key(item) in shared)
                return CatalogMatch(ingredients, incomplete=incomplete, suspect_strengths=warnings,
                                    az_source=any(row["source"] == AZ_SOURCE for row in brands))

            return CatalogMatch(self._ingredient_match(db, key))

    @staticmethod
    def _ingredient_match(db: sqlite3.Connection, key: str) -> tuple[str, ...] | None:
        ingredients = db.execute("""
            SELECT i.name_display FROM ingredient_names n JOIN ingredients i ON i.id = n.ingredient_id
            WHERE n.name_normalized = ? ORDER BY i.id
        """, (key,)).fetchall()
        if len(ingredients) == 1:
            return (ingredients[0]["name_display"],)
        return () if ingredients else None

    def generic_components(self, names: list[str]) -> tuple[str, ...]:
        """Resolve exact ingredient aliases. Unlisted names still need FDA verification."""
        if not self.available:
            return tuple(names)
        components = []
        with closing(self.connect()) as db:
            for name in names:
                match = self._ingredient_match(db, drug_key(name))
                if match == ():
                    return ()
                components.extend(match or (name,))
        return tuple(dict.fromkeys(components))

    def search(self, name: str, limit: int) -> list[SearchResult]:
        if not self.available:
            return []
        key = drug_key(name)
        if not key or limit <= 0:
            return []
        results = []
        with closing(self.connect()) as db:
            alphabet = db.execute("SELECT value FROM catalog_metadata WHERE key = 'alphabet'").fetchone()[0]
            for kind in ("brand", "ingredient"):
                used_ids = set()
                used_formulas = set()
                for row in self._matching_ids(db, kind, key, alphabet):
                    if row[0] in used_ids:
                        continue
                    used_ids.add(row[0])
                    result = self.result(db, kind, row[0])
                    if kind == "brand":
                        formula = brand_formula_key(result["name"], result["ingredients"])
                        if formula in used_formulas:
                            continue
                        used_formulas.add(formula)
                    results.append(result)
                    if len(results) == limit:
                        return results
        return results

    @staticmethod
    def _matching_ids(db: sqlite3.Connection, kind: str, key: str, alphabet: str):
        table, column = ("brand_names", "brand_id") if kind == "brand" else ("ingredient_names", "ingredient_id")
        # Limit the final results after collapsing identical formulas, not the source rows.
        yield from db.execute(f"""
            SELECT {column} FROM {table} WHERE name_normalized >= ? AND name_normalized < ?
            GROUP BY {column} ORDER BY MIN(name_normalized), {column}
        """, (key, key + "\U0010ffff"))
        fuzzy = typo_candidates(key, alphabet)
        for start in range(0, len(fuzzy), 400):
            batch = fuzzy[start:start + 400]
            placeholders = ",".join("?" for _ in batch)
            yield from db.execute(f"""
                SELECT {column} FROM {table} WHERE name_normalized IN ({placeholders})
                GROUP BY {column} ORDER BY MIN(name_normalized), {column}
            """, batch)

    @staticmethod
    def result(db: sqlite3.Connection, kind: str, row_id: int) -> SearchResult:
        if kind == "brand":
            row = db.execute("SELECT * FROM brands WHERE id = ?", (row_id,)).fetchone()
            ingredients = db.execute("""
                SELECT i.name_display FROM brand_ingredients bi JOIN ingredients i ON i.id = bi.ingredient_id
                WHERE bi.brand_id = ? ORDER BY bi.rowid
            """, (row_id,)).fetchall()
            result: SearchResult = {
                "name": row["brand_name"], "type": kind, "ingredients": [item[0] for item in ingredients],
                "strength": row["strength_text"], "form": row["form"], "source": row["source"],
                "confidence": row["confidence"],
            }
            if incomplete_row(row):
                result["ingredientListIncomplete"] = True
            elif row["source"] == AZ_SOURCE:
                result["sourceNote"] = AZ_SOURCE_NOTE
            if "suspect_strength" in row.keys() and row["suspect_strength"]:
                result["suspectStrength"] = row["suspect_strength"]
            return result
        row = db.execute("""
            SELECT * FROM ingredients i JOIN ingredient_details d ON d.ingredient_id = i.id WHERE i.id = ?
        """, (row_id,)).fetchone()
        return {"name": row["name_display"], "type": kind, "ingredients": [row["name_display"]],
                "strength": row["strength_text"], "form": row["form"], "source": row["source"],
                "confidence": row["confidence"]}
