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
from django.db import transaction
from django.db.models import F
from django.middleware.csrf import get_token
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from game.cache import cached_default_level
from game.models import DailyActivity, Level, LevelMetrics
from rest_framework import serializers, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

# The groups of default levels, as the SPA names them. Default levels are
# identified by number within their group. Their Level names are the number
# plus the group's offset (e.g. Python Den level 3 is named "1003").
DEFAULT_LEVEL_GROUPS = {
    "rapid_router": {
        "name_offset": 0,
        "max_number": 79,
        "levels_url": "levels",
    },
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
        names = Level.objects.filter(
            default=True, locked_for_class=klass
        ).values_list("_name_plain", flat=True)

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


# The longest an attempt can count as taking. Longer ones (e.g. a level left
# open overnight) are clamped, so they don't inflate the class's time spent.
MAX_ATTEMPT_SECONDS = 60 * 60


def get_max_score(level):
    """
    The most a run of the level can score: the route score is out of 20 for the
    first 12 levels and out of 10 otherwise, and the algorithm score is out of
    10. Either can be disabled. Custom levels have no model solution, so no
    algorithm score (the legacy editor also disables it when saving).
    """

    route = 0 if level.disable_route_score else (20 if level.id < 13 else 10)
    algorithm = 0 if level.disable_algorithm_score or not level.default else 10
    return route + algorithm


class LevelMetricsSerializer(serializers.Serializer):
    """A default level (group and number) or a custom level (its id)."""

    group = serializers.ChoiceField(
        choices=list(DEFAULT_LEVEL_GROUPS), required=False
    )
    number = serializers.IntegerField(min_value=1, required=False)
    custom_level = serializers.IntegerField(min_value=1, required=False)
    score = serializers.IntegerField(min_value=0)
    time_spent = serializers.IntegerField(min_value=0)

    def validate(self, attrs):
        is_default = "group" in attrs or "number" in attrs
        if is_default == ("custom_level" in attrs):
            raise ValidationError(
                "Must have either a group and a number, or a custom_level."
            )

        if is_default:
            if "group" not in attrs or "number" not in attrs:
                raise ValidationError("Must have both a group and a number.")
            group = DEFAULT_LEVEL_GROUPS[attrs["group"]]
            if attrs["number"] > group["max_number"]:
                raise ValidationError(
                    {"number": [f"Must be at most {group['max_number']}."]}
                )
        return attrs


class LevelMetricsView(SpaAPIView):
    """
    Records a student's attempt at a level: adds to their LevelMetrics
    for the level (attempt count, time spent and, if beaten, top score) and to
    the level's DailyActivity count. The SPA sends every run, with a score of 0
    if the level wasn't completed.

    Only school students and independent learners are recorded. Nothing is
    saved unless every check passes: 403 for anyone else or for a level locked
    for the student's class, 400 for an unknown group, a number or score out
    of range or a negative time, and 404 for a level that doesn't exist.

    A custom level counts only if the student may open it (as the custom
    level page checks, see api_spa_custom_levels.py); otherwise 404.
    """

    def post(self, request):
        serializer = LevelMetricsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        session_user = get_session_user(request.user)
        if session_user is None or session_user["type"] not in (
            "student",
            "indy",
        ):
            raise PermissionDenied("Only students' attempts are recorded.")
        student = request.user.userprofile.student

        if "custom_level" in data:
            # Imported here: that module builds on this one.
            from game.views.api_spa_custom_levels import get_custom_level

            # Also refuses levels locked for the student's class.
            level = get_custom_level(request.user, data["custom_level"])
        else:
            group = DEFAULT_LEVEL_GROUPS[data["group"]]
            level = cached_default_level(
                str(data["number"] + group["name_offset"])
            )

            klass = student.class_field
            if (
                klass is not None
                and level.locked_for_class.filter(id=klass.id).exists()
            ):
                raise PermissionDenied("This level is locked for your class.")

        score = data["score"]
        max_score = get_max_score(level)
        if score > max_score:
            raise ValidationError({"score": [f"Must be at most {max_score}."]})

        time_spent = min(data["time_spent"], MAX_ATTEMPT_SECONDS)

        with transaction.atomic():
            level_metrics, created = LevelMetrics.objects.update_or_create(
                level=level,
                student=student,
                defaults={
                    "time_spent": F("time_spent") + time_spent,
                    "attempt_count": F("attempt_count") + 1,
                },
                create_defaults={
                    "level": level,
                    "student": student,
                    "top_score": score,
                    "time_spent": time_spent,
                    "attempt_count": 1,
                },
            )
            if not created and score > level_metrics.top_score:
                level_metrics.top_score = score
                level_metrics.save(update_fields=["top_score"])

            DailyActivity.objects.update_or_create(
                date=timezone.now().date(),
                level=level,
                defaults={"count": F("count") + 1},
                create_defaults={"count": 1},
            )

        return Response(status=status.HTTP_204_NO_CONTENT)
