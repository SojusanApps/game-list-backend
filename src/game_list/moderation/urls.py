"""This module contains the urls used within the moderation application."""

from django.urls import include, path
from rest_framework import routers

from game_list.moderation.views import QueueCountsView, ReportViewSet

app_name = "moderation"

router = routers.SimpleRouter()
router.register("reports", ReportViewSet, basename="reports")

urlpatterns = [
    path("queue-counts/", QueueCountsView.as_view(), name="queue-counts"),
    path("", include(router.urls)),
]
