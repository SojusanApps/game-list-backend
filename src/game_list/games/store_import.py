"""Matching of store library entries (from the browser extension) against games and Store Mappings."""

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q, Value
from django.db.models.functions import Concat
from django.utils import timezone

from game_list.game_list.metrics import Metrics
from game_list.games.models import (
    ExternalGame,
    Game,
    GameList,
    GameListStatus,
    GameMedia,
    StoreMapping,
    StorePlatform,
)
from game_list.games.search import MAIN_GAME_TYPE, STANDALONE_GAME_TYPES
from game_list.games.stats import refresh_game_stats
from game_list.games.utils import normalize_title, title_key

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from game_list.users.models import User

# The single place that ties a store to the IGDB `ExternalGameSource` names it may appear under.
IGDB_SOURCE_NAMES: dict[str, tuple[str, ...]] = {
    StorePlatform.STEAM: ("Steam",),
    StorePlatform.GOG: ("GOG",),
    StorePlatform.EPIC: ("Epic Games", "Epic Games Store"),
    StorePlatform.PLAYSTATION: ("Playstation Store US", "PlayStation Store US", "PlayStation Store"),
    StorePlatform.NINTENDO: ("Nintendo eShop",),
}

# The `GameMedia` (English name) a game owned on the store is recorded under in `GameList.owned_on`.
GAME_MEDIA_NAMES: dict[str, str] = {
    StorePlatform.STEAM: "Steam",
    StorePlatform.GOG: "GOG",
    StorePlatform.EPIC: "Epic Games Store",
    StorePlatform.PLAYSTATION: "PlayStation Store",
    StorePlatform.NINTENDO: "Nintendo eShop",
}

StoreKey = tuple[str, str]


@dataclass(frozen=True)
class StoreEntry:
    """One game of a store library, as sent by the browser extension."""

    platform: str
    store_id: str
    title: str
    wishlisted: bool

    @property
    def key(self) -> StoreKey:
        """The (platform, store id) pair identifying the game on its store."""
        return (self.platform, self.store_id)


def _igdb_matches(keys: set[StoreKey]) -> dict[StoreKey, set[int]]:
    """Games linked to each key through IGDB's external games."""
    matches: dict[StoreKey, set[int]] = defaultdict(set)
    for platform in {platform for platform, _ in keys}:
        ids = {store_id for key_platform, store_id in keys if key_platform == platform}
        rows = ExternalGame.objects.filter(
            external_game_source__name_en__in=IGDB_SOURCE_NAMES[platform],
            external_id__in=ids,
            games__isnull=False,
        ).values_list("external_id", "games__id")
        for external_id, game_id in rows:
            matches[(platform, external_id)].add(game_id)
    return matches


def _mapping_matches(keys: set[StoreKey], user: User, *, accepted: bool) -> dict[StoreKey, set[int]]:
    """Games linked to each key by accepted Store Mappings, or by the user's own pending ones."""
    condition = Q()
    for platform, store_id in keys:
        condition |= Q(platform=platform, store_id=store_id)
    if accepted:
        scope = Q(status=StoreMapping.Status.ACCEPTED)
    else:
        scope = Q(status=StoreMapping.Status.PENDING, submitted_by=user)
    matches: dict[StoreKey, set[int]] = defaultdict(set)
    if not keys:
        return matches
    for platform, store_id, game_id in StoreMapping.objects.filter(condition, scope, not_a_game=False).values_list(
        "platform",
        "store_id",
        "game_id",
    ):
        matches[(platform, store_id)].add(game_id)
    return matches


def _not_a_game_keys(keys: set[StoreKey], user: User) -> set[StoreKey]:
    """Keys marked as not a game by an accepted Store Mapping, or by the user's own pending one."""
    if not keys:
        return set()
    condition = Q()
    for platform, store_id in keys:
        condition |= Q(platform=platform, store_id=store_id)
    scope = Q(status=StoreMapping.Status.ACCEPTED) | Q(status=StoreMapping.Status.PENDING, submitted_by=user)
    return set(
        StoreMapping.objects.filter(condition, scope, not_a_game=True).values_list("platform", "store_id"),
    )


def resolve_games(keys: Iterable[StoreKey], user: User) -> dict[StoreKey, int]:
    """Map each store key to exactly one game id; keys with no match or an ambiguous one are left out.

    Resolution order is accepted Store Mappings, then the user's own pending mappings, then IGDB external games, so
    that a mapping can correct what IGDB says. The first source that knows the key decides: if it points at several
    games, the key is ambiguous and left unmatched.
    """
    pending = set(keys)
    resolved: dict[StoreKey, int] = {}
    lookups: tuple[Callable[[set[StoreKey]], dict[StoreKey, set[int]]], ...] = (
        lambda remaining: _mapping_matches(remaining, user, accepted=True),
        lambda remaining: _mapping_matches(remaining, user, accepted=False),
        _igdb_matches,
    )
    for lookup in lookups:
        if not pending:
            break
        for key, game_ids in lookup(pending).items():
            if len(game_ids) == 1:
                resolved[key] = next(iter(game_ids))
            pending.discard(key)
    return resolved


def game_media_ids() -> dict[str, int]:
    """The `GameMedia` id of each store, for the stores whose media row exists."""
    by_name = dict(GameMedia.objects.filter(name_en__in=GAME_MEDIA_NAMES.values()).values_list("name_en", "id"))
    return {platform: by_name[name] for platform, name in GAME_MEDIA_NAMES.items() if name in by_name}


@dataclass
class ImportOutcome:
    """The result of auto-importing the matched entries of one store sync."""

    imported: list[tuple[StoreEntry, int]]
    already_added: list[tuple[StoreEntry, int]]
    unmatched: list[StoreEntry]
    skipped: list[StoreEntry]


def suggest_games(titles: Iterable[str]) -> dict[str, list[Game]]:
    """The catalogue games that carry exactly the given store title, for the titles that have any.

    Only games playable on their own count, so a mod or a DLC named like its game does not make the title ambiguous.
    Several games under one title are all returned (the oldest first): it is up to the user which one it is.
    """
    wanted: dict[str, list[str]] = defaultdict(list)
    for title in set(titles):
        if normalized := normalize_title(title):
            wanted[normalized].append(title)
    if not wanted:
        return {}

    # The concatenation keeps the trigram index on `search_title` out of the query: looking up many exact titles
    # through it takes seconds, while reading the whole table once takes about 0.1 s.
    candidates = (
        Game.objects.annotate(exact_title=Concat("search_title", Value("")))
        .filter(
            Q(game_type__isnull=True) | Q(game_type__igdb_id__in=(MAIN_GAME_TYPE, *STANDALONE_GAME_TYPES)),
            exact_title__in=list(wanted),
        )
        .order_by("release_date", "pk")
    )
    suggestions: dict[str, list[Game]] = defaultdict(list)
    for game in candidates:
        game_keys = {title_key(title) for title in (game.title_en, game.title_pl) if title}
        for title in wanted[game.search_title]:
            if title_key(title) in game_keys:
                suggestions[title].append(game)
    return dict(suggestions)


def _add_to_list(owned_on: dict[int, set[int]], user: User) -> set[int]:
    """Put the games on the user's list and append the given `GameMedia` ids to their `owned_on`.

    `owned_on` has a key for every game, also when there is no media to record. A game new to the list is added as
    plan-to-play and unscored; for one already on it nothing but `owned_on` is touched. Returns the ids of the games
    that were new.
    """
    already_listed = set(GameList.objects.filter(user=user, game_id__in=owned_on).values_list("game_id", flat=True))
    new_ids = owned_on.keys() - already_listed
    # Bulk writes send no signals, so what the `GameList` signals do is done here, once for all games.
    GameList.objects.bulk_create(
        [GameList(user=user, game_id=game_id, status=GameListStatus.PLAN_TO_PLAY) for game_id in new_ids],
        # The same game may have been added in another tab in the meantime.
        ignore_conflicts=True,
    )
    owned_on_model = GameList.owned_on.through
    owned_on_model.objects.bulk_create(
        [
            owned_on_model(gamelist_id=pk, gamemedia_id=media_id)
            for pk, game_id in GameList.objects.filter(user=user, game_id__in=owned_on).values_list("pk", "game_id")
            for media_id in owned_on[game_id]
        ],
        ignore_conflicts=True,
    )
    if new_ids:
        refresh_game_stats(new_ids)
        Metrics.game_lists_entries_created_total.inc(len(new_ids))
    return new_ids


def _owned_on(matches: Iterable[tuple[StoreEntry, int]]) -> dict[int, set[int]]:
    """The `GameMedia` ids to record per matched game; none for a game that is only wishlisted."""
    media = game_media_ids()
    owned_on: dict[int, set[int]] = {}
    for entry, game_id in matches:
        media_ids = owned_on.setdefault(game_id, set())
        if not entry.wishlisted and entry.platform in media:
            media_ids.add(media[entry.platform])
    return owned_on


def import_entries(entries: list[StoreEntry], user: User) -> ImportOutcome:
    """Add matched entries to the user's game list and report what happened to every entry.

    New games are added as plan-to-play and unscored, with `owned_on` set to the store only when the user owns the
    game. For a game already on the list only the store is appended to `owned_on`; nothing else is touched.
    """
    keys = {entry.key for entry in entries}
    not_a_game = _not_a_game_keys(keys, user)
    resolved = resolve_games(keys - not_a_game, user)
    new_ids = _add_to_list(
        _owned_on((entry, resolved[entry.key]) for entry in entries if entry.key in resolved),
        user,
    )

    outcome = ImportOutcome(imported=[], already_added=[], unmatched=[], skipped=[])
    for entry in entries:
        game_id = resolved.get(entry.key)
        if entry.key in not_a_game:
            outcome.skipped.append(entry)
        elif game_id is None:
            outcome.unmatched.append(entry)
        else:
            (outcome.imported if game_id in new_ids else outcome.already_added).append((entry, game_id))
    return outcome


@dataclass(frozen=True)
class StoreLink:
    """A store entry the user matched by hand to a game."""

    entry: StoreEntry
    game: Game


@dataclass(frozen=True)
class LinkOutcome:
    """How many games a set of hand-made matches put on the list, and how many were there already."""

    added: int
    already_added: int


def link_games(links: list[StoreLink], user: User) -> LinkOutcome:
    """Apply the matches the user made by hand, the same way `import_entries` applies the automatic ones.

    Every pick is also recorded as a pending Store Mapping. Applying the same matches again changes nothing.
    """
    owned_on = _owned_on((link.entry, link.game.pk) for link in links)
    new_ids = _add_to_list(owned_on, user)
    submit_pending_mappings(user, [StorePick(link.entry.key, link.entry.title, link.game.pk) for link in links])
    return LinkOutcome(added=len(new_ids), already_added=len(owned_on) - len(new_ids))


SUPERSEDED_REASON = "Superseded by mapping #%(id)s."
REPLACED_REASON = "Another mapping was accepted for this store id (#%(id)s)."


@dataclass(frozen=True)
class StorePick:
    """What the user says a store id is: a game, or not a game when `game_id` is None."""

    key: StoreKey
    store_title: str
    game_id: int | None


def submit_pending_mappings(user: User, picks: Iterable[StorePick]) -> None:
    """Record the user's own picks for store ids as pending Store Mappings.

    Nothing is recorded for a pick that needs no mapping: an accepted mapping already knows the store id, or IGDB
    links it to the picked game and to no other. A previous pending mapping of the same user for the same store id is
    replaced, and so is an earlier pick for the same store id within `picks`.
    """
    by_key = {pick.key: pick for pick in picks}
    if not by_key:
        return
    condition = Q()
    for platform, store_id in by_key:
        condition |= Q(platform=platform, store_id=store_id)
    accepted = set(
        StoreMapping.objects.filter(condition, status=StoreMapping.Status.ACCEPTED).values_list("platform", "store_id"),
    )
    igdb_matches = _igdb_matches(set(by_key))
    pending = {
        (mapping.platform, mapping.store_id): mapping
        for mapping in StoreMapping.objects.filter(
            condition,
            submitted_by=user,
            status=StoreMapping.Status.PENDING,
        )
    }

    created: list[StoreMapping] = []
    updated: list[StoreMapping] = []
    for key, pick in by_key.items():
        if key in accepted or (pick.game_id is not None and igdb_matches.get(key) == {pick.game_id}):
            continue
        mapping = pending.get(key)
        if mapping is None:
            mapping = StoreMapping(
                platform=key[0],
                store_id=key[1],
                submitted_by=user,
                status=StoreMapping.Status.PENDING,
            )
            created.append(mapping)
        else:
            updated.append(mapping)
        mapping.game_id = pick.game_id
        mapping.not_a_game = pick.game_id is None
        mapping.store_title = pick.store_title
    StoreMapping.objects.bulk_create(created)
    StoreMapping.objects.bulk_update(updated, ["game", "not_a_game", "store_title"], batch_size=1000)


def _reject_rivals(mapping: StoreMapping, admin: User) -> None:
    """Reject the accepted mapping (superseded) and every other pending one for the same store id."""
    now = timezone.now()
    rivals = StoreMapping.objects.filter(platform=mapping.platform, store_id=mapping.store_id).exclude(pk=mapping.pk)
    rivals.filter(status=StoreMapping.Status.ACCEPTED).update(
        status=StoreMapping.Status.REJECTED,
        reviewed_by=admin,
        reviewed_at=now,
        rejection_reason=SUPERSEDED_REASON % {"id": mapping.pk},
    )
    rivals.filter(status=StoreMapping.Status.PENDING).update(
        status=StoreMapping.Status.REJECTED,
        reviewed_by=admin,
        reviewed_at=now,
        rejection_reason=REPLACED_REASON % {"id": mapping.pk},
    )


def accept_mapping(mapping: StoreMapping, admin: User) -> StoreMapping:
    """Make a pending mapping the one accepted mapping of its store id, superseding the previous one."""
    with transaction.atomic():
        _reject_rivals(mapping, admin)
        mapping.status = StoreMapping.Status.ACCEPTED
        mapping.reviewed_by = admin
        mapping.reviewed_at = timezone.now()
        mapping.save(update_fields=["status", "reviewed_by", "reviewed_at"])
    return mapping


def review_mappings(ids: Iterable[int], admin: User, *, accept: bool, rejection_reason: str = "") -> int:
    """Accept or reject several pending mappings at once and return how many of them were reviewed.

    Mappings that are not pending are left alone. So are the ones that map one store id to different
    games when accepting: only one of them can be right, so an admin has to choose it.
    """
    with transaction.atomic():
        pending = StoreMapping.objects.select_for_update().filter(pk__in=ids, status=StoreMapping.Status.PENDING)
        if not accept:
            return pending.update(
                status=StoreMapping.Status.REJECTED,
                reviewed_by=admin,
                reviewed_at=timezone.now(),
                rejection_reason=rejection_reason,
            )
        by_store_id: dict[StoreKey, list[StoreMapping]] = {}
        for mapping in pending.order_by("id"):
            by_store_id.setdefault((mapping.platform, mapping.store_id), []).append(mapping)
        reviewed = 0
        for mappings in by_store_id.values():
            if len({mapping.game_id for mapping in mappings}) == 1:
                # Accepting the first one closes the others, which say the same.
                accept_mapping(mappings[0], admin)
                reviewed += len(mappings)
        return reviewed


def create_accepted_mapping(
    admin: User,
    platform: str,
    store_id: str,
    store_title: str,
    game: Game | None,
) -> StoreMapping:
    """Create an admin-made mapping, accepted at once, superseding the previous one.

    A None game marks the store item as not a game, so imports skip it.
    """
    with transaction.atomic():
        mapping, _ = StoreMapping.objects.update_or_create(
            platform=platform,
            store_id=store_id,
            submitted_by=admin,
            status=StoreMapping.Status.PENDING,
            defaults={"game": game, "not_a_game": game is None, "store_title": store_title},
        )
        return accept_mapping(mapping, admin)
