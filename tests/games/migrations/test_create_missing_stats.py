"""Tests for the `create_missing_stats` RunPython function of the ordering-indexes migration."""

import importlib

import pytest
from django.apps import apps
from model_bakery import baker

from game_list.games.models import Game, GameStats

_migration = importlib.import_module("game_list.games.migrations.0009_game_stats_ordering_indexes")


@pytest.mark.django_db()
def test_create_missing_stats_fills_gaps_and_keeps_existing_rows() -> None:
    """A game without a stats row gets one, and the rows that exist are left as they are."""
    with_stats = baker.make(Game)
    without_stats = baker.make(Game)
    GameStats.objects.filter(game=with_stats).update(members_count=3)
    GameStats.objects.filter(game=without_stats).delete()

    _migration.create_missing_stats(apps, None)

    assert GameStats.objects.get(game=with_stats).members_count == 3  # noqa: PLR2004
    assert GameStats.objects.get(game=without_stats).members_count == 0
