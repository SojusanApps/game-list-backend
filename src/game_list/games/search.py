"""Fuzzy game title search.

Trigram similarity is used only in SQL for candidate retrieval (recall), because trigram
scores are biased toward shorter strings: "witchre" scores higher against "witch" than
against "witcher", so no trigram-based ranking can put the intended game first. The
actual ranking happens in Python with Damerau-Levenshtein similarity, which treats the
"re" <-> "er" transposition as a single edit. Ties are broken by the kind of game (a main
game before its DLCs, mods and bundles), then by members count so well-known games win, then
by the shorter title. The pk is always the last key: without it equally good matches came
back in a different order on every request, so pages repeated some games and lost others.
"""

from typing import Any

from django.contrib.postgres.search import TrigramWordSimilarity
from django.db.models import Case, F, IntegerField, QuerySet, Value, When
from rapidfuzz.distance import DamerauLevenshtein

from game_list.games.utils import normalize_title

# How many trigram candidates are fetched from the database for re-ranking.
CANDIDATE_POOL_SIZE = 200
# Word similarity threshold for a row to become a candidate; kept loose on purpose,
# precision comes from the Python re-ranking.
CANDIDATE_MIN_WORD_SIMILARITY = 0.2
# Minimal Damerau-Levenshtein based score for a candidate to appear in the results.
MIN_SCORE = 0.55
# Applied to matches against a fragment of the title, so that a full-title match
# always outranks a partial one ("The Witcher" query: the game "The Witcher" must
# come before "The Witcher 3: Wild Hunt").
PARTIAL_MATCH_PENALTY = 0.95
# Applied to matches found only by rewriting a numeral, so that "Mega Man X" still beats
# "Mega Man 10" for the query "mega man x", while "gta 5" puts "Grand Theft Auto V" above
# partial matches.
NUMERAL_VARIANT_PENALTY = 0.98

# Common abbreviations of game series, expanded before matching. Keys and values are normalized.
SERIES_ALIASES = {
    "ac": "assassin s creed",
    "bg": "baldur s gate",
    "bf": "battlefield",
    "botw": "breath of the wild",
    "cod": "call of duty",
    "cs": "counter strike",
    "ff": "final fantasy",
    "gow": "god of war",
    "gta": "grand theft auto",
    "hl": "half life",
    "kotor": "knights of the old republic",
    "lol": "league of legends",
    "mgs": "metal gear solid",
    "nfs": "need for speed",
    "rdr": "red dead redemption",
    "tes": "the elder scrolls",
    "tlou": "the last of us",
    "totk": "tears of the kingdom",
    "wow": "world of warcraft",
}
ROMAN_NUMERALS = (
    "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii", "xiii", "xiv", "xv", "xvi",
)  # fmt: skip
ARABIC_TO_ROMAN = {str(number): roman for number, roman in enumerate(ROMAN_NUMERALS, start=2)}
NUMERAL_SWAPS = ARABIC_TO_ROMAN | {roman: arabic for arabic, roman in ARABIC_TO_ROMAN.items()}

# IGDB game type ids, see https://api-docs.igdb.com/#game-type
MAIN_GAME_TYPE = 0
# Standalone expansion, remake, remaster, expanded game, port: playable on their own.
STANDALONE_GAME_TYPES = (4, 8, 9, 10, 11)


def query_variants(query: str) -> dict[str, float]:
    """Return the spellings a normalized query should be matched with, each with its score multiplier.

    Expands a series abbreviation ("gta" -> "grand theft auto") and swaps Arabic and Roman numerals ("5" <-> "v").
    """
    words = query.split()
    variants = {query: 1.0}
    expanded = " ".join(SERIES_ALIASES.get(word, word) for word in words)
    variants.setdefault(expanded, 1.0)
    for variant in list(variants):
        # The first word is never a sequel number ("V Rising", "7 Days to Die").
        first, *rest = variant.split()
        swapped = " ".join([first, *(NUMERAL_SWAPS.get(word, word) for word in rest)])
        variants.setdefault(swapped, NUMERAL_VARIANT_PENALTY)
    return variants


def score_title_match(query: str, title: str) -> float:
    """Score how well a normalized query matches a single normalized title, in [0, 1].

    Both arguments must already be normalized with `normalize_title`.
    """
    if not query or not title:
        return 0.0
    if query == title:
        return 1.0
    similarity = DamerauLevenshtein.normalized_similarity
    score = max(
        # Whole-title match with typos.
        similarity(query, title),
        # Word order must not matter: "life half" matches "half life".
        similarity(" ".join(sorted(query.split())), " ".join(sorted(title.split()))),
        # Search-as-you-type: the query is a (possibly misspelled) prefix of the title.
        similarity(query, title[: len(query)]) * PARTIAL_MATCH_PENALTY,
    )
    # Align the query against every window of consecutive title words, so that
    # "the witchre" is scored against "the witcher" instead of the whole
    # "the witcher 3 wild hunt".
    title_words = title.split()
    window_size = len(query.split())
    for start in range(len(title_words) - window_size + 1):
        window = " ".join(title_words[start : start + window_size])
        window_score = max(similarity(query, window), similarity(query, window[: len(query)]))
        score = max(score, window_score * PARTIAL_MATCH_PENALTY)
    return score


def _title_candidates(
    queryset: QuerySet[Any],
    query: str,
    game_field: str,
    *,
    is_original: bool,
) -> list[tuple[Any, ...]]:
    """Return up to `CANDIDATE_POOL_SIZE` rows whose title resembles `query`, as tuples for re-ranking.

    What the user typed may be misspelled, so it is compared loosely with every title. The other variants are
    built from known words, so the stricter indexed lookup is enough for them and keeps the search fast.
    """
    title_field = f"{game_field}search_title"
    if not is_original:
        queryset = queryset.filter(**{f"{title_field}__trigram_word_similar": query})
    return list(
        queryset.alias(word_similarity=TrigramWordSimilarity(query, title_field))
        .annotate(
            type_priority=Case(
                When(**{f"{game_field}game_type__igdb_id": MAIN_GAME_TYPE}, then=Value(0)),
                When(**{f"{game_field}game_type__igdb_id__in": STANDALONE_GAME_TYPES}, then=Value(1)),
                When(**{f"{game_field}game_type__isnull": True}, then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            ),
        )
        .filter(word_similarity__gte=CANDIDATE_MIN_WORD_SIMILARITY)
        # The pool is cut at a fixed size, so a broad query must fill it with main and well-known games first.
        .order_by(
            "-word_similarity",
            "type_priority",
            F(f"{game_field}stats__members_count").desc(nulls_last=True),
            "pk",
        )
        .values_list(
            "pk",
            f"{game_field}title_en",
            f"{game_field}title_pl",
            f"{game_field}stats__members_count",
            "type_priority",
        )[:CANDIDATE_POOL_SIZE],
    )


def ranked_title_match_pks(queryset: QuerySet[Any], value: str, game_field: str = "") -> list[Any]:
    """Return the pks of queryset rows whose game title fuzzy-matches `value`, best match first.

    `game_field` is the lookup prefix from the queryset's model to the `Game` model:
    empty for `Game` querysets, "game__" for `GameList` querysets.
    """
    normalized = normalize_title(value)
    if not normalized:
        return []
    variants = query_variants(normalized)
    candidates = [
        candidate
        for variant in variants
        for candidate in _title_candidates(queryset, variant, game_field, is_original=variant == normalized)
    ]
    # Sort keys, best match first. The sign is flipped where a higher value is better.
    ranked: dict[Any, tuple[float, int, int, int]] = {}
    for pk, title_en, title_pl, members_count, type_priority in candidates:
        titles = [normalize_title(title) for title in (title_en, title_pl) if title]
        score = max(
            (
                score_title_match(variant, title) * multiplier
                for variant, multiplier in variants.items()
                for title in titles
            ),
            default=0.0,
        )
        if score >= MIN_SCORE:
            # Round so that near-identical scores tie and the remaining keys decide.
            sort_key = (-round(score, 2), type_priority, -(members_count or 0), min(map(len, titles)))
            ranked[pk] = min(ranked.get(pk, sort_key), sort_key)
    return sorted(ranked, key=lambda pk: (ranked[pk], pk))


def filter_queryset_by_title(queryset: QuerySet[Any], value: str, game_field: str = "") -> QuerySet[Any]:
    """Filter a queryset by a fuzzy title match and order it best match first.

    `game_field` is the lookup prefix from the queryset's model to the `Game` model:
    empty for `Game` querysets, "game__" for `GameList` querysets.
    """
    ordered_pks = ranked_title_match_pks(queryset, value, game_field)
    if not ordered_pks:
        return queryset.none()
    position = Case(*[When(pk=pk, then=Value(index)) for index, pk in enumerate(ordered_pks)])
    return queryset.filter(pk__in=ordered_pks).order_by(position)
