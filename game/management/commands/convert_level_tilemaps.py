"""
Converts custom levels into the new Rapid Router frontend's tilemap format
and stores the result in `Level.tilemap`.

Usage:
    python manage.py convert_level_tilemaps [--dry-run] [--all] [--samples N]

Only custom levels are converted: the default levels' tilemaps ship with the
frontend. Levels that can no longer be read are skipped: those whose owner
was anonymised (deleting the owner's encryption key, so the level's name and
texts can't be decrypted) and those with no owner (legacy's throwaway random
levels, whose texts can't be decrypted either). By default, only levels
without a tilemap are converted, so the command can be stopped and run
again. Levels that can't be converted are reported and left without a
tilemap. Levels that convert, but that the new editor's save would refuse
(see game/tilemap_validation.py), are reported as warnings.
"""

import re
import typing as t

from django.core.management.base import BaseCommand
from django.db.models import Prefetch, Q
from game.models import Level, LevelDecor
from game.tilemap_converter import ConversionError, convert_level
from game.tilemap_validation import TilemapError, validate_tilemap

# How much of a sample value to show.
SAMPLE_LENGTH = 80


class Command(BaseCommand):
    help = "Converts custom levels into the new frontend's tilemap format."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Convert the levels and report the results, without saving.",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            dest="reconvert",
            help="Convert levels again even if they already have a tilemap.",
        )
        parser.add_argument(
            "--samples",
            type=int,
            default=0,
            metavar="N",
            help=(
                "In the summary, show up to N failed levels for each failure,"
                " with the start of the stored value at fault where there's"
                " one (e.g. text that isn't valid JSON)."
            ),
        )

    def handle(
        self,
        *args,
        dry_run: bool,
        reconvert: bool,
        samples: int,
        **options,
    ):
        levels = Level.objects.filter(default=False)
        if not reconvert:
            levels = levels.filter(tilemap__isnull=True)
        unreadable = Q(owner__isnull=True) | Q(owner__user__dek__isnull=True)
        anonymised = levels.filter(
            owner__isnull=False, owner__user__dek__isnull=True
        ).count()
        ownerless = levels.filter(owner__isnull=True).count()
        levels = levels.exclude(unreadable)
        levels = levels.order_by("id").only(
            "id",
            "path",
            "origin",
            "destinations",
            "traffic_lights",
            "cows",
            "theme_name",
            "character_name",
        )

        # Counted up front, so the summary can show every level was processed.
        to_process = levels.count()

        converted = failed = with_warnings = 0
        failures: t.Dict[str, int] = {}
        failure_samples: t.Dict[str, t.List[str]] = {}
        warnings: t.Dict[str, int] = {}
        for level in levels.prefetch_related(
            Prefetch(
                "leveldecor_set", queryset=LevelDecor.objects.order_by("id")
            )
        ).iterator(chunk_size=500):
            try:
                conversion = convert_level(level)
            except ConversionError as error:
                failed += 1
                message = str(error)
                failures[message] = failures.get(message, 0) + 1
                level_samples = failure_samples.setdefault(message, [])
                if len(level_samples) < samples:
                    level_samples.append(self.sample(level.id, error.value))
                self.stdout.write(f"Level {level.id}: FAILED: {error}")
                continue

            converted += 1
            level_warnings = list(conversion.warnings)
            # The owner can open the level in the new editor, but saving it
            # again would be refused until they fix this.
            try:
                validate_tilemap(conversion.tilemap)
            except TilemapError as error:
                # Without the item's number, so the summary groups them.
                level_warnings.append(
                    "The new editor won't save it as is: "
                    + re.sub(r"\d+", "N", str(error))
                )
            if level_warnings:
                with_warnings += 1
                for warning in level_warnings:
                    warnings[warning] = warnings.get(warning, 0) + 1
                    self.stdout.write(f"Level {level.id}: warning: {warning}")

            if not dry_run:
                level.tilemap = conversion.tilemap
                # Saving through the model also clears the level's cache.
                level.save(update_fields=["tilemap"])

        self.stdout.write("")
        processed = converted + failed
        self.stdout.write(
            f"Processed {processed} of the {to_process} levels to process"
            + ("." if processed == to_process else " - SOME WERE MISSED.")
        )
        self.stdout.write(
            f"{'Would convert' if dry_run else 'Converted'} {converted} levels"
            f" ({with_warnings} with warnings); {failed} failed."
        )
        self.stdout.write(
            f"Skipped {anonymised} levels with an anonymised owner and"
            f" {ownerless} with no owner."
        )
        for title, counts in (("Failures", failures), ("Warnings", warnings)):
            if counts:
                self.stdout.write(f"{title}, most common first:")
                for message, count in sorted(
                    counts.items(), key=lambda item: -item[1]
                ):
                    self.stdout.write(f"  {count} x {message}")
                    for sample in failure_samples.get(message, []):
                        self.stdout.write(f"      e.g. {sample}")

    @staticmethod
    def sample(level_id: int, value: t.Any):
        """A failed level, and the start of its value at fault, if any."""
        if value is None:
            return f"level {level_id}"
        text = str(value)
        # repr, so the value is shown exactly and never interpreted.
        return (
            f"level {level_id} ({len(text)} characters):"
            f" {text[:SAMPLE_LENGTH]!r}"
        )
