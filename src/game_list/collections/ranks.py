"""The place of a collection item among the items of its collection."""

from decimal import Decimal

from django.db.models import Count, DecimalField, F, IntegerField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce

from game_list.collections.models import CollectionItem

# Items without an order come last. More than the `order` column can hold.
_AFTER_ALL = Value(Decimal(10**10), output_field=DecimalField(max_digits=21, decimal_places=10))


def item_rank() -> Coalesce:
    """Build the 1-based place of an item within its collection and tier.

    It counts the items before it, so it stays the same when the list itself is filtered or sorted differently.
    """
    items_before = (
        CollectionItem.objects.filter(collection=OuterRef("collection"), tier=OuterRef("tier"))
        .annotate(place=Coalesce("order", _AFTER_ALL), outer_place=Coalesce(OuterRef("order"), _AFTER_ALL))
        .filter(Q(place__lt=F("outer_place")) | Q(place=F("outer_place"), id__lt=OuterRef("id")))
        .order_by()
        .values("collection")
        .annotate(rank=Count("id") + 1)
        .values("rank")
    )
    return Coalesce(Subquery(items_before, output_field=IntegerField()), 1)
