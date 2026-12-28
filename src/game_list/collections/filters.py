"""Filters for collection related data."""

from typing import TYPE_CHECKING, Any

from django.db.models import F, OuterRef, Q, Subquery
from django.utils.translation import gettext_lazy as _
from django_filters import rest_framework as filters

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from django.db.models.functions import Coalesce

from game_list.collections.models import (
    Collection,
    CollectionItem,
    CollectionMode,
    CollectionType,
    CollectionVisibility,
    Tier,
)
from game_list.games.filters import RelatedGameFilterSet, game_title_sort_key
from game_list.games.models import GameList


class CollectionFilterSet(filters.FilterSet):
    """FilterSet for collection model."""

    name = filters.CharFilter(lookup_expr="icontains")
    user = filters.NumberFilter(field_name="user__id")
    visibility = filters.MultipleChoiceFilter(choices=CollectionVisibility.choices)
    mode = filters.MultipleChoiceFilter(choices=CollectionMode.choices)
    type = filters.MultipleChoiceFilter(choices=CollectionType.choices)
    is_favorite = filters.BooleanFilter()
    collaborator = filters.NumberFilter(field_name="collaborators__id")
    member = filters.NumberFilter(
        label=_("Member"),
        method="filter_member",
    )

    def filter_member(
        self,
        queryset: QuerySet[Collection],
        name: str,  # noqa: ARG002
        value: int,
    ) -> QuerySet[Collection]:
        """Filter collections where the given user is the owner or a collaborator.

        Args:
            queryset: The queryset to filter
            name: The field name (unused)
            value: The user ID to check
        """
        return queryset.filter(Q(user__id=value) | Q(collaborators__id=value)).distinct()

    class Meta:
        """Meta class for collection filter set."""

        model = Collection
        fields = (
            "id",
            "name",
            "user",
            "visibility",
            "mode",
            "type",
            "is_favorite",
            "collaborator",
            "member",
        )


class CollectionItemFilterSet(RelatedGameFilterSet):
    """FilterSet for collection item model."""

    collection = filters.NumberFilter(field_name="collection__id")
    game = filters.NumberFilter(field_name="game__id")
    tier = filters.MultipleChoiceFilter(choices=Tier.choices)
    has_tier = filters.BooleanFilter(label=_("Has Tier"), method="filter_has_tier")
    added_by = filters.NumberFilter(field_name="added_by__id")

    def filter_has_tier(
        self,
        queryset: QuerySet[CollectionItem],
        name: str,  # noqa: ARG002
        value: bool,  # noqa: FBT001
    ) -> QuerySet[CollectionItem]:
        """Filter for items with or without a tier.

        Args:
            queryset: The queryset to filter
            name: The field name (unused)
            value: True to get items with a tier, False for items without a tier
        """
        if value is True:
            return queryset.exclude(tier="")
        if value is False:
            return queryset.filter(tier="")
        return queryset

    ordering = filters.OrderingFilter(
        fields=(
            ("order", "order"),
            ("created_at", "created_at"),
            ("tier", "tier"),
            ("title", "title"),
            ("release_date", "release_date"),
            ("rank_position", "rank_position"),
            ("my_score", "my_score"),
        ),
        method="filter_ordering",
    )

    def filter_ordering(self, queryset: QuerySet[Any], _name: str, value: list[str]) -> QuerySet[Any]:
        """Order by the requested keys, in the order given.

        `my_score` is the requesting user's own score for the game, so for anonymous visitors it changes nothing.

        Items without a value (no release date, no score) always come last, whatever the direction. Ties are broken by
        the position in the collection; `id` is always the last key, so pages stay stable. An explicit ordering
        replaces the best-match-first order of the `title` filter.
        """
        sort_keys: dict[str, F | Coalesce] = {
            "order": F("order"),
            "created_at": F("created_at"),
            "tier": F("tier"),
            "title": game_title_sort_key(),
            "release_date": F("game__release_date"),
            "rank_position": F("game__stats__rank_position"),
        }
        user = self.request.user
        if user.is_authenticated:
            my_score = GameList.objects.filter(user=user, game=OuterRef("game")).values("score")[:1]
            queryset = queryset.annotate(my_score=Subquery(my_score))
            sort_keys["my_score"] = F("my_score")
        ordering = []
        for term in value:
            key = sort_keys.get(term.removeprefix("-"))
            if key is not None:
                ordering.append(key.desc(nulls_last=True) if term.startswith("-") else key.asc(nulls_last=True))
        return queryset.order_by(*ordering, F("order").asc(nulls_last=True), "id")

    class Meta:
        """Meta class for collection item filter set."""

        model = CollectionItem
        fields = (
            "id",
            "collection",
            "game",
            "tier",
            "has_tier",
            "added_by",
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
