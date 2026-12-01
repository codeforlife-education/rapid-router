"""
The API for the new Rapid Router frontend (a single-page app, or SPA).

It's mounted at /api/rapidrouter/ (see example_project/urls.py): outside the
/rapidrouter/ and /pythonden/ prefixes that App Engine dispatches to the SPA's
own service, so the SPA's requests come straight to this app. Because the SPA
and this app share an origin, Django's session and CSRF cookies just work.

Conventions:
- Authentication is Django's session cookie. Every view sets it explicitly,
  because production's DRF default authentication is none.
- Responses are always JSON, including errors: 400 for invalid input, 401 when
  not logged in (or the session expired), 403 when not allowed (including CSRF
  failures), and 404 when not found.
- Writes need the CSRF token in the X-CSRFToken header. The SPA gets the
  cookie from csrf/cookie/ before its first write.
"""

from django.middleware.csrf import get_token
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView


class SpaSessionAuthentication(SessionAuthentication):
    """
    Session authentication that answers 401 (rather than 403) when the user
    isn't logged in, so the SPA can tell an expired session (offer to log in
    again) apart from a forbidden action.

    DRF only answers 401 if the authentication class provides a
    WWW-Authenticate header value.
    """

    def authenticate_header(self, request):
        return "Session"


class SpaAPIView(APIView):
    """The base view for the SPA's API. By default, the user must be logged in."""

    authentication_classes = (SpaSessionAuthentication,)
    permission_classes = (IsAuthenticated,)
    renderer_classes = (JSONRenderer,)


class CsrfCookieView(SpaAPIView):
    """Sets the CSRF cookie, which the SPA needs before it can send writes."""

    permission_classes = (AllowAny,)

    def get(self, request):
        # Getting the token makes CsrfViewMiddleware set the cookie.
        get_token(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


def get_session_user(user):
    """
    The logged-in user as the SPA sees them, or None.

    Accounts without a teacher or student profile (e.g. Django admin-only
    accounts) can't use the game's personal features (scores, custom levels,
    sharing), so they're treated as logged out.
    """

    if not user.is_authenticated:
        return None

    userprofile = getattr(user, "userprofile", None)
    if userprofile is None:
        return None

    teacher = getattr(userprofile, "teacher", None)
    if teacher is not None:
        return {"id": user.id, "type": "teacher", "is_admin": teacher.is_admin}

    student = getattr(userprofile, "student", None)
    if student is not None:
        return {
            "id": user.id,
            "type": "indy" if student.is_independent() else "student",
        }

    return None


class SessionView(SpaAPIView):
    """
    Who's logged in. Always answers 200 (with a null user when logged out), so
    the SPA can call it on every page load.
    """

    permission_classes = (AllowAny,)

    def get(self, request):
        return Response({"user": get_session_user(request.user)})
