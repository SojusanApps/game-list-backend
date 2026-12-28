"""Test the admin review queue: one item per decision, and the counts shown in the admin panel."""

from typing import TYPE_CHECKING

import pytest
from model_bakery import baker
from rest_framework import status
from rest_framework.reverse import reverse

from game_list.games.models import GameReview, StoreMapping, TranslationSuggestion
from game_list.moderation.models import ModerationWarning, Report, ReportTargetType

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_django import DjangoAssertNumQueries
    from rest_framework.test import APIClient

    from game_list.collections.models import CollectionItem
    from game_list.games.models import GameList
    from game_list.users.models import User as UserModel

QUEUE_URL = "moderation:reports-queue"
REPORT_COUNT = 8


@pytest.fixture
def reporters() -> list[UserModel]:
    """Two users who report the same content."""
    return [baker.make("users.User", username=name, email=f"{name}@email.com") for name in ("first", "second")]


@pytest.mark.django_db()
def test_queue_groups_pending_reports_of_one_target(
    admin_authenticated_api_client: APIClient,
    other_user_fixture: UserModel,
    other_user_game_review_fixture: GameReview,
    reporters: list[UserModel],
    make_review_report: Callable[..., Report],
) -> None:
    """Two reports about one review form one item; a report about another target stays separate."""
    first, second = [make_review_report(user, other_user_game_review_fixture) for user in reporters]
    username_report = Report.objects.create(
        target_type=ReportTargetType.USERNAME,
        reported_by=reporters[0],
        reported_user=other_user_fixture,
        reason="Impersonation.",
    )

    response = admin_authenticated_api_client.get(reverse(QUEUE_URL), {"status": "pending"})

    assert response.status_code == status.HTTP_200_OK
    review_item, username_item = response.data["results"]
    game = other_user_game_review_fixture.game
    assert review_item["id"] == first.pk
    assert [related["id"] for related in review_item["related_reports"]] == [second.pk]
    assert review_item["target_page"] == {
        "page": "game_reviews",
        "id": game.pk,
        "slug": game.slug or "",
        "title": game.title,
    }
    assert username_item["id"] == username_report.pk
    assert username_item["related_reports"] == []
    assert username_item["target_page"]["page"] == "profile"


@pytest.mark.django_db()
def test_queue_points_at_the_pages_of_notes(
    admin_authenticated_api_client: APIClient,
    user_fixture: UserModel,
    other_user_fixture: UserModel,
    other_user_game_list_fixture: GameList,
    other_user_collection_item_fixture: CollectionItem,
) -> None:
    """A game list note is shown on its owner's list, a collection note in the collection."""
    common = {"reported_by": user_fixture, "reported_user": other_user_fixture, "reason": "Harassment."}
    Report.objects.create(
        target_type=ReportTargetType.GAME_LIST_NOTE,
        target_game_list=other_user_game_list_fixture,
        **common,
    )
    Report.objects.create(
        target_type=ReportTargetType.COLLECTION_ITEM_NOTE,
        target_collection_item=other_user_collection_item_fixture,
        **common,
    )

    results = admin_authenticated_api_client.get(reverse(QUEUE_URL)).data["results"]

    pages = [(item["target_page"]["page"], item["target_page"]["id"]) for item in results]
    collection = other_user_collection_item_fixture.collection
    assert pages == [("game_list", other_user_fixture.pk), ("collection", collection.pk)]


@pytest.mark.django_db()
def test_accept_closes_duplicates_with_one_warning(
    admin_authenticated_api_client: APIClient,
    other_user_fixture: UserModel,
    other_user_game_review_fixture: GameReview,
    reporters: list[UserModel],
    make_review_report: Callable[..., Report],
) -> None:
    """Accepting one of two reports about a review closes both and warns the author once."""
    first, second = [make_review_report(user, other_user_game_review_fixture) for user in reporters]

    response = admin_authenticated_api_client.post(reverse("moderation:reports-accept", kwargs={"pk": second.pk}))

    assert response.status_code == status.HTTP_200_OK
    assert response.data["reported_user_warning_count"] == 1
    assert response.data["reported_user_is_banned"] is False
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.status == second.status == Report.StatusChoices.ACCEPTED
    assert first.reviewed_at == second.reviewed_at
    assert ModerationWarning.objects.get(user=other_user_fixture).report == second
    accepted = admin_authenticated_api_client.get(reverse(QUEUE_URL), {"status": "accepted"})
    assert accepted.data["count"] == 1


@pytest.mark.django_db()
def test_accept_of_a_leftover_duplicate_does_not_warn_again(
    admin_user_fixture: UserModel,
    other_user_fixture: UserModel,
    other_user_game_review_fixture: GameReview,
    reporters: list[UserModel],
    make_review_report: Callable[..., Report],
) -> None:
    """A report left pending from before its target was moderated warns nobody; one filed later does."""
    leftover = make_review_report(reporters[0], other_user_game_review_fixture)
    decided = make_review_report(reporters[1], other_user_game_review_fixture)
    decided.accept(admin_user_fixture)
    Report.objects.filter(pk=leftover.pk).update(status=Report.StatusChoices.PENDING, reviewed_at=None)
    leftover.refresh_from_db()

    assert leftover.accept(admin_user_fixture) is None
    assert ModerationWarning.objects.filter(user=other_user_fixture).count() == 1

    later = make_review_report(reporters[0], other_user_game_review_fixture)
    assert later.accept(admin_user_fixture) is not None


@pytest.mark.django_db()
def test_reject_closes_duplicates(
    admin_authenticated_api_client: APIClient,
    other_user_game_review_fixture: GameReview,
    reporters: list[UserModel],
    make_review_report: Callable[..., Report],
) -> None:
    """Rejecting one of two reports about a review rejects both with the same reason."""
    first, second = [make_review_report(user, other_user_game_review_fixture) for user in reporters]

    admin_authenticated_api_client.post(
        reverse("moderation:reports-reject", kwargs={"pk": first.pk}),
        {"rejection_reason": "Not a violation."},
        format="json",
    )

    second.refresh_from_db()
    assert second.status == Report.StatusChoices.REJECTED
    assert second.rejection_reason == "Not a violation."
    assert not ModerationWarning.objects.exists()


@pytest.mark.django_db()
@pytest.mark.parametrize(("warnings", "is_staff", "expected"), [(1, False, False), (2, False, True), (2, True, False)])
def test_queue_announces_the_ban(
    admin_authenticated_api_client: APIClient,
    user_fixture: UserModel,
    other_user_fixture: UserModel,
    other_user_game_review_fixture: GameReview,
    make_review_report: Callable[..., Report],
    warnings: int,
    is_staff: bool,  # noqa: FBT001
    expected: bool,  # noqa: FBT001
) -> None:
    """The queue tells beforehand whether accepting bans the user, and accepting does exactly that."""
    other_user_fixture.is_staff = is_staff
    other_user_fixture.save()
    for _ in range(warnings):
        past = make_review_report(user_fixture, baker.make(GameReview, user=other_user_fixture))
        Report.objects.filter(pk=past.pk).update(status=Report.StatusChoices.ACCEPTED)
        ModerationWarning.objects.create(user=other_user_fixture, report=past)
    report = make_review_report(user_fixture, other_user_game_review_fixture)

    item = admin_authenticated_api_client.get(reverse(QUEUE_URL), {"status": "pending"}).data["results"][0]
    accepted = admin_authenticated_api_client.post(reverse("moderation:reports-accept", kwargs={"pk": report.pk}))

    assert item["reported_user_warning_count"] == warnings
    assert item["accepting_bans_user"] is expected
    assert accepted.data["reported_user_is_banned"] is expected


@pytest.mark.django_db()
def test_queue_query_count_does_not_grow(
    admin_authenticated_api_client: APIClient,
    user_fixture: UserModel,
    make_review_report: Callable[..., Report],
    django_assert_max_num_queries: DjangoAssertNumQueries,
) -> None:
    """Listing the queue takes the same few queries however many reports there are."""
    authors: list[UserModel] = baker.make("users.User", _quantity=REPORT_COUNT)
    for author in authors:
        make_review_report(user_fixture, baker.make(GameReview, user=author), reported_user=author)

    with django_assert_max_num_queries(6):
        response = admin_authenticated_api_client.get(reverse(QUEUE_URL))

    assert response.data["count"] == REPORT_COUNT


@pytest.mark.django_db()
def test_queue_counts(
    admin_authenticated_api_client: APIClient,
    other_user_game_review_fixture: GameReview,
    other_user_translation_suggestion_fixture: TranslationSuggestion,
    reporters: list[UserModel],
    make_review_report: Callable[..., Report],
) -> None:
    """Counts cover pending items only, and duplicate reports count as one decision."""
    for user in reporters:
        make_review_report(user, other_user_game_review_fixture)
    for store_id, mapping_status in (("1", "pending"), ("2", "pending"), ("3", "rejected")):
        StoreMapping.objects.create(
            platform="steam",
            store_id=store_id,
            game=other_user_translation_suggestion_fixture.game,
            submitted_by=reporters[0],
            status=mapping_status,
        )

    response = admin_authenticated_api_client.get(reverse("moderation:queue-counts"))

    assert response.data == {"reports": 1, "translation_suggestions": 1, "store_mappings": 2}


@pytest.mark.django_db()
@pytest.mark.parametrize("url_name", [QUEUE_URL, "moderation:queue-counts"])
def test_queue_is_for_staff_only(api_client: APIClient, user_fixture: UserModel, url_name: str) -> None:
    """Ordinary users see neither the queue nor the counts."""
    api_client.force_authenticate(user=user_fixture)

    assert api_client.get(reverse(url_name)).status_code == status.HTTP_403_FORBIDDEN
