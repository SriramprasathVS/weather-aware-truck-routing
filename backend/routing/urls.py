from django.urls import path

from .views import analyze_view, health_view

urlpatterns = [
    path("health/", health_view, name="health"),
    path("analyze/", analyze_view, name="analyze"),
]

