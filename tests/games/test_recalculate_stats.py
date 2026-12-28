"""Tests for the `recalculate_stats` management command."""

from decimal import Decimal

import pytest
from django.core.management import call_command
from model_bakery import baker

from game_list.games.models import Game, GameList, GameListStatus, GameStats


@pytest.mark.django_db()
def test_recalculate_stats_creates_missing_gamestats() -> None:
    """A game whose GameStats row was deleted gets a fresh, zeroed GameStats row created."""
    game = baker.make(Game)
    GameStats.objects.filter(game=game).delete()
    assert not GameStats.objects.filter(game=game).exists()

    call_command("recalculate_stats")

    stats = GameStats.objects.get(game=game)
    assert stats.score_sum == 0
    assert stats.score_count == 0
    assert stats.average_score == 0
    assert stats.members_count == 0


@pytest.mark.django_db()
def test_recalculate_stats_computes_aggregate_math_from_gamelist_scores() -> None:
    """The command recomputes score_sum/score_count/average_score/members_count from GameList rows."""
    game = baker.make(Game)
    baker.make(GameList, game=game, score=10, status=GameListStatus.COMPLETED, _quantity=1)
    baker.make(GameList, game=game, score=8, status=GameListStatus.COMPLETED, _quantity=1)
    baker.make(GameList, game=game, score=6, status=GameListStatus.PLAYING, _quantity=1)
    # Corrupt the stats that the GameList signals already computed, to prove the command
    # genuinely recomputes them rather than relying on the values being right already.
    GameStats.objects.filter(game=game).update(score_sum=0, score_count=0, average_score=0, members_count=0)

    call_command("recalculate_stats")

    stats = GameStats.objects.get(game=game)
    assert stats.score_sum == 24  # noqa: PLR2004
    assert stats.score_count == 3  # noqa: PLR2004
    assert stats.average_score == Decimal("8.00")
    assert stats.members_count == 3  # noqa: PLR2004


@pytest.mark.django_db()
def test_recalculate_stats_counts_not_planned_entries() -> None:
    """A Not planned entry's score still counts toward score_sum/score_count/members_count (ADR-0020)."""
    game = baker.make(Game)
    baker.make(GameList, game=game, score=10, status=GameListStatus.COMPLETED, _quantity=1)
    baker.make(GameList, game=game, score=4, status=GameListStatus.NOT_PLANNED, _quantity=1)
    GameStats.objects.filter(game=game).update(score_sum=0, score_count=0, average_score=0, members_count=0)

    call_command("recalculate_stats")

    stats = GameStats.objects.get(game=game)
    assert stats.score_sum == 14  # noqa: PLR2004
    assert stats.score_count == 2  # noqa: PLR2004
    assert stats.average_score == Decimal("7.00")
    assert stats.members_count == 2  # noqa: PLR2004


@pytest.mark.django_db()
def test_recalculate_stats_resets_to_zero_when_no_gamelist_entries() -> None:
    """A game with stale nonzero GameStats but no GameList entries gets reset to zero."""
    game = baker.make(Game)
    GameStats.objects.filter(game=game).update(
        score_sum=50,
        score_count=5,
        average_score=Decimal("10.00"),
        members_count=5,
    )

    call_command("recalculate_stats")

    stats = GameStats.objects.get(game=game)
    assert stats.score_sum == 0
    assert stats.score_count == 0
    assert stats.average_score == 0
    assert stats.members_count == 0


@pytest.mark.django_db()
def test_recalculate_stats_also_recalculates_ranks() -> None:
    """After recomputing aggregates, the command also assigns rank_position and popularity."""
    game = baker.make(Game)
    baker.make(GameList, game=game, score=10, status=GameListStatus.COMPLETED)

    call_command("recalculate_stats")

    stats = GameStats.objects.get(game=game)
    assert stats.rank_position == 1
    assert stats.popularity == 1


@pytest.mark.django_db()
def test_recalculate_stats_leaves_unscored_and_unlisted_games_without_ranks() -> None:
    """A game nobody scored has no rank_position and one on nobody's list has no popularity, even if stale."""
    unlisted, unscored = baker.make(Game, _quantity=2)
    baker.make(GameList, game=unscored, score=None, status=GameListStatus.PLAN_TO_PLAY)
    GameStats.objects.update(rank_position=7, popularity=7)

    call_command("recalculate_stats")

    unlisted_stats = GameStats.objects.get(game=unlisted)
    unscored_stats = GameStats.objects.get(game=unscored)
    assert (unlisted_stats.rank_position, unlisted_stats.popularity) == (None, None)
    assert (unscored_stats.rank_position, unscored_stats.popularity) == (None, 1)


@pytest.mark.django_db()
def test_recalculate_stats_does_not_let_a_single_ten_win() -> None:
    """A game many people rated 9 ranks above a game with a single 10."""
    single, proven, weak = baker.make(Game, _quantity=3)
    baker.make(GameList, game=single, score=10, status=GameListStatus.COMPLETED)
    baker.make(GameList, game=proven, score=9, status=GameListStatus.COMPLETED, _quantity=10)
    baker.make(GameList, game=weak, score=4, status=GameListStatus.COMPLETED, _quantity=5)

    call_command("recalculate_stats")

    ranked = GameStats.objects.order_by("rank_position").values_list("game_id", flat=True)
    assert list(ranked) == [proven.pk, single.pk, weak.pk]
