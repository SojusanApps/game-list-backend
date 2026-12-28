"""Filters for game related data."""

from typing import TYPE_CHECKING, Any

from django.db.models import F, OuterRef, Q, QuerySet, Subquery, Value
from django.db.models.functions import Coalesce, NullIf
from django_filters import rest_framework as filters
from modeltranslation.utils import build_localized_fieldname, get_language

from game_list.friendships.models import Friendship
from game_list.game_list.filters import BaseLookupFilterSet, BilingualModelMultipleChoiceFilter
from game_list.games.models import (
    Company,
    ExternalGameSource,
    Game,
    GameEngine,
    GameFollow,
    GameList,
    GameListStatus,
    GameMedia,
    GameMode,
    GameReview,
    GameReviewRecommendation,
    GameStatus,
    GameType,
    Genre,
    Platform,
    PlayerPerspective,
    ReviewLanguage,
    StoreMapping,
    TranslationSuggestion,
)
from game_list.games.search import filter_queryset_by_title
from game_list.games.utils import is_same_title

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from django.db.models.expressions import OrderBy

    from game_list.users.models import User


class CompanyFilterSet(BaseLookupFilterSet):
    """Filter set for company model."""

    class Meta(BaseLookupFilterSet.Meta):
        """Meta class for CompanyFilterSet."""

        model = Company
        fields: tuple[str, ...] = (*BaseLookupFilterSet.Meta.fields, "igdb_id")


class GameFollowFilterSet(filters.FilterSet):
    """FilterSet for game follow model."""

    game = filters.NumberFilter(field_name="game__id")
    user = filters.NumberFilter(field_name="user_id")

    class Meta:
        """Meta class for game follow filter set."""

        model = GameFollow
        fields = (
            "id",
            "game",
            "user",
        )


def game_title_sort_key() -> Coalesce:
    """Return the related game's title in the active language, falling back to English when it is blank.

    Only `Game` querysets are rewritten by modeltranslation, so the language column is picked explicitly.
    This mirrors what `Game.title` resolves to in the serializer.
    """
    localized_title = F(f"game__{build_localized_fieldname('title', get_language())}")
    return Coalesce(NullIf(localized_title, Value("")), F("game__title_en"))


class NumberInFilter(filters.BaseInFilter, filters.NumberFilter):
    """Match any of several comma-separated numbers."""


class RelatedGameFilterSet(filters.FilterSet):
    """The game filters for models that point at a game with a `game` foreign key, such as a list entry."""

    title = filters.CharFilter(method="filter_title")
    release_date = filters.DateFromToRangeFilter(field_name="game__release_date")
    publisher = filters.CharFilter(method="filter_publisher")
    developer = filters.CharFilter(method="filter_developer")
    genres = BilingualModelMultipleChoiceFilter(
        field_name="game__genres",
        queryset=Genre.objects.all(),
    )
    platforms = BilingualModelMultipleChoiceFilter(
        field_name="game__platforms",
        queryset=Platform.objects.all(),
    )
    game_type = BilingualModelMultipleChoiceFilter(
        field_name="game__game_type",
        queryset=GameType.objects.all(),
        en_field="type_en",
        pl_field="type_pl",
    )
    game_status = BilingualModelMultipleChoiceFilter(
        field_name="game__game_status",
        queryset=GameStatus.objects.all(),
        en_field="status_en",
        pl_field="status_pl",
    )
    game_engines = BilingualModelMultipleChoiceFilter(
        field_name="game__game_engines",
        queryset=GameEngine.objects.all(),
    )
    game_modes = BilingualModelMultipleChoiceFilter(
        field_name="game__game_modes",
        queryset=GameMode.objects.all(),
    )
    player_perspectives = BilingualModelMultipleChoiceFilter(
        field_name="game__player_perspectives",
        queryset=PlayerPerspective.objects.all(),
    )
    external_games = BilingualModelMultipleChoiceFilter(
        field_name="game__external_games__external_game_source",
        queryset=ExternalGameSource.objects.all(),
    )

    def filter_title(self, queryset: QuerySet[Any], _name: str, value: str) -> QuerySet[Any]:
        """Filter by game title using fuzzy matching, best match first."""
        return filter_queryset_by_title(queryset, value, game_field="game__")

    def filter_publisher(self, queryset: QuerySet[Any], _name: str, value: str) -> QuerySet[Any]:
        """Filter by publisher name in English or Polish."""
        return queryset.filter(
            Q(game__publisher__name_en__icontains=value) | Q(game__publisher__name_pl__icontains=value),
        )

    def filter_developer(self, queryset: QuerySet[Any], _name: str, value: str) -> QuerySet[Any]:
        """Filter by developer name in English or Polish."""
        return queryset.filter(
            Q(game__developer__name_en__icontains=value) | Q(game__developer__name_pl__icontains=value),
        )


class GameListFilterSet(RelatedGameFilterSet):
    """FilterSet for game list model."""

    status = filters.MultipleChoiceFilter(choices=GameListStatus.choices)
    game = filters.NumberFilter(field_name="game__id")
    games = NumberInFilter(field_name="game_id", lookup_expr="in")
    user = filters.NumberFilter(field_name="user__id")
    friends = filters.BooleanFilter(method="filter_friends")

    def filter_friends(
        self,
        queryset: QuerySet[Any],
        _name: str,
        value: bool,  # noqa: FBT001
    ) -> QuerySet[Any]:
        """Keep only entries of the requesting user's friends. Anonymous visitors have none."""
        if not value:
            return queryset
        user = self.request.user
        if not user.is_authenticated:
            return queryset.none()
        return queryset.filter(user_id__in=Friendship.objects.filter(user=user).values("friend_id"))

    ordering = filters.OrderingFilter(
        fields=(
            ("score", "score"),
            ("title", "title"),
            ("created_at", "created_at"),
            ("last_modified_at", "last_modified_at"),
            ("playtime", "playtime"),
            ("started_at", "started_at"),
            ("completed_at", "completed_at"),
        ),
        method="filter_ordering",
    )

    def filter_ordering(self, queryset: QuerySet[Any], _name: str, value: list[str]) -> QuerySet[Any]:
        """Order by the requested keys, in the order given.

        `created_at` is when the entry was added to the list, `last_modified_at` when it was last edited.

        Entries without a score, playtime or date always come last, whatever the direction. Unless `title` is itself
        requested, ties are broken by game title A-Z; `id` is always the last key, so pages stay stable. An explicit
        ordering replaces the best-match-first order of the `title` filter.
        """
        sort_keys: dict[str, F | Coalesce] = {
            "score": F("score"),
            "title": game_title_sort_key(),
            "created_at": F("created_at"),
            "last_modified_at": F("last_modified_at"),
            "playtime": F("playtime"),
            "started_at": F("started_at"),
            "completed_at": F("completed_at"),
        }
        ordering = []
        for term in value:
            key = sort_keys[term.removeprefix("-")]
            ordering.append(key.desc(nulls_last=True) if term.startswith("-") else key.asc(nulls_last=True))
        if not any(term.removeprefix("-") == "title" for term in value):
            ordering.append(sort_keys["title"].asc())
        return queryset.order_by(*ordering, "id")

    class Meta:
        """Meta class for game list filter set."""

        model = GameList
        fields = (
            "id",
            "status",
            "game",
            "user",
            "title",
            "release_date",
            "publisher",
            "developer",
            "genres",
            "platforms",
            "game_type",
            "game_status",
            "game_engines",
            "game_modes",
            "player_perspectives",
        )


class GameReviewFilterSet(filters.FilterSet):
    """FilterSet for game review model."""

    score = filters.NumberFilter()
    game = filters.NumberFilter(field_name="game__id")
    user = filters.NumberFilter(field_name="user__id")
    recommendation = filters.ChoiceFilter(choices=GameReviewRecommendation.choices)
    language = filters.ChoiceFilter(choices=ReviewLanguage.choices)

    ordering = filters.OrderingFilter(
        fields=(("created_at", "created_at"), ("score", "score")),
        method="filter_ordering",
    )

    def filter_ordering(self, queryset: QuerySet[Any], _name: str, value: list[str]) -> QuerySet[Any]:
        """Order by the requested `created_at` and/or `score` keys, in the order given.

        The score is the reviewer's score for the reviewed game from their game list. Reviews whose author has not
        scored the game always come last, whatever the score direction. Newest reviews win ties; `id` is always the
        last key, so pages stay stable.
        """
        reviewer_score = GameList.objects.filter(user=OuterRef("user"), game=OuterRef("game")).values("score")[:1]
        queryset = queryset.annotate(reviewer_score=Subquery(reviewer_score))
        sort_keys = {"created_at": F("created_at"), "score": F("reviewer_score")}
        ordering = []
        for term in value:
            key = sort_keys[term.removeprefix("-")]
            ordering.append(key.desc(nulls_last=True) if term.startswith("-") else key.asc(nulls_last=True))
        if not any(term.removeprefix("-") == "created_at" for term in value):
            ordering.append(F("created_at").desc())
        return queryset.order_by(*ordering, "id")

    class Meta:
        """Meta class for game review filter set."""

        model = GameReview
        fields = (
            "id",
            "score",
            "game",
            "user",
            "recommendation",
            "language",
        )


def tracked_games(queryset: QuerySet[Any], user: User | AnonymousUser) -> QuerySet[Any]:
    """Keep only games the user follows or has on their list as Plan to Play. Anonymous visitors track none."""
    if not user.is_authenticated:
        return queryset.none()
    planned = GameList.objects.filter(user=user, status=GameListStatus.PLAN_TO_PLAY).values("game_id")
    followed = GameFollow.objects.filter(user=user).values("game_id")
    return queryset.filter(Q(pk__in=planned) | Q(pk__in=followed))


class GameFilterSet(filters.FilterSet):
    """FilterSet for game model."""

    title = filters.CharFilter(method="filter_title")
    tracked = filters.BooleanFilter(method="filter_tracked")
    release_date = filters.DateFromToRangeFilter()
    publisher = filters.CharFilter(method="filter_publisher")
    developer = filters.CharFilter(method="filter_developer")
    genres = BilingualModelMultipleChoiceFilter(
        field_name="genres",
        queryset=Genre.objects.all(),
    )
    platforms = BilingualModelMultipleChoiceFilter(
        field_name="platforms",
        queryset=Platform.objects.all(),
    )
    game_type = BilingualModelMultipleChoiceFilter(
        field_name="game_type",
        queryset=GameType.objects.all(),
        en_field="type_en",
        pl_field="type_pl",
    )
    game_status = BilingualModelMultipleChoiceFilter(
        field_name="game_status",
        queryset=GameStatus.objects.all(),
        en_field="status_en",
        pl_field="status_pl",
    )
    game_engines = BilingualModelMultipleChoiceFilter(
        field_name="game_engines",
        queryset=GameEngine.objects.all(),
    )
    game_modes = BilingualModelMultipleChoiceFilter(
        field_name="game_modes",
        queryset=GameMode.objects.all(),
    )
    player_perspectives = BilingualModelMultipleChoiceFilter(
        field_name="player_perspectives",
        queryset=PlayerPerspective.objects.all(),
    )
    external_games = BilingualModelMultipleChoiceFilter(
        field_name="external_games__external_game_source",
        queryset=ExternalGameSource.objects.all(),
    )

    def filter_title(self, queryset: QuerySet[Any], _name: str, value: str) -> QuerySet[Any]:
        """Filter by game title using fuzzy matching, best match first."""
        return filter_queryset_by_title(queryset, value)

    def filter_tracked(
        self,
        queryset: QuerySet[Any],
        _name: str,
        value: bool,  # noqa: FBT001
    ) -> QuerySet[Any]:
        """Keep only games the requesting user follows or plans to play."""
        return tracked_games(queryset, self.request.user) if value else queryset

    def filter_publisher(self, queryset: QuerySet[Any], _name: str, value: str) -> QuerySet[Any]:
        """Filter by publisher name in English or Polish."""
        return queryset.filter(Q(publisher__name_en__icontains=value) | Q(publisher__name_pl__icontains=value))

    def filter_developer(self, queryset: QuerySet[Any], _name: str, value: str) -> QuerySet[Any]:
        """Filter by developer name in English or Polish."""
        return queryset.filter(Q(developer__name_en__icontains=value) | Q(developer__name_pl__icontains=value))

    ordering = filters.OrderingFilter(
        fields=(
            ("created_at", "created_at"),
            ("stats__rank_position", "rank_position"),
            ("stats__popularity", "popularity"),
            ("release_date", "release_date"),
        ),
        method="filter_ordering",
    )

    def filter_ordering(self, queryset: QuerySet[Any], _name: str, value: list[str]) -> QuerySet[Any]:
        """Order by the requested keys, in the order given.

        Games without a value (no rank, no release date) always come last, whatever the direction. `id` is always
        the last key, so pages stay stable.
        """
        sort_fields = {
            "created_at": "created_at",
            "rank_position": "stats__rank_position",
            "popularity": "stats__popularity",
            "release_date": "release_date",
        }
        ordering: list[OrderBy | str] = []
        for term in value:
            field = sort_fields[term.removeprefix("-")]
            if field == "created_at":
                # Never null, and asking for nulls last would keep the database from using its index.
                ordering.append(term)
                continue
            key = F(field)
            ordering.append(key.desc(nulls_last=True) if term.startswith("-") else key.asc(nulls_last=True))
        return queryset.order_by(*ordering, "id")

    class Meta:
        """Meta class for GameFilterSet."""

        model = Game
        fields = (
            "id",
            "igdb_id",
            "title",
            "release_date",
            "publisher",
            "developer",
            "genres",
            "platforms",
            "game_type",
            "game_status",
            "game_engines",
            "game_modes",
            "player_perspectives",
        )


class GenreFilterSet(BaseLookupFilterSet):
    """Filter set for genre model."""

    class Meta(BaseLookupFilterSet.Meta):
        """Meta class for GenreFilterSet."""

        model = Genre


class PlatformFilterSet(BaseLookupFilterSet):
    """Filter set for platform model."""

    class Meta(BaseLookupFilterSet.Meta):
        """Meta class for PlatformFilterSet."""

        model = Platform


class GameTypeFilterSet(filters.FilterSet):
    """Filter set for game type model."""

    type = filters.CharFilter(method="filter_type")

    def filter_type(self, queryset: QuerySet[Any], _name: str, value: str) -> QuerySet[Any]:
        """Filter by type in English or Polish."""
        return queryset.filter(Q(type_en__icontains=value) | Q(type_pl__icontains=value))

    class Meta:
        """Meta class for GameTypeFilterSet."""

        model = GameType
        fields = ("id", "type", "igdb_id")


class GameStatusFilterSet(filters.FilterSet):
    """Filter set for game status model."""

    status = filters.CharFilter(method="filter_status")

    def filter_status(self, queryset: QuerySet[Any], _name: str, value: str) -> QuerySet[Any]:
        """Filter by status in English or Polish."""
        return queryset.filter(Q(status_en__icontains=value) | Q(status_pl__icontains=value))

    class Meta:
        """Meta class for GameStatusFilterSet."""

        model = GameStatus
        fields = ("id", "status", "igdb_id")


class GameEngineFilterSet(BaseLookupFilterSet):
    """Filter set for game engine model."""

    class Meta(BaseLookupFilterSet.Meta):
        """Meta class for GameEngineFilterSet."""

        model = GameEngine
        fields = (*BaseLookupFilterSet.Meta.fields, "igdb_id")


class GameModeFilterSet(BaseLookupFilterSet):
    """Filter set for game mode model."""

    class Meta(BaseLookupFilterSet.Meta):
        """Meta class for GameModeFilterSet."""

        model = GameMode
        fields = (*BaseLookupFilterSet.Meta.fields, "igdb_id")


class PlayerPerspectiveFilterSet(BaseLookupFilterSet):
    """Filter set for player perspective model."""

    class Meta(BaseLookupFilterSet.Meta):
        """Meta class for PlayerPerspectiveFilterSet."""

        model = PlayerPerspective
        fields = (*BaseLookupFilterSet.Meta.fields, "igdb_id")


class ExternalGameSourceFilterSet(BaseLookupFilterSet):
    """Filter set for external game source model."""

    class Meta(BaseLookupFilterSet.Meta):
        """Meta class for ExternalGameSourceFilterSet."""

        model = ExternalGameSource
        fields = (*BaseLookupFilterSet.Meta.fields, "igdb_id")


class GameMediaFilterSet(BaseLookupFilterSet):
    """Filter set for game media model."""

    class Meta(BaseLookupFilterSet.Meta):
        """Meta class for GameMediaFilterSet."""

        model = GameMedia


class TranslationSuggestionFilterSet(filters.FilterSet):
    """Filter set for translation suggestion model."""

    game = filters.NumberFilter(field_name="game__id")
    submitted_by = filters.NumberFilter(field_name="submitted_by__id")

    class Meta:
        """Meta class for translation suggestion filter set."""

        model = TranslationSuggestion
        fields = (
            "id",
            "game",
            "field",
            "status",
            "submitted_by",
        )


class StoreMappingFilterSet(filters.FilterSet):
    """Filter set for store mapping model."""

    game = filters.NumberFilter(field_name="game__id")
    submitted_by = filters.NumberFilter(field_name="submitted_by__id")
    search = filters.CharFilter(method="filter_search")
    # Not listed in Meta.fields, so it runs after the other filters have narrowed the mappings down.
    same_title = filters.BooleanFilter(method="filter_same_title")

    def filter_search(self, queryset: QuerySet[StoreMapping], _name: str, value: str) -> QuerySet[StoreMapping]:
        """Find mappings by a part of the store title, the store id or the title of the mapped game."""
        return queryset.filter(
            Q(store_title__icontains=value)
            | Q(store_id__icontains=value)
            | Q(game__title_en__icontains=value)
            | Q(game__title_pl__icontains=value),
        )

    def filter_same_title(
        self,
        queryset: QuerySet[StoreMapping],
        _name: str,
        value: bool,  # noqa: FBT001
    ) -> QuerySet[StoreMapping]:
        """Keep the mappings whose store title is (or is not) the title of the mapped game."""
        titles = queryset.values_list("pk", "store_title", "game__title_en", "game__title_pl")
        matching = [pk for pk, store_title, *game_titles in titles if is_same_title(store_title, game_titles)]
        return queryset.filter(pk__in=matching) if value else queryset.exclude(pk__in=matching)

    class Meta:
        """Meta class for store mapping filter set."""

        model = StoreMapping
        fields = (
            "id",
            "platform",
            "store_id",
            "game",
            "not_a_game",
            "status",
            "submitted_by",
        )
