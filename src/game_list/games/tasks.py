"""Tasks for the games app."""

import logging

from celery import shared_task
from django.core.management import call_command
from django.db import transaction

from game_list.games.models import GameStats

logger = logging.getLogger(__name__)


# How many "average" votes every game starts with in the ranking. It keeps a game with a single 10
# from outranking games that many people scored highly; its effect fades as real scores come in.
RANKING_PRIOR_VOTES = 5


@shared_task
def recalculate_ranks() -> None:
    """Recalculate rank_position and popularity.

    Only games somebody scored get a `rank_position`, and only games on somebody's list get a `popularity`;
    for the others both stay null, because a position among unscored games would mean nothing.
    """
    scored = list(GameStats.objects.filter(score_count__gt=0))
    total_score = sum(stat.score_sum for stat in scored)
    total_votes = sum(stat.score_count for stat in scored)
    mean_score = total_score / total_votes if total_votes else 0

    def weighted_score(stat: GameStats) -> float:
        """Average score pulled towards the mean of all scores while the game has few votes."""
        return (stat.score_sum + RANKING_PRIOR_VOTES * mean_score) / (stat.score_count + RANKING_PRIOR_VOTES)

    scored.sort(key=lambda stat: (-weighted_score(stat), -stat.score_count, stat.game_id))
    for position, stat in enumerate(scored, start=1):
        stat.rank_position = position

    listed = list(GameStats.objects.filter(members_count__gt=0).order_by("-members_count", "game_id"))
    for position, stat in enumerate(listed, start=1):
        stat.popularity = position

    with transaction.atomic():
        GameStats.objects.filter(score_count=0, rank_position__isnull=False).update(rank_position=None)
        GameStats.objects.filter(members_count=0, popularity__isnull=False).update(popularity=None)
        GameStats.objects.bulk_update(scored, ["rank_position"], batch_size=1000)
        GameStats.objects.bulk_update(listed, ["popularity"], batch_size=1000)

    logger.info("Recalculated ranks for %d games and popularity for %d games.", len(scored), len(listed))


@shared_task
def nightly_igdb_import_and_recalculate() -> None:
    """Import all data from IGDB then recalculate game statistics."""
    call_command(
        "import_data_from_igdb",
        "platforms",
        "genres",
        "game_modes",
        "player_perspectives",
        "game_engines",
        "game_types",
        "game_statuses",
        "external_game_sources",
        "external_games",
        "companies",
        "games",
    )
    call_command("recalculate_stats")
