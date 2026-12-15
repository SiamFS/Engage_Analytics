import uuid
import logging
import threading
from django.conf import settings
from django.db.models import F, Max, Count, Q, Prefetch, Case, When, Value, IntegerField
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone

from rest_framework import generics, status
from rest_framework.exceptions import AuthenticationFailed, NotAcceptable
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.views import APIView
from rest_framework.response import Response

logger = logging.getLogger(__name__)

# Constants
AUTH_REQUIRED_MESSAGE = "Authentication required"

from api.models import (
    SiteSettings,
    ViewerProfile,
    Video,
    VideoView,
    VideoLike,
    VideoShare,
    WebcamRecording,
    EmotionFrame,
    VideoEmotionSummary,
    AnalysisRunLog,
    EMOTION_CLASSES,
    UploadRequest,
)
from api.serializers import (
    FilenameSerializer,
    RecordingCompleteSerializer,
    OnboardingSerializer,
    VideoSerializer,
    VideoFeedSerializer,
    VideoDetailSerializer,
    VideoUploadStartSerializer,
    VideoUploadPartsSerializer,
    VideoShareSerializer,
    UserPointsSerializer,
    VideoSearchQuerySerializer,
    CategoryQuerySerializer,
    VideoEmotionSummarySerializer,
    AnalysisRunLogSerializer,
    WebcamRecordingSerializer,
    UploadRequestListSerializer,
    UploadRequestDetailSerializer,
    UploadRequestCreateSerializer,
)
from api.services import (
    StorageService,
    PointsService,
    VideoUploadService,
    MultipartUploadService,
    WebcamUploadService,
    VideoViewService,
    VideoLikeService,
    VideoShareService,
    EmotionAnalysisService,
    AnalysisDispatchService,
)
from api.utils import optional_int_param, safe_int_param
from api.permissions import IsAdmin, IsCompanyOrAdmin, IsCompanyOrAdminOrOwner
from api.services.cache_service import CacheService
from api.services.upload_request_service import UploadRequestService


class OnboardingAPIView(generics.UpdateAPIView):
    """API endpoint for handling user onboarding and providing recommendations."""

    permission_classes = [IsAuthenticated]
    serializer_class = OnboardingSerializer

    def get_object(self):
        viewer_profile, _ = ViewerProfile.objects.get_or_create(user=self.request.user)
        return viewer_profile

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)

        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        serializer.validated_data["onboarding_completed"] = True
        serializer.save()

        # Generate video recommendations based on updated preferences
        limit = safe_int_param(request, "limit", 10, 1, 50)
        recommendations = Video.get_recommendations_for_user(request.user, limit)

        # Create response with profile and recommendations
        response_data = {
            "profile": serializer.data,
            "recommendations": VideoFeedSerializer(recommendations, many=True).data,
        }

        return Response(response_data, status=status.HTTP_200_OK)

    def get(self, request, *args, **kwargs):
        """Get user profile and recommendations."""
        profile = self.get_object()
        profile_serializer = self.get_serializer(profile)

        # Generate video recommendations
        limit = safe_int_param(request, "limit", 10, 1, 50)
        recommendations = Video.get_recommendations_for_user(request.user, limit)

        # Create response with profile and recommendations
        response_data = {
            "profile": profile_serializer.data,
            "recommendations": VideoFeedSerializer(recommendations, many=True).data,
        }

        return Response(response_data, status=status.HTTP_200_OK)

    def handle_exception(self, exc):
        """Convert any authentication-related exceptions to 401 status."""
        if isinstance(exc, (AuthenticationFailed, PermissionError)):
            return Response(
                {"error": AUTH_REQUIRED_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED
            )
        return super().handle_exception(exc)


class VideoFeedView(generics.ListAPIView):
    """List all publicly available videos for feed."""

    serializer_class = VideoFeedSerializer
    permission_classes = [AllowAny]

    def get_queryset(self):
        limit = safe_int_param(self.request, "limit", 50, 1, 100)
        offset = safe_int_param(self.request, "offset", 0, 0)
        return CacheService.cached_feed(
            limit, offset, lambda: Video._public_available_qs().order_by("-upload_date", "-id")
        )


class MyVideosView(generics.ListAPIView):
    serializer_class = VideoFeedSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        limit = safe_int_param(self.request, "limit", 200, 1, 200)
        offset = safe_int_param(self.request, "offset", 0, 0)
        return (
            Video.objects.select_related("uploader")
            .filter(uploader=self.request.user, upload_status="completed")
            .order_by("-upload_date", "-id")[offset:offset + limit]
        )


class VideoDetailView(generics.RetrieveAPIView):
    """Retrieve detailed information about a specific video."""

    queryset = Video.objects.all()
    serializer_class = VideoDetailSerializer
    permission_classes = [AllowAny]
    lookup_url_kwarg = "video_identifier"

    def get_video_by_id(self, video_id):
        """Get video by numeric ID."""
        return get_object_or_404(Video.objects.select_related("uploader"), id=int(video_id))

    def get_video_by_token(self, token):
        """Get video by share token and update access count."""
        share = get_object_or_404(VideoShare, share_token=token, active=True)

        share.access_count = F("access_count") + 1
        share.save(update_fields=["access_count"])

        self._via_share_token = True
        return share.video

    def is_valid_uuid(self, identifier):
        try:
            uuid.UUID(identifier, version=4)
            return True
        except ValueError:
            return False

    def get_object(self):
        self._via_share_token = False
        identifier = self.kwargs.get(self.lookup_url_kwarg)
        if not identifier:
            raise Http404("Video identifier is required")

        # Case 1: Numeric ID
        if identifier.isdigit():
            video = self.get_video_by_id(identifier)
            is_available = self.check_video_availability(video)
            if not is_available:
                return Response(
                    {"error": "This video is no longer available"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            return video

        # Case 2: Video UUID or share token
        if self.is_valid_uuid(identifier):
            try:
                video = get_object_or_404(Video, uuid=identifier)
                return video
            except Http404:
                pass
            try:
                video = self.get_video_by_token(identifier)
                return video
            except Http404:
                raise Http404("Video not found")

        # Case 3: Invalid format
        raise Http404("Invalid video identifier format")

    def check_video_availability(self, video):
        """Check if the video is available for viewing."""
        # Share token grants access only for public and unlisted videos
        if getattr(self, '_via_share_token', False):
            return video.is_viewable_by(None)

        return video.is_viewable_by(self.request.user)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["frontend_url"] = settings.FRONTEND_URL
        return context

    def retrieve(self, request, *args, **kwargs):
        try:
            instance = self.get_object()

            if isinstance(instance, Response):
                return instance

            if isinstance(instance, Video) and not self.check_video_availability(
                instance
            ):
                return Response(
                    {"error": "This video is no longer available"},
                    status=status.HTTP_403_FORBIDDEN,
                )

            serializer = self.get_serializer(instance)
            return Response(serializer.data)
        except Http404 as e:
            logger.error("Http404 exception occurred: %s", str(e))
            return Response({"error": "Resource not found"}, status=status.HTTP_404_NOT_FOUND)


class RecordVideoViewAPI(generics.CreateAPIView):
    """Record a view for a video."""

    permission_classes = [AllowAny]

    def create(self, request, *args, **kwargs):
        video_id = kwargs.get("video_id")
        
        # Use VideoViewService to handle the business logic
        _, new_view_count, privacy_changed = VideoViewService.record_view(
            video_id, request.user
        )
        
        # If the view_count is None, it means the video is private and inaccessible
        if new_view_count is None:
            return Response(
                {"error": "Video is private"}, status=status.HTTP_403_FORBIDDEN
            )

        if privacy_changed:
            CacheService.invalidate_video_lists()

        return Response(
            {
                "success": True,
                "message": "View recorded",
                "views": new_view_count,
                "privacy_changed": privacy_changed,
            },
            status=status.HTTP_200_OK,
        )


class ToggleVideoLikeAPI(generics.CreateAPIView):
    """Toggle like status for a video."""

    permission_classes = [IsAuthenticated]

    def create(self, request, *args, **kwargs):
        video_id = kwargs.get("video_id")
        
        # Use VideoLikeService to handle the business logic
        video, liked, like_count = VideoLikeService.toggle_like(video_id, request.user)
        
        if not video:
            return Response(
                {"error":AUTH_REQUIRED_MESSAGE},
                status=status.HTTP_401_UNAUTHORIZED
            )

        CacheService.invalidate_video_lists()

        return Response(
            {
                "liked": liked,
                "message": f"Video {'liked' if liked else 'unliked'} successfully.",
                "likes": like_count,
            }
        )

    def handle_exception(self, exc):
        if isinstance(exc, (AuthenticationFailed, PermissionError)):
            return Response(
                {"error": AUTH_REQUIRED_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED
            )
        return super().handle_exception(exc)


class CreateVideoShareAPI(generics.CreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = VideoShareSerializer

    def create(self, request, *args, **kwargs):
        video_id = kwargs.get("video_id")

        share = VideoShareService.create_share(video_id, request.user)

        if share is None:
            return Response(
                {"error": "This video cannot be shared because it is private or still uploading."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = self.get_serializer(
            share, context={"request": request, "frontend_url": settings.FRONTEND_URL}
        )

        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def handle_exception(self, exc):
        if isinstance(exc, (AuthenticationFailed, PermissionError)):
            return Response(
                {"error": AUTH_REQUIRED_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED
            )
        return super().handle_exception(exc)


class UserHistoryAPI(generics.ListAPIView):
    """List videos the user has viewed."""

    permission_classes = [IsAuthenticated]
    serializer_class = VideoDetailSerializer

    def list(self, request, *args, **kwargs):
        user = request.user
        limit = safe_int_param(request, "limit", 50, 1, 100)
        offset = safe_int_param(request, "offset", 0, 0)

        video_ids = list(
            VideoView.objects.filter(viewer=user)
            .values("video_id")
            .annotate(last_viewed=Max("viewed_at"))
            .order_by("-last_viewed")
            .values_list("video_id", flat=True)
        )

        paginated_ids = video_ids[offset : offset + limit]
        vids_map = Video.objects.select_related("uploader").in_bulk(paginated_ids)
        ordered_videos = [vids_map[vid] for vid in paginated_ids if vid in vids_map]

        liked_ids = set(
            VideoLike.objects.filter(user=user, video_id__in=paginated_ids).values_list(
                "video_id", flat=True
            )
        )

        serializer = self.get_serializer(ordered_videos, many=True)
        serializer.context["liked_video_ids"] = liked_ids
        serializer.context["frontend_url"] = settings.FRONTEND_URL
        return Response(serializer.data)

    def handle_exception(self, exc):
        """Convert any authentication-related exceptions to 401 status."""
        if isinstance(exc, (AuthenticationFailed, PermissionError)):
            return Response(
                {"error": AUTH_REQUIRED_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED
            )
        return super().handle_exception(exc)


class UserLikedVideosAPI(generics.ListAPIView):
    """List videos the user has liked."""

    permission_classes = [IsAuthenticated]
    serializer_class = VideoDetailSerializer

    def list(self, request, *args, **kwargs):
        user = request.user
        limit = safe_int_param(request, "limit", 50, 1, 100)
        offset = safe_int_param(request, "offset", 0, 0)

        video_ids = list(
            VideoLike.objects.filter(user=user)
            .order_by("-liked_at")
            .values_list("video_id", flat=True)
        )

        paginated_ids = video_ids[offset : offset + limit]
        vids_map = Video.objects.select_related("uploader").in_bulk(paginated_ids)
        ordered_videos = [vids_map[vid] for vid in paginated_ids if vid in vids_map]

        liked_ids = set(paginated_ids)

        serializer = self.get_serializer(ordered_videos, many=True)
        serializer.context["liked_video_ids"] = liked_ids
        serializer.context["frontend_url"] = settings.FRONTEND_URL
        return Response(serializer.data)


class UploadVideoView(generics.CreateAPIView):

    permission_classes = [IsAuthenticated, IsCompanyOrAdmin]
    serializer_class = VideoSerializer

    def create(self, request, *args, **kwargs):
        filename_serializer = FilenameSerializer(data=request.data)
        filename_serializer.is_valid(raise_exception=True)
        filename = filename_serializer.validated_data["filename"]

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            # Use the service layer to prepare upload URLs and save metadata
            (
                video_upload_url,
                video_view_url,
                thumbnail_upload_url,
                thumbnail_view_url,
            ) = VideoUploadService.prepare_video_upload(filename)
            if not video_upload_url or not thumbnail_upload_url:
                return Response(
                    {"error": "Upload service is temporarily unavailable. Please try again later."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

            video = VideoUploadService.save_video_metadata(
                serializer, self.request.user, video_view_url, thumbnail_view_url
            )
            if not video:
                return Response(
                    {"error": "The video could not be saved. Please try again."},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

            return Response(
                {
                    "video_id": video.id,
                    "video_upload_url": video_upload_url,
                    "thumbnail_upload_url": thumbnail_upload_url,
                    "message": "Upload URLs generated successfully",
                },
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            logger.error(f"An error occurred during video upload:{str(e)}", exc_info=True)
            return Response(
                {"error": "An internal error occurred. Please try again later."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class VideoUploadStepView(APIView):
    permission_classes = [IsAuthenticated, IsCompanyOrAdmin, IsCompanyOrAdminOrOwner]

    def get_video(self):
        video = get_object_or_404(Video, id=self.kwargs["video_id"])
        self.check_object_permissions(self.request, video)
        return video

    def get_input(self, serializer_class):
        serializer = serializer_class(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    @staticmethod
    def respond(result):
        status_code, payload = result
        return Response(payload or None, status=status_code)


class VideoUploadStartView(VideoUploadStepView):
    def post(self, request, video_id):
        self.get_video()
        data = self.get_input(VideoUploadStartSerializer)
        return self.respond(
            MultipartUploadService.start(video_id, data["size"], data["content_type"])
        )


class VideoUploadPartsView(VideoUploadStepView):
    def post(self, request, video_id):
        video = self.get_video()
        data = self.get_input(VideoUploadPartsSerializer)
        return self.respond(MultipartUploadService.part_urls(video, data["part_numbers"]))


class VideoUploadCompleteView(VideoUploadStepView):
    def post(self, request, video_id):
        self.get_video()
        return self.respond(MultipartUploadService.complete(video_id))


class VideoUploadAbortView(VideoUploadStepView):
    def post(self, request, video_id):
        self.get_video()
        return self.respond(MultipartUploadService.abort(video_id))


class WebcamUploadView(generics.CreateAPIView):
    permission_classes = [IsAuthenticated]

    def create(self, request, *args, **kwargs):
        video_id = kwargs.get("video_id")
        video = get_object_or_404(Video, id=video_id)
        if not video.is_viewable_by(request.user):
            return Response(
                {"error": "This video is not available."}, status=status.HTTP_403_FORBIDDEN
            )
        if not SiteSettings.load().recording_enabled:
            return Response(
                {"error": "Webcam recording is turned off."}, status=status.HTTP_403_FORBIDDEN
            )

        filename_serializer = FilenameSerializer(data=request.data)
        filename_serializer.is_valid(raise_exception=True)
        filename = filename_serializer.validated_data["filename"]

        try:
            upload_url, view_url = WebcamUploadService.prepare_webcam_upload(filename)
            if not upload_url:
                logger.error("WebcamUploadService.prepare_webcam_upload returned None — storage may not be configured")
                return Response(
                    {"error": "Upload service is temporarily unavailable. Please try again later."},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

            recording = WebcamUploadService.create_webcam_recording(
                video, request.user, filename, view_url
            )
            if not recording:
                logger.error("WebcamUploadService.create_webcam_recording returned None")
                return Response(
                    {"error": "Failed to create recording entry. Please try again."},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

            return Response(
                {
                    "upload_url": upload_url,
                    "recording_id": recording.id,
                    "message": "Successfully generated upload link.",
                },
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            logger.error(f"An error occurred during webcam upload:{str(e)}", exc_info=True)
            return Response(
                {"error": "An internal error occurred. Please try again later."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class VideoSearchView(generics.ListAPIView):
    serializer_class = VideoSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        params_serializer = VideoSearchQuerySerializer(data=self.request.query_params)
        params_serializer.is_valid(raise_exception=True)
        filename = params_serializer.validated_data["filename"]

        parts = filename.split("?")[0].split("/")
        base_filename = parts[-1] if parts else filename

        videos = Video.objects.filter(
            Q(video_url__contains=base_filename)
            | Q(title__icontains=base_filename)
            | Q(description__icontains=base_filename)
            | Q(category__icontains=base_filename)
        )

        if self.request.user.role != "admin":
            videos = videos.filter(uploader=self.request.user)

        if not videos:
            return videos

        limit = safe_int_param(self.request, "limit", 50, 1, 100)
        offset = safe_int_param(self.request, "offset", 0, 0)
        return videos[offset:offset + limit]


class UserPointsView(generics.RetrieveAPIView):

    permission_classes = [IsAuthenticated]
    serializer_class = UserPointsSerializer

    def get_object(self):
        profile, _ = ViewerProfile.objects.get_or_create(user=self.request.user)
        return profile

    def handle_exception(self, exc):
        if isinstance(exc, (AuthenticationFailed, PermissionError)):
            return Response(
                {"error": AUTH_REQUIRED_MESSAGE}, status=status.HTTP_401_UNAUTHORIZED
            )
        return super().handle_exception(exc)


class VideoRecommendationsView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = VideoFeedSerializer

    def get_queryset(self):
        limit = safe_int_param(self.request, "limit", 20, 1, 50)
        offset = safe_int_param(self.request, "offset", 0, 0)
        user_id = self.request.user.pk
        return CacheService.cached_recommendations(
            user_id, limit, offset,
            lambda: Video.get_recommendations_for_user(self.request.user, limit, offset),
        )


class FeaturedCarouselVideosView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = VideoFeedSerializer

    def get_queryset(self):
        limit = safe_int_param(self.request, "limit", 5, 1, 10)
        return CacheService.cached_featured(
            limit,
            lambda: Video.get_featured_carousel_videos(limit),
        )


class CategoryVideosView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = VideoFeedSerializer

    def get_queryset(self):
        params_serializer = CategoryQuerySerializer(data=self.request.query_params)
        params_serializer.is_valid(raise_exception=True)
        qs = params_serializer.validated_data
        category = qs.get("category", "")
        limit = qs["limit"]
        offset = qs["offset"]

        return Video.get_category_videos(category, limit, offset)


class TrendingVideosView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = VideoFeedSerializer

    def get_queryset(self):
        limit = safe_int_param(self.request, "limit", 20, 1, 50)
        offset = safe_int_param(self.request, "offset", 0, 0)
        return CacheService.cached_trending(
            limit, offset,
            lambda: Video.get_trending_videos(limit, offset),
        )


class RecentVideosView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = VideoFeedSerializer

    def get_queryset(self):
        limit = safe_int_param(self.request, "limit", 20, 1, 50)
        offset = safe_int_param(self.request, "offset", 0, 0)

        return Video.get_recently_uploaded_videos(limit, offset)


class PopularVideosView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = VideoFeedSerializer

    def get_queryset(self):
        limit = safe_int_param(self.request, "limit", 20, 1, 50)
        offset = safe_int_param(self.request, "offset", 0, 0)

        return Video.get_popular_videos(limit, offset)


def _frame_to_dict(frame):
    return {
        "t": frame.t_seconds,
        "angry": frame.angry,
        "disgust": frame.disgust,
        "fear": frame.fear,
        "happy": frame.happy,
        "neutral": frame.neutral,
        "sad": frame.sad,
        "surprise": frame.surprise,
        "dominant": frame.dominant,
        "confidence": frame.confidence,
    }


class WebcamUploadCompleteView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RecordingCompleteSerializer

    def patch(self, request, video_id, recording_id):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        code, body = WebcamUploadService.mark_upload_complete(
            recording_id, request.user, video_id, serializer.validated_data["time_map"]
        )
        return Response(body, status=code)


class RunEmotionAnalysisView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request):
        video_id = request.data.get("video_id") or None
        if video_id is not None:
            video_id = get_object_or_404(Video, id=video_id).id

        if AnalysisDispatchService.active_run():
            return Response({"status": "already_running"}, status=status.HTTP_202_ACCEPTED)

        if AnalysisDispatchService.is_configured():
            run_log = AnalysisDispatchService.dispatch(video_id=video_id)
            if run_log.status == "failed":
                return Response({"error": run_log.error}, status=status.HTTP_502_BAD_GATEWAY)
            return Response({"status": "started"}, status=status.HTTP_202_ACCEPTED)

        if settings.ENVIRONMENT == "PROD":
            return Response(
                {"error": "Manual analysis is not configured on this server."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        def _run():
            try:
                EmotionAnalysisService.run(trigger="manual", video_id=video_id)
            except Exception:
                logger.exception("Manual emotion analysis run failed")
            finally:
                from django.db import close_old_connections

                close_old_connections()

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        return Response({"status": "started"}, status=status.HTTP_202_ACCEPTED)


class EmotionAnalysisStatusView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request):
        run = AnalysisRunLog.objects.first()
        if not run:
            return Response(
                {"status": "idle", "processed": 0, "total": 0, "trigger": None}
            )
        return Response(AnalysisRunLogSerializer(run).data)


class VideoEmotionSummaryView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsCompanyOrAdminOrOwner]
    serializer_class = VideoEmotionSummarySerializer

    def get(self, request, video_id):
        video = get_object_or_404(Video, id=video_id)
        self.check_object_permissions(request, video)

        summary = getattr(video, "emotion_summary", None)
        if not summary:
            stats = WebcamRecording.objects.filter(video=video).aggregate(
                total=Count("id"),
                completed_analysis=Count("id", filter=Q(analysis_status="completed")),
                failed_analysis=Count("id", filter=Q(analysis_status="failed")),
                pending_analysis=Count("id", filter=Q(upload_status="completed", analysis_status="pending")),
                completed_with_frames=Count(
                    "id",
                    filter=Q(analysis_status="completed", emotion_frames__isnull=False),
                ),
                completed_no_faces=Count(
                    "id",
                    filter=Q(analysis_status="completed", emotion_frames__isnull=True),
                ),
            )
            return Response(
                {
                    "distribution": {e: 0.0 for e in EMOTION_CLASSES},
                    "timeline": [],
                    "total_frames": 0,
                    "analyzed_recordings": 0,
                    "total_recordings": stats["total"] or 0,
                    "completed_recordings": stats["completed_analysis"] or 0,
                    "failed_recordings": stats["failed_analysis"] or 0,
                    "pending_recordings": stats["pending_analysis"] or 0,
                    "no_faces_recordings": stats["completed_no_faces"] or 0,
                }
            )
        return Response(VideoEmotionSummarySerializer(summary).data)


class VideoEmotionRecordingsView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsCompanyOrAdminOrOwner]

    def get(self, request, video_id):
        video = get_object_or_404(Video, id=video_id)
        self.check_object_permissions(request, video)

        is_admin = request.user.role == "admin"
        limit = safe_int_param(request, "limit", 20, 1, 100)
        offset = safe_int_param(request, "offset", 0, 0)

        recordings = WebcamRecording.objects.filter(
            video=video
        ).prefetch_related(
            Prefetch("emotion_frames", queryset=EmotionFrame.objects.order_by("t_seconds"))
        ).order_by("-recording_date", "-id")[offset:offset + limit]

        data = []
        for recording in recordings:
            frames = list(recording.emotion_frames.all())

            entry = {
                "recording_id": recording.id,
                "filename": recording.filename,
                "analysis_status": recording.analysis_status,
                "upload_status": recording.upload_status,
                "analysis_error": recording.analysis_error,
            }
            if is_admin:
                entry["recording_url"] = StorageService.recording_view_url(recording.recording_url)
                entry["thumbnail_url"] = StorageService.recording_view_url(recording.thumbnail_url)
                entry["viewer_id"] = recording.recorder_id

            if frames:
                distribution = {e: 0.0 for e in EMOTION_CLASSES}
                for frame in frames:
                    for e in EMOTION_CLASSES:
                        distribution[e] += getattr(frame, e)
                distribution = {
                    e: round(distribution[e] / len(frames), 4) for e in EMOTION_CLASSES
                }

                timeline = [_frame_to_dict(f) for f in frames]
                duration = max((f.t_seconds for f in frames), default=0)

                entry["distribution"] = distribution
                entry["timeline"] = timeline
                entry["duration"] = round(duration, 2)
            else:
                entry["distribution"] = {e: 0.0 for e in EMOTION_CLASSES}
                entry["timeline"] = []
                entry["duration"] = 0

            data.append(entry)

        return Response(data)


class MyEmotionView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, video_id):
        video = get_object_or_404(Video, id=video_id)

        frames = EmotionFrame.objects.filter(
            video=video, viewer=request.user
        ).order_by("t_seconds", "-recording_id")

        seconds = {}
        for frame in frames:
            seconds.setdefault(int(round(frame.t_seconds)), _frame_to_dict(frame))
        timeline = list(seconds.values())
        distribution = {e: 0.0 for e in EMOTION_CLASSES}
        for frame in frames:
            for e in EMOTION_CLASSES:
                distribution[e] += getattr(frame, e)
        if frames:
            distribution = {
                e: round(distribution[e] / len(frames), 4) for e in EMOTION_CLASSES
            }

        return Response({"distribution": distribution, "timeline": timeline})


class VideoRelatedView(generics.GenericAPIView):
    permission_classes = [AllowAny]

    def get(self, request, video_id):
        video = get_object_or_404(Video, id=video_id)
        limit = safe_int_param(request, "limit", 4, 1, 10)

        related = (
            Video._public_available_qs()
            .filter(
                Q(category=video.category) | Q(uploader=video.uploader)
            )
            .exclude(id=video.id)
            .annotate(
                relevance=Case(
                    When(category=video.category, then=Value(2)),
                    When(uploader=video.uploader, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            )
            .order_by("-relevance", "-views")[:limit]
        )

        serializer = VideoFeedSerializer(related, many=True)
        return Response(serializer.data)


class UserWebcamRecordingsView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = WebcamRecordingSerializer

    def get_queryset(self):
        recordings = WebcamRecording.objects.filter(
            recorder=self.request.user
        ).select_related("video", "recorder", "video__uploader").order_by("-recording_date")
        video_id = optional_int_param(self.request, "video")
        return recordings.filter(video_id=video_id) if video_id else recordings


class UserProfileView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from api.serializers import UserSerializer
        return Response(UserSerializer(request.user).data)

    def patch(self, request):
        from api.serializers import UserSerializer
        serializer = UserSerializer(request.user, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(serializer.data)


class UserDeviceView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(request.user.devices or [])

    def post(self, request):
        device_id = request.data.get("id")
        device_name = request.data.get("name")
        if not device_id or not device_name:
            return Response(
                {"error": "id and name are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        devices = request.user.devices or []
        existing = next((d for d in devices if d.get("id") == device_id), None)
        now = timezone.now().isoformat()
        if existing:
            existing["name"] = device_name
            existing["lastActive"] = now
        else:
            max_devices = SiteSettings.load().max_devices
            if request.user.role != 'admin' and len([d for d in devices if d.get("id")]) >= max_devices:
                return Response(
                    {"error": f"Maximum device limit reached ({max_devices}). Please remove a device first.", "code": "MAX_DEVICES_REACHED"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            devices.append({"id": device_id, "name": device_name, "lastActive": now})
        request.user.devices = devices
        request.user.save(update_fields=["devices"])
        return Response(devices, status=status.HTTP_200_OK)

    def delete(self, request):
        device_id = request.query_params.get("device_id")
        if not device_id:
            return Response(
                {"error": "device_id query parameter is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        devices = request.user.devices or []
        devices = [d for d in devices if d.get("id") != device_id]
        request.user.devices = devices
        request.user.save(update_fields=["devices"])
        return Response(devices)


class PermissiveContentNegotiation(DefaultContentNegotiation):
    def select_renderer(self, request, renderers, format_suffix=None):
        try:
            return super().select_renderer(request, renderers, format_suffix)
        except NotAcceptable:
            return renderers[0], renderers[0].media_type


class PingView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []
    content_negotiation_class = PermissiveContentNegotiation

    def get(self, request):
        return Response({"status": "ok"}, status=status.HTTP_200_OK)


class HealthCheckView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []
    content_negotiation_class = PermissiveContentNegotiation

    def get(self, request):
        from django.db import connection
        from django.conf import settings

        checks = {}

        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                checks["db"] = cursor.fetchone() is not None
        except Exception:
            checks["db"] = False

        try:
            firebase_admin = __import__("firebase_admin", fromlist=["credential"])
            checks["firebase"] = bool(firebase_admin._apps)
        except Exception:
            checks["firebase"] = False

        checks["storage"] = StorageService.is_configured()

        all_ok = all(checks.values())
        status_code = status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE

        response_data = {"status": "healthy" if all_ok else "degraded"}
        response_data.update(checks)

        return Response(response_data, status=status_code)


class UploadRequestListCreateView(APIView):
    permission_classes = [IsAuthenticated, IsCompanyOrAdmin]

    def get(self, request):
        limit = safe_int_param(request, "limit", 50, 1, 200)
        offset = safe_int_param(request, "offset", 0, 0)
        status_filter = request.query_params.get("status", None)

        if request.user.role == "admin":
            requests, total = UploadRequestService.get_all_requests(
                status=status_filter, limit=limit, offset=offset
            )
        else:
            requests, total = UploadRequestService.get_company_requests(
                request.user, status=status_filter, limit=limit, offset=offset
            )

        serializer = UploadRequestListSerializer(requests, many=True)
        return Response({
            "results": serializer.data,
            "total": total,
            "limit": limit,
            "offset": offset,
        })

    def post(self, request):
        serializer = UploadRequestCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        upload_request = UploadRequestService.create_draft(
            request.user, serializer.validated_data
        )
        result = UploadRequestDetailSerializer(upload_request).data
        return Response(result, status=status.HTTP_201_CREATED)


class UploadRequestDetailView(APIView):
    permission_classes = [IsAuthenticated, IsCompanyOrAdmin]

    def get(self, request, request_id):
        upload_request = UploadRequestService.get_request_detail(request_id, request.user)
        if not upload_request:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        if upload_request.company != request.user and request.user.role != "admin":
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        serializer = UploadRequestDetailSerializer(upload_request)
        return Response(serializer.data)

    def patch(self, request, request_id):
        upload_request = UploadRequestService.get_request_detail(request_id, request.user)
        if not upload_request:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            updated = UploadRequestService.update_draft(
                upload_request, request.data, request.user
            )
            serializer = UploadRequestDetailSerializer(updated)
            return Response(serializer.data)
        except (PermissionError, ValueError) as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class UploadRequestSubmitView(APIView):
    permission_classes = [IsAuthenticated, IsCompanyOrAdmin]

    def post(self, request, request_id):
        upload_request = UploadRequestService.get_request_detail(request_id, request.user)
        if not upload_request:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            updated = UploadRequestService.submit(upload_request, request.user)
            serializer = UploadRequestDetailSerializer(updated)
            return Response(serializer.data)
        except (PermissionError, ValueError) as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class UploadRequestCancelView(APIView):
    permission_classes = [IsAuthenticated, IsCompanyOrAdmin]

    def post(self, request, request_id):
        upload_request = UploadRequestService.get_request_detail(request_id, request.user)
        if not upload_request:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            updated = UploadRequestService.cancel(upload_request, request.user)
            serializer = UploadRequestDetailSerializer(updated)
            return Response(serializer.data)
        except (PermissionError, ValueError) as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class CompanyAnalyticsView(APIView):
    permission_classes = [IsAuthenticated, IsCompanyOrAdmin]

    def get(self, request):
        if request.user.role == "admin":
            company_id = request.query_params.get("company_id", None)
            if not company_id:
                return Response(
                    {"error": "company_id query parameter is required for admin analytics"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            company = get_object_or_404(User, id=company_id, role="company")
            data = UploadRequestService.get_company_analytics(company)
        else:
            data = UploadRequestService.get_company_analytics(request.user)

        return Response(data)
