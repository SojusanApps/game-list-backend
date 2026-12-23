"""Tests for the games app fuzzy title search helpers."""

import pytest
from model_bakery import baker

from game_list.games.models import Game, GameType
from game_list.games.search import query_variants, ranked_title_match_pks, score_title_match


def test_score_title_match_returns_zero_for_empty_query() -> None:
    """An empty normalized query scores 0.0 against any title."""
    assert score_title_match("", "half life") == 0.0


def test_score_title_match_returns_zero_for_empty_title() -> None:
    """An empty normalized title scores 0.0 against any query."""
    assert score_title_match("half life", "") == 0.0


def test_ranked_title_match_pks_returns_empty_list_for_blank_value() -> None:
    """A value that normalizes to an empty string short-circuits before touching the queryset."""
    assert ranked_title_match_pks(Game.objects.all(), "   ") == []


def test_query_variants_expand_aliases_and_swap_numerals() -> None:
    """A series abbreviation is expanded and sequel numbers are tried in both notations."""
    assert set(query_variants("gta 5")) == {"gta 5", "gta v", "grand theft auto 5", "grand theft auto v"}


def test_query_variants_leave_plain_queries_and_leading_numerals_alone() -> None:
    """Most queries have one spelling, and a leading numeral is part of the name, not a sequel number."""
    assert query_variants("half life") == {"half life": 1.0}
    assert set(query_variants("v rising")) == {"v rising"}


@pytest.mark.django_db()
def test_ranked_title_match_finds_game_by_abbreviation_and_numeral() -> None:
    """The query "gta 5" finds Grand Theft Auto V and puts it before the other games of the series."""
    baker.make(Game, title_en="Grand Theft Auto IV", title_pl="")
    fifth = baker.make(Game, title_en="Grand Theft Auto V", title_pl="")
    baker.make(Game, title_en="Grand Theft Auto V: Story Mode", title_pl="")

    assert ranked_title_match_pks(Game.objects.all(), "gta 5")[0] == fifth.pk


@pytest.mark.django_db()
def test_ranked_title_match_puts_main_game_before_its_additions() -> None:
    """Among equally good matches the main game comes first, even when a DLC has more members."""
    main_type = baker.make(GameType, igdb_id=0)
    dlc_type = baker.make(GameType, igdb_id=1)
    dlc = baker.make(Game, title_en="The Witcher 3: Blood and Wine", title_pl="", game_type=dlc_type)
    main = baker.make(Game, title_en="The Witcher 3: Wild Hunt", title_pl="", game_type=main_type)
    dlc.stats.members_count = 10
    dlc.stats.save()

    assert ranked_title_match_pks(Game.objects.all(), "witcher 3") == [main.pk, dlc.pk]


@pytest.mark.django_db()
def test_ranked_title_match_order_is_stable_for_ties() -> None:
    """Games that tie on everything else are ordered by pk, so pages never overlap."""
    games = [baker.make(Game, title_en="Tie", title_pl="", slug=f"tie-{index}") for index in range(5)]

    assert ranked_title_match_pks(Game.objects.all(), "tie") == sorted(game.pk for game in games)
