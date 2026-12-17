"""
Custom levels, for the new Rapid Router frontend's level editor and its
custom level page. Part of the SPA's API: see game/views/api_spa.py for its
conventions.

The rules follow legacy's (game/permissions.py, game/views/level_editor.py),
except where legacy left a gap. Every check fails closed:
- A school student can only open their own levels and levels shared with
  them. Legacy let them play any approved level, from any school, by its id.
- A level can only be opened through sharing by someone in the owner's
  school. Legacy checked this when loading a level, but not when listing them.
- Levels that can't be read are treated as not found: ones with no owner (the
  legacy editor's throwaway "anonymous" levels) and ones whose owner was
  anonymised or deactivated (their names and texts were encrypted with a key
  that has since been deleted).
- A level someone may not open answers 404, the same as a level that doesn't
  exist, so ids can't be probed.

Saving keeps legacy's approval flow: a school student's level needs their
teacher's approval (again, each time they change it), and the teacher is
emailed; it's shared with their teacher and the school's admin teachers.

Levels are stored in the frontend's tilemap format (Level.tilemap). The
legacy columns that describe the road get empty placeholders, so a level made
in the new editor can't be played by the legacy game.
"""

import re
import typing as t

import game.level_management as level_management
from codeforlife.legacy.app_settings import domain
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import reverse
from game.character import get_character
from game.models import Block, Level, LevelBlock
from game.theme import get_theme
from game.tilemap_converter import CHARACTERS, ConversionError, get_tilemap
from game.tilemap_validation import TilemapError, validate_tilemap
from game.views.api_spa import SpaAPIView, get_session_user
from rest_framework import serializers, status
from rest_framework.exceptions import (
    NotFound,
    PermissionDenied,
    ValidationError,
)
from rest_framework.response import Response

from portal.templatetags.app_tags import make_into_username

# The legacy name of each block the frontend knows. Six blocks have a
# different name in each game; the rest are the same.
SPA_TO_LEGACY_BLOCKS = {
    # Commands.
    "move_forwards": "move_forwards",
    "turn_left": "turn_left",
    "turn_right": "turn_right",
    "turn_around": "turn_around",
    "wait": "wait",
    "deliver": "deliver",
    "sound_horn": "sound_horn",
    # Conditions.
    "road_exists": "road_exists",
    "traffic_light": "traffic_light",
    "dead_end": "dead_end",
    "at_destination": "at_destination",
    "cow_crossing": "cow_crossing",
    "pigeon_crossing": "pigeon_crossing",
    # Loops.
    "repeat_while": "controls_repeat_while",
    "repeat_until": "controls_repeat_until",
    "controls_repeat": "controls_repeat",
    # Logic, numbers and variables.
    "controls_if": "controls_if",
    "logic_negate": "logic_negate",
    "logic_compare": "logic_compare",
    "math_number": "math_number",
    "math_change": "variables_increment",
    "variables_get": "variables_get",
    "variables_set": "variables_set",
    # Procedures.
    "procedures_defnoreturn": "declare_proc",
    "procedures_callnoreturn": "call_proc",
}
LEGACY_TO_SPA_BLOCKS = {
    legacy: spa for spa, legacy in SPA_TO_LEGACY_BLOCKS.items()
}
# Legacy's "set variable to a number" block: the frontend's "set variable"
# block does the same.
LEGACY_TO_SPA_BLOCKS["variables_numeric_set"] = "variables_set"

# How many of a block a level can allow (the editor offers 1 to 9, or no
# limit). Legacy levels can allow more.
MAX_BLOCK_LIMIT = 100

# The editor's range for the maximum number of steps.
MIN_FUEL, MAX_FUEL = 1, 100

# The legacy editor's rules for which characters a level's texts may contain.
# The description and hint may also have line breaks: the new editor's boxes
# for them take several lines, and line breaks can't be used to inject code.
NAME_PATTERN = re.compile(r"[\w ]*")
TEXT_PATTERN = re.compile(r"[\w.?!', ]*")
MULTILINE_TEXT_PATTERN = re.compile(r"[\w.?!', \n]*")

# The frontend's background -> the legacy theme.
THEMES = {"GRASS": "grass", "SNOW": "snow", "PAVEMENT": "city"}
# The frontend's character -> the legacy character.
LEGACY_CHARACTERS = {spa: legacy for legacy, spa in CHARACTERS.items()}

# The three legacy flags for each of the frontend's modes, and back.
MODES = {
    # (blockly_enabled, python_enabled, python_view_enabled)
    "blockly": (True, False, False),
    "blocklyAndPython": (True, False, True),
    "python": (False, True, False),
}

# The legacy columns that describe the road, for a level saved by the new
# editor: an empty road (see the module's docstring).
LEGACY_ROAD_PLACEHOLDERS = {
    "path": "[]",
    "origin": "[]",
    "destinations": "[[]]",
    "traffic_lights": "[]",
    "cows": "[]",
}


# ------------------------------------------------------------------------------
# Who can do what
# ------------------------------------------------------------------------------


def readable_custom_levels():
    """
    Custom levels whose texts can be decrypted: ones with an owner who is
    active and still has their encryption key.
    """

    return Level.objects.filter(
        default=False,
        anonymous=False,
        owner__isnull=False,
        owner__user__is_active=True,
        owner__user__dek__isnull=False,
    ).select_related(
        "owner__user", "owner__teacher", "owner__student__class_field__teacher"
    )


def get_school(userprofile):
    """The school of a teacher, or of a student in a class, or None."""

    teacher = getattr(userprofile, "teacher", None)
    if teacher is not None:
        return teacher.school

    student = getattr(userprofile, "student", None)
    if student is not None and student.class_field is not None:
        return student.class_field.teacher.school

    return None


def in_same_school(userprofile, other_userprofile):
    school = get_school(userprofile)
    return school is not None and school == get_school(other_userprofile)


def teaches_owner(user, level):
    """
    Whether the user is the teacher of the level's owner, or an admin teacher
    in the owner's school. Legacy lets them open and delete their students'
    levels.
    """

    teacher = getattr(user.userprofile, "teacher", None)
    if teacher is None:
        return False

    owner_student = getattr(level.owner, "student", None)
    if owner_student is None or owner_student.class_field is None:
        return False

    if owner_student.class_field.teacher == teacher:
        return True

    return (
        teacher.is_admin
        and teacher.school is not None
        and teacher.school == get_school(level.owner)
    )


def can_open(user, level):
    """
    Whether the user may open the level, to play it or to load it in the
    editor. The level must be one of `readable_custom_levels()`.
    """

    userprofile = user.userprofile
    if level.owner_id == userprofile.id:
        return True

    student = getattr(userprofile, "student", None)
    if student is not None:
        klass = student.class_field
        if (
            klass is not None
            and level.locked_for_class.filter(id=klass.id).exists()
        ):
            return False
        # Students only see their classmates' levels once they're approved.
        if level.needs_approval:
            return False

    if level.shared_with.filter(id=user.id).exists() and in_same_school(
        userprofile, level.owner
    ):
        return True

    return teaches_owner(user, level)


def get_always_shared_user_id(level):
    """
    The user the level must always be shared with: a school student's class
    teacher (who approves it). None for anyone else's level.
    """

    owner_student = getattr(level.owner, "student", None)
    if owner_student is None or owner_student.class_field is None:
        return None
    return owner_student.class_field.teacher.new_user_id


def get_custom_level(user, level_id):
    """The custom level the user may open, else 404."""

    level = get_object_or_404(readable_custom_levels(), id=level_id)
    if not can_open(user, level):
        raise NotFound()
    return level


def require_session_user(request):
    """
    The logged-in user as get_session_user sees them. Accounts without a
    teacher or student profile can't have levels.
    """

    session_user = get_session_user(request.user)
    if session_user is None:
        raise PermissionDenied("Only teachers and students have custom levels.")
    return session_user


# ------------------------------------------------------------------------------
# Reading levels
# ------------------------------------------------------------------------------


def get_blocks(level):
    """The level's blocks, as the frontend names them."""

    blocks: t.Dict[str, t.Optional[int]] = {}
    # In the order they were saved (the editor's order).
    for level_block in (
        LevelBlock.objects.filter(level=level)
        .select_related("type")
        .order_by("id")
    ):
        name = LEGACY_TO_SPA_BLOCKS.get(level_block.type.type)
        if name is None:
            continue
        number = level_block.number
        if name in blocks:
            # Two legacy blocks became one: allow both's worth.
            previous = blocks[name]
            number = (
                None
                if previous is None or number is None
                else previous + number
            )
        blocks[name] = number

    return [
        name if number is None else [name, number]
        for name, number in blocks.items()
    ]


def get_mode(level):
    if level.python_enabled and not level.blockly_enabled:
        return "python"
    if level.blockly_enabled and (
        level.python_view_enabled or level.python_enabled
    ):
        return "blocklyAndPython"
    return "blockly"


def summarise(level):
    return {
        "id": level.id,
        "name": level.name,
        "owner": make_into_username(level.owner.user),
        "needs_approval": level.needs_approval,
    }


# ------------------------------------------------------------------------------
# Saving levels
# ------------------------------------------------------------------------------


def text_field(pattern, max_length, allow_blank, allowed):
    def validate(value):
        if not pattern.fullmatch(value):
            raise ValidationError(f"Can only contain {allowed}.")

    return serializers.CharField(
        max_length=max_length,
        allow_blank=allow_blank,
        trim_whitespace=True,
        validators=[validate],
    )


class CustomLevelSerializer(serializers.Serializer):
    name = text_field(
        NAME_PATTERN,
        Level.name_max_length,
        False,
        "letters, numbers and spaces",
    )
    subtitle = text_field(
        TEXT_PATTERN,
        Level.subtitle_max_length,
        True,
        "letters, numbers, spaces and . ? ! ' ,",
    )
    description = text_field(
        MULTILINE_TEXT_PATTERN,
        Level.lesson_max_length,
        True,
        "letters, numbers, spaces, line breaks and . ? ! ' ,",
    )
    hint = text_field(
        MULTILINE_TEXT_PATTERN,
        Level.hint_max_length,
        True,
        "letters, numbers, spaces, line breaks and . ? ! ' ,",
    )
    mode = serializers.ChoiceField(choices=list(MODES))
    blockly_toolbox_block_types = serializers.JSONField()
    max_fuel = serializers.IntegerField(min_value=MIN_FUEL, max_value=MAX_FUEL)
    tilemap = serializers.JSONField()

    def validate_blockly_toolbox_block_types(self, value):
        """
        A list of block types, each either a name (no limit) or a [name, limit]
        pair. Returns {legacy block name: limit or None}.
        """

        if not isinstance(value, list) or len(value) > len(
            SPA_TO_LEGACY_BLOCKS
        ):
            raise ValidationError("Must be a list of blocks.")

        blocks: t.Dict[str, t.Optional[int]] = {}
        for entry in value:
            limit = None
            if isinstance(entry, list):
                if len(entry) != 2:
                    raise ValidationError(
                        "A limited block must be [type, limit]."
                    )
                entry, limit = entry
                if (
                    not isinstance(limit, int)
                    or isinstance(limit, bool)
                    or not 1 <= limit <= MAX_BLOCK_LIMIT
                ):
                    raise ValidationError(
                        f"A block's limit must be from 1 to {MAX_BLOCK_LIMIT}."
                    )
            if not isinstance(entry, str) or entry not in SPA_TO_LEGACY_BLOCKS:
                raise ValidationError("Unknown block type.")
            legacy = SPA_TO_LEGACY_BLOCKS[entry]
            if legacy in blocks:
                raise ValidationError("Each block can only be listed once.")
            blocks[legacy] = limit

        return blocks

    def validate_tilemap(self, value):
        try:
            validate_tilemap(value)
        except TilemapError as error:
            raise ValidationError(str(error)) from error
        return value

    def validate(self, attrs):
        # The legacy columns that the tilemap's properties replace.
        background, character = validate_tilemap(attrs["tilemap"])
        attrs["theme"] = THEMES[background]
        attrs["character"] = LEGACY_CHARACTERS[character]
        return attrs


def set_blocks(level, blocks):
    """Replaces the level's LevelBlocks. `blocks` is {legacy name: limit}."""

    block_rows = {
        block.type: block for block in Block.objects.filter(type__in=blocks)
    }
    missing = set(blocks) - set(block_rows)
    if missing:
        # A Block row is missing from the database (e.g. migration 0009 hasn't
        # run). Refuse rather than silently save fewer blocks.
        raise ValidationError(
            {"blockly_toolbox_block_types": ["Unknown block type."]}
        )

    LevelBlock.objects.filter(level=level).delete()
    LevelBlock.objects.bulk_create(
        LevelBlock(level=level, type=block_rows[name], number=limit)
        for name, limit in blocks.items()
    )


def email_teacher(request, level):
    """Asks a school student's teacher to approve their level (as legacy)."""

    student = level.owner.student
    teacher_email = student.class_field.teacher.new_user.email
    moderate_url = f"{domain(request)}{reverse('level_moderation')}"
    level_url = (
        f"{domain(request)}"
        f"{reverse('play_custom_level', kwargs={'levelId': level.id})}"
    )
    student_name = str(student)
    class_name = student.class_field.name

    # Only email once the level is saved for sure.
    transaction.on_commit(
        lambda: level_management.email_new_custom_level(
            teacher_email, moderate_url, level_url, student_name, class_name
        )
    )


def save(request, level, data, created):
    """Saves the level, and runs legacy's approval flow."""

    level.name = data["name"]
    level.subtitle = data["subtitle"]
    level.lesson = data["description"]
    level.hint = data["hint"]
    level.max_fuel = data["max_fuel"]
    (
        level.blockly_enabled,
        level.python_enabled,
        level.python_view_enabled,
    ) = MODES[data["mode"]]
    level.theme = get_theme(data["theme"])
    level.character = get_character(data["character"])
    level.tilemap = data["tilemap"]
    for column, value in LEGACY_ROAD_PLACEHOLDERS.items():
        setattr(level, column, value)
    # As legacy: custom levels are scored on their route only.
    level.disable_algorithm_score = True

    owner = level.owner
    owner_student = getattr(owner, "student", None)
    is_school_student = (
        owner_student is not None and not owner_student.is_independent()
    )

    if created and not is_school_student:
        # Teachers' and independent learners' levels don't need approval.
        level.needs_approval = False

    # Each time a school student changes an approved level, it needs
    # approving again.
    email = is_school_student and (created or not level.needs_approval)
    if is_school_student:
        level.needs_approval = True

    level.save()
    # The legacy editor's decor is replaced by the tilemap's scenery.
    level_management.set_decor(level, [])
    set_blocks(level, data["blockly_toolbox_block_types"])

    # A school student's level is always shared with their teacher (see
    # get_always_shared_user_id). Shared on every save, not only the first:
    # it repairs levels unshared in legacy, and follows a student who moved
    # class.
    if is_school_student:
        level.shared_with.add(owner_student.class_field.teacher.new_user)

    if created:
        teacher = (
            owner_student.class_field.teacher
            if is_school_student
            else getattr(owner, "teacher", None)
        )

        if teacher is not None and teacher.school is not None:
            admins = teacher.school.admins() or []
            level.shared_with.add(
                *(
                    admin.new_user
                    for admin in admins
                    if admin.new_user_id != request.user.id
                )
            )

    if email:
        email_teacher(request, level)


# ------------------------------------------------------------------------------
# Views
# ------------------------------------------------------------------------------


class CustomLevelListView(SpaAPIView):
    """
    GET: the user's own levels (scope=owned) or the levels shared with them
    (scope=shared), for the editor's Load dialog.
    POST: creates a level owned by the user. Answers {"id": ...}.
    """

    def get(self, request):
        require_session_user(request)
        scope = request.query_params.get("scope")

        if scope == "owned":
            levels = readable_custom_levels().filter(
                owner=request.user.userprofile
            )
        elif scope == "shared":
            levels = (
                readable_custom_levels()
                .filter(shared_with=request.user)
                .exclude(owner=request.user.userprofile)
            )
        else:
            raise ValidationError({"scope": ["Must be one of: owned, shared."]})

        return Response(
            {
                "levels": [
                    summarise(level)
                    for level in levels.order_by("id")
                    if scope == "owned" or can_open(request.user, level)
                ]
            }
        )

    def post(self, request):
        require_session_user(request)

        serializer = CustomLevelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            level = Level(default=False, owner=request.user.userprofile)
            save(request, level, serializer.validated_data, created=True)

        return Response({"id": level.id}, status=status.HTTP_201_CREATED)


class CustomLevelDetailView(SpaAPIView):
    """
    GET: the level, to play it or to load it in the editor.
    PUT: replaces the level. Only its owner can.
    DELETE: deletes the level. Its owner, their teacher and the school's admin
    teachers can.
    """

    def get(self, request, level_id):
        require_session_user(request)
        level = get_custom_level(request.user, level_id)

        try:
            tilemap = get_tilemap(level)
        except ConversionError as error:
            # A legacy level the new game can't draw.
            raise NotFound("This level can't be opened.") from error

        return Response(
            {
                "id": level.id,
                "name": level.name,
                "subtitle": level.subtitle,
                "description": level.lesson,
                "hint": level.hint,
                "mode": get_mode(level),
                "blockly_toolbox_block_types": get_blocks(level),
                "max_fuel": level.max_fuel,
                "tilemap": tilemap,
                "owned": level.owner_id == request.user.userprofile.id,
                "needs_approval": level.needs_approval,
            }
        )

    def put(self, request, level_id):
        require_session_user(request)
        level = get_custom_level(request.user, level_id)
        if level.owner_id != request.user.userprofile.id:
            raise PermissionDenied("Only the level's owner can change it.")

        serializer = CustomLevelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            save(request, level, serializer.validated_data, created=False)

        return Response({"id": level.id})

    def delete(self, request, level_id):
        require_session_user(request)
        level = get_custom_level(request.user, level_id)
        if level.owner_id != request.user.userprofile.id and not teaches_owner(
            request.user, level
        ):
            raise PermissionDenied("Only the level's owner can delete it.")

        level.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
