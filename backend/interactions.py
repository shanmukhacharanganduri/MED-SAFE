import asyncio
import os
import re
import time
import unicodedata
from collections import OrderedDict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import combinations, product

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator

from .drug_catalog import AZ_SOURCE_NOTE, DrugCatalog, SearchResult, brand_formula_key, drug_key
from .excerpts import (
    EXCERPTS_PER_DIRECTION,
    MatchedExcerpt,
    excerpt_signature,
    format_excerpt,
    key_phrases,
    normalized,
    sentence_spans,
)

router = APIRouter()
LABEL_URL = "https://api.fda.gov/drug/label.json"
SOURCE = "FDA drug label (openFDA)"
NO_MENTION = (
    "No interaction found in the FDA label text we checked. "
    "This does not rule out an interaction. Ask your pharmacist or doctor."
)
MISSING_INGREDIENT = "Missing ingredient in the source list. Check the pack."
VERDICT_TEXT = {
    "do_not_combine": "Do not combine. Ask your doctor or pharmacist.",
    "ask_doctor": "Ask your doctor or pharmacist before using together.",
    "none_found": "No known interaction found in FDA label data. This is not a guarantee.",
    "cannot_check": "We couldn't check this combination.",
}
LABEL_LIMIT = 25
SEARCH_LIMIT = 10
LOOKUP_TIMEOUT = 5
OPENFDA_BUDGET = 7.5
CACHE_SECONDS = 24 * 60 * 60
CACHE_SIZE = 512
REQUESTS_PER_MINUTE = 10
MAX_TRACKED_IPS = 4096

CONTRAINDICATED = re.compile(r"\bcontraindicated\b", re.IGNORECASE)
CONTRAINDICATION_NEGATION = re.compile(r"\b(?:not|no\s+longer)\s+\Z", re.IGNORECASE)
COMBINATION = re.compile(r"\s+and\s+|[&,+;/]")
SEARCH_SPECIAL = re.compile(r'([+\-=&|><!(){}\[\]^"~*?:\\/\s])')
CLASS_FIELDS = ("pharm_class_epc", "pharm_class_moa", "pharm_class_cs")
CLASS_TAG = re.compile(r"\s*\[(?:EPC|MoA|CS|Chemical/Ingredient)\]$", re.IGNORECASE)
PARENTHETICAL_INITIALISM = re.compile(r"\(([A-Z][A-Z0-9]{2,7}s?)\)")
GENERIC_CLASS_TAIL = re.compile(r"\s+(?:agents?|drugs?|medications?)$")
JOINED_PREFIX = re.compile(r"\b(non|anti)([a-z]{4,})\b")
SEPARATED_PREFIX = re.compile(r"\b(non|anti) (?=[a-z]{4,}\b)")

# Exact ingredient spellings verified against FDA references and NLEM 2022.
# Provenance is listed in the README. Catalog display names stay as supplied.
FDA_INGREDIENT_ALIASES = {
    "lignocaine": "Lidocaine",
    "adrenaline": "Epinephrine",
    "tenofovir disproxil fumarate": "Tenofovir disoproxil fumarate",
    "glucose": "Dextrose",
    "paracetamol": "Acetaminophen",
    "paracetamol/acetaminophen": "Acetaminophen",
    "sulphamethoxazole": "Sulfamethoxazole",
}
# NLEM 2022 lists this named combination in sections 6.2.2.6 and 6.9.3.2.
NLEM_COMBINATION_ALIASES = {"co trimoxazole": ("Sulphamethoxazole", "Trimethoprim")}

# The bundled catalog is read once when this serverless instance starts.
drug_catalog = DrugCatalog()


def fda_ingredient_name(name: str) -> str:
    return FDA_INGREDIENT_ALIASES.get(drug_key(name), name)


def clean_drug_name(name: str) -> str:
    name = " ".join(
        "".join(char for char in name if unicodedata.category(char) not in {"Cc", "Cf", "Cs"}).split()
    )
    if not 2 <= len(name) <= 60:
        raise ValueError("Each drug name must contain 2 to 60 characters.")
    return name


class CheckRequest(BaseModel):
    drugs: list[str] = Field(min_length=2, max_length=6)

    @field_validator("drugs")
    @classmethod
    def clean_names(cls, names: list[str]) -> list[str]:
        return [clean_drug_name(name) for name in names]


@dataclass(frozen=True)
class Label:
    generic_names: tuple[str, ...]
    brand_names: tuple[str, ...]
    classes: tuple[str, ...]
    interactions: tuple[str, ...]
    set_id: str | None
    substance_names: tuple[str, ...]


@dataclass(frozen=True)
class Lookup:
    labels: tuple[Label, ...]
    fetched_at: datetime
    expires_at: float


@dataclass(frozen=True)
class MentionPatterns:
    names: re.Pattern[str]
    classes: re.Pattern[str] | None
    class_names: dict[str, str]


class OpenFDAUnavailable(Exception):
    pass


# Each warm serverless instance has its own cache, which vanishes on recycle.
cache: OrderedDict[str, Lookup] = OrderedDict()
request_times: OrderedDict[str, deque[float]] = OrderedDict()


def enforce_rate_limit(request: Request) -> None:
    # Use the ASGI client's address after the server's trusted proxy processing.
    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    times = request_times.setdefault(ip, deque())
    while times and times[0] <= now - 60:
        times.popleft()
    if len(times) >= REQUESTS_PER_MINUTE:
        retry_after = max(1, int(times[0] + 60 - now) + 1)
        raise HTTPException(429, "Too many label checks. Try again shortly.", {"Retry-After": str(retry_after)})
    times.append(now)
    request_times.move_to_end(ip)
    if len(request_times) > MAX_TRACKED_IPS:
        request_times.popitem(last=False)


def strings(value: object) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())
    return ()


def parse_label(record: dict, name: str) -> Label | None:
    metadata = record.get("openfda", {})
    generic_names = strings(metadata.get("generic_name"))
    brand_names = strings(metadata.get("brand_name"))
    substance_names = strings(metadata.get("substance_name"))
    substances = {normalized(value) for value in substance_names}
    generics = {normalized(value) for value in generic_names}
    brands = {normalized(value) for value in brand_names}
    # A generic phrase can resolve a single-ingredient salt, but a partial brand
    # or a match only inside a multi-ingredient product does not resolve the name.
    single_ingredient = len(substances) == 1 and any(
        not COMBINATION.search(substance) and (substance == name or substance.startswith(f"{name} "))
        for substance in substances
    )
    if name not in generics | brands and not (single_ingredient and any(
        generic.startswith(f"{name} ") and not COMBINATION.search(generic) for generic in generics
    )):
        return None
    return Label(
        generic_names,
        brand_names,
        tuple(dict.fromkeys(value for field in CLASS_FIELDS for value in strings(metadata.get(field)))),
        strings(record.get("drug_interactions")),
        record.get("set_id"),
        substance_names,
    )


def single_ingredient_labels(name: str, labels: tuple[Label, ...]) -> tuple[Label, ...]:
    key = normalized(name)
    matches = []
    for label in labels:
        substances = {normalized(value) for value in label.substance_names}
        generics = {normalized(value) for value in label.generic_names}
        if len(substances) > 1 or any(COMBINATION.search(value) for value in substances):
            continue
        salt = len(substances) == 1 and any(value.startswith(f"{key} ") or value == key for value in substances)
        if generics and all(
            not COMBINATION.search(generic) and (generic == key or (salt and generic.startswith(f"{key} ")))
            for generic in generics
        ):
            matches.append(label)
    return tuple(matches)


def openfda_client() -> httpx.AsyncClient:
    key = os.getenv("OPENFDA_API_KEY")
    return httpx.AsyncClient(timeout=LOOKUP_TIMEOUT, auth=(key, "") if key else None)


async def fetch_label_records(client: httpx.AsyncClient, search: str) -> list[dict]:
    clock = asyncio.get_running_loop().time
    deadline = clock() + OPENFDA_BUDGET
    last_error = None
    for _ in range(2):
        remaining = deadline - clock()
        if remaining <= 0:
            break
        try:
            response = await asyncio.wait_for(
                client.get(LABEL_URL, params={"search": search, "limit": LABEL_LIMIT}),
                timeout=min(LOOKUP_TIMEOUT, remaining),
            )
            if response.status_code == 404 and response.json().get("error", {}).get("code") == "NOT_FOUND":
                return []
            response.raise_for_status()
            records = response.json()["results"]
            if not isinstance(records, list) or any(
                not isinstance(record, dict) or not isinstance(record.get("openfda", {}), dict) for record in records
            ):
                raise ValueError("Expected an array of openFDA label records")
            return records
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, KeyError, AttributeError, TypeError) as error:
            last_error = error
    raise OpenFDAUnavailable from last_error


async def fetch_labels(client: httpx.AsyncClient, name: str) -> tuple[Label, ...]:
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    search = f'openfda.generic_name:"{escaped}" OR openfda.brand_name.exact:"{escaped}"'
    records = await fetch_label_records(client, search)
    key = normalized(name)
    return tuple(label for record in records if (label := parse_label(record, key)))


@router.get("/drugs/search")
async def search_drugs(request: Request, q: str = Query(min_length=2, max_length=60)) -> dict[str, list[SearchResult]]:
    try:
        name = clean_drug_name(q)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    enforce_rate_limit(request)

    local = drug_catalog.search(name, SEARCH_LIMIT)
    if local:
        return {"results": local}

    fields = {"brand_name": "brand", "generic_name": "ingredient"}
    # Wildcards in the exact fields match the start of a full name and are case-sensitive.
    variants = dict.fromkeys((name, name.lower(), name.upper(), name.title()))
    prefixes = [SEARCH_SPECIAL.sub(lambda match: "\\" + match[0], variant) for variant in variants]
    search = " OR ".join(f"openfda.{field}.exact:{prefix}*" for field in fields for prefix in prefixes)
    try:
        async with openfda_client() as client:
            records = await fetch_label_records(client, search)
    except OpenFDAUnavailable as error:
        raise HTTPException(503, "FDA drug labels are temporarily unavailable. Try again later.") from error

    prefix = normalized(name)
    results: list[SearchResult] = []
    brand_formulas = set()
    shown_names = set()
    for field, result_type in fields.items():
        for record in records:
            metadata = record.get("openfda", {})
            for match in strings(metadata.get(field)):
                key = normalized(match)
                if not key.startswith(prefix) or (result_type == "ingredient" and key in shown_names):
                    continue
                ingredients = list(strings(metadata.get("substance_name")))
                generic_names = strings(metadata.get("generic_name"))
                if not ingredients and len(generic_names) == 1 and not COMBINATION.search(normalized(generic_names[0])):
                    ingredients = list(generic_names)
                if result_type == "brand":
                    formula = brand_formula_key(match, ingredients)
                    if formula in brand_formulas:
                        continue
                    brand_formulas.add(formula)
                shown_names.add(key)
                results.append({
                    "name": match, "type": result_type, "ingredients": ingredients,
                    "strength": "", "form": "", "source": SOURCE, "confidence": "official",
                })
                if len(results) == SEARCH_LIMIT:
                    return {"results": results}
    return {"results": results}


async def lookup(client: httpx.AsyncClient, name: str) -> Lookup:
    key = normalized(name)
    cached = cache.get(key)
    if cached and cached.expires_at > time.monotonic():
        cache.move_to_end(key)
        return cached
    labels = await fetch_labels(client, name)
    result = Lookup(labels, datetime.now(timezone.utc), time.monotonic() + CACHE_SECONDS)
    cache[key] = result
    cache.move_to_end(key)
    if len(cache) > CACHE_SIZE:
        cache.popitem(last=False)
    return result


def compile_mentions(terms: Iterable[str]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(term) for term in sorted(terms, key=lambda term: (-len(term), term)))
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)")


def class_aliases(class_name: str) -> set[str]:
    # Derive forms from the returned class text. There is no drug-to-class lookup table.
    base = PARENTHETICAL_INITIALISM.sub("", class_name).strip()
    phrases = [base]
    if base.count(",") == 1:
        head, modifier = base.split(",")
        phrases.append(f"{modifier.strip()} {head.strip()}")

    aliases = {normalized(class_name)}
    aliases.update(value.lower() for value in PARENTHETICAL_INITIALISM.findall(class_name))
    for phrase in phrases:
        term = normalized(phrase)
        if not term:
            continue
        for form in (term, GENERIC_CLASS_TAIL.sub("", term)):
            aliases.update((form, JOINED_PREFIX.sub(r"\1 \2", form), SEPARATED_PREFIX.sub(r"\1", form)))
        words = JOINED_PREFIX.sub(r"\1 \2", term).split()
        initials = [word[0] for word in words if word not in {"and", "of", "the"}]
        if 3 <= len(initials) <= 8 and all(word.isalpha() for word in words):
            aliases.add("".join(initials))

    aliases.discard("")
    inflections = set()
    for alias in aliases:
        if alias.endswith("s"):
            if len(alias) > 3 and not alias.endswith(("ss", "is", "us")):
                inflections.add(alias[:-1])
        else:
            inflections.add(f"{alias}s")
    return aliases | inflections


def mention_patterns(name: str, labels: tuple[Label, ...]) -> MentionPatterns:
    names = {normalized(name)}
    fda_key = normalized(fda_ingredient_name(name))
    names.add(fda_key)
    names.update(alias for alias, canonical in FDA_INGREDIENT_ALIASES.items() if normalized(canonical) == fda_key)
    classes = {}
    for label in labels:
        names.update(normalized(value) for value in label.generic_names + label.brand_names)
        for value in label.classes:
            class_name = CLASS_TAG.sub("", value).strip()
            for alias in class_aliases(class_name):
                classes.setdefault(alias, class_name)
    names.discard("")
    return MentionPatterns(compile_mentions(names), compile_mentions(classes) if classes else None, classes)


def find_excerpts(name: str, labels: tuple[Label, ...], mentions: MentionPatterns) -> list[MatchedExcerpt]:
    excerpts = []
    seen = set()
    for label in labels:
        label_drug = (label.brand_names or label.generic_names or (name,))[0]
        for section in label.interactions:
            spans = sentence_spans(section)
            for index, (start, end) in enumerate(spans):
                fragment = section[start:end]
                text = fragment.strip()
                if text in seen:
                    continue
                comparison = normalized(text)
                name_match = mentions.names.search(comparison)
                class_match = mentions.classes.search(comparison) if not name_match and mentions.classes else None
                match = name_match or class_match
                if match:
                    seen.add(text)
                    excerpts.append(MatchedExcerpt(
                        text, label_drug, label.set_id, section,
                        spans[max(0, index - 1)][0], spans[min(len(spans) - 1, index + 1)][1],
                        start + len(fragment) - len(fragment.lstrip()), match.start(), match.end(),
                        mentions.class_names[class_match[0]] if class_match else None,
                    ))
    return excerpts


def has_contraindication(text: str) -> bool:
    return any(
        not CONTRAINDICATION_NEGATION.search(text, 0, match.start())
        for match in CONTRAINDICATED.finditer(text)
    )


def select_excerpts(*directions: list[MatchedExcerpt]) -> tuple[list[tuple[MatchedExcerpt, dict]], int]:
    selected = []
    unique = set()
    displayed = set()
    for direction in directions:
        shown = 0
        # Keep verdict-driving evidence visible when it would otherwise be capped.
        for excerpt in sorted(direction, key=lambda candidate: not has_contraindication(candidate.text)):
            signature = excerpt_signature(excerpt.text)
            formatted = format_excerpt(excerpt, displayed)
            if formatted is None:
                continue
            unique.add(signature)
            if shown < EXCERPTS_PER_DIRECTION and signature not in displayed:
                result, signatures = formatted
                selected.append((excerpt, result))
                displayed.update(signatures)
                shown += 1
    return selected, len(unique - displayed)


def lookup_plan(name: str, match: tuple[str, ...] | None) -> tuple[str, ...] | None:
    if match is not None:
        return match
    if components := NLEM_COMBINATION_ALIASES.get(drug_key(name)):
        return components
    parts = unicodedata.normalize("NFKC", name).split("+")
    if len(parts) == 1:
        return None
    try:
        components = [clean_drug_name(part) for part in parts]
    except ValueError:
        return ()
    # Explicit components must each match an ingredient in the FDA response.
    return drug_catalog.generic_components(components)


@router.post("/interactions/check")
async def check_labels(
    body: CheckRequest,
    request: Request,
    response: Response,
    full_label_id: str | None = Query(default=None, alias="fullLabelId", pattern=r"^[a-f0-9]{64}$"),
) -> dict:
    enforce_rate_limit(request)
    names = {}
    for name in body.drugs:
        names.setdefault(drug_key(name), name)
    if len(names) < 2:
        raise HTTPException(422, "Add at least two different medication names.")

    catalog_matches = {name: drug_catalog.resolve_details(name) for name in names.values()}
    plans = {name: lookup_plan(name, match.ingredients) for name, match in catalog_matches.items()}
    lookup_names = {}
    for name, ingredients in plans.items():
        for ingredient in (name,) if ingredients is None else ingredients:
            fda_name = fda_ingredient_name(ingredient)
            lookup_names.setdefault(normalized(fda_name), fda_name)
    async with openfda_client() as client:
        # Each distinct ingredient is fetched once in the same parallel response window.
        fetched = await asyncio.gather(*(lookup(client, name) for name in lookup_names.values()),
                                       return_exceptions=True)
    results = dict(zip(lookup_names, fetched))
    known = {name: [] for name in plans}
    missing = set()
    unknown = {}
    unavailable = set()
    fetch_times = []
    prepared = {}
    for name, ingredients in plans.items():
        if ingredients == () and not catalog_matches[name].incomplete:
            missing.add(name)
            unknown.setdefault(drug_key(name), {"status": "drug_not_found", "name": name})
        for ingredient in (name,) if ingredients is None else ingredients:
            fda_name = fda_ingredient_name(ingredient)
            key = normalized(fda_name)
            result = results[key]
            if isinstance(result, OpenFDAUnavailable):
                unavailable.add(name)
                continue
            if isinstance(result, BaseException):
                raise result
            fetch_times.append(result.fetched_at)
            mapped = ingredients is not None or key != normalized(ingredient)
            labels = single_ingredient_labels(fda_name, result.labels) if mapped else result.labels
            if not labels:
                missing.add(name)
                unknown.setdefault(drug_key(ingredient), {"status": "drug_not_found", "name": ingredient})
                continue
            if (key, mapped) not in prepared:
                prepared[key, mapped] = (key, ingredient, labels, mention_patterns(ingredient, labels))
            known[name].append(prepared[key, mapped])

    pairs = []
    for name_a, name_b in combinations(names.values(), 2):
        excerpts = []
        label_drugs = []
        more_excerpts = 0
        flagged = False
        matching_products = (catalog_matches[name_a], catalog_matches[name_b])
        incomplete = any(match.incomplete for match in matching_products)
        if not incomplete and (name_a in unavailable or name_b in unavailable):
            status, verdict = "data_source_failed", "cannot_check"
        else:
            from_a = []
            from_b = []
            compared = False
            for left, right in product(known[name_a], known[name_b]):
                key_a, ingredient_a, labels_a, pattern_a = left
                key_b, ingredient_b, labels_b, pattern_b = right
                if key_a == key_b:
                    continue
                compared = True
                from_a.extend(find_excerpts(ingredient_a, labels_a, pattern_b))
                from_b.extend(find_excerpts(ingredient_b, labels_b, pattern_a))
            matches = from_a + from_b
            # Verdicts use the original matching sentences, before any truncation or de-duplication.
            flagged = any(has_contraindication(excerpt.text) for excerpt in matches)
            if matches:
                status = "label_mention"
                verdict = "do_not_combine" if flagged else "ask_doctor"
                label_drugs = list(dict.fromkeys(match.label_drug for match in matches))
                selected, more_excerpts = select_excerpts(from_a, from_b)
                for match, excerpt in selected:
                    if full_label_id == excerpt["labelTextId"]:
                        return {"text": match.section}
                    excerpts.append(excerpt)
            elif incomplete:
                status, verdict = "ingredient_list_incomplete", "cannot_check"
            elif name_a in missing or name_b in missing:
                status, verdict = "drug_not_found", "cannot_check"
            elif not compared:
                status, verdict = "same_ingredients", "cannot_check"
            else:
                status, verdict = "not_found_in_labels", "none_found"
        pair = {
            "drugA": name_a,
            "drugB": name_b,
            "status": status,
            "excerpts": excerpts,
            "source": SOURCE,
            "labelDrug": label_drugs,
            "moreExcerptsAvailable": more_excerpts,
            "keyPhrases": key_phrases(excerpts),
            "flagged_contraindicated": flagged,
            "verdict": verdict,
            "verdictText": "Couldn't fully check" if status == "ingredient_list_incomplete" else VERDICT_TEXT[verdict],
        }
        if plans[name_a]:
            pair["ingredientsA"] = list(plans[name_a])
        if plans[name_b]:
            pair["ingredientsB"] = list(plans[name_b])
        if status == "not_found_in_labels":
            pair["message"] = NO_MENTION
        if incomplete:
            pair["missingIngredient"] = True
            pair["message"] = MISSING_INGREDIENT
        elif any(match.az_source for match in matching_products):
            pair["sourceNote"] = AZ_SOURCE_NOTE
        strength_warnings = [
            f"{name}: the source lists {strength}. Verify the strength against the product label."
            for name in (name_a, name_b) for strength in catalog_matches[name].suspect_strengths
        ]
        if strength_warnings:
            pair["strengthWarnings"] = strength_warnings
        pairs.append(pair)
    if full_label_id:
        if unavailable:
            raise HTTPException(503, "FDA drug labels are temporarily unavailable. Try again later.")
        raise HTTPException(404, "This label text is no longer available. Run the check again.")
    payload = {
        "pairs": pairs,
        "unknownDrugs": list(unknown.values()),
        "fetchedAt": min(fetch_times).isoformat() if fetch_times else None,
    }
    if unavailable:
        response.status_code = 503
        payload["detail"] = "FDA drug labels are temporarily unavailable. Try again later."
    return payload
