"""Tests for the `ordering` parameter of the games API endpoint."""

from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest
from django.db import connection
from django.utils import timezone
from model_bakery import baker
from rest_framework import status
from rest_framework.reverse import reverse

from game_list.games.filters import GameFilterSet
from game_list.games.models import Game, GameStats
from game_list.games.pagination import GamePaginator

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from rest_framework.test import APIClient


def _game(**stats: int | None) -> Game:
    """Create a game with the given ranks."""
    game = baker.make(Game)
    GameStats.objects.filter(game=game).update(**stats)
    return game


def _ids(response: Any) -> list[int]:  # noqa: ANN401
    """Return the ids of the games in a list response, in response order."""
    assert response.status_code == status.HTTP_200_OK
    return [game["id"] for game in response.json()["results"]]


@pytest.mark.django_db()
@pytest.mark.parametrize("field", ["rank_position", "popularity"])
def test_ordering_by_rank_puts_games_without_one_last(api_client: APIClient, field: str) -> None:
    """Both directions sort the ranked games and keep the others, by id, at the end."""
    unranked = _game()
    second = _game(**{field: 2})
    other_unranked = _game()
    first = _game(**{field: 1})
    url = reverse("games:games-list")

    ascending = api_client.get(url, {"ordering": field})
    descending = api_client.get(url, {"ordering": f"-{field}"})

    assert _ids(ascending) == [first.id, second.id, unranked.id, other_unranked.id]
    assert _ids(descending) == [second.id, first.id, unranked.id, other_unranked.id]
    assert ascending.json()["count"] == Game.objects.count()


@pytest.mark.django_db()
def test_ordering_by_created_at(api_client: APIClient) -> None:
    """`created_at` lists the oldest game first and `-created_at` the newest; equal times are decided by id."""
    now = timezone.now()
    newest, oldest, also_newest = _game(), _game(), _game()
    Game.objects.filter(pk__in=[newest.pk, also_newest.pk]).update(created_at=now)
    Game.objects.filter(pk=oldest.pk).update(created_at=now - timedelta(days=1))
    url = reverse("games:games-list")

    assert _ids(api_client.get(url, {"ordering": "created_at"})) == [oldest.id, newest.id, also_newest.id]
    assert _ids(api_client.get(url, {"ordering": "-created_at"})) == [newest.id, also_newest.id, oldest.id]


@pytest.mark.django_db()
@pytest.mark.parametrize(
    ("ordering", "index"),
    [
        ("rank_position", "gamestats_rank_asc"),
        ("-rank_position", "gamestats_rank_desc"),
        ("popularity", "gamestats_popularity_asc"),
        ("-popularity", "gamestats_popularity_desc"),
    ],
)
def test_large_result_ordered_by_rank_is_read_from_an_index(
    monkeypatch: pytest.MonkeyPatch,
    ordering: str,
    index: str,
) -> None:
    """The sort key matches an index, so a page of a large result does not need all of it sorted."""
    monkeypatch.setattr("game_list.games.pagination.INDEX_WALK_MIN_COUNT", 1)
    game = _game()
    queryset = GameFilterSet({"ordering": ordering}, queryset=Game.objects.select_related("stats")).qs
    with connection.cursor() as cursor:
        # The planner prefers to sort the few rows of a test table; without that option it has to show the index.
        cursor.execute("SET LOCAL enable_sort = off")
        cursor.execute("SET LOCAL enable_seqscan = off")

        page = GamePaginator(queryset, 25).page(1)
        plan = cast("QuerySet[Game]", page.object_list).explain()

    assert list(page) == [game]
    assert index in plan
    assert "Sort" not in plan


@pytest.mark.django_db()
def test_large_and_small_results_have_the_same_order(api_client: APIClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reading from the index or sorting changes only the speed."""
    for rank in (3, None, 1, None, 2):
        _game(rank_position=rank)
    url = reverse("games:games-list")
    small = api_client.get(url, {"ordering": "rank_position"}).json()
    monkeypatch.setattr("game_list.games.pagination.INDEX_WALK_MIN_COUNT", 1)

    assert api_client.get(url, {"ordering": "rank_position"}).json() == small
