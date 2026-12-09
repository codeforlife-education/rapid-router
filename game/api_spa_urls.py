"""
URLs of the new Rapid Router frontend's API (see game/views/api_spa.py).

Mount them at /api/rapidrouter/, outside the /rapidrouter/ and /pythonden/
prefixes that are dispatched to the frontend's own service.
"""

from django.urls import path

from game.views.api_spa import (
    CsrfCookieView,
    DefaultLevelLocksView,
    LevelMetricsView,
    SessionView,
    login_required_redirect,
)

urlpatterns = [
    path("csrf/cookie/", CsrfCookieView.as_view(), name="api-spa-csrf-cookie"),
    path("session/", SessionView.as_view(), name="api-spa-session"),
    path(
        "default-levels/locks/",
        DefaultLevelLocksView.as_view(),
        name="api-spa-default-level-locks",
    ),
    path(
        "level-metrics/",
        LevelMetricsView.as_view(),
        name="api-spa-level-metrics",
    ),
    path(
        "login-required/",
        login_required_redirect,
        name="api-spa-login-required",
    ),
]
