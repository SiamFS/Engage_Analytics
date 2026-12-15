import logging
from typing import Dict, Tuple

from django.db import transaction
from django.db.models import Avg, Count, F
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from api.models import FeedbackResponse, SiteSettings, SurveyQuestion, User, Video
from api.services.notification_service import NotificationService
from api.services.points_service import PointsService

logger = logging.getLogger(__name__)

MAX_TEXT_LENGTH = 2000
RATING_TYPES = ("star_rating", "emoji_rating")


def _clean_text(value) -> str:
    if not isinstance(value, str) or len(value) > MAX_TEXT_LENGTH:
        raise ValidationError({"error": f"Text answers can have up to {MAX_TEXT_LENGTH} characters."})
    return value.strip()


class FeedbackService:

    @staticmethod
    def get_active_questions():
        return SurveyQuestion.objects.filter(is_active=True).order_by("order", "id")

    @classmethod
    def can_submit(cls, user: User, video: Video) -> bool:
        return (
            video.is_viewable_by(user)
            and not cls.has_submitted_feedback(user, video)
            and SiteSettings.load().survey_enabled
        )

    @staticmethod
    def points_for(user: User, video: Video) -> int:
        return 0 if video.uploader_id == user.pk else SiteSettings.load().survey_points

    @staticmethod
    def counted_responses():
        return FeedbackResponse.objects.exclude(video__uploader=F("user"))

    @staticmethod
    def _clean_answer(question: SurveyQuestion, value):
        kind = question.question_type
        options = question.options if isinstance(question.options, list) else []
        if kind in RATING_TYPES and type(value) is int and 1 <= value <= 5:
            return value
        if kind == "multiple_choice" and value in options:
            return value
        if kind == "checkbox" and isinstance(value, list) and all(v in options for v in value):
            return [option for option in options if option in value]
        if kind == "text":
            return _clean_text(value)
        raise ValidationError({"error": f"Please check your answer to: {question.question_text}"})

    @classmethod
    def clean_responses(cls, raw: Dict) -> Tuple[Dict, int]:
        cleaned = {}
        rating = None
        for question in cls.get_active_questions():
            value = raw.get(str(question.pk))
            answer = None if value in (None, "", []) else cls._clean_answer(question, value)
            if answer in (None, ""):
                if question.is_required:
                    raise ValidationError({"error": f"Please answer: {question.question_text}"})
                continue
            cleaned[str(question.pk)] = answer
            if rating is None and question.question_type in RATING_TYPES:
                rating = answer
        comment = _clean_text(raw.get("comment") or "")
        if comment:
            cleaned["comment"] = comment
        if not cleaned:
            raise ValidationError({"error": "Please answer at least one question."})
        return cleaned, rating

    @classmethod
    def submit(cls, user: User, video: Video, data: Dict) -> Tuple[FeedbackResponse, bool, int]:
        responses, rating = cls.clean_responses(data["responses"])
        with transaction.atomic():
            feedback, created = FeedbackResponse.objects.update_or_create(
                user=user,
                video=video,
                defaults={
                    "responses": responses,
                    "rating": rating or data.get("rating"),
                    "is_anonymous": data["is_anonymous"],
                    "is_bug_report": data["is_bug_report"],
                    "consent_to_improve": data["consent_to_improve"],
                    "source": data["source"],
                    "completed_at": timezone.now(),
                },
            )
            points = cls.points_for(user, video) if created else 0
            if points:
                PointsService.award_points_for_feedback(user, points)
        if created:
            NotificationService.notify_admins(
                notification_type="feedback_submitted",
                title="New ad feedback submitted",
                message=f"A user submitted feedback for \"{video.title}\".",
                data={"feedback_id": feedback.id, "rating": feedback.rating},
            )
        return feedback, created, points

    @staticmethod
    def has_submitted_feedback(user, video=None):
        qs = FeedbackResponse.objects.filter(user=user)
        if video:
            qs = qs.filter(video=video)
        return qs.exists()

    @staticmethod
    def get_user_feedback(user, limit=20, offset=0):
        qs = FeedbackResponse.objects.filter(user=user).select_related("video").order_by("-submitted_at")
        total = qs.count()
        return qs[offset:offset + limit], total

    @staticmethod
    def calculate_analytics():
        base = FeedbackService.counted_responses()
        total = base.count()

        agg = base.aggregate(avg_rating=Avg("rating"))
        avg_rating = round(agg["avg_rating"], 2) if agg["avg_rating"] else 0.0

        rating_dist = {str(i): base.filter(rating=i).count() for i in range(1, 6)}

        completed = base.filter(completed_at__isnull=False).count()
        completion_rate = round(completed / total * 100, 1) if total else 0.0

        trend_qs = (
            base.annotate(date=TruncDate("submitted_at"))
            .values("date")
            .annotate(count=Count("id"), avg_rating=Avg("rating"))
            .order_by("-date")[:30]
        )
        recent_trend = [
            {
                "date": str(item["date"]),
                "count": item["count"],
                "avg_rating": round(item["avg_rating"], 2) if item["avg_rating"] else 0,
            }
            for item in trend_qs
        ]

        return {
            "total_responses": total,
            "average_rating": avg_rating,
            "rating_distribution": rating_dist,
            "completion_rate": completion_rate,
            "bug_report_count": base.filter(is_bug_report=True).count(),
            "recent_trend": recent_trend,
        }
