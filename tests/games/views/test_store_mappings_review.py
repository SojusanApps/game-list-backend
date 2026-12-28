"""Tests for reviewing many Store Mappings: search, the same-title filter and the bulk review."""

from typing import TYPE_CHECKING

import pytest
from model_bakery import baker
from rest_framework import status as http_status
from rest_framework.reverse import reverse

from game_list.games.models import Game, StoreMapping

if TYPE_CHECKING:
    from rest_framework.test import APIClient

    from game_list.users.models import User as UserModel

LIST_URL = "games:store-mappings-list"
BULK_URL = "games:store-mappings-bulk-review"


@pytest.fixture
def witcher() -> Game:
    """A game with an English and a Polish title."""
    return baker.make(Game, title_en="The Witcher 3: Wild Hunt", title_pl="Wiedźmin 3: Dziki Gon")


def _mapping(
    user: UserModel,
    game: Game | None,
    store_id: str,
    title: str,
    status: str = StoreMapping.Status.PENDING,
) -> StoreMapping:
    return StoreMapping.objects.create(
        platform="steam",
        store_id=store_id,
        store_title=title,
        game=game,
        not_a_game=game is None,
        submitted_by=user,
        status=status,
    )


@pytest.mark.django_db()
def test_same_title_ignores_case_and_punctuation(
    admin_authenticated_api_client: APIClient,
    user_fixture: UserModel,
    witcher: Game,
) -> None:
    """The store title may match either language; a longer title or a non-game does not match."""
    english = _mapping(user_fixture, witcher, "1", "THE WITCHER® 3 - Wild Hunt")
    polish = _mapping(user_fixture, witcher, "2", "Wiedzmin 3: Dziki Gon")
    longer = _mapping(user_fixture, witcher, "3", "The Witcher 3: Wild Hunt - Complete Edition")
    not_a_game = _mapping(user_fixture, None, "4", "Soundtrack")

    everything = admin_authenticated_api_client.get(reverse(LIST_URL)).data["results"]
    same = admin_authenticated_api_client.get(reverse(LIST_URL), {"same_title": "true"}).data["results"]
    different = admin_authenticated_api_client.get(reverse(LIST_URL), {"same_title": "false"}).data["results"]

    assert [item["same_title"] for item in everything] == [True, True, False, False]
    assert [item["id"] for item in same] == [english.pk, polish.pk]
    assert [item["id"] for item in different] == [longer.pk, not_a_game.pk]


@pytest.mark.django_db()
@pytest.mark.parametrize("search", ["sound", "9912", "dziki"])
def test_search_by_store_title_store_id_or_game(
    admin_authenticated_api_client: APIClient,
    user_fixture: UserModel,
    witcher: Game,
    search: str,
) -> None:
    """A part of any of the three texts finds the mapping."""
    _mapping(user_fixture, baker.make(Game, title_en="Other"), "1", "Other")
    game = witcher if search == "dziki" else None
    match = _mapping(user_fixture, game, "99123", "Hades Soundtrack")

    response = admin_authenticated_api_client.get(reverse(LIST_URL), {"search": search})

    assert [item["id"] for item in response.data["results"]] == [match.pk]


@pytest.mark.django_db()
def test_bulk_accept_skips_conflicts_and_reviewed_mappings(
    admin_authenticated_api_client: APIClient,
    user_fixture: UserModel,
    admin_user_fixture: UserModel,
    witcher: Game,
) -> None:
    """Agreeing mappings are accepted once; ones naming different games for a store id wait for an admin."""
    other_user: UserModel = baker.make("users.User")
    other_game: Game = baker.make(Game)
    agreed = _mapping(user_fixture, witcher, "1", "A")
    repeated = _mapping(other_user, witcher, "1", "A")
    conflicts = [_mapping(user_fixture, witcher, "2", "B"), _mapping(other_user, other_game, "2", "B")]
    reviewed = _mapping(user_fixture, witcher, "3", "C", status=StoreMapping.Status.REJECTED)
    ids = [mapping.pk for mapping in (agreed, repeated, *conflicts, reviewed)]

    response = admin_authenticated_api_client.post(
        reverse(BULK_URL),
        {"ids": ids, "decision": "accepted"},
        format="json",
    )

    assert response.status_code == http_status.HTTP_200_OK
    assert response.data == {"reviewed": 2, "skipped": 3}
    statuses = dict(StoreMapping.objects.values_list("pk", "status"))
    assert [statuses[pk] for pk in ids] == ["accepted", "rejected", "pending", "pending", "rejected"]
    agreed.refresh_from_db()
    assert agreed.reviewed_by == admin_user_fixture


@pytest.mark.django_db()
def test_bulk_reject_stores_the_reason(
    admin_authenticated_api_client: APIClient,
    user_fixture: UserModel,
    witcher: Game,
) -> None:
    """All selected mappings are rejected with the given reason; the others stay pending."""
    selected = [_mapping(user_fixture, witcher, store_id, "A") for store_id in ("1", "2")]
    left = _mapping(user_fixture, witcher, "3", "A")

    response = admin_authenticated_api_client.post(
        reverse(BULK_URL),
        {"ids": [mapping.pk for mapping in selected], "decision": "rejected", "rejection_reason": "Wrong game."},
        format="json",
    )

    assert response.data == {"reviewed": 2, "skipped": 0}
    rejected = StoreMapping.objects.filter(status=StoreMapping.Status.REJECTED, rejection_reason="Wrong game.")
    assert set(rejected) == set(selected)
    left.refresh_from_db()
    assert left.status == StoreMapping.Status.PENDING


@pytest.mark.django_db()
@pytest.mark.parametrize("payload", [{"ids": [], "decision": "accepted"}, {"ids": [1], "decision": "pending"}])
def test_bulk_review_validates_the_request(
    admin_authenticated_api_client: APIClient,
    payload: dict[str, object],
) -> None:
    """An empty selection or a decision that is not one is refused."""
    response = admin_authenticated_api_client.post(reverse(BULK_URL), payload, format="json")

    assert response.status_code == http_status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db()
def test_bulk_review_is_for_staff_only(api_client: APIClient, user_fixture: UserModel) -> None:
    """Ordinary users cannot review mappings."""
    api_client.force_authenticate(user=user_fixture)

    response = api_client.post(reverse(BULK_URL), {"ids": [1], "decision": "accepted"}, format="json")

    assert response.status_code == http_status.HTTP_403_FORBIDDEN
