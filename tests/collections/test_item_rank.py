"""Tests for the `rank` of collection items."""

from typing import TYPE_CHECKING, Any

import pytest
from django.urls import reverse
from model_bakery import baker

if TYPE_CHECKING:
    from rest_framework.test import APIClient

    from game_list.collections.models import Collection
    from game_list.games.models import Game
    from game_list.users.models import User


@pytest.fixture
def ranking_fixture(user_fixture: User) -> Collection:
    """Create a ranking whose second and third item share an order."""
    ranking: Collection = baker.make("collections.Collection", user=user_fixture, type="RNK")
    for title, order in (("Hades", 1), ("Celeste", 2), ("Portal", 2), ("Portal 2", 3), ("Braid", None)):
        game: Game = baker.make("games.Game", title=title)
        baker.make("collections.CollectionItem", collection=ranking, game=game, order=order)
    return ranking


def _ranks(client: APIClient, **params: Any) -> list[tuple[str, int]]:  # noqa: ANN401
    response = client.get(reverse("collections:collection-items-list"), params)
    return [(item["game"]["title"], item["rank"]) for item in response.data["results"]]


@pytest.mark.django_db()
class TestCollectionItemRank:
    """Tests for the `rank` field of the collection items list."""

    def test_follows_the_order_of_the_collection(
        self,
        authenticated_api_client: APIClient,
        ranking_fixture: Collection,
    ) -> None:
        """Ties are broken by ID and items without an order come last."""
        assert _ranks(authenticated_api_client, collection=ranking_fixture.pk) == [
            ("Hades", 1),
            ("Celeste", 2),
            ("Portal", 3),
            ("Portal 2", 4),
            ("Braid", 5),
        ]

    def test_ignores_filters_and_ordering(
        self,
        authenticated_api_client: APIClient,
        ranking_fixture: Collection,
    ) -> None:
        """A search shows the place in the whole ranking, not among the results."""
        params = {"collection": ranking_fixture.pk, "title": "portal", "ordering": "-order"}
        assert _ranks(authenticated_api_client, **params) == [("Portal 2", 4), ("Portal", 3)]

    def test_counts_only_the_same_collection_and_tier(
        self,
        authenticated_api_client: APIClient,
        ranking_fixture: Collection,
        user_fixture: User,
    ) -> None:
        """Items of other collections and other tiers do not count."""
        tier_list: Collection = baker.make("collections.Collection", user=user_fixture, type="TIE")
        game: Game
        for title, tier, order in (("Doom", "S", 1), ("Quake", "A", 2), ("Unreal", "A", 3)):
            game = baker.make("games.Game", title=title)
            baker.make("collections.CollectionItem", collection=tier_list, game=game, tier=tier, order=order)
        assert _ranks(authenticated_api_client, collection=tier_list.pk) == [("Doom", 1), ("Quake", 1), ("Unreal", 2)]
        assert _ranks(authenticated_api_client, collection=ranking_fixture.pk)[-1] == ("Braid", 5)
