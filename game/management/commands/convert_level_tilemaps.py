"""
Converts custom levels into the new Rapid Router frontend's tilemap format
and stores the result in `Level.tilemap`.

Usage:
    python manage.py convert_level_tilemaps [--dry-run] [--all]

Only custom levels are converted: the default levels' tilemaps ship with the
frontend. By default, only levels without a tilemap are converted, so the
command can be stopped and run again. Levels that can't be converted are
reported and left without a tilemap.
"""

import typing as t

from django.core.management.base import BaseCommand
from django.db.models import Prefetch
from game.models import Level, LevelDecor
from game.tilemap_converter import ConversionError, convert_level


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

    def handle(self, *args, dry_run: bool, reconvert: bool, **options):
        levels = Level.objects.filter(default=False)
        if not reconvert:
            levels = levels.filter(tilemap__isnull=True)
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

        converted = failed = with_warnings = 0
        failures: t.Dict[str, int] = {}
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
                failures[str(error)] = failures.get(str(error), 0) + 1
                self.stdout.write(f"Level {level.id}: FAILED: {error}")
                continue

            converted += 1
            if conversion.warnings:
                with_warnings += 1
                for warning in conversion.warnings:
                    warnings[warning] = warnings.get(warning, 0) + 1
                    self.stdout.write(f"Level {level.id}: warning: {warning}")

            if not dry_run:
                level.tilemap = conversion.tilemap
                # Saving through the model also clears the level's cache.
                level.save(update_fields=["tilemap"])

        self.stdout.write("")
        self.stdout.write(
            f"{'Would convert' if dry_run else 'Converted'} {converted} levels"
            f" ({with_warnings} with warnings); {failed} failed."
        )
        for title, counts in (("Failures", failures), ("Warnings", warnings)):
            if counts:
                self.stdout.write(f"{title}, most common first:")
                for message, count in sorted(
                    counts.items(), key=lambda item: -item[1]
                ):
                    self.stdout.write(f"  {count} x {message}")
