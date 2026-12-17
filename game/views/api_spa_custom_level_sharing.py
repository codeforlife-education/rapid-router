"""
Sharing custom levels, for the new Rapid Router frontend's level editor. Part
of the SPA's API: see game/views/api_spa.py for its conventions.

The rules follow legacy's (game/permissions.py: CanShareLevel and
CanShareLevelWith; game/views/level_editor.py: SharingInformationForEditor and
ShareLevelView):
- A school student can share their own level, once their teacher has
  approved it, with their classmates and their teacher.
- A teacher can share a level they own, or one that was shared with them,
  with the students in their classes (every class in the school, for an
  admin teacher) and the other teachers in their school.
- Independent learners can't share levels.

Where legacy left gaps, every check fails closed:
- Legacy's share endpoint never checked whether the user may share the level
  (its permission class was listed but never run on the level), so anyone
  could share or unshare any level by its id. Here the level must be one the
  user may open (else 404) and may share (else 403).
- Legacy shared with any allowed user whose id was sent, including inactive
  ones, and silently skipped the rest. Here a request can only name people
  the user's sharing list offers, or nothing changes (400).
- The owner isn't listed (legacy showed them as "shared").
- A school student's level can't be unshared from their teacher, by anyone
  (legacy let the student, or a teacher it was shared with, unshare it).
"""

import typing as t

from codeforlife.legacy.models import Student, Teacher
from game.views.api_spa import SpaAPIView
from game.views.api_spa_custom_levels import (
    get_always_shared_user_id,
    get_custom_level,
    require_session_user,
)
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from portal.templatetags.app_tags import make_into_username

# The most people one request can share with or unshare from.
MAX_RECIPIENTS = 1000


def get_sharing_refusal(user, level) -> t.Optional[str]:
    """Why the user can't share the level (which they may open), or None."""

    userprofile = user.userprofile

    student = getattr(userprofile, "student", None)
    if student is not None:
        if student.is_independent():
            return "Independent learners can't share levels."
        if level.owner_id != userprofile.id:
            return "You can only share your own levels."
        if level.needs_approval:
            return (
                "Your teacher needs to approve this level before you can "
                "share it."
            )
        return None

    if getattr(userprofile, "teacher", None) is not None:
        if (
            level.owner_id == userprofile.id
            or level.shared_with.filter(id=user.id).exists()
        ):
            return None
        return "You can only share levels you own or that were shared with you."

    return "You can't share levels."


def get_recipient_groups(user, level) -> t.List[t.Dict[str, t.Any]]:
    """
    The people the user can share the level with, in groups, and whether
    each already has it. Each group is a class's students (kind "class") or
    teachers (kind "teachers"). Only active accounts, never the user or the owner.
    """

    shared_ids = set(level.shared_with.values_list("id", flat=True))
    always_shared_id = get_always_shared_user_id(level)
    excluded_ids = {user.id, level.owner.user_id}

    def people(users):
        # Sorted here: names are encrypted, so the database can't sort them.
        return sorted(
            (
                {
                    "id": person.id,
                    "name": make_into_username(person),
                    "shared": person.id in shared_ids,
                    # Can't be unshared (a student's teacher).
                    "always_shared": person.id == always_shared_id
                    and person.id in shared_ids,
                }
                for person in users
                if person.id not in excluded_ids
            ),
            key=lambda person: (person["name"].casefold(), person["id"]),
        )

    def students_in(klass):
        return [
            student.new_user
            for student in Student.objects.filter(
                class_field=klass, new_user__is_active=True
            ).select_related("new_user")
        ]

    groups = []
    userprofile = user.userprofile

    student = getattr(userprofile, "student", None)
    if student is not None:
        klass = student.class_field
        teacher_user = klass.teacher.new_user
        if teacher_user.is_active:
            groups.append(
                {
                    "kind": "teachers",
                    "name": "Your teacher",
                    "people": people([teacher_user]),
                }
            )
        groups.append(
            {
                "kind": "class",
                "name": f"Your class ({klass.name})",
                "people": people(students_in(klass)),
            }
        )

    teacher = getattr(userprofile, "teacher", None)
    if teacher is not None:
        if teacher.is_admin and teacher.school is not None:
            classes = teacher.school.classes() or []
        else:
            classes = list(teacher.class_teacher.all())

        for klass in classes:
            name = klass.name
            if klass.teacher_id != teacher.id:
                name += f" ({make_into_username(klass.teacher.new_user)})"
            groups.append(
                {
                    "kind": "class",
                    "name": name,
                    "people": people(students_in(klass)),
                }
            )

        if teacher.school is not None:
            teachers = [
                colleague.new_user
                for colleague in Teacher.objects.filter(
                    school=teacher.school, new_user__is_active=True
                ).select_related("new_user")
            ]
            groups.append(
                {
                    "kind": "teachers",
                    "name": "Teachers",
                    "people": people(teachers),
                }
            )

    # Groups with nobody to share with aren't worth showing.
    return [group for group in groups if group["people"]]


def sharing_response(user, level):
    refusal = get_sharing_refusal(user, level)
    return Response(
        {
            "can_share": refusal is None,
            "reason": refusal,
            "groups": [] if refusal else get_recipient_groups(user, level),
        }
    )


class ShareSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["share", "unshare"])
    recipients = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=MAX_RECIPIENTS,
    )


class CustomLevelSharingView(SpaAPIView):
    """
    GET: who the user can share the level with. If they can't share it,
    `can_share` is false and `reason` says why (so the editor can explain).
    POST: shares the level with, or unshares it from, some of those people.
    Answers the same as GET.
    """

    def get(self, request, level_id):
        require_session_user(request)
        level = get_custom_level(request.user, level_id)
        return sharing_response(request.user, level)

    def post(self, request, level_id):
        require_session_user(request)
        level = get_custom_level(request.user, level_id)

        refusal = get_sharing_refusal(request.user, level)
        if refusal:
            raise PermissionDenied(refusal)

        serializer = ShareSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        allowed_ids = {
            person["id"]
            for group in get_recipient_groups(request.user, level)
            for person in group["people"]
        }
        recipient_ids = set(data["recipients"])
        if not recipient_ids <= allowed_ids:
            raise ValidationError(
                {
                    "recipients": [
                        "You can't share this level with some of them."
                    ]
                }
            )

        always_shared_id = get_always_shared_user_id(level)
        if data["action"] == "unshare" and always_shared_id in recipient_ids:
            raise ValidationError(
                {
                    "recipients": [
                        "A student's level is always shared with their teacher."
                    ]
                }
            )

        if data["action"] == "share":
            level.shared_with.add(*recipient_ids)
        else:
            level.shared_with.remove(*recipient_ids)

        return sharing_response(request.user, level)
