"""Tests for the `games` and `friends` filters on the game-lists API endpoint."""

from typing import TYPE_CHECKING, Any

import pytest
from django.urls import reverse
from model_bakery import baker

from game_list.friendships.models import Friendship
from game_list.games.models import Game, GameList

if TYPE_CHECKING:
    from rest_framework.test import APIClient

    from game_list.users.models import User


@pytest.mark.django_db()
def test_filter_by_several_games(api_client: APIClient) -> None:
    """`games` keeps the entries of any of the listed games."""
    user: User = baker.make("users.User")
    first, second, third = baker.make(Game, _quantity=3)
    for game in (first, second, third):
        baker.make(GameList, user=user, game=game)

    response = api_client.get(
        reverse("games:game-lists-list"),
        {"user": str(user.pk), "games": f"{first.pk},{third.pk}"},
    )

    assert {entry["game_id"] for entry in response.json()["results"]} == {first.pk, third.pk}


@pytest.mark.django_db()
def test_filter_by_friends(api_client: APIClient) -> None:
    """`friends` keeps entries of the requesting user's friends only, and none for anonymous visitors."""
    user: User = baker.make("users.User")
    friend: User = baker.make("users.User")
    stranger: User = baker.make("users.User")
    Friendship.objects.create(user=user, friend=friend)
    friend_entry = baker.make(GameList, user=friend)
    baker.make(GameList, user=stranger)
    baker.make(GameList, user=user)
    url = reverse("games:game-lists-list")

    assert api_client.get(url, {"friends": "true"}).json()["count"] == 0

    api_client.force_authenticate(user)
    results = api_client.get(url, {"friends": "true"}).json()["results"]
    assert [entry["id"] for entry in results] == [friend_entry.pk]


@pytest.mark.django_db()
@pytest.mark.parametrize(
    ("field", "low", "high"),
    [("playtime", 60, 600), ("started_at", "2026-01-01", "2026-06-01"), ("completed_at", "2026-01-01", "2026-06-01")],
)
def test_order_by_playtime_and_dates(api_client: APIClient, field: str, low: int | str, high: int | str) -> None:
    """Entries without a value come last in both directions."""
    user: User = baker.make("users.User")
    values: list[dict[str, Any]] = [{field: low}, {field: None}, {field: high}]
    small, empty, big = (GameList.objects.create(user=user, game=baker.make(Game), **value) for value in values)
    url = reverse("games:game-lists-list")

    ascending = api_client.get(url, {"user": str(user.pk), "ordering": field}).json()["results"]
    descending = api_client.get(url, {"user": str(user.pk), "ordering": f"-{field}"}).json()["results"]

    assert [entry["id"] for entry in ascending] == [small.pk, big.pk, empty.pk]
    assert [entry["id"] for entry in descending] == [big.pk, small.pk, empty.pk]
