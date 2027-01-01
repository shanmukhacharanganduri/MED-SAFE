import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import TypedDict

from .excerpts import normalized

DATA_PATH = Path(__file__).with_name("data") / "drugs.sqlite"
CONFIDENCE = {"unverified": 0, "official": 1, "verified": 2}


class SearchResult(TypedDict):
    name: str
    type: str
    ingredients: list[str]
    strength: str
    form: str
    source: str
    confidence: str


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
        """None permits FDA fallback. An empty tuple means conflicting local matches."""
        if not self.available:
            return None
        key = drug_key(name)
        with closing(self.connect()) as db:
            brands = db.execute("""
                SELECT bn.brand_id, i.name_display
                FROM brand_names bn
                JOIN brand_ingredients bi ON bi.brand_id = bn.brand_id
                JOIN ingredients i ON i.id = bi.ingredient_id
                WHERE bn.name_normalized = ? ORDER BY bn.brand_id, bi.rowid
            """, (key,)).fetchall()
            if brands:
                by_product = {}
                for row in brands:
                    by_product.setdefault(row["brand_id"], []).append(row["name_display"])
                formulas = {frozenset(map(drug_key, values)) for values in by_product.values()}
                return tuple(next(iter(by_product.values()))) if len(formulas) == 1 else ()

            return self._ingredient_match(db, key)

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
            return {"name": row["brand_name"], "type": kind, "ingredients": [item[0] for item in ingredients],
                    "strength": row["strength_text"], "form": row["form"], "source": row["source"],
                    "confidence": row["confidence"]}
        row = db.execute("""
            SELECT * FROM ingredients i JOIN ingredient_details d ON d.ingredient_id = i.id WHERE i.id = ?
        """, (row_id,)).fetchone()
        return {"name": row["name_display"], "type": kind, "ingredients": [row["name_display"]],
                "strength": row["strength_text"], "form": row["form"], "source": row["source"],
                "confidence": row["confidence"]}
