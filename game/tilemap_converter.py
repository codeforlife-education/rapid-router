"""
Converts a level from legacy's format (road nodes, origin, destinations,
traffic lights, cows and decor) into the tilemap format the new Rapid Router
frontend plays and edits (its `ExportedOrthogonalTilemap`).

The mapping was worked out against the frontend's hand-made tilemaps of the
128 default levels, and is checked against them the same way.

Things the frontend has no equivalent for are dropped or changed, and
reported as warnings rather than failing the conversion:
- brown cows become the frontend's one cow;
- animals with no valid tile on the grid, which legacy never drew;
- duplicate destinations (legacy made the house need one delivery per copy)
  and destinations on the origin's tile (the frontend can't put a house on
  the CFC's tile);
- decor with no matching scenery ("cfc", "tile1", "tile2", and any name
  legacy's editor wouldn't have saved).

Legacy's game ignores a cow group's min/max cow count and shows an animal on
every potential tile, so the frontend's level does too. Animals on the grass
stay there, as in legacy, where the character never reaches them.

A level that can't be drawn on the frontend's grid raises `ConversionError`.
"""

import json
import typing as t
from dataclasses import dataclass, field

# The grid, in tiles, and the size of a tile, in pixels.
COLS, ROWS = 10, 8
TILE_SIZE = 64
# Legacy draws a 100px tile, with y measured up from the bottom of the map.
LEGACY_TILE_SIZE = 100
LEGACY_MAP_HEIGHT = ROWS * LEGACY_TILE_SIZE
SCALE = TILE_SIZE / LEGACY_TILE_SIZE

# Tiled's flip flags, which the frontend uses to rotate tiles.
FLIP_H = 0x80000000
FLIP_V = 0x40000000
FLIP_D = 0x20000000
# The flags that rotate a tile clockwise by 0, 90, 180 or 270 degrees.
ROTATIONS = (0, FLIP_H | FLIP_D, FLIP_H | FLIP_V, FLIP_V | FLIP_D)

# The frontend's tile IDs (its `tilesets.IDs`).
ROAD_IDS = {
    "asphalt": {"straight": 1, "turn": 2, "t": 3, "cross": 4, "dead_end": 5},
    "dirt": {"straight": 6, "turn": 7, "t": 8, "cross": 9, "dead_end": 10},
}
COW_ID = 11
PIGEON_ID = 12
# Legacy animal type -> the frontend's animal ID. Legacy saves no type for
# its oldest cows, which are white.
ANIMAL_IDS = {
    None: COW_ID,
    "WHITE": COW_ID,
    "BROWN": COW_ID,
    "PIGEON": PIGEON_ID,
}
TRAFFIC_LIGHT_IDS = {"GREEN": 13, "RED": 14}
CFC_IDS = {"warehouse": 18, "warehouse_snow": 19, "barn": 16}
HOUSE_IDS = {"orange": 24, "snow_orange": 21, "straw": 25, "blue": 23}
SCENERY_IDS = {
    "hospital": 26,
    "house": 27,
    "log_cabin": 28,
    "school": 29,
    "shop": 30,
    "bush": 34,
    "crops": 35,
    "hay": 36,
    "pond": 37,
    "oak": 38,
    "pine": 39,
    "snow_bush": 40,
    "snow_pond": 42,
    "snow_oak": 43,
    "snow_pine": 44,
    "solar_panel": 45,
    "snow_solar_panel": 46,
}

# Each road tile's connections at 0 degrees, as the frontend draws it. A
# tile's other rotations turn these clockwise.
ROAD_SHAPES = {
    "straight": "NS",
    "turn": "SW",
    "t": "NSW",
    "cross": "NESW",
    "dead_end": "S",
}
CLOCKWISE = {"N": "E", "E": "S", "S": "W", "W": "N"}
OPPOSITE = {"N": "S", "E": "W", "S": "N", "W": "E"}
# The step, in (column, row), to the next tile in each direction.
STEPS = {"N": (0, -1), "E": (1, 0), "S": (0, 1), "W": (-1, 0)}
# The frontend's names for the sides of a tile.
SIDES = {"N": "top", "E": "right", "S": "bottom", "W": "left"}
CORNERS = {
    frozenset("NE"): "topRight",
    frozenset("NW"): "topLeft",
    frozenset("SE"): "bottomRight",
    frozenset("SW"): "bottomLeft",
}


def _rotate(connections: str, quarter_turns: int):
    for _ in range(quarter_turns):
        connections = "".join(CLOCKWISE[c] for c in connections)
    return frozenset(connections)


def _int32(number: int):
    """
    The frontend's tile IDs are signed 32-bit integers, because JavaScript's
    bitwise operators return those, so store them the same way.
    """
    return number - (1 << 32) if number & (1 << 31) else number


def _road_tiles(ids: t.Dict[str, int]):
    tiles: t.Dict[t.FrozenSet[str], int] = {}
    for shape, connections in ROAD_SHAPES.items():
        for quarter_turns, rotation in enumerate(ROTATIONS):
            # A straight road looks the same turned 90 or 270 degrees: keep
            # the smallest turn, as the frontend does.
            tiles.setdefault(
                _rotate(connections, quarter_turns),
                _int32(ids[shape] | rotation),
            )
    return tiles


# Every road tile ID (with its rotation flags), by its connections.
ROAD_TILES = {material: _road_tiles(ids) for material, ids in ROAD_IDS.items()}


@dataclass(frozen=True)
class Theme:
    """How a legacy theme is drawn on the frontend."""

    background: str
    cfc: int
    house: int
    # Legacy decor name -> scenery ID.
    decor: t.Dict[str, int]


THEMES = {
    "grass": Theme(
        background="GRASS",
        cfc=CFC_IDS["warehouse"],
        house=HOUSE_IDS["orange"],
        decor={
            "tree1": SCENERY_IDS["oak"],
            "tree2": SCENERY_IDS["pine"],
            "bush": SCENERY_IDS["bush"],
            "pond": SCENERY_IDS["pond"],
            "house": SCENERY_IDS["house"],
            "solar_panel": SCENERY_IDS["solar_panel"],
        },
    ),
    "snow": Theme(
        background="SNOW",
        cfc=CFC_IDS["warehouse_snow"],
        house=HOUSE_IDS["snow_orange"],
        decor={
            "tree1": SCENERY_IDS["snow_oak"],
            "tree2": SCENERY_IDS["snow_pine"],
            "bush": SCENERY_IDS["snow_bush"],
            "pond": SCENERY_IDS["snow_pond"],
            "house": SCENERY_IDS["house"],
            "solar_panel": SCENERY_IDS["snow_solar_panel"],
        },
    ),
    "farm": Theme(
        background="GRASS",
        cfc=CFC_IDS["barn"],
        house=HOUSE_IDS["straw"],
        decor={
            "tree1": SCENERY_IDS["oak"],
            "tree2": SCENERY_IDS["log_cabin"],
            "bush": SCENERY_IDS["hay"],
            "pond": SCENERY_IDS["crops"],
            "house": SCENERY_IDS["house"],
            "solar_panel": SCENERY_IDS["solar_panel"],
        },
    ),
    "city": Theme(
        background="PAVEMENT",
        cfc=CFC_IDS["warehouse"],
        house=HOUSE_IDS["blue"],
        decor={
            "tree1": SCENERY_IDS["shop"],
            "tree2": SCENERY_IDS["school"],
            "bush": SCENERY_IDS["bush"],
            "pond": SCENERY_IDS["hospital"],
            "house": SCENERY_IDS["house"],
            "solar_panel": SCENERY_IDS["solar_panel"],
        },
    ),
}
DEFAULT_THEME = "grass"

# Legacy character name -> the frontend's.
CHARACTERS = {
    "Van": "VAN",
    "Dee": "DEE",
    "Nigel": "NIGEL",
    "Kirsty": "KIRSTY",
    "Wes": "WES",
    "Phil": "PHIL",
    "Electric van": "ELECTRIC_VAN",
}
DEFAULT_CHARACTER = "Van"
# As in legacy, vans drive on roads and everyone else on dirt paths.
ASPHALT_CHARACTERS = {"Van", "Electric van"}

# Legacy decor sizes, in legacy pixels, by (name, theme). Legacy draws decor
# at its own size from its bottom-left corner; the frontend draws every
# scenery object at one tile's size, so the centre is what's kept.
DECOR_SIZES = {
    ("tree1", "grass"): (100, 100),
    ("tree2", "grass"): (100, 100),
    ("bush", "grass"): (50, 50),
    ("house", "grass"): (50, 50),
    ("pond", "grass"): (150, 100),
    ("solar_panel", "grass"): (100, 100),
    ("tree1", "snow"): (100, 100),
    ("tree2", "snow"): (100, 100),
    ("bush", "snow"): (50, 50),
    ("house", "snow"): (50, 50),
    ("pond", "snow"): (150, 100),
    ("solar_panel", "snow"): (100, 100),
    ("tree1", "farm"): (100, 100),
    ("tree2", "farm"): (65, 88),
    ("bush", "farm"): (50, 30),
    ("house", "farm"): (184, 224),
    ("pond", "farm"): (150, 100),
    ("solar_panel", "farm"): (100, 100),
    ("tree1", "city"): (70, 70),
    ("tree2", "city"): (100, 100),
    ("bush", "city"): (50, 50),
    ("house", "city"): (50, 50),
    ("pond", "city"): (140, 157),
    ("solar_panel", "city"): (100, 100),
}


class ConversionError(ValueError):
    """The level can't be drawn on the frontend's grid."""

    def __init__(self, message: str, value: t.Any = None):
        super().__init__(message)
        # The stored value at fault, if there's one worth showing (e.g. text
        # that isn't valid JSON).
        self.value = value


@dataclass
class Conversion:
    """A converted level, and anything that was dropped along the way."""

    tilemap: t.Dict[str, t.Any]
    warnings: t.List[str] = field(default_factory=list)


@dataclass(frozen=True)
class Decor:
    """A legacy decor item, as stored in `LevelDecor`."""

    name: str
    x: int
    y: int


def _load(value: t.Any, name: str):
    """Legacy stores its level data as JSON text."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError as error:
        raise ConversionError(
            f"The {name} isn't valid JSON.", value=value
        ) from error


def _tile(coordinate: t.Any, name: str) -> t.Tuple[int, int]:
    """Converts a legacy [x, y] coordinate into a (column, row) tile."""
    try:
        x, y = (int(value) for value in coordinate)
    except (TypeError, ValueError) as error:
        raise ConversionError(f"The {name} has no valid coordinate.") from error
    col, row = x, ROWS - 1 - y
    if not (0 <= col < COLS and 0 <= row < ROWS):
        raise ConversionError(f"The {name} at {[x, y]} is off the grid.")
    return col, row


def _direction(
    from_tile: t.Tuple[int, int], to_tile: t.Tuple[int, int], name: str
):
    """The direction from a tile to a neighbouring one."""
    step = (to_tile[0] - from_tile[0], to_tile[1] - from_tile[1])
    for direction, direction_step in STEPS.items():
        if step == direction_step:
            return direction
    raise ConversionError(
        f"The {name} connects {_legacy(from_tile)} to {_legacy(to_tile)},"
        " which aren't next to each other."
    )


def _road(path: t.Any):
    """Each road tile's connections, by tile."""
    if not isinstance(path, list) or not path:
        raise ConversionError("The level has no road.")

    tiles: t.List[t.Tuple[int, int]] = []
    for index, node in enumerate(path):
        if not isinstance(node, dict):
            raise ConversionError(f"Road node {index} isn't valid.")
        tiles.append(_tile(node.get("coordinate"), f"road node {index}"))
    if len(set(tiles)) != len(tiles):
        raise ConversionError("Two road nodes are on the same tile.")

    connections: t.Dict[t.Tuple[int, int], t.Set[str]] = {
        tile: set() for tile in tiles
    }
    for index, node in enumerate(path):
        for other in node.get("connectedNodes") or []:
            if not isinstance(other, int) or not 0 <= other < len(path):
                raise ConversionError(
                    f"Road node {index} connects to a node that doesn't exist."
                )
            if other == index:
                continue
            direction = _direction(tiles[index], tiles[other], "road")
            # Legacy lists each connection on both nodes, but don't rely on it.
            connections[tiles[index]].add(direction)
            connections[tiles[other]].add(OPPOSITE[direction])

    for tile, directions in connections.items():
        if not directions:
            raise ConversionError(
                f"The road tile at {_legacy(tile)} isn't connected to anything."
            )
    return connections


def _legacy(tile: t.Tuple[int, int]):
    """A tile's legacy [x, y] coordinate, for messages."""
    return [tile[0], ROWS - 1 - tile[1]]


def _road_object(
    gid: int,
    variant: str,
    tile: t.Tuple[int, int],
    extra_properties: t.Iterable[t.Dict[str, t.Any]] = (),
):
    """An object placed on a road tile (the frontend's `ExportedRoadObject`)."""
    return {
        "gid": gid,
        "properties": [
            {"name": "variant", "type": "string", "value": variant},
            {"name": "tileRow", "type": "int", "value": tile[1]},
            {"name": "tileCol", "type": "int", "value": tile[0]},
            *extra_properties,
        ],
    }


def _house_variant(directions: t.Set[str]):
    """
    Which way a house faces on its road tile, as the frontend's own levels
    place them: across a straight road or dead end, on the outside of a turn,
    and away from a junction's open side.
    """
    if len(directions) == 2 and frozenset(directions) in CORNERS:
        corner = CORNERS[frozenset(directions)]
        return f"out{corner[0].upper()}{corner[1:]}"
    if len(directions) == 3:
        (missing,) = set("NESW") - directions
        return SIDES[OPPOSITE[missing]]
    if directions & {"N", "S"} and not directions & {"E", "W"}:
        return "right"
    return "top"


def _animal_variant(directions: t.Set[str]):
    """
    Which way an animal faces on its tile, as the frontend's own levels place
    them: along a straight road or dead end, and across a turn. On the grass
    (no directions), it faces up: legacy drew off-road animals unrotated.

    The frontend names each variant by the way the animal faces, so the same
    variant works for cows and pigeons.
    """
    if not directions:
        return "top"
    if len(directions) == 2 and frozenset(directions) in CORNERS:
        return CORNERS[frozenset(directions)]
    if directions & {"N", "S"} and not directions & {"E", "W"}:
        return "right"
    return "top"


def _int(value: t.Any, name: str):
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ConversionError(f"The {name} isn't a number.") from error


def convert(
    *,
    path: t.Any,
    origin: t.Any,
    destinations: t.Any,
    traffic_lights: t.Any = "[]",
    cows: t.Any = "[]",
    theme_name: t.Optional[str] = None,
    character_name: t.Optional[str] = None,
    decor: t.Iterable[Decor] = (),
) -> Conversion:
    """
    Converts a legacy level into the frontend's tilemap format.

    The JSON fields can be given as legacy stores them (JSON text) or already
    parsed.
    """
    warnings: t.List[str] = []

    if theme_name not in THEMES:
        warnings.append(
            f"Unknown theme {theme_name!r}; used {DEFAULT_THEME!r} instead."
        )
        theme_name = DEFAULT_THEME
    theme = THEMES[theme_name]

    if character_name not in CHARACTERS:
        warnings.append(
            f"Unknown character {character_name!r};"
            f" used {DEFAULT_CHARACTER!r} instead."
        )
        character_name = DEFAULT_CHARACTER
    material = "asphalt" if character_name in ASPHALT_CHARACTERS else "dirt"

    # Road.
    connections = _road(_load(path, "road"))
    data = [[0] * COLS for _ in range(ROWS)]
    for (col, row), directions in connections.items():
        data[row][col] = ROAD_TILES[material][frozenset(directions)]

    def road_tile(coordinate: t.Any, name: str):
        tile = _tile(coordinate, name)
        if tile not in connections:
            raise ConversionError(
                f"The {name} at {_legacy(tile)} isn't on the road."
            )
        return tile

    # Origin.
    origin = _load(origin, "origin")
    if not isinstance(origin, dict):
        raise ConversionError("The level has no origin.")
    origin_tile = road_tile(origin.get("coordinate"), "origin")
    origin_direction = origin.get("direction")
    if origin_direction not in SIDES:
        raise ConversionError("The origin has no valid direction.")
    if origin_direction not in connections[origin_tile]:
        raise ConversionError("The origin faces away from the road.")
    endpoints = [_road_object(theme.cfc, SIDES[origin_direction], origin_tile)]

    # Destinations.
    destinations = _load(destinations, "destinations")
    if not isinstance(destinations, list) or not destinations:
        raise ConversionError("The level has no destinations.")
    destination_tiles = []
    for index, coordinate in enumerate(destinations):
        tile = road_tile(coordinate, f"destination {index + 1}")
        if tile == origin_tile:
            warnings.append(
                "Dropped a destination on the origin's tile: the frontend"
                " can't put a house on the CFC's tile."
            )
            continue
        if tile in destination_tiles:
            warnings.append(
                "Merged a duplicate destination: legacy needed one delivery"
                " per copy; the frontend's house needs one."
            )
            continue
        destination_tiles.append(tile)
        endpoints.append(
            _road_object(
                theme.house,
                _house_variant(connections[tile]),
                tile,
            )
        )
    if not destination_tiles:
        raise ConversionError("The level has no destination off the origin.")

    # Obstacles.
    obstacles = []

    traffic_lights = _load(traffic_lights, "traffic lights") or []
    if not isinstance(traffic_lights, list):
        raise ConversionError("The traffic lights aren't valid.")
    light_sides = set()
    for index, light in enumerate(traffic_lights):
        name = f"traffic light {index + 1}"
        if not isinstance(light, dict):
            raise ConversionError(f"The {name} isn't valid.")
        source = light.get("sourceCoordinate") or {}
        source_tile = road_tile([source.get("x"), source.get("y")], name)
        direction = light.get("direction")
        if direction not in STEPS:
            raise ConversionError(f"The {name} has no valid direction.")
        if direction not in connections[source_tile]:
            raise ConversionError(f"The {name} points off the road.")
        # Legacy puts a light on the tile before the one it guards, pointing
        # the way traffic goes; the frontend puts it on the guarded tile, on
        # the side the traffic comes in from.
        step = STEPS[direction]
        tile = (source_tile[0] + step[0], source_tile[1] + step[1])
        side = SIDES[OPPOSITE[direction]]
        if (tile, side) in light_sides:
            # Legacy only ever obeys the first light for the same move.
            warnings.append(
                "Dropped a duplicate traffic light: legacy only obeyed the"
                " first."
            )
            continue
        light_sides.add((tile, side))
        state = light.get("startingState")
        if state not in TRAFFIC_LIGHT_IDS:
            raise ConversionError(f"The {name} has no valid starting colour.")
        # Any whole numbers are kept as they are, even 0 or negative ones (the
        # legacy editor always wrote 3, 3 and 0, but other saves didn't): the
        # frontend's lights count time exactly as legacy's do, so they behave
        # the same.
        obstacles.append(
            _road_object(
                TRAFFIC_LIGHT_IDS[state],
                side,
                tile,
                [
                    {
                        "name": "redDuration",
                        "type": "int",
                        "value": _int(
                            light.get("redDuration"), f"{name}'s red time"
                        ),
                    },
                    {
                        "name": "greenDuration",
                        "type": "int",
                        "value": _int(
                            light.get("greenDuration"), f"{name}'s green time"
                        ),
                    },
                    {
                        "name": "startTime",
                        "type": "int",
                        "value": _int(
                            light.get("startTime", 0), f"{name}'s start time"
                        ),
                    },
                ],
            )
        )

    cows = _load(cows, "cows") or []
    if not isinstance(cows, list):
        raise ConversionError("The cows aren't valid.")
    # Legacy shows an animal on every potential tile of every group: it never
    # uses a group's min/max count.
    animal_tiles: t.Set[t.Tuple[int, int]] = set()
    for group_index, group in enumerate(cows):
        if not isinstance(group, dict):
            raise ConversionError(f"Cow group {group_index + 1} isn't valid.")
        animal_type = group.get("type")
        if animal_type not in ANIMAL_IDS:
            warnings.append("Drew an unknown animal type as a cow.")
        elif animal_type == "BROWN":
            warnings.append("Drew brown cows as the frontend's one cow.")
        gid = ANIMAL_IDS.get(animal_type, COW_ID)
        coordinates = group.get("potentialCoordinates") or []
        if not isinstance(coordinates, list):
            raise ConversionError(f"Cow group {group_index + 1} isn't valid.")
        for coordinate in coordinates:
            # Legacy draws nothing for an animal it can't place on the map.
            if not isinstance(coordinate, dict):
                warnings.append("Dropped an animal with no valid tile.")
                continue
            try:
                tile = _tile(
                    [coordinate.get("x"), coordinate.get("y")], "animal"
                )
            except ConversionError:
                warnings.append("Dropped an animal with no valid tile.")
                continue
            # The frontend has one obstacle per tile; legacy drew a second
            # animal on the same tile over the first.
            if tile in animal_tiles:
                continue
            animal_tiles.add(tile)
            obstacles.append(
                _road_object(
                    gid, _animal_variant(connections.get(tile, set())), tile
                )
            )

    # Scenery.
    scenery = []
    for item in decor:
        gid = theme.decor.get(item.name)
        size = DECOR_SIZES.get((item.name, theme_name))
        if gid is None or size is None:
            warnings.append(f"Dropped {item.name!r} decor: no equivalent.")
            continue
        width, height = size
        # Keep the centre: legacy's is measured from its bottom-left corner,
        # with y going up; the frontend's objects are positioned by their
        # bottom-left corner, with y going down.
        centre_x = (item.x + width / 2) * SCALE
        centre_y = (LEGACY_MAP_HEIGHT - item.y - height / 2) * SCALE
        scenery.append(
            {
                "gid": gid,
                "x": round(centre_x - TILE_SIZE / 2),
                "y": round(centre_y + TILE_SIZE / 2),
                "width": TILE_SIZE,
                "height": TILE_SIZE,
                "rotation": 0,
            }
        )

    return Conversion(
        tilemap={
            "properties": [
                {
                    "name": "background",
                    "type": "string",
                    "value": theme.background,
                },
                {
                    "name": "character",
                    "type": "string",
                    "value": CHARACTERS[character_name],
                },
            ],
            "layers": [
                {"data": data},
                {"objects": obstacles},
                {"objects": endpoints},
                {"objects": scenery},
            ],
        },
        # Each kind of warning once per level, so the backfill's summary
        # counts levels rather than items.
        warnings=list(dict.fromkeys(warnings)),
    )


def convert_level(level) -> Conversion:
    """Converts a `game.models.Level` into the frontend's tilemap format."""
    return convert(
        path=level.path,
        origin=level.origin,
        destinations=level.destinations,
        traffic_lights=level.traffic_lights,
        cows=level.cows,
        theme_name=level.theme_name,
        character_name=level.character_name,
        decor=[
            Decor(name=item.decor_name, x=item.x, y=item.y)
            for item in level.leveldecor_set.all()
        ],
    )


def get_tilemap(level) -> t.Dict[str, t.Any]:
    """
    A level's tilemap: the stored one, or else one converted from its legacy
    fields (for a level that hasn't been backfilled yet, or that was changed
    in the legacy editor since). Raises `ConversionError` if it can't be
    converted.
    """
    if level.tilemap is not None:
        return level.tilemap
    return convert_level(level).tilemap
