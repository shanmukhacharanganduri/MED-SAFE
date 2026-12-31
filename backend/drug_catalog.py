import json
import unicodedata
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
from typing import NotRequired, TypedDict

from .excerpts import normalized

DATA_PATH = Path(__file__).with_name("data") / "drugs.json"
DATA_LIMIT = 20_000_000
CONFIDENCE = {"unverified": 0, "verified": 1, "official": 2}


class DrugRow(TypedDict):
    brand: str
    ingredients: list[str]
    strength: str
    form: str
    source: str
    confidence: str
    imported_on: str
    aliases: NotRequired[list[str]]


class SearchResult(TypedDict):
    name: str
    type: str
    ingredients: list[str]
    strength: str
    source: str
    confidence: str


def drug_key(value: str) -> str:
    return normalized(unicodedata.normalize("NFKC", value))


class NameIndex:
    def __init__(self, names: dict):
        self.names = names
        self.sorted_keys = sorted(names)
        self.alphabet = sorted({char for name in names for char in name})
        self.max_length = max(map(len, names), default=0)

    def matches(self, query: str):
        start = bisect_left(self.sorted_keys, query)
        prefix_matches = set()
        for index in range(start, len(self.sorted_keys)):
            key = self.sorted_keys[index]
            if not key.startswith(query):
                break
            prefix_matches.add(key)
            yield key

        if not 4 <= len(query) <= self.max_length + 1:
            return
        # One typo, including adjacent transpositions. Generate candidates from
        # the query instead of scanning the entire catalog on each keystroke.
        candidates = set()
        for index in range(len(query) + 1):
            before, after = query[:index], query[index:]
            if after:
                candidates.add(before + after[1:])
            if len(after) >= 2:
                candidates.add(before + after[1] + after[0] + after[2:])
            for char in self.alphabet:
                candidates.add(before + char + after)
                if after:
                    candidates.add(before + char + after[1:])
        yield from sorted((candidates - prefix_matches) & self.names.keys())


class DrugCatalog:
    def __init__(self, rows: list[DrugRow]):
        self.rows = rows
        self.brands = defaultdict(list)
        self.ingredients = defaultdict(dict)
        self.ingredient_results = {}
        for row in rows:
            aliases = row.get("aliases", [])
            if row["brand"]:
                for name in {row["brand"], *aliases}:
                    self.brands[drug_key(name)].append(row)
            elif len(row["ingredients"]) == 1:
                ingredient = row["ingredients"][0]
                for alias in aliases:
                    self.ingredients[drug_key(alias)][drug_key(ingredient)] = ingredient
            for ingredient in row["ingredients"]:
                key = drug_key(ingredient)
                self.ingredients[key].setdefault(key, ingredient)
                previous = self.ingredient_results.get(key)
                if previous is None or CONFIDENCE[row["confidence"]] > CONFIDENCE[previous["confidence"]]:
                    self.ingredient_results[key] = {
                        "name": ingredient, "type": "ingredient", "ingredients": [ingredient],
                        "strength": "", "source": row["source"], "confidence": row["confidence"],
                    }
        self.brand_index = NameIndex(self.brands)
        self.ingredient_index = NameIndex(self.ingredients)

    @classmethod
    def load(cls, path: Path = DATA_PATH):
        if path.stat().st_size >= DATA_LIMIT:
            raise ValueError("The drug lookup must be under 20 MB.")
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def resolve(self, name: str) -> tuple[str, ...] | None:
        """None permits FDA fallback. An empty tuple means conflicting local matches."""
        key = drug_key(name)
        if key in self.brands:
            formulas = {
                frozenset(map(drug_key, row["ingredients"])): tuple(row["ingredients"])
                for row in self.brands[key]
            }
            return next(iter(formulas.values())) if len(formulas) == 1 else ()
        if key in self.ingredients:
            matches = self.ingredients[key]
            return tuple(matches.values()) if len(matches) == 1 else ()
        return None

    def search(self, name: str, limit: int) -> list[SearchResult]:
        key = drug_key(name)
        results = []
        seen = set()
        for match in self.brand_index.matches(key):
            for row in sorted(self.brands[match], key=lambda entry: -CONFIDENCE[entry["confidence"]]):
                signature = (drug_key(row["brand"]), frozenset(map(drug_key, row["ingredients"])),
                             drug_key(row["strength"]))
                if signature in seen:
                    continue
                seen.add(signature)
                results.append({
                    "name": row["brand"], "type": "brand", "ingredients": row["ingredients"],
                    "strength": row["strength"], "source": row["source"], "confidence": row["confidence"],
                })
                if len(results) == limit:
                    return results
        seen.clear()
        for match in self.ingredient_index.matches(key):
            for ingredient in self.ingredients[match]:
                if ingredient in seen:
                    continue
                seen.add(ingredient)
                results.append(self.ingredient_results[ingredient])
                if len(results) == limit:
                    return results
        return results
