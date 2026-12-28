"""Tests for filtering, searching and ordering collection items by their game."""

from datetime import date
from typing import TYPE_CHECKING, Any

import pytest
from django.urls import reverse
from model_bakery import baker
from rest_framework import status

from game_list.collections.models import Collection, CollectionItem, CollectionVisibility
from game_list.games.models import Game, GameList, GameListStatus, GameStats

if TYPE_CHECKING:
    from pytest_django import DjangoAssertNumQueries
    from rest_framework.test import APIClient

    from game_list.games.models import GameType, Genre
    from game_list.users.models import User

URL = reverse("collections:collection-items-list")


def _item(collection: Collection, title: str, order: int, **game_kwargs: Any) -> CollectionItem:  # noqa: ANN401
    """Add a fresh game called `title` to the collection."""
    game = baker.make(Game, title_en=title, title_pl=title, **game_kwargs)
    return baker.make(CollectionItem, collection=collection, game=game, order=order, tier="")


def _titles(client: APIClient, collection: Collection, **params: Any) -> list[str]:  # noqa: ANN401
    """Return the game titles of the collection's items, in response order."""
    response = client.get(URL, {"collection": collection.id, **params})
    assert response.status_code == status.HTTP_200_OK, response.data
    return [item["game"]["title"] for item in response.data["results"]]


@pytest.mark.django_db()
def test_title_finds_games_despite_typos(api_client: APIClient, public_collection_fixture: Collection) -> None:
    """`title` searches the collection the same way as the game search."""
    _item(public_collection_fixture, "Hades", 1)
    _item(public_collection_fixture, "The Witcher 3: Wild Hunt", 2)

    assert _titles(api_client, public_collection_fixture, title="witchre") == ["The Witcher 3: Wild Hunt"]


@pytest.mark.django_db()
def test_game_filters_narrow_the_collection(api_client: APIClient, public_collection_fixture: Collection) -> None:
    """Genres and release dates filter by the item's game, without repeating items that match twice."""
    puzzle: Genre = baker.make("games.Genre", name_en="Puzzle", name_pl="Łamigłówka")
    indie: Genre = baker.make("games.Genre", name_en="Indie", name_pl="Niezależna")
    old = _item(public_collection_fixture, "Old puzzle", 1, release_date=date(1999, 1, 1))
    new = _item(public_collection_fixture, "New puzzle", 2, release_date=date(2020, 1, 1))
    _item(public_collection_fixture, "Not a puzzle", 3, release_date=date(2020, 1, 1))
    old.game.genres.add(puzzle)
    new.game.genres.add(puzzle, indie)

    assert _titles(api_client, public_collection_fixture, genres=["Puzzle", "Indie"]) == ["Old puzzle", "New puzzle"]
    assert _titles(api_client, public_collection_fixture, genres="Puzzle", release_date_after="2000-01-01") == [
        "New puzzle",
    ]


@pytest.mark.django_db()
@pytest.mark.parametrize(
    ("ordering", "expected"),
    [
        ("order", ["B", "C", "A"]),
        ("-order", ["A", "C", "B"]),
        ("title", ["A", "B", "C"]),
        ("-title", ["C", "B", "A"]),
        ("release_date", ["A", "B", "C"]),
        ("-release_date", ["B", "A", "C"]),
        ("rank_position", ["C", "A", "B"]),
    ],
)
def test_ordering_by_game(
    api_client: APIClient,
    public_collection_fixture: Collection,
    ordering: str,
    expected: list[str],
) -> None:
    """Items can be ordered by their game; games without a value come last in both directions."""
    _item(public_collection_fixture, "B", 1, release_date=date(2020, 1, 1))
    second = _item(public_collection_fixture, "C", 2, release_date=None)
    third = _item(public_collection_fixture, "A", 3, release_date=date(2010, 1, 1))
    GameStats.objects.update_or_create(game=second.game, defaults={"rank_position": 1})
    GameStats.objects.update_or_create(game=third.game, defaults={"rank_position": 2})

    assert _titles(api_client, public_collection_fixture, ordering=ordering) == expected


@pytest.mark.django_db()
def test_ordering_by_my_score_uses_the_viewers_scores(
    api_client: APIClient,
    public_collection_fixture: Collection,
) -> None:
    """`my_score` sorts by the scores of the user looking at the collection, not of its owner."""
    owner = public_collection_fixture.user
    viewer: User = baker.make("users.User")
    items = [_item(public_collection_fixture, title, order) for order, title in enumerate("ABC", start=1)]
    for user, scores in ((owner, (10, 9, 8)), (viewer, (3, None, 7))):
        for item, score in zip(items, scores, strict=True):
            baker.make(GameList, user=user, game=item.game, score=score, status=GameListStatus.COMPLETED)

    api_client.force_authenticate(viewer)

    assert _titles(api_client, public_collection_fixture, ordering="-my_score") == ["C", "A", "B"]
    assert _titles(api_client, public_collection_fixture, ordering="my_score") == ["A", "C", "B"]


@pytest.mark.django_db()
def test_ordering_by_my_score_keeps_the_collection_order_for_guests(api_client: APIClient) -> None:
    """Anonymous visitors have no scores, so the collection's own order stays."""
    collection = baker.make(Collection, visibility=CollectionVisibility.PUBLIC)
    _item(collection, "Second", 2)
    _item(collection, "First", 1)

    assert _titles(api_client, collection, ordering="-my_score") == ["First", "Second"]


@pytest.mark.django_db()
def test_filters_do_not_reveal_private_collections(api_client: APIClient, collection_fixture: Collection) -> None:
    """Searching and ordering only ever cover the collections the visitor may see."""
    _item(collection_fixture, "Hades", 1)

    assert _titles(api_client, collection_fixture, title="hades", ordering="title") == []


@pytest.mark.django_db()
def test_items_describe_the_game_without_extra_queries(
    api_client: APIClient,
    public_collection_fixture: Collection,
    django_assert_max_num_queries: DjangoAssertNumQueries,
) -> None:
    """An item has what a game card shows, and longer pages take no more queries."""
    game_type: GameType = baker.make("games.GameType", type_en="Remake", type_pl="Remake")
    for order in range(10):
        item = _item(
            public_collection_fixture,
            f"Game {order}",
            order,
            release_date=date(2020, 1, 1),
            game_type=game_type,
        )
        GameStats.objects.update_or_create(game=item.game, defaults={"average_score": 8})

    with django_assert_max_num_queries(3):
        response = api_client.get(URL, {"collection": public_collection_fixture.id})

    game = response.data["results"][0]["game"]
    assert game["release_date"] == "2020-01-01"
    assert game["game_type"] == "Remake"
    assert game["average_score"] == 8  # noqa: PLR2004
