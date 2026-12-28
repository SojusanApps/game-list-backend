"""Tests for the Collection reorder items endpoint."""

from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from django.urls import reverse
from model_bakery import baker
from rest_framework import status

if TYPE_CHECKING:
    from rest_framework.test import APIClient

    from game_list.collections.models import Collection, CollectionItem
    from game_list.users.models import User


@pytest.mark.django_db()
class TestCollectionReorderItems:
    """Tests for the reorder-items action in CollectionViewSet."""

    def test_reorder_items_success(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
    ) -> None:
        """Test successfully reordering items in a collection."""
        collection: Collection = baker.make("collections.Collection", user=user_fixture)
        item1: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=1)
        item3: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=3)

        # Move item3 to position 0 (beginning)
        url = reverse(
            "collections:collections-reorder-item",
            kwargs={"pk": collection.pk, "item_id": item3.pk},
        )
        data = {"position": 0}

        response = authenticated_api_client.post(url, data, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert "order" in response.data

        item3.refresh_from_db()
        item1.refresh_from_db()
        # item3's new order should be less than item1's order (it's now first)
        assert item3.order is not None
        assert item1.order is not None
        assert item3.order < item1.order

    def test_reorder_items_not_owner(
        self,
        authenticated_api_client: APIClient,
    ) -> None:
        """Test that a non-owner cannot reorder items in a private collection."""
        other_user: User = baker.make("users.User")
        collection: Collection = baker.make("collections.Collection", user=other_user, visibility="PRI")
        item: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=1)

        url = reverse(
            "collections:collections-reorder-item",
            kwargs={"pk": collection.pk, "item_id": item.pk},
        )
        data = {"position": 0}

        response = authenticated_api_client.post(url, data, format="json")

        assert response.status_code == status.HTTP_404_NOT_FOUND  # Because get_queryset filters it out

    def test_reorder_items_invalid_id(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
    ) -> None:
        """Test reordering with an item ID that doesn't belong to the collection."""
        collection: Collection = baker.make("collections.Collection", user=user_fixture)
        other_collection: Collection = baker.make("collections.Collection", user=user_fixture)
        other_item: CollectionItem = baker.make("collections.CollectionItem", collection=other_collection)

        url = reverse(
            "collections:collections-reorder-item",
            kwargs={"pk": collection.pk, "item_id": other_item.pk},
        )
        data = {"position": 0}

        response = authenticated_api_client.post(url, data, format="json")

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert "not found in this collection" in response.data["detail"]

    def test_reorder_items_collaborative(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
    ) -> None:
        """Test that a collaborator can reorder items in a collaborative collection."""
        owner: User = baker.make("users.User")
        collection: Collection = baker.make(
            "collections.Collection",
            user=owner,
            mode="C",  # COLLABORATIVE
            visibility="PUB",
        )
        collection.collaborators.add(user_fixture)
        item1: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=1)
        item2: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=2)

        url = reverse(
            "collections:collections-reorder-item",
            kwargs={"pk": collection.pk, "item_id": item2.pk},
        )
        data = {"position": 0}

        response = authenticated_api_client.post(url, data, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert "order" in response.data
        item2.refresh_from_db()
        item1.refresh_from_db()
        # item2 should now be before item1
        assert item2.order is not None
        assert item1.order is not None
        assert item2.order < item1.order

    def test_reorder_item_to_middle_position(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
    ) -> None:
        """Test reordering an item to the middle of a collection."""
        collection: Collection = baker.make("collections.Collection", user=user_fixture)
        item1: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=1)
        item2: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=2)
        item3: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=3)

        # Move item1 to position 1 (between item2 and item3 in the list without item1)
        # After excluding item1, the list is: [item2 at pos 0, item3 at pos 1]
        # Position 1 means "between pos 0 and pos 1", i.e., between item2 and item3
        url = reverse(
            "collections:collections-reorder-item",
            kwargs={"pk": collection.pk, "item_id": item1.pk},
        )
        data = {"position": 1}

        response = authenticated_api_client.post(url, data, format="json")

        assert response.status_code == status.HTTP_200_OK

        item1.refresh_from_db()
        item2.refresh_from_db()
        item3.refresh_from_db()
        # item1 should now be between item2 and item3
        assert item1.order is not None
        assert item2.order is not None
        assert item3.order is not None
        assert item2.order < item1.order < item3.order

    def test_reorder_item_to_end(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
    ) -> None:
        """Test reordering an item to the end of a collection."""
        collection: Collection = baker.make("collections.Collection", user=user_fixture)
        item1: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=1)
        item3: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=3)

        # Move item1 to the end (position 3 or higher)
        url = reverse(
            "collections:collections-reorder-item",
            kwargs={"pk": collection.pk, "item_id": item1.pk},
        )
        data = {"position": 10}  # Position beyond the end

        response = authenticated_api_client.post(url, data, format="json")

        assert response.status_code == status.HTTP_200_OK

        item1.refresh_from_db()
        item3.refresh_from_db()
        # item1 should now be after item3
        assert item1.order is not None
        assert item3.order is not None
        assert item1.order > item3.order

    def test_reorder_only_item_to_position_zero(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
    ) -> None:
        """Test that reordering the only item in a collection to position 0 defaults to order 1.0."""
        collection: Collection = baker.make("collections.Collection", user=user_fixture)
        item: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=5)

        url = reverse(
            "collections:collections-reorder-item",
            kwargs={"pk": collection.pk, "item_id": item.pk},
        )
        data = {"position": 0}

        response = authenticated_api_client.post(url, data, format="json")

        assert response.status_code == status.HTTP_200_OK
        item.refresh_from_db()
        assert item.order == Decimal("1.0")

    def test_reorder_only_item_to_position_beyond_end(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
    ) -> None:
        """Test that reordering the only item in a collection past the end defaults to order 1.0."""
        collection: Collection = baker.make("collections.Collection", user=user_fixture)
        item: CollectionItem = baker.make("collections.CollectionItem", collection=collection, order=5)

        url = reverse(
            "collections:collections-reorder-item",
            kwargs={"pk": collection.pk, "item_id": item.pk},
        )
        data = {"position": 10}

        response = authenticated_api_client.post(url, data, format="json")

        assert response.status_code == status.HTTP_200_OK
        item.refresh_from_db()
        assert item.order == Decimal("1.0")

    @pytest.mark.parametrize(
        ("orders", "position"),
        [
            pytest.param(["1", "5", "5", "7"], 1, id="between-equal-orders"),
            pytest.param(["3", "0", "1", "2"], 0, id="before-zero-left-by-bulk-reorder"),
            pytest.param(["3", "0", "1", "2"], 1, id="after-zero-left-by-bulk-reorder"),
            pytest.param(["3", "0.0000000001", "1", "2"], 0, id="no-room-at-the-top"),
            pytest.param(["3", "1", "1.0000000001", "2"], 1, id="no-room-in-the-middle"),
            pytest.param(["1", "2", None, None], 2, id="between-missing-orders"),
            pytest.param(["1", "2", None, None], 3, id="after-missing-orders"),
        ],
    )
    def test_item_lands_at_the_requested_position(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
        orders: list[str | None],
        position: int,
    ) -> None:
        """The first item lands exactly where asked, and the others keep their order among themselves."""
        collection: Collection = baker.make("collections.Collection", user=user_fixture)
        moving: int
        others: list[int]
        moving, *others = [
            baker.make("collections.CollectionItem", collection=collection, order=order and Decimal(order)).pk
            for order in orders
        ]

        url = reverse("collections:collections-reorder-item", kwargs={"pk": collection.pk, "item_id": moving})
        response = authenticated_api_client.post(url, {"position": position}, format="json")

        assert response.status_code == status.HTTP_200_OK
        items = authenticated_api_client.get(
            reverse("collections:collection-items-list"),
            {"collection": collection.pk},
        ).data["results"]
        expected: list[int] = [*others[:position], moving, *others[position:]]
        assert [item["id"] for item in items] == expected
        assert [item["rank"] for item in items] == [1, 2, 3, 4]

    def test_repeated_moves_never_run_out_of_room(
        self,
        authenticated_api_client: APIClient,
        user_fixture: User,
    ) -> None:
        """Every move to the top halves the first order, which must not get stuck at zero."""
        collection: Collection = baker.make("collections.Collection", user=user_fixture)
        first: int
        second: int
        first, second = (
            baker.make("collections.CollectionItem", collection=collection, order=order).pk for order in (1, 2)
        )
        for _ in range(40):
            first, second = second, first
            url = reverse("collections:collections-reorder-item", kwargs={"pk": collection.pk, "item_id": first})
            authenticated_api_client.post(url, {"position": 0}, format="json")
            ids = list(collection.items.order_by("order").values_list("pk", flat=True))
            assert ids == [first, second]
