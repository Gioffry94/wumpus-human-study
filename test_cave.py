"""Rules of cave.py, checked one by one.

    python test_cave.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from cave import Cave, layout, pit_count  # noqa: E402

passed = failed = 0


def check(cond, name, detail=""):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(("  ok  " if cond else "  FAIL ") + name + ("" if cond else f"  {detail}"))


def cave_with(size, seed, **changes):
    """A cave with things placed by hand, for the rule checks."""
    c = Cave(size, seed)
    lay = c.layout
    c.layout = type(lay)(size, seed, changes.get("gold", lay.gold), changes.get("wumpus", lay.wumpus),
                         frozenset(changes.get("pits", lay.pits)))
    c.sensed, c.marks = {}, {}
    c._visit()
    return c


# Layout
for size in (4, 5, 6):
    for seed in range(42, 72):
        lay = layout(size, seed)
        things = {lay.gold, lay.wumpus} | set(lay.pits)
        ok = ((0, 0) not in things and len(lay.pits) == pit_count(size)
              and lay.gold not in lay.pits and lay.wumpus not in lay.pits)
        if not ok:
            check(False, f"layout {size}/{seed}", lay)
check(True, "layouts: entrance free, pit count, pits apart from gold and Wumpus")
check(layout(5, 50) == layout(5, 50), "same size and seed, same cave")
known = json.load(open(os.path.join(HERE, "caves.json"), encoding="utf-8"))
check(all(layout(int(k.split("/")[0]), int(k.split("/")[1])).fingerprint() == v
          for k, v in known.items()) and len(known) == 90, "caves.json matches the layouts")

# Moving, turning, walls
c = cave_with(4, 1, gold=(3, 3), wumpus=(3, 0), pits={(2, 2)})
check(c.facing == "EAST" and c.room == (0, 0) and c.label((0, 0)) == "OK", "start at (0,0) facing east")
check(c.act("left") == "turned" and c.facing == "NORTH" and c.score == -1, "left turns north, costs 1")
check(c.act("right") == "turned" and c.facing == "EAST", "right turns back east")
c.act("right")
check(c.act("forward") == "bump" and c.room == (0, 0) and c.score == -4, "wall: bump, costs 1")
c.act("left")
check(c.act("forward") == "moved" and c.room == (1, 0), "forward moves east")
check(c.senses() == [] and c.label((1, 0)) == "OK", "nothing sensed at (1,0)")
c.act("forward")
check(c.senses() == ["Stench"] and c.label((2, 0)) == "S", "Stench next to the Wumpus")

# Climbing
check(c.act("climb") == "not_at_exit" and c.score == -7 and c.actions == 7,
      "climbing away from the exit: refused, free, not an action")

# Shooting
check(c.act("shoot") == "scream" and not c.wumpus_alive and c.score == -7 - 1 - 10 + 30,
      "shot east kills the Wumpus: -1 -10 +30")
check(c.label((2, 0)) == "OK" and c.senses() == [], "the remembered Stench goes with the Wumpus")
check(c.act("shoot") == "no_arrow" and c.score == 12 - 11, "shooting without arrows still costs 11")
c.act("forward")
check(c.room == (3, 0) and not c.over, "a dead Wumpus's room is safe")

# Marks
c2 = cave_with(4, 1, gold=(3, 3), wumpus=(3, 0), pits={(2, 2)})
check(c2.mark((0, 1), "pit") == "marked" and c2.label((0, 1)) == "P!" and c2.score == 0,
      "mark: free, shown as P!")
check(c2.mark((0, 1), "wumpus") == "marked" and c2.label((0, 1)) == "W!", "mark replaced")
check(c2.mark((0, 0), "pit") == "mark_refused", "a visited room cannot be marked")
check(c2.mark((9, 9), "pit") == "mark_refused", "outside the cave: refused")
check(c2.mark((0, 2), None) == "no_mark", "removing a missing mark")
c2.act("left")
c2.act("forward")
check((0, 1) not in c2.marks and c2.label((0, 1)) == "OK", "entering a marked room drops the mark")

# Gold, pits, ending
c3 = cave_with(4, 1, gold=(1, 0), wumpus=(3, 3), pits={(0, 2)})
c3.act("forward")
check(c3.senses() == ["Glitter"] and c3.label((1, 0)) == "OK", "Glitter is sensed, not remembered")
check(c3.act("grab") == "grabbed" and c3.has_gold and c3.senses() == [], "gold picked up")
c3.act("left"), c3.act("left"), c3.act("forward")
check(c3.act("grab") == "already_have_gold", "grab again elsewhere")
check(c3.act("climb") == "climbed" and c3.end == "win" and c3.score == 1000 - 7, "win: +1000")
check(c3.act("forward") == "over", "nothing happens after the end")

c4 = cave_with(4, 1, gold=(3, 3), wumpus=(3, 0), pits={(0, 2)})
c4.act("left"), c4.act("forward")
check(c4.senses() == ["Breeze"] and c4.label((0, 1)) == "B", "Breeze next to a pit")
check(c4.act("forward") == "pit" and c4.over and c4.score == -3 - 1000, "pit: -1000, game over")
check((0, 2) not in c4.sensed, "the fatal room is not remembered")

c5 = cave_with(4, 1, gold=(3, 3), wumpus=(1, 0), pits={(0, 2)})
check(c5.act("forward") == "wumpus" and c5.end == "wumpus", "the Wumpus eats the player")

c6 = Cave(4, 1)
c6.act("climb")
check(c6.end == "climbed_without_gold" and c6.score == -1, "climbing out without gold keeps the score")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
