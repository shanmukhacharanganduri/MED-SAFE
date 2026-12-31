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

            ingredients = db.execute("""
                SELECT i.name_display FROM ingredient_names n JOIN ingredients i ON i.id = n.ingredient_id
                WHERE n.name_normalized = ? ORDER BY i.id
            """, (key,)).fetchall()
            if len(ingredients) == 1:
                return (ingredients[0]["name_display"],)
            return () if ingredients else None

    def search(self, name: str, limit: int) -> list[SearchResult]:
        if not self.available:
            return []
        key = drug_key(name)
        if not key:
            return []
        results = []
        with closing(self.connect()) as db:
            alphabet = db.execute("SELECT value FROM catalog_metadata WHERE key = 'alphabet'").fetchone()[0]
            fuzzy = None
            for kind in ("brand", "ingredient"):
                table = {"brand": "brand_names", "ingredient": "ingredient_names"}[kind]
                column = {"brand": "brand_id", "ingredient": "ingredient_id"}[kind]
                # Identifiers are chosen from the two internal tables above. User strings are parameters.
                limit_left = limit - len(results)
                prefix = db.execute(f"""
                    SELECT {column} FROM {table} WHERE name_normalized >= ? AND name_normalized < ?
                    GROUP BY {column} ORDER BY MIN(name_normalized), {column} LIMIT ?
                """, (key, key + "\U0010ffff", limit_left)).fetchall()
                used = set()
                for row in prefix:
                    used.add(row[0])
                    results.append(self.result(db, kind, row[0]))
                if len(results) == limit:
                    break
                if fuzzy is None:
                    fuzzy = typo_candidates(key, alphabet)
                for start in range(0, len(fuzzy), 400):
                    batch = fuzzy[start:start + 400]
                    placeholders = ",".join("?" for _ in batch)
                    matches = db.execute(f"""
                        SELECT {column} FROM {table} WHERE name_normalized IN ({placeholders})
                        GROUP BY {column} ORDER BY MIN(name_normalized), {column} LIMIT ?
                    """, (*batch, limit + len(used))).fetchall()
                    for row in matches:
                        if row[0] not in used:
                            used.add(row[0])
                            results.append(self.result(db, kind, row[0]))
                        if len(results) == limit:
                            return results
        return results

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
