import hashlib
import re
import unicodedata
from dataclasses import dataclass

EXCERPT_LIMIT = 400
EXCERPTS_PER_DIRECTION = 2
KEY_PHRASES = (
    "increase the risk of bleeding",
    "avoid",
    "do not use",
    "not recommended",
    "monitor",
    "dose adjustment",
    "fatal",
    "life-threatening",
)
DASHES = "-‐‑‒–—"
DASH_TRANSLATION = str.maketrans({dash: " " for dash in DASHES})
SENTENCE_BREAK = re.compile(r"(?<!\b[a-zA-Z]\.[a-zA-Z]\.)(?<=[.!?])\s+|\r?\n[ \t]*\r?\n")
TABLE_CELLS = re.compile(r"[,;|\t\n]| {3,}")
TABLE_HEADING = re.compile(r"\bTable\s+\d+\b|<(?:table|tr|td)\b", re.IGNORECASE)
SENTENCE_END = re.compile(r"""[.!?]["'’”)\]]*$""")
SIGNATURE_TOKENS = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+|[<>+=%−]")


@dataclass(frozen=True)
class MatchedExcerpt:
    text: str
    label_drug: str
    label_set_id: str | None
    section: str
    context_start: int
    context_end: int
    sentence_start: int
    match_start: int
    match_end: int
    matched_class: str | None


def normalized(text: str) -> str:
    return " ".join(text.casefold().translate(DASH_TRANSLATION).split())


KEY_PHRASE_PATTERNS = {
    phrase: re.compile(rf"(?<!\w){re.escape(normalized(phrase))}(?!\w)") for phrase in KEY_PHRASES
}


def sentence_spans(section: str) -> list[tuple[int, int]]:
    spans = []
    start = 0
    for boundary in SENTENCE_BREAK.finditer(section):
        spans.append((start, boundary.start()))
        start = boundary.end()
    spans.append((start, len(section)))
    return spans


def original_match_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Map case-folded, whitespace-normalized indices to the verbatim quote."""
    positions = []
    separator = None
    for index, char in enumerate(text):
        for folded in char.casefold():
            if folded.isspace() or folded in DASHES:
                if positions and separator is None:
                    separator = index
                continue
            if separator is not None:
                positions.append(separator)
                separator = None
            positions.append(index)
            if len(positions) >= end:
                return positions[start], positions[end - 1] + 1
    raise ValueError("Label match falls outside the original sentence")


def looks_like_table(text: str, match_start: int) -> bool:
    around_match = text[max(0, match_start - 200):match_start + 200]
    cells = TABLE_CELLS.split(around_match)
    short_cells = sum(1 <= len(cell.split()) <= 4 for cell in cells)
    return short_cells >= 6 or (len(text) > EXCERPT_LIMIT and bool(TABLE_HEADING.search(text)))


def display_sentence(text: str, match_start: int = 0) -> bool:
    return (len(text) <= EXCERPT_LIMIT and bool(SENTENCE_END.search(text))
            and not looks_like_table(text, match_start))


def format_excerpt(excerpt: MatchedExcerpt, displayed: set[tuple[str, ...]]) -> tuple[dict, set[tuple[str, ...]]] | None:
    local_start, local_end = original_match_span(excerpt.text, excerpt.match_start, excerpt.match_end)
    if not display_sentence(excerpt.text, local_start):
        return None
    start = excerpt.sentence_start
    end = start + len(excerpt.text)
    signatures = {excerpt_signature(excerpt.text)}
    before = excerpt.section[excerpt.context_start:start].lstrip()
    after = excerpt.section[end:excerpt.context_end].rstrip()
    candidate_start = start - len(before)
    candidate_end = end + len(after)
    before, after = before.rstrip(), after.lstrip()
    if before and display_sentence(before):
        signature = excerpt_signature(before)
        if signature not in displayed | signatures and end - candidate_start <= EXCERPT_LIMIT:
            start = candidate_start
            signatures.add(signature)
    if after and display_sentence(after):
        signature = excerpt_signature(after)
        if signature not in displayed | signatures and candidate_end - start <= EXCERPT_LIMIT:
            end = candidate_end
            signatures.add(signature)
    result = {
        "text": excerpt.section[start:end],
        "matchStart": excerpt.sentence_start + local_start - start,
        "matchEnd": excerpt.sentence_start + local_end - start,
        "clippedStart": False,
        "clippedEnd": False,
        "fromTable": False,
        "labelDrug": excerpt.label_drug,
        "labelSetId": excerpt.label_set_id,
        "labelTextId": hashlib.sha256(excerpt.section.encode()).hexdigest(),
        "matchType": "class" if excerpt.matched_class else "name",
    }
    if excerpt.matched_class:
        result["matchedClass"] = excerpt.matched_class
    return result, signatures


def excerpt_signature(text: str) -> tuple[str, ...]:
    # Treat typography and optional articles as editorial differences. Keep
    # numbers, word order and negation so contrasting label language stays visible.
    words = SIGNATURE_TOKENS.findall(normalized(unicodedata.normalize("NFKC", text)))
    return tuple(word for word in words if word not in {"a", "an", "the"})


def key_phrases(excerpts: list[dict]) -> list[str]:
    texts = [normalized(excerpt["text"]) for excerpt in excerpts]
    return [phrase for phrase, pattern in KEY_PHRASE_PATTERNS.items() if any(
        pattern.search(text) for text in texts
    )]
