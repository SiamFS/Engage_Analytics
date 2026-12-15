from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.models import SiteSettings
from api.permissions import IsAdmin
from api.serializers import PublicSettingsSerializer, SiteSettingsSerializer
from api.services.analysis_dispatch_service import AnalysisDispatchService


class PublicSettingsView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(PublicSettingsSerializer(SiteSettings.load()).data)


class AdminSettingsView(APIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    @staticmethod
    def _payload(site_settings: SiteSettings, daily_analysis) -> dict:
        fields = SiteSettingsSerializer().fields
        defaults = SiteSettings()
        return {
            **SiteSettingsSerializer(site_settings).data,
            "daily_analysis": daily_analysis,
            "defaults": {
                name: getattr(defaults, name)
                for name, field in fields.items()
                if not field.read_only
            },
            "limits": {
                name: [field.min_value, field.max_value]
                for name, field in fields.items()
                if isinstance(field, serializers.IntegerField)
            },
        }

    def get(self, request):
        return Response(
            self._payload(SiteSettings.load(), AnalysisDispatchService.daily_run_enabled())
        )

    def patch(self, request):
        serializer = SiteSettingsSerializer(SiteSettings.load(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        daily_analysis = None
        if "daily_analysis" in request.data:
            daily_analysis = serializers.BooleanField().run_validation(
                request.data["daily_analysis"]
            )
            if not AnalysisDispatchService.set_daily_run(daily_analysis):
                return Response(
                    {"error": "GitHub did not accept the daily run change. Nothing was saved."},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
        else:
            daily_analysis = AnalysisDispatchService.daily_run_enabled()

        site_settings = serializer.save(updated_by=request.user)
        return Response(self._payload(site_settings, daily_analysis))
