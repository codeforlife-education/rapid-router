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
- The one exception is login-required/, which the SPA navigates to (rather
  than fetches) and which answers with a redirect.
"""

from django.contrib import messages
from django.middleware.csrf import get_token
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.html import format_html
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from game.models import Level

# The groups of default levels, as the SPA names them. Default levels are
# identified by number within their group. Their Level names are the number
# plus the group's offset (e.g. Python Den level 3 is named "1003").
DEFAULT_LEVEL_GROUPS = {
    "rapid_router": {"name_offset": 0, "max_number": 79, "levels_url": "levels"},
    "python_den": {
        "name_offset": 1000,
        "max_number": 49,
        "levels_url": "python_levels",
    },
}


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

    Also returns how many milliseconds are left until the user's screen-time
    reminder is due, as worked out by the monolith's
    ScreentimeWarningMiddleware (null when logged out, or when that middleware
    isn't installed).
    """

    permission_classes = (AllowAny,)

    def get(self, request):
        user = get_session_user(request.user)
        screentime_warning_timeout = (
            request.session.get("screentime_warning_timeout") if user else None
        )

        return Response(
            {
                "user": user,
                "screentime_warning_timeout": screentime_warning_timeout,
            }
        )


def get_default_level_group(request):
    """The default level group named by the request's `group` query param."""

    group = request.query_params.get("group")
    if group not in DEFAULT_LEVEL_GROUPS:
        raise ValidationError(
            {"group": [f"Must be one of: {', '.join(DEFAULT_LEVEL_GROUPS)}."]}
        )

    return DEFAULT_LEVEL_GROUPS[group]


class DefaultLevelLocksView(SpaAPIView):
    """
    The numbers of the default levels in a group that the student's teacher has
    locked for their class. Empty for everyone but students in a class.
    """

    permission_classes = (AllowAny,)

    def get(self, request):
        group = get_default_level_group(request)

        session_user = get_session_user(request.user)
        if session_user is None or session_user["type"] != "student":
            return Response({"locked": []})

        klass = request.user.userprofile.student.class_field
        names = Level.objects.filter(default=True, locked_for_class=klass).values_list(
            "_name_plain", flat=True
        )

        locked = []
        for name in names:
            number = int(name) - group["name_offset"]
            if 1 <= number <= group["max_number"]:
                locked.append(number)

        return Response({"locked": sorted(locked)})


def login_required_redirect(request):
    """
    Where the SPA sends logged-out users who open a level that needs a login.
    Adds a message (shown in the banner under the site's header) asking them
    to register or log in, and redirects to the group's level selection page.

    Unlike the rest of this API, this isn't fetched: the SPA navigates to it,
    so it answers with a redirect rather than JSON. A missing or unknown group
    falls back to Rapid Router's levels, rather than an error page.
    """

    group = DEFAULT_LEVEL_GROUPS.get(
        request.GET.get("group"), DEFAULT_LEVEL_GROUPS["rapid_router"]
    )

    # Logged-in users only get here if the SPA's page was open while they
    # logged in. They can play the level now, so they don't need the message.
    if not request.user.is_authenticated:
        messages.info(
            request,
            format_html(
                "You need to be logged in to play that level. "
                "<a href='{}'>Register</a> or log in to continue.",
                reverse("register"),
            ),
            extra_tags="safe",
        )

    return redirect(group["levels_url"])
