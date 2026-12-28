"""Keeping the `GameStats` of games in step with users' game lists."""

from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Avg, Count, Sum

from game_list.games.models import GameList, GameStats

if TYPE_CHECKING:
    from collections.abc import Collection


def refresh_game_stats(game_ids: Collection[int]) -> None:
    """Recalculate the scores and the members count of the games from the game list entries they are in."""
    with transaction.atomic():
        GameStats.objects.bulk_create([GameStats(game_id=game_id) for game_id in game_ids], ignore_conflicts=True)
        # `order_by` clears the default ordering, which would split the groups.
        rows = (
            GameList.objects.filter(game_id__in=game_ids)
            .order_by()
            .values("game_id")
            .annotate(
                total_score=Sum("score"),
                count_score=Count("score"),
                avg_score=Avg("score"),
                total_members=Count("id"),
            )
        )
        aggregates: dict[int, dict[str, Any]] = {row["game_id"]: dict(row) for row in rows}
        # Locked in a fixed order, so two imports of the same games cannot deadlock.
        all_stats = list(GameStats.objects.select_for_update().filter(game_id__in=game_ids).order_by("game_id"))
        for stats in all_stats:
            row = aggregates.get(stats.game_id, {})
            stats.score_sum = row.get("total_score") or 0
            stats.score_count = row.get("count_score") or 0
            stats.average_score = row.get("avg_score") or 0
            stats.members_count = row.get("total_members") or 0
        GameStats.objects.bulk_update(
            all_stats,
            ["score_sum", "score_count", "average_score", "members_count"],
            batch_size=1000,
        )
