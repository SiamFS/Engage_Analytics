import logging
from django.db.models import Q
from django.shortcuts import get_object_or_404

from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from api.models import SiteSettings, SurveyQuestion, FeedbackResponse, Video
from api.serializers import (
    SurveyQuestionSerializer,
    FeedbackResponseSerializer,
    FeedbackSubmitSerializer,
    QuestionOrderSerializer,
)
from api.permissions import IsAdmin
from api.services import FeedbackService
from api.utils import optional_int_param, safe_int_param

logger = logging.getLogger(__name__)


class ActiveSurveyQuestionsView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = SurveyQuestionSerializer

    def get_queryset(self):
        return SurveyQuestion.objects.filter(is_active=True)


class AdminSurveyQuestionsView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsAdmin]
    serializer_class = SurveyQuestionSerializer

    def get(self, request, question_id=None):
        if question_id:
            try:
                question = SurveyQuestion.objects.get(id=question_id)
                serializer = self.get_serializer(question)
                return Response(serializer.data)
            except SurveyQuestion.DoesNotExist:
                return Response({"error": "Question not found"}, status=404)
        questions = SurveyQuestion.objects.all().order_by("order", "id")
        serializer = self.get_serializer(questions, many=True)
        return Response(serializer.data)

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def patch(self, request, question_id):
        try:
            question = SurveyQuestion.objects.get(id=question_id)
        except SurveyQuestion.DoesNotExist:
            return Response({"error": "Question not found"}, status=404)
        serializer = self.get_serializer(question, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, question_id):
        try:
            question = SurveyQuestion.objects.get(id=question_id)
            question.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except SurveyQuestion.DoesNotExist:
            return Response({"error": "Question not found"}, status=404)


class AdminSurveyReorderView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request):
        serializer = QuestionOrderSerializer(data=request.data.get("order", []), many=True)
        serializer.is_valid(raise_exception=True)
        for item in serializer.validated_data:
            SurveyQuestion.objects.filter(id=item["id"]).update(order=item["order"])
        return Response({"message": "Order updated"})


class SubmitFeedbackView(generics.CreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = FeedbackSubmitSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        video = get_object_or_404(Video, id=data["video"])
        if not video.is_viewable_by(request.user):
            return Response({"error": "This video is not available."}, status=status.HTTP_403_FORBIDDEN)
        if not SiteSettings.load().survey_enabled:
            return Response({"error": "The survey is turned off."}, status=status.HTTP_403_FORBIDDEN)

        feedback, created, points = FeedbackService.submit(request.user, video, data)
        out = FeedbackResponseSerializer(feedback, context={"request": request})
        return Response(
            {**out.data, "points_awarded": points},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class FeedbackPendingCheckView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        video_id = optional_int_param(request, "video")
        video = Video.objects.filter(id=video_id).first() if video_id else None
        if video_id and not video:
            return Response({"has_feedback": False, "can_submit": False, "points": 0})
        return Response({
            "has_feedback": FeedbackService.has_submitted_feedback(request.user, video),
            "can_submit": bool(video) and FeedbackService.can_submit(request.user, video),
            "points": FeedbackService.points_for(request.user, video) if video else 0,
        })


class UserFeedbackHistoryView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = FeedbackResponseSerializer

    def list(self, request, *args, **kwargs):
        qs = FeedbackResponse.objects.filter(user=request.user).select_related("video", "user")
        total = qs.count()
        limit = safe_int_param(request, "limit", 20, 1, 100)
        offset = safe_int_param(request, "offset", 0, 0)
        page = qs.order_by("-submitted_at")[offset:offset + limit]
        serializer = self.get_serializer(page, many=True)
        return Response({"results": serializer.data, "total": total, "limit": limit, "offset": offset})


class AdminFeedbackListView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsAdmin]
    serializer_class = FeedbackResponseSerializer

    def get(self, request):
        qs = FeedbackResponse.objects.select_related("user", "video").all()

        user_id = optional_int_param(request, "user_id")
        video_id = optional_int_param(request, "video_id")
        rating = optional_int_param(request, "rating")
        search = request.query_params.get("search")

        if request.query_params.get("is_bug_report") == "true":
            qs = qs.filter(is_bug_report=True)
        if user_id:
            qs = qs.filter(user_id=user_id, is_anonymous=False)
        if video_id:
            qs = qs.filter(video_id=video_id)
        if rating:
            qs = qs.filter(rating=rating)
        if search:
            qs = qs.filter(
                Q(user__email__icontains=search, is_anonymous=False)
                | Q(responses__icontains=search)
            )

        qs = qs.order_by("-submitted_at")
        limit = safe_int_param(request, "limit", 50, 1, 200)
        offset = safe_int_param(request, "offset", 0, 0)
        total = qs.count()
        page = qs[offset:offset + limit]
        serializer = self.get_serializer(page, many=True)
        return Response({
            "feedback": serializer.data,
            "total": total,
        })


class AdminFeedbackDetailView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsAdmin]
    serializer_class = FeedbackResponseSerializer

    def get(self, request, feedback_id):
        try:
            fb = FeedbackResponse.objects.select_related("user", "video").get(id=feedback_id)
            return Response(self.get_serializer(fb).data)
        except FeedbackResponse.DoesNotExist:
            return Response({"error": "Feedback not found"}, status=404)

    def delete(self, request, feedback_id):
        try:
            fb = FeedbackResponse.objects.get(id=feedback_id)
            fb.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except FeedbackResponse.DoesNotExist:
            return Response({"error": "Feedback not found"}, status=404)


class FeedbackAnalyticsView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request):
        data = FeedbackService.calculate_analytics()
        base = FeedbackService.counted_responses()
        total = base.count()
        consent_count = base.filter(consent_to_improve=True).count()
        data["consent_rate"] = round(consent_count / total * 100, 1) if total else 0.0

        return Response(data)
