"""Wumpus World rules for a single human player.

The cave is a square grid of rooms. (0, 0) is the bottom-left room, where the
player enters, facing east. Hidden in the cave are some pits, one Wumpus and the
gold. The layout depends only on the grid size and the seed (see `layout`).

Everything here is plain Python with no dependencies, so that the rules can be
read and tested on their own (test_cave.py).
"""

import hashlib
import random
from dataclasses import dataclass, field

EXIT = (0, 0)
# Turning left goes one step forward in this list, turning right one step back.
HEADINGS = ("EAST", "NORTH", "WEST", "SOUTH")
DELTA = {"EAST": (1, 0), "NORTH": (0, 1), "WEST": (-1, 0), "SOUTH": (0, -1)}
ACTIONS = ("forward", "left", "right", "shoot", "grab", "climb")
MARKS = {"pit": "P!", "wumpus": "W!"}


@dataclass(frozen=True)
class Scoring:
    action: int = 1          # every action
    death: int = 1000        # falling into a pit or meeting a living Wumpus
    arrow: int = 10          # every shot, hit or miss, even with no arrows left
    kill: int = 30           # killing the Wumpus
    gold: int = 1000         # climbing out with the gold
    arrows: int = 1          # arrows at the start


@dataclass(frozen=True)
class Layout:
    size: int
    seed: int
    gold: tuple
    wumpus: tuple
    pits: frozenset = field(default_factory=frozenset)

    def fingerprint(self):
        """Short stable id of where things are (not of how they were drawn)."""
        text = "{}|g{},{}|w{},{}|p{}".format(
            self.size, *self.gold, *self.wumpus,
            ";".join(f"{x},{y}" for x, y in sorted(self.pits)))
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def pit_count(size):
    return 1 if size == 4 else size // 2 + 1


def layout(size, seed):
    """The cave for (size, seed).

    Draws, with Python's Mersenne Twister seeded with `seed`: the gold among all
    rooms but the entrance (rooms listed column by column, x then y), then the
    Wumpus among the same rooms, then the pits one by one among the rooms that
    hold neither the gold nor the Wumpus.
    """
    if size < 2:
        raise ValueError("the cave needs at least 2x2 rooms")
    rng = random.Random(seed)
    rooms = [(x, y) for x in range(size) for y in range(size) if (x, y) != EXIT]
    gold = rng.choice(rooms)
    wumpus = rng.choice(rooms)
    free = [r for r in rooms if r not in (gold, wumpus)]
    pits = set()
    for _ in range(min(pit_count(size), len(free))):
        room = rng.choice(free)
        free.remove(room)
        pits.add(room)
    return Layout(size, seed, gold, wumpus, frozenset(pits))


def neighbours(room, size):
    x, y = room
    for dx, dy in DELTA.values():
        if 0 <= x + dx < size and 0 <= y + dy < size:
            yield (x + dx, y + dy)


class Cave:
    """One game. `act` and `mark` return a short result code for the UI."""

    def __init__(self, size, seed, scoring=Scoring(), marks_allowed=True):
        self.layout = layout(size, seed)
        self.size = size
        self.scoring = scoring
        self.marks_allowed = marks_allowed
        self.room = EXIT
        self.heading = 0
        self.score = 0
        self.actions = 0
        self.arrows = scoring.arrows
        self.has_gold = False
        self.wumpus_alive = True
        self.over = False
        self.end = None            # "win", "climbed_without_gold", "pit", "wumpus"
        self.sensed = {}           # visited room -> set of "Breeze"/"Stench"
        self.marks = {}            # never visited room -> "pit" | "wumpus"
        self._visit()

    # --- what the player perceives -------------------------------------
    def senses(self):
        found = set()
        for n in neighbours(self.room, self.size):
            if n in self.layout.pits:
                found.add("Breeze")
            if n == self.layout.wumpus and self.wumpus_alive:
                found.add("Stench")
        if self.room == self.layout.gold and not self.has_gold:
            found.add("Glitter")
        return sorted(found)

    def label(self, room):
        """What the memory grid shows for a room."""
        if room in self.sensed:
            s = self.sensed[room]
            return "+".join(k for k, v in (("B", "Breeze"), ("S", "Stench")) if v in s) or "OK"
        return MARKS.get(self.marks.get(room), "?")

    @property
    def facing(self):
        return HEADINGS[self.heading]

    def _visit(self):
        # The gold glint is not remembered: it only concerns the current room.
        self.sensed[self.room] = {s for s in self.senses() if s != "Glitter"}
        self.marks.pop(self.room, None)    # being here settles the room

    def _spend(self, points):
        self.score -= points

    # --- actions --------------------------------------------------------
    def act(self, action):
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        if self.over:
            return "over"
        if action == "climb" and self.room != EXIT:
            return "not_at_exit"           # refused: no cost, not an action
        self.actions += 1
        self._spend(self.scoring.action)
        return getattr(self, "_" + action)()

    def _forward(self):
        dx, dy = DELTA[self.facing]
        target = (self.room[0] + dx, self.room[1] + dy)
        if not (0 <= target[0] < self.size and 0 <= target[1] < self.size):
            return "bump"
        self.room = target
        if target in self.layout.pits:
            return self._die("pit")
        if target == self.layout.wumpus and self.wumpus_alive:
            return self._die("wumpus")
        self._visit()
        return "moved"

    def _die(self, cause):
        self._spend(self.scoring.death)
        self.over, self.end = True, cause
        return cause

    def _left(self):
        self.heading = (self.heading + 1) % 4
        return "turned"

    def _right(self):
        self.heading = (self.heading - 1) % 4
        return "turned"

    def _shoot(self):
        self._spend(self.scoring.arrow)
        if self.arrows <= 0:
            return "no_arrow"
        self.arrows -= 1
        dx, dy = DELTA[self.facing]
        wx, wy = self.layout.wumpus
        x, y = self.room
        ahead = (dx and wy == y and (wx - x) * dx > 0) or (dy and wx == x and (wy - y) * dy > 0)
        if not (self.wumpus_alive and ahead):
            return "miss"
        self.wumpus_alive = False
        self.score += self.scoring.kill
        # The smell was the living Wumpus: what was remembered of it is void.
        for s in self.sensed.values():
            s.discard("Stench")
        return "scream"

    def _grab(self):
        if self.room == self.layout.gold:
            self.has_gold = True
            return "grabbed"
        return "already_have_gold" if self.has_gold else "no_gold_here"

    def _climb(self):
        self.over = True
        if self.has_gold:
            self.score += self.scoring.gold
            self.end = "win"
        else:
            self.end = "climbed_without_gold"
        return "climbed"

    # --- marks: free notes on rooms never visited -----------------------
    def mark(self, room, kind):
        """kind: "pit", "wumpus", or None to remove the mark."""
        room = (int(room[0]), int(room[1]))
        if not self.marks_allowed or self.over:
            return "mark_refused"
        if not kind:
            return "unmarked" if self.marks.pop(room, None) else "no_mark"
        if not (0 <= room[0] < self.size and 0 <= room[1] < self.size) or room in self.sensed:
            return "mark_refused"
        if kind not in MARKS:
            return "mark_refused"
        self.marks[room] = kind
        return "marked"
