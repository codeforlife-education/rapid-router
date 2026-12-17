"""
Adds the "pigeon crossing" condition block, which the new Rapid Router
frontend offers. Custom levels store the blocks they allow as LevelBlock rows,
so each block needs a Block row. Additive: the legacy game never uses it.
"""

from django.db import migrations


def add_block(apps, schema_editor):
    Block = apps.get_model("game", "Block")
    # A new database gets every block, this one included, from the game
    # fixture (which sets their ids), so don't take one of its ids first.
    if not Block.objects.exists():
        return
    # 2 is "Condition".
    Block.objects.get_or_create(
        type="pigeon_crossing", defaults={"block_type": 2}
    )


def remove_block(apps, schema_editor):
    Block = apps.get_model("game", "Block")
    Block.objects.filter(type="pigeon_crossing").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("game", "0008_level_tilemap"),
    ]

    operations = [
        migrations.RunPython(add_block, reverse_code=remove_block),
    ]
