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

metrics = {m.label: m.value for m in at.metric}
check(metrics.get("Punteggio") == "-5" and metrics.get("Azioni") == "5"
      and metrics.get("Totale partite") == "-5", "summary card after the game", metrics)

# Another participant's game, so that the leaderboard has someone to compare with.
os.makedirs(os.path.join(OUT, "4x4"), exist_ok=True)
with open(os.path.join(OUT, "4x4", "s43_aaaaaaaa.json"), "w", encoding="utf-8") as f:
    json.dump({"participant": {"id": "aaaaaaaa"}, "result": {"score": 980, "end": "win"}}, f)

button(at, "Fine").click().run()
check(at.session_state["page"] == "done" and not at.exception, "thank-you page", at.exception)
board = "\n".join(m.value for m in at.markdown)
check("| 2 | **Tu** | **-5** |" in board and "| 1 | Esploratore " in board and "aaaaaaaa" not in board,
      "leaderboard: own row second, other player under a nickname", board[-600:])
check("Totale" in [t.label for t in at.tabs], "total tab")
check(game["participant"]["resumed"] is False, "first session: not resumed")
pid = at.session_state["pid"]

# Coming back with the code, now that the study has two sizes: the 4x4 already
# played is skipped and the 5x5 is saved under the same code.
back = AppTest.from_file(os.path.join(HERE, "app.py"), default_timeout=60)
back.secrets["study"] = {"sizes": [4, 5], "seed_from": 42, "seed_to": 42}
back.run()
back.text_input(key="q_resume").input("zz").run()
button(back, "Riprendi").click().run()
check("8 caratteri" in (back.session_state["resume_message"] or ""), "malformed code refused")
back.text_input(key="q_resume").input("0123abcd").run()
button(back, "Riprendi").click().run()
check("Nessuna partita" in (back.session_state["resume_message"] or ""), "unknown code refused")
back.text_input(key="q_resume").input(pid.upper()).run()
button(back, "Riprendi").click().run()
check(back.session_state["page"] == "practice_offer" and not back.exception, "resumed", back.exception)
check(back.session_state["plan"] == [(4, 42), (5, 42)] and back.session_state["game_index"] == 1,
      "resume starts at the 5x5", (back.session_state["plan"], back.session_state["game_index"]))
button(back, "Salta, vai alle partite vere").click().run()
check(back.session_state["cave"].size == 5, "5x5 game")
button(back, "Esci").click().run()
check(back.session_state["saved"] == "local", "5x5 game saved", back.session_state["save_error"])
again = json.load(open(glob.glob(os.path.join(OUT, "5x5", f"s42_{pid}.json"))[0], encoding="utf-8"))
p = again["participant"]
check(p["id"] == pid and p["answers"] == game["participant"]["answers"]
      and p["consent_at"] == game["participant"]["consent_at"], "same code, answers and consent")
check(p["resumed"] is True and p["resumed_at"] and p["game"] == 2 and p["games"] == 2,
      "marked as resumed, game 2 of 2", p)
check(back.session_state["scores"] == {0: -5, 1: -1}, "resumed scores include the saved game",
      back.session_state["scores"])
button(back, "Fine").click().run()
check(back.session_state["page"] == "done" and not back.exception, "thank-you page after resuming",
      back.exception)
board = "\n".join(m.value for m in back.markdown)
check("**-6**" in board, "total of both games in the total tab", board[-600:])

full = AppTest.from_file(os.path.join(HERE, "app.py"), default_timeout=60)
full.secrets["study"] = {"sizes": [4, 5], "seed_from": 42, "seed_to": 42}
full.run()
full.text_input(key="q_resume").input(pid).run()
button(full, "Riprendi").click().run()
check("tutte le partite" in (full.session_state["resume_message"] or "")
      and "page" not in full.session_state, "all games played: nothing to resume")

print(f"\n{passed} passed, {failed} failed  (games in {OUT})")
sys.exit(1 if failed else 0)
