"""The whole page, without network.

    python test_app.py

Plays the practice game and one 4x4 study game (seed 42) through the real
Streamlit page with AppTest and checks the saved JSON file. Marks are made
with a right click in the browser, which AppTest cannot do: they are covered
by test_cave.py.
"""
import glob
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = tempfile.mkdtemp(prefix="wumpus_games_")
os.environ["WUMPUS_LOCAL_GAMES"] = OUT
os.environ["WUMPUS_APPTEST"] = "1"        # static map: AppTest cannot mount components

from streamlit.testing.v1 import AppTest  # noqa: E402

passed = failed = 0


def check(cond, name, detail=""):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(("  ok  " if cond else "  FAIL ") + name + ("" if cond else f"  {detail}"))


def button(at, label):
    for b in at.button:
        if b.label.endswith(label):
            return b
    raise KeyError(f"no button {label!r}: {[b.label for b in at.button]}")


at = AppTest.from_file(os.path.join(HERE, "app.py"), default_timeout=60)
at.secrets["study"] = {"sizes": [4], "seed_from": 42, "seed_to": 42}
at.run()
check(not at.exception, "intro page", at.exception)
check(button(at, "Inizia").disabled, "start disabled before consent")
at.radio[1].set_value("heard")
at.radio[2].set_value("some")
at.checkbox[0].check()
at.run()
button(at, "Inizia").click().run()
check(at.session_state["plan"] == [(4, 42)], "plan = the only allowed cave", at.session_state["plan"])

button(at, "Gioca la prova").click().run()
check(at.session_state["practice"] is True and not at.exception, "practice game", at.exception)
button(at, "Esci").click().run()
check(at.session_state["cave"].over, "practice game over")
check(not glob.glob(os.path.join(OUT, "**", "*.json"), recursive=True), "practice game not saved")
button(at, "Inizia le partite vere").click().run()
cave = at.session_state["cave"]
check(not at.session_state["practice"] and cave.layout.seed == 42, "study game on seed 42")

for label in ("Avanti", "Gira a sinistra", "Gira a sinistra", "Avanti", "Esci"):
    button(at, label).click().run()
cave = at.session_state["cave"]
check(not at.exception, "no exception during the game", at.exception)
check(cave.over and cave.score == -5 and cave.end == "climbed_without_gold", "climbed out, score -5",
      (cave.score, cave.end))
check(at.session_state["saved"] == "local", "game saved", at.session_state["save_error"])

files = glob.glob(os.path.join(OUT, "4x4", "s42_*.json"))
check(len(files) == 1, "one file", files)
game = json.load(open(files[0], encoding="utf-8"))
check([e["action"] for e in game["events"]] == ["forward", "left", "left", "forward", "climb"],
      "events in order")
check(game["result"]["end"] == "climbed_without_gold" and game["result"]["score"] == -5,
      "result recorded")
check(game["participant"]["answers"] == {"knew_wumpus": "heard", "logic_ai": "some"},
      "answers recorded")

button(at, "Fine").click().run()
check(at.session_state["page"] == "done" and not at.exception, "thank-you page")

print(f"\n{passed} passed, {failed} failed  (games in {OUT})")
sys.exit(1 if failed else 0)
