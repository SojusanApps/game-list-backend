"""This module contains the viewsets for moderation related interactions."""

from typing import TYPE_CHECKING, Self, cast

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.mixins import CreateModelMixin, ListModelMixin, RetrieveModelMixin
from rest_framework.permissions import IsAdminUser, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import GenericViewSet

from game_list.games.models import StoreMapping, TranslationSuggestion
from game_list.moderation.filters import ReportFilterSet
from game_list.moderation.models import Report
from game_list.moderation.serializers import (
    QueueCountsSerializer,
    ReportCreateSerializer,
    ReportDecisionSerializer,
    ReportDirectModerateSerializer,
    ReportQueueItemSerializer,
    ReportRejectSerializer,
    ReportSerializer,
)

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from rest_framework.request import Request

    from game_list.moderation.models import ReportQuerySet


REPORT_FILTER_PARAMETERS = [
    OpenApiParameter(
        name="id",
        description="Filter by exact report ID.",
    ),
    OpenApiParameter(
        name="target_type",
        description=(
            "Filter by what the report targets. Accepted values: avatar, username, review, "
            "translation_suggestion, game_list_note, collection, collection_item_note."
        ),
    ),
    OpenApiParameter(
        name="source",
        description="Filter by how the report came to exist. Accepted values: user_submitted, admin_direct.",
    ),
    OpenApiParameter(
        name="status",
        description="Filter by lifecycle status. Accepted values: pending, accepted, rejected.",
    ),
    OpenApiParameter(
        name="reported_by",
        description="Filter by the ID of the user who filed the report.",
    ),
    OpenApiParameter(
        name="reported_user",
        description="Filter by the ID of the user whose content or profile field was reported.",
    ),
]


@extend_schema_view(
    list=extend_schema(
        description=(
            "List reports. A non-staff user only sees reports they personally filed; "
            "is_staff users see every report, regardless of who filed it."
        ),
        parameters=REPORT_FILTER_PARAMETERS,
    ),
    retrieve=extend_schema(
        description="Retrieve a single report by ID.",
    ),
)
class ReportViewSet(GenericViewSet[Report], ListModelMixin, RetrieveModelMixin, CreateModelMixin):
    """A ViewSet for submitting and reviewing reports."""

    queryset = Report.objects.select_related("reported_by", "reported_user", "reviewed_by")
    permission_classes = (IsAuthenticated,)
    filterset_class = ReportFilterSet

    def get_serializer_class(
        self: Self,
    ) -> type[ReportCreateSerializer | ReportDirectModerateSerializer | ReportSerializer]:
        """Get the serializer class for the report viewset."""
        if self.action == "create":
            return ReportCreateSerializer
        if self.action == "direct_moderate":
            return ReportDirectModerateSerializer
        return ReportSerializer

    def get_queryset(self: Self) -> QuerySet[Report]:
        """Scope visible reports: staff see everything, everyone else sees only what they filed."""
        user = self.request.user
        queryset: QuerySet[Report] = super().get_queryset()

        if not user.is_authenticated:
            return queryset.none()

        if user.is_staff:
            return queryset

        return queryset.filter(reported_by=user)

    @extend_schema(
        description=(
            "List the review queue (admin only): one item per decision to make. Pending reports about the same "
            "target form one item, the oldest of them, with the others in `related_reports`; accepting or rejecting "
            "it closes them all. Reports closed together are listed as one item too."
        ),
        parameters=REPORT_FILTER_PARAMETERS,
        responses=ReportQueueItemSerializer(many=True),
    )
    @action(detail=False, methods=["get"], permission_classes=[IsAdminUser])
    def queue(self: Self, request: Request) -> Response:  # noqa: ARG002
        """List the reports by decision, with everything an admin needs to make it."""
        reports = cast("ReportQuerySet", self.filter_queryset(self.get_queryset()))
        queryset = (
            reports.one_per_decision()
            .select_related(
                "target_review__game",
                "target_translation_suggestion__game",
                "target_game_list__game",
                "target_collection",
                "target_collection_item__collection",
            )
            .prefetch_related("reported_user__warnings")
        )
        page = self.paginate_queryset(queryset) or []
        related_ids = {pk for report in page for pk in report.report_ids} - {report.pk for report in page}
        related = Report.objects.select_related("reported_by").in_bulk(related_ids)
        context = {**self.get_serializer_context(), "related_reports": related}
        return self.get_paginated_response(ReportQueueItemSerializer(page, many=True, context=context).data)

    @extend_schema(responses={201: ReportDecisionSerializer})
    @action(detail=False, methods=["post"], url_path="direct-moderate", permission_classes=[IsAdminUser])
    def direct_moderate(self: Self, request: Request) -> Response:
        """Admin fast lane: create and immediately accept a report, skipping the pending queue.

        Sweeps and closes any other pending reports already filed against the exact same target,
        without issuing them an additional warning. Refuses staff targets and already-moderated targets.
        """
        if not request.user.is_authenticated:
            return Response(status=status.HTTP_401_UNAUTHORIZED)

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        report = serializer.save()
        output_serializer = ReportDecisionSerializer(report, context=self.get_serializer_context())
        return Response(output_serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: ReportDecisionSerializer})
    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def accept(self: Self, request: Request, pk: str | None = None) -> Response:  # noqa: ARG002
        """Accept a pending report: flag the target as moderated and issue one warning.

        Every other pending report about the same target is accepted with it, without another warning.
        """
        if not request.user.is_authenticated:
            return Response(status=status.HTTP_401_UNAUTHORIZED)

        report = self.get_object()
        report.accept(request.user)
        serializer = ReportDecisionSerializer(report, context=self.get_serializer_context())
        return Response(serializer.data)

    @extend_schema(request=ReportRejectSerializer, responses={200: ReportDecisionSerializer})
    @action(detail=True, methods=["post"], permission_classes=[IsAdminUser])
    def reject(self: Self, request: Request, pk: str | None = None) -> Response:  # noqa: ARG002
        """Reject a pending report and every other pending one about the same target.

        No flag changes, no warning, no notification.
        """
        if not request.user.is_authenticated:
            return Response(status=status.HTTP_401_UNAUTHORIZED)

        report = self.get_object()
        reason_serializer = ReportRejectSerializer(data=request.data)
        reason_serializer.is_valid(raise_exception=True)
        report.reject(request.user, rejection_reason=reason_serializer.validated_data["rejection_reason"])
        serializer = ReportDecisionSerializer(report, context=self.get_serializer_context())
        return Response(serializer.data)


class QueueCountsView(APIView):
    """How much work waits in the review queues of the admin panel."""

    permission_classes = (IsAdminUser,)

    @extend_schema(
        description="Count the decisions waiting for an admin in each review queue (admin only).",
        responses=QueueCountsSerializer,
    )
    def get(self: Self, request: Request) -> Response:  # noqa: ARG002
        """Count the pending items of each queue."""
        counts = {
            "reports": Report.objects.filter(status=Report.StatusChoices.PENDING).one_per_decision().count(),
            "translation_suggestions": TranslationSuggestion.objects.filter(
                status=TranslationSuggestion.Status.PENDING,
            ).count(),
            "store_mappings": StoreMapping.objects.filter(status=StoreMapping.Status.PENDING).count(),
        }
        return Response(QueueCountsSerializer(counts).data)
