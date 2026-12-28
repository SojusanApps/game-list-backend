"""This module contains the serializers for moderation related data."""

from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple, Self

from django.db import models, transaction
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from game_list.collections.models import Collection
from game_list.games.models import Game
from game_list.moderation.models import Report, ReportTargetType, is_target_already_moderated
from game_list.users.models import User
from game_list.users.serializers import UserSimpleSerializer

if TYPE_CHECKING:
    from collections.abc import Callable


class _TargetSpec(NamedTuple):
    """How to handle one target_type at create time: which attrs key holds the target, and how to read it."""

    field: str
    get_owner: Callable[[Any], Any]
    get_value: Callable[[Any], str]


_TARGET_SPECS: dict[str, _TargetSpec] = {
    ReportTargetType.REVIEW: _TargetSpec("target_review", lambda t: t.user, lambda t: t.review),
    ReportTargetType.GAME_LIST_NOTE: _TargetSpec("target_game_list", lambda t: t.user, lambda t: t.description),
    ReportTargetType.TRANSLATION_SUGGESTION: _TargetSpec(
        "target_translation_suggestion",
        lambda t: t.submitted_by,
        lambda t: t.proposed_value,
    ),
    ReportTargetType.COLLECTION: _TargetSpec(
        "target_collection",
        lambda t: t.user,
        lambda t: f"name: {t.name}\ndescription: {t.description}",
    ),
    ReportTargetType.COLLECTION_ITEM_NOTE: _TargetSpec(
        "target_collection_item",
        lambda t: t.added_by,
        lambda t: t.description,
    ),
    # AVATAR/USERNAME target a User directly - no content row, no target FK. The "target" the
    # client supplies IS the reported user, so field points at reported_user itself and get_owner
    # is the identity function.
    ReportTargetType.AVATAR: _TargetSpec("reported_user", lambda t: t, lambda _t: ""),
    ReportTargetType.USERNAME: _TargetSpec("reported_user", lambda t: t, lambda t: t.username),
}


class ReportTargetPage(models.TextChoices):
    """The pages that show content a report can target."""

    PROFILE = "profile", "Profile"
    GAME = "game", "Game"
    GAME_REVIEWS = "game_reviews", "Game reviews"
    GAME_LIST = "game_list", "Game list"
    COLLECTION = "collection", "Collection"


class ReportSerializer(serializers.ModelSerializer[Report]):
    """A serializer for reading reports."""

    reported_by = UserSimpleSerializer(read_only=True)
    reported_user = UserSimpleSerializer(read_only=True)
    reviewed_by = UserSimpleSerializer(read_only=True)

    class Meta:
        """Meta data for the report serializer."""

        model = Report
        fields = (
            "id",
            "target_type",
            "target_review",
            "target_translation_suggestion",
            "target_game_list",
            "target_collection",
            "target_collection_item",
            "reported_by",
            "reported_user",
            "reported_value",
            "reason",
            "source",
            "status",
            "submitted_at",
            "reviewed_by",
            "reviewed_at",
            "rejection_reason",
        )
        read_only_fields = tuple(f for f in fields if f not in {"reported_by", "reported_user", "reviewed_by"})


class ReportDecisionSerializer(ReportSerializer):
    """A report as an admin sees it: with the standing of the reported user."""

    reported_user_is_banned = serializers.BooleanField(
        source="reported_user.is_banned",
        read_only=True,
        help_text="Whether the reported user is banned.",
    )
    reported_user_warning_count = serializers.SerializerMethodField(
        help_text="How many warnings the reported user has.",
    )

    class Meta(ReportSerializer.Meta):
        """Meta data for the report decision serializer."""

        fields = (  # type: ignore[assignment]
            *ReportSerializer.Meta.fields,
            "reported_user_is_banned",
            "reported_user_warning_count",
        )
        read_only_fields = fields

    def get_reported_user_warning_count(self: Self, instance: Report) -> int:
        """Count the warnings of the reported user, prefetched when listing the queue."""
        return len(instance.reported_user.warnings.all())


class RelatedReportSerializer(serializers.ModelSerializer[Report]):
    """Another report closed by the same decision: who filed it and why."""

    reported_by = UserSimpleSerializer(read_only=True)

    class Meta:
        """Meta data for the related report serializer."""

        model = Report
        fields = ("id", "reported_by", "reason", "submitted_at")
        read_only_fields = fields


class ReportTargetPageSerializer(serializers.Serializer[Any]):
    """The page that shows the reported content."""

    page = serializers.ChoiceField(
        choices=ReportTargetPage.choices,
        help_text="Which page shows the reported content.",
    )
    id = serializers.IntegerField(help_text="The ID in the address of that page.")
    slug = serializers.CharField(allow_blank=True, help_text="The slug in the address of that page.")
    title = serializers.CharField(
        allow_blank=True,
        help_text="The game or collection the content belongs to; empty for a profile.",
    )


def _target_page(page: ReportTargetPage, owner: Game | Collection | User) -> dict[str, Any]:
    """The address of a page, and the title of the game or collection it is about."""
    title = ""
    if isinstance(owner, Game):
        title = owner.title
    elif isinstance(owner, Collection):
        title = owner.name
    return {"page": page, "id": owner.pk, "slug": owner.slug or "", "title": title or ""}


class ReportQueueItemSerializer(ReportDecisionSerializer):
    """One decision of the review queue: the oldest report about a target and everything needed to decide."""

    related_reports = serializers.SerializerMethodField(
        help_text="The other reports about the same target, closed by the same decision.",
    )
    target_page = serializers.SerializerMethodField(help_text="The page that shows the reported content.")
    accepting_bans_user = serializers.SerializerMethodField(
        help_text="Whether accepting the report bans the reported user, as their last allowed warning.",
    )

    class Meta(ReportDecisionSerializer.Meta):
        """Meta data for the report queue item serializer."""

        fields = (  # type: ignore[assignment]
            *ReportDecisionSerializer.Meta.fields,
            "related_reports",
            "target_page",
            "accepting_bans_user",
        )
        read_only_fields = fields  # type: ignore[assignment]

    @extend_schema_field(RelatedReportSerializer(many=True))
    def get_related_reports(self: Self, instance: Report) -> list[dict[str, Any]]:
        """Serialize the other reports of the decision, loaded for the whole page by the view."""
        related: dict[int, Report] = self.context["related_reports"]
        report_ids: list[int] = instance.report_ids
        reports = [related[pk] for pk in sorted(report_ids) if pk in related]
        return RelatedReportSerializer(reports, many=True, context=self.context).data  # type: ignore[return-value]

    @extend_schema_field(ReportTargetPageSerializer)
    def get_target_page(self: Self, instance: Report) -> dict[str, Any]:
        """Point at the page showing the content; a profile field, or content without its row, at the profile."""
        if instance.target_review:
            return _target_page(ReportTargetPage.GAME_REVIEWS, instance.target_review.game)
        if instance.target_translation_suggestion:
            return _target_page(ReportTargetPage.GAME, instance.target_translation_suggestion.game)
        if instance.target_collection:
            return _target_page(ReportTargetPage.COLLECTION, instance.target_collection)
        if instance.target_collection_item:
            return _target_page(ReportTargetPage.COLLECTION, instance.target_collection_item.collection)
        if instance.target_game_list:
            game = instance.target_game_list.game
            return {**_target_page(ReportTargetPage.GAME_LIST, instance.reported_user), "title": game.title}
        return _target_page(ReportTargetPage.PROFILE, instance.reported_user)

    def get_accepting_bans_user(self: Self, instance: Report) -> bool:
        """Tell the admin beforehand that accepting bans the user."""
        return instance.accepting_bans_user(self.get_reported_user_warning_count(instance))


class ReportRejectSerializer(serializers.Serializer[Any]):
    """The optional reason an admin gives when rejecting a report."""

    rejection_reason = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True,
        default="",
        help_text="Optional reason for the rejection.",
    )


class QueueCountsSerializer(serializers.Serializer[Any]):
    """How many decisions wait for an admin in each review queue."""

    reports = serializers.IntegerField(help_text="Reported targets waiting for a decision.")
    translation_suggestions = serializers.IntegerField(help_text="Pending translation suggestions.")
    store_mappings = serializers.IntegerField(help_text="Pending store mappings.")


class ReportCreateSerializer(serializers.ModelSerializer[Report]):
    """A serializer for submitting a new report."""

    # Writable, but only meaningful for AVATAR/USERNAME (target a User directly, no content row to
    # derive an owner from). For content-based target_types this is ignored - create() always
    # derives reported_user from the live content, never from client input.
    reported_user = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), required=False)

    class Meta:
        """Meta data for the report create serializer."""

        model = Report
        fields = (
            "id",
            "target_type",
            "target_review",
            "target_translation_suggestion",
            "target_game_list",
            "target_collection",
            "target_collection_item",
            "reason",
            "reported_by",
            "reported_user",
            "reported_value",
            "status",
            "submitted_at",
        )
        read_only_fields: ClassVar[tuple[str, ...]] = (
            "id",
            "reported_by",
            "reported_value",
            "status",
            "submitted_at",
        )

    def validate(self: Self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Validate the target reference for the chosen target_type and reject self-reports/duplicates."""
        target_type: str | None = attrs.get("target_type")
        request = self.context["request"]

        spec = _TARGET_SPECS.get(target_type) if target_type is not None else None
        if spec is None:
            message = _("Reporting a %(target_type)s is not yet supported.") % {"target_type": target_type}
            raise serializers.ValidationError({"target_type": message})

        target = attrs.get(spec.field)
        if target is None:
            message = _("This field is required for %(target_type)s reports.") % {"target_type": target_type}
            raise serializers.ValidationError({spec.field: message})

        owner = spec.get_owner(target)
        if owner is None:
            no_user_message = _("This item has no reportable user (its adding user was deleted).")
            raise serializers.ValidationError({"non_field_errors": [no_user_message]})

        if owner.id == request.user.id:
            own_content_message = _("You cannot report your own content.")
            raise serializers.ValidationError({"non_field_errors": [own_content_message]})

        if Report.objects.filter(
            reported_by=request.user,
            status=Report.StatusChoices.PENDING,
            target_type=target_type,
            **{spec.field: target},
        ).exists():
            duplicate_report_message = _("You already have a pending report for this.")
            raise serializers.ValidationError({"non_field_errors": [duplicate_report_message]})

        return attrs

    def create(self: Self, validated_data: dict[str, Any]) -> Report:
        """Create a report, deriving reported_user/reported_value server-side from the live target."""
        request = self.context["request"]
        target_type = validated_data["target_type"]
        spec = _TARGET_SPECS[target_type]
        target = validated_data[spec.field]
        kwargs: dict[str, Any] = {
            "target_type": target_type,
            "reason": validated_data.get("reason", ""),
            "reported_by": request.user,
            "reported_user": spec.get_owner(target),
            "reported_value": spec.get_value(target),
        }
        # spec.field is "reported_user" for AVATAR/USERNAME, already set above with the same value.
        kwargs.setdefault(spec.field, target)

        return Report.objects.create(**kwargs)


class ReportDirectModerateSerializer(ReportCreateSerializer):
    """A serializer for an admin directly moderating a target, bypassing the pending queue."""

    def validate(self: Self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Run the base target/self-report checks, then refuse staff targets and already-moderated targets."""
        attrs = super().validate(attrs)
        target_type = attrs["target_type"]
        spec = _TARGET_SPECS[target_type]
        target = attrs[spec.field]
        owner = spec.get_owner(target)

        if owner.is_staff:
            message = _("This admin action cannot target a staff user.")
            raise serializers.ValidationError({"non_field_errors": [message]})

        if is_target_already_moderated(target_type, target):
            message = _("This has already been moderated.")
            raise serializers.ValidationError({"non_field_errors": [message]})

        return attrs

    def create(self: Self, validated_data: dict[str, Any]) -> Report:
        """Create a Report authored by the admin and immediately accept it, sweeping duplicate pending reports.

        `Report.accept` closes them together, so the target is warned only once.
        """
        request = self.context["request"]
        target_type = validated_data["target_type"]
        spec = _TARGET_SPECS[target_type]
        target = validated_data[spec.field]
        owner = spec.get_owner(target)

        kwargs: dict[str, Any] = {
            "target_type": target_type,
            "reason": validated_data.get("reason", ""),
            "reported_by": request.user,
            "reported_user": owner,
            "reported_value": spec.get_value(target),
            "source": Report.SourceChoices.ADMIN_DIRECT,
        }
        kwargs.setdefault(spec.field, target)

        with transaction.atomic():
            report = Report.objects.create(**kwargs)
            report.accept(request.user)

        return report
