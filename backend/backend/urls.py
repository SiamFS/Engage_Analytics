from django.contrib import admin
from django.urls import path, include

from api.views import PingView

urlpatterns = [
    path("", PingView.as_view(), name="root-ping"),
    path('admin/', admin.site.urls),
    path('api/', include('api.urls')),
]
