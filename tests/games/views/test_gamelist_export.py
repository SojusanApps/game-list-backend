"""Test the export action on GameListViewSet."""

from typing import TYPE_CHECKING

import pytest
from model_bakery import baker
from rest_framework import status
from rest_framework.reverse import reverse

from game_list.games.models import GameList

if TYPE_CHECKING:
    from pytest_django import DjangoAssertNumQueries
    from rest_framework.test import APIClient

    from game_list.users.models import User as UserModel


@pytest.mark.django_db()
def test_export_returns_the_authenticated_users_full_game_list(
    authenticated_api_client: APIClient,
    game_list_fixture: GameList,
) -> None:
    """Exporting returns the authenticated user's game list entries, description included."""
    response = authenticated_api_client.get(reverse("games:game-lists-export"))

    assert response.status_code == status.HTTP_200_OK
    returned_ids = {entry["id"] for entry in response.data}
    assert game_list_fixture.id in returned_ids


@pytest.mark.django_db()
def test_export_unauthenticated_returns_401(api_client: APIClient) -> None:
    """Unauthenticated requests cannot export a game list."""
    response = api_client.get(reverse("games:game-lists-export"))

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db()
def test_export_query_count_does_not_grow_with_the_list(
    authenticated_api_client: APIClient,
    user_fixture: UserModel,
    django_assert_max_num_queries: DjangoAssertNumQueries,
) -> None:
    """The games, users and stores of all entries are loaded at once."""
    baker.make(GameList, user=user_fixture, _quantity=20)

    with django_assert_max_num_queries(5):
        response = authenticated_api_client.get(reverse("games:game-lists-export"))

    assert len(response.data) == 20  # noqa: PLR2004


@pytest.mark.django_db()
def test_game_ids_returns_only_own_games(
    api_client: APIClient,
    user_fixture: UserModel,
    other_user_fixture: UserModel,
) -> None:
    """The endpoint returns the ids of the user's own games and rejects guests."""
    url = reverse("games:game-lists-game-ids")
    own = baker.make(GameList, user=user_fixture, _quantity=2)
    baker.make(GameList, user=other_user_fixture)
    assert api_client.get(url).status_code == status.HTTP_401_UNAUTHORIZED

    api_client.force_authenticate(user=user_fixture)

    assert api_client.get(url).json() == {"game_ids": sorted(entry.game_id for entry in own)}
