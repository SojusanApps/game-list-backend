"""Pagination of the game catalogue."""

from typing import TYPE_CHECKING, Self, cast

from django.core.paginator import Page, Paginator
from rest_framework.pagination import PageNumberPagination

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from game_list.games.models import Game

# From this many results on, walking a `GameStats` index finds a page of them sooner than sorting them all does. With
# fewer, most of the walked games would not match the filters.
INDEX_WALK_MIN_COUNT = 10_000


class GamePaginator(Paginator["Game"]):
    """A paginator that lets the database read a page of a large, rank-ordered result from an index."""

    def page(self: Self, number: int | str) -> Page[Game]:
        """Return the page with the given 1-based number.

        Every game has a stats row. Saying so turns the outer join with `GameStats` into an inner one, and only then
        can the database follow the order of its indexes instead of sorting every game found.
        """
        if self.count >= INDEX_WALK_MIN_COUNT:
            self.object_list = cast("QuerySet[Game]", self.object_list).filter(stats__isnull=False)
        return super().page(number)


class GamePagination(PageNumberPagination):
    """Page-number pagination for lists of games."""

    django_paginator_class = GamePaginator
