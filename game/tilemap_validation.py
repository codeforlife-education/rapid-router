"""
Validates a tilemap sent by the new Rapid Router frontend's level editor (its
`ExportedOrthogonalTilemap`), before it's saved as a custom level.

Everything is checked against an allow-list, and anything unexpected is
rejected: an unknown key, ID, variant or property, a value of the wrong type
or out of range, or a level that can't be played (no road, no CFC, no house,
or objects on top of each other). The legacy save endpoint stored whatever it
was sent, which let security scanners store attack payloads in levels.

The allowed IDs and variants are the frontend's own, from
`src/phaser/tilesets/tilesets.ts` and the object factories under
`src/phaser/layers/objectGroup/objects/`. Keep them in step.
"""

import math
import typing as t

from game.tilemap_converter import (
    CHARACTERS,
    COLS,
    ROAD_TILES,
    ROWS,
    TILE_SIZE,
    TRAFFIC_LIGHT_IDS,
)

BACKGROUNDS = {"GRASS", "SNOW", "PAVEMENT"}
FRONTEND_CHARACTERS = set(CHARACTERS.values())

# Every road tile ID the frontend writes, with its rotation flags, plus 0 for
# an empty tile.
ROAD_IDS = {0} | {
    tile_id for tiles in ROAD_TILES.values() for tile_id in tiles.values()
}

SIDES = ("top", "right", "bottom", "left")
CORNERS = ("topLeft", "topRight", "bottomRight", "bottomLeft")

ANIMAL_IDS = {11, 12}  # Cow, pigeon.
LIGHT_IDS = set(TRAFFIC_LIGHT_IDS.values())  # Green, red.
CFC_IDS = set(range(15, 20))
HOUSE_IDS = set(range(20, 26))
SCENERY_IDS = set(range(26, 47))

# The variants each object can be drawn with.
VARIANTS: t.Dict[int, t.Set[str]] = {
    **{gid: set(SIDES) | set(CORNERS) for gid in ANIMAL_IDS},
    **{gid: set(SIDES) for gid in LIGHT_IDS | CFC_IDS},
    **{
        gid: set(SIDES)
        | {
            f"{side}{corner[0].upper()}{corner[1:]}"
            for corner in CORNERS
            for side in ("in", "out")
        }
        for gid in HOUSE_IDS
    },
}

# A traffic light's timing, in the van's actions. Optional: the frontend uses
# its default timing (red 3, green 3, start 0) without them. The legacy
# editor's lights always had these three, and converted lights keep their
# values unchanged, so there's no tighter range than a sanity bound.
LIGHT_TIMING = ("redDuration", "greenDuration", "startTime")
MAX_TIMING = 10_000

# The editor allows at most 50 scenery objects.
MAX_SCENERY = 50

MAP_WIDTH = COLS * TILE_SIZE
MAP_HEIGHT = ROWS * TILE_SIZE
# Scenery images are at most a few tiles across.
MAX_SCENERY_SIZE = 4 * TILE_SIZE


class TilemapError(ValueError):
    """The tilemap isn't one the frontend's editor could have made."""


def _fail(message: str) -> t.NoReturn:
    raise TilemapError(message)


def _dict(value: t.Any, keys: t.Set[str], name: str) -> t.Dict[str, t.Any]:
    if not isinstance(value, dict) or set(value) != keys:
        _fail(
            f"{name} must be an object with exactly: {', '.join(sorted(keys))}."
        )
    return value


def _list(value: t.Any, name: str, max_length: int) -> t.List[t.Any]:
    if not isinstance(value, list):
        _fail(f"{name} must be a list.")
    if len(value) > max_length:
        _fail(f"{name} can have at most {max_length} items.")
    return value


def _int(value: t.Any, name: str, low: int, high: int) -> int:
    # bool is a subclass of int.
    if not isinstance(value, int) or isinstance(value, bool):
        _fail(f"{name} must be a whole number.")
    if not low <= value <= high:
        _fail(f"{name} must be from {low} to {high}.")
    return value


def _number(value: t.Any, name: str, low: float, high: float) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(value)
    ):
        _fail(f"{name} must be a number.")
    if not low <= value <= high:
        _fail(f"{name} must be from {low} to {high}.")
    return value


def _property(value: t.Any, name: str, type_: str, label: str) -> t.Any:
    prop = _dict(value, {"name", "type", "value"}, label)
    if prop["name"] != name or prop["type"] != type_:
        _fail(f"{label} must be the {type_} property {name!r}.")
    return prop["value"]


def _properties(value: t.Any):
    props = _list(value, "properties", 2)
    if len(props) != 2:
        _fail("properties must be the background and the character.")
    background = _property(props[0], "background", "string", "properties[0]")
    if background not in BACKGROUNDS:
        _fail(
            f"The background must be one of: {', '.join(sorted(BACKGROUNDS))}."
        )
    character = _property(props[1], "character", "string", "properties[1]")
    if character not in FRONTEND_CHARACTERS:
        _fail(
            "The character must be one of: "
            f"{', '.join(sorted(FRONTEND_CHARACTERS))}."
        )
    return background, character


def _road(value: t.Any) -> t.Set[t.Tuple[int, int]]:
    """The road layer. Returns the (row, column) of every road tile."""
    rows = _list(_dict(value, {"data"}, "layers[0]")["data"], "The road", ROWS)
    if len(rows) != ROWS:
        _fail(f"The road must have {ROWS} rows.")

    tiles = set()
    for row, cells in enumerate(rows):
        cells = _list(cells, f"The road's row {row}", COLS)
        if len(cells) != COLS:
            _fail(f"The road's rows must have {COLS} tiles.")
        for col, tile_id in enumerate(cells):
            if isinstance(tile_id, bool) or tile_id not in ROAD_IDS:
                _fail(f"The road tile at row {row}, column {col} isn't valid.")
            if tile_id != 0:
                tiles.add((row, col))

    if not tiles:
        _fail("The level has no road.")
    return tiles


def _road_object(value: t.Any, ids: t.Set[int], name: str):
    """
    An object placed on a tile. Returns its ID, variant, (row, column) and its
    extra properties by name.
    """
    obj = _dict(value, {"gid", "properties"}, name)
    gid = obj["gid"]
    if isinstance(gid, bool) or gid not in ids:
        _fail(f"{name} has an unknown ID.")

    props = _list(
        obj["properties"], f"{name}'s properties", 3 + len(LIGHT_TIMING)
    )
    if len(props) < 3:
        _fail(f"{name} must have a variant, row and column.")
    variant = _property(props[0], "variant", "string", f"{name}'s variant")
    if variant not in VARIANTS[gid]:
        _fail(f"{name} has an unknown variant.")
    row = _property(props[1], "tileRow", "int", f"{name}'s row")
    col = _property(props[2], "tileCol", "int", f"{name}'s column")
    tile = (
        _int(row, f"{name}'s row", 0, ROWS - 1),
        _int(col, f"{name}'s column", 0, COLS - 1),
    )

    extra: t.Dict[str, int] = {}
    for prop in props[3:]:
        prop = _dict(prop, {"name", "type", "value"}, f"{name}'s properties")
        if gid not in LIGHT_IDS or prop["name"] not in LIGHT_TIMING:
            _fail(f"{name} has an unknown property.")
        if prop["type"] != "int" or prop["name"] in extra:
            _fail(f"{name}'s {prop['name']} isn't valid.")
        extra[prop["name"]] = _int(
            prop["value"], f"{name}'s {prop['name']}", -MAX_TIMING, MAX_TIMING
        )
    if extra and len(extra) != len(LIGHT_TIMING):
        _fail(f"{name} must have all of: {', '.join(LIGHT_TIMING)}, or none.")

    return gid, variant, tile, extra


def _scenery(value: t.Any, name: str):
    obj = _dict(value, {"gid", "x", "y", "width", "height", "rotation"}, name)
    if isinstance(obj["gid"], bool) or obj["gid"] not in SCENERY_IDS:
        _fail(f"{name} has an unknown ID.")
    _number(obj["x"], f"{name}'s x", -MAP_WIDTH, 2 * MAP_WIDTH)
    _number(obj["y"], f"{name}'s y", -MAP_HEIGHT, 2 * MAP_HEIGHT)
    _number(obj["width"], f"{name}'s width", 1, MAX_SCENERY_SIZE)
    _number(obj["height"], f"{name}'s height", 1, MAX_SCENERY_SIZE)
    _number(obj["rotation"], f"{name}'s rotation", -360, 360)


def validate_tilemap(tilemap: t.Any):
    """
    Checks a tilemap from the frontend's editor. Raises `TilemapError`, with a
    message for the user, if it isn't valid. Returns the background and the
    character, which the level's legacy columns need.
    """

    tilemap = _dict(tilemap, {"properties", "layers"}, "The tilemap")
    background, character = _properties(tilemap["properties"])

    layers = _list(tilemap["layers"], "layers", 4)
    if len(layers) != 4:
        _fail("layers must be the road, obstacles, endpoints and scenery.")
    road = _road(layers[0])

    # Endpoints: one CFC, at least one house, each on its own road tile.
    endpoints = _list(
        _dict(layers[2], {"objects"}, "layers[2]")["objects"],
        "The endpoints",
        ROWS * COLS,
    )
    endpoint_tiles = set()
    cfcs = houses = 0
    for index, value in enumerate(endpoints):
        gid, _, tile, _ = _road_object(
            value, CFC_IDS | HOUSE_IDS, f"Endpoint {index}"
        )
        if tile not in road:
            _fail(f"Endpoint {index} isn't on the road.")
        if tile in endpoint_tiles:
            _fail(f"Endpoint {index} is on the same tile as another.")
        endpoint_tiles.add(tile)
        if gid in CFC_IDS:
            cfcs += 1
        else:
            houses += 1
    if cfcs != 1:
        _fail("The level must have exactly one CFC.")
    if houses == 0:
        _fail("The level must have at least one house.")

    # Obstacles: an animal (on the road or the grass) or lights (on the road,
    # at most one per side), never on an endpoint's tile.
    obstacles = _list(
        _dict(layers[1], {"objects"}, "layers[1]")["objects"],
        "The obstacles",
        ROWS * COLS * len(SIDES),
    )
    animal_tiles = set()
    light_sides = set()
    for index, value in enumerate(obstacles):
        gid, variant, tile, _ = _road_object(
            value, ANIMAL_IDS | LIGHT_IDS, f"Obstacle {index}"
        )
        if tile in endpoint_tiles:
            _fail(f"Obstacle {index} is on a CFC's or house's tile.")
        if gid in ANIMAL_IDS:
            if tile in animal_tiles or any(
                lit == tile for lit, _ in light_sides
            ):
                _fail(f"Obstacle {index} is on the same tile as another.")
            animal_tiles.add(tile)
        else:
            if tile not in road:
                _fail(f"Obstacle {index} isn't on the road.")
            if tile in animal_tiles or (tile, variant) in light_sides:
                _fail(f"Obstacle {index} is on the same tile as another.")
            light_sides.add((tile, variant))

    sceneries = _list(
        _dict(layers[3], {"objects"}, "layers[3]")["objects"],
        "The scenery",
        MAX_SCENERY,
    )
    for index, value in enumerate(sceneries):
        _scenery(value, f"Scenery {index}")

    return background, character
