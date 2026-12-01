"""
URLs of the new Rapid Router frontend's API (see game/views/api_spa.py).

Mount them at /api/rapidrouter/, outside the /rapidrouter/ and /pythonden/
prefixes that are dispatched to the frontend's own service.
"""

from django.urls import path

from game.views.api_spa import CsrfCookieView, SessionView

urlpatterns = [
    path("csrf/cookie/", CsrfCookieView.as_view(), name="api-spa-csrf-cookie"),
    path("session/", SessionView.as_view(), name="api-spa-session"),
]
