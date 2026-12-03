"""Wumpus World — a human player study.

    streamlit run app.py

A participant gives consent, answers two questions, may play a practice game
and then plays one cave per grid size. The rules are in cave.py. Each finished
game is one JSON file (moves, marks, timings, outcome), saved on a GitHub branch
or, without a token, in local_games/ (storage.py, settings in README.md).
"""

import concurrent.futures
import dataclasses
import datetime
import hashlib
import json
import os
import random
import re
import time
import uuid

import streamlit as st

from cave import MARKS, Cave, Scoring
from storage import GitHubFolder, LocalFolder, StorageError

HERE = os.path.dirname(os.path.abspath(__file__))
# 1: first version. 2: summary card after each game and anonymous leaderboard at the end.
APP_VERSION = "2"
SCORING = Scoring()
PRACTICE = (4, 7)          # practice cave: not one of the study caves, never saved

with open(os.path.join(HERE, "caves.json"), encoding="utf-8") as f:
    KNOWN_CAVES = json.load(f)  # "size/seed" -> fingerprint of the study caves

ARROW = {"EAST": "▶", "NORTH": "▲", "WEST": "◀", "SOUTH": "▼"}
HEADING_IT = {"EAST": "EST", "NORTH": "NORD", "WEST": "OVEST", "SOUTH": "SUD"}
ss = st.session_state


def tr(it, en):
    return it if ss.get("lang", "it") == "it" else en


# ---------------------------------------------------------------------------
# Settings (Streamlit secrets, all optional)
# ---------------------------------------------------------------------------

def secret(section, key, default=None):
    try:
        return st.secrets[section][key]
    except Exception:
        return default


def study_settings():
    first, last = int(secret("study", "seed_from", 42)), int(secret("study", "seed_to", 71))
    return {"sizes": [int(s) for s in secret("study", "sizes", [4, 5, 6])],
            "seeds": list(range(first, last + 1)),
            "access_code": str(secret("study", "access_code", "") or ""),
            "contact": str(secret("study", "contact", "") or "")}


def storage_settings():
    return (secret("github", "token"), secret("github", "repo", ""),
            secret("github", "branch", "human-study"), secret("github", "folder", "games"))


def storage():
    # The settings are passed to the cached function, so that new or changed
    # secrets take effect at once instead of reusing the folder made before.
    return _storage(*storage_settings())


@st.cache_resource(show_spinner=False)
def _storage(token, repo, branch, folder):
    if token:
        return GitHubFolder(token, repo, branch=branch, folder=folder)
    return LocalFolder(os.environ.get("WUMPUS_LOCAL_GAMES") or os.path.join(HERE, "local_games"))


SAVE_HINTS = {
    401: "token non valido o scaduto / token not valid or expired",
    403: "il token non ha 'Contents: Read and write' / the token lacks 'Contents: Read and write'",
    404: "il token non vede il repository, o il nome del repository e' sbagliato / "
         "the token cannot see the repository, or the repository name is wrong",
}


# ---------------------------------------------------------------------------
# Game state
# ---------------------------------------------------------------------------

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def new_game(size, seed, practice=False):
    cave = Cave(size, seed, SCORING)
    known = KNOWN_CAVES.get(f"{size}/{seed}")
    if not practice and known != cave.layout.fingerprint():
        raise RuntimeError(f"cave {size}/{seed} is not one of the study caves")
    ss.cave, ss.practice = cave, practice
    ss.events, ss.t0, ss.started = [], time.time(), now()
    ss.last = ("start", None)
    ss.saved = ss.save_error = ss.message = None
    ss.celebrated = False


def elapsed():
    return round(time.time() - ss.t0, 2)


def act(action):
    cave = ss.cave
    result = cave.act(action)
    ss.events.append({"t": elapsed(), "action": action, "result": result,
                      "room": list(cave.room), "facing": cave.facing, "score": cave.score})
    ss.last = (result, None)
    ss.message = None


def on_grid_mark():
    """Right click on the map: {"kind": "pit" | "wumpus" | "", "x", "y"}."""
    value = ss.get("grid")
    payload = value.get("mark") if hasattr(value, "get") else None
    if not isinstance(payload, dict):
        return
    try:
        room, kind = (int(payload["x"]), int(payload["y"])), payload.get("kind") or None
    except (KeyError, TypeError, ValueError):
        return
    result = ss.cave.mark(room, kind)
    if result == "mark_refused":
        ss.message = tr("Questa stanza non si puo' segnare.", "This room cannot be marked.")
        return
    ss.events.append({"t": elapsed(), "mark": list(room), "as": kind, "result": result})
    ss.last = (result, (room, kind))
    ss.message = None


# ---------------------------------------------------------------------------
# Saving and map assignment
# ---------------------------------------------------------------------------

def game_record():
    cave, lay = ss.cave, ss.cave.layout
    record = {
        "app_version": APP_VERSION,
        "participant": {"id": ss.pid, "language": ss.lang, "answers": ss.answers,
                        "consent_at": ss.consent_at,
                        "game": ss.game_index + 1, "games": len(ss.plan),
                        "resumed": bool(ss.get("resumed_at")), "resumed_at": ss.get("resumed_at")},
        "cave": {"size": lay.size, "seed": lay.seed, "fingerprint": lay.fingerprint(),
                 "gold": list(lay.gold), "wumpus": list(lay.wumpus),
                 "pits": sorted(list(p) for p in lay.pits)},
        "scoring": dataclasses.asdict(SCORING),
        "events": ss.events,
        "result": {"end": cave.end, "score": cave.score, "actions": cave.actions,
                   "seconds": ss.events[-1]["t"] if ss.events else 0.0,
                   "started_at": ss.started, "finished_at": now()},
    }
    name = f"{lay.size}x{lay.size}/s{lay.seed}_{ss.pid}.json"
    return name, json.dumps(record, indent=1, ensure_ascii=False)


def save_game():
    name, text = game_record()
    try:
        ss.saved = storage().save(name, text, f"game {name}")
        ss.save_error = None
    except StorageError as err:
        hint = SAVE_HINTS.get(err.status)
        ss.save_error = f"{err}" + (f" — {hint}" if hint else "")


def assign_caves(settings, pid=None):
    """One cave per size: the seed played the fewest times so far (ties at random).

    With the code of a returning participant, a size they already played keeps
    the cave they played. Returns the plan, a note if the saved games could not
    be read, and the saved files of that participant ({plan index: file name}).
    """
    plan, note, mine = [], None, {}
    for size in settings["sizes"]:
        played = {s: 0 for s in settings["seeds"] if f"{size}/{s}" in KNOWN_CAVES}
        names = []
        try:
            names = storage().names(f"{size}x{size}")
        except StorageError as err:
            note = str(err)
        own = sorted(n for n in names if pid and n.endswith(f"_{pid}.json"))
        if own:
            mine[len(plan)] = f"{size}x{size}/{own[0]}"
            plan.append((size, int(re.match(r"s(\d+)_", own[0]).group(1))))
            continue
        for name in names:
            m = re.match(r"s(\d+)_", name)
            if m and int(m.group(1)) in played:
                played[int(m.group(1))] += 1
        fewest = min(played.values())
        plan.append((size, random.choice([s for s, n in played.items() if n == fewest])))
    return plan, note, mine


# ---------------------------------------------------------------------------
# The map
# ---------------------------------------------------------------------------

CSS = """
<style>
.wg{border-collapse:collapse;margin:4px auto 12px auto;font-family:ui-monospace,monospace}
.wg td{width:64px;height:56px;text-align:center;vertical-align:middle;border:2px solid #555;
 font-size:17px;font-weight:600;color:#222}
.wg td.ax{border:none;width:28px;height:28px;color:#888;font-weight:400;font-size:13px;background:none}
.wg .unk{background:#c9c9c9;color:#666}
.wg .vis{background:#f3ecd6}
.wg .mark{background:#c9c9c9;color:#b00020}
.wg .glit{background:#f7d64a;color:#5a4300}
.wg .here{outline:4px solid #1565c0;outline-offset:-4px}
.wg .pit{background:#3b3b3b;color:#fff}
.wg .wum{background:#7b1f1f;color:#fff}
.wg small{display:block;font-size:12px;font-weight:400}
.wg td[data-x]{cursor:context-menu}
.wg td[data-x]:hover{filter:brightness(0.92)}
.wroot{position:relative}
.wmenu{position:absolute;z-index:10;display:none;min-width:150px;padding:4px 0;
 background:#fff;border:1px solid #999;border-radius:6px;box-shadow:0 4px 14px rgba(0,0,0,.25);
 font-family:sans-serif;font-size:14px;color:#222}
.wmenu .tt{padding:4px 12px;color:#666;font-size:12px}
.wmenu button{display:block;width:100%;padding:6px 12px;border:none;background:none;
 text-align:left;font:inherit;color:inherit;cursor:pointer}
.wmenu button:hover{background:#e8eefb}
.wmenu button:disabled{color:#aaa;cursor:default;background:none}
</style>
"""

# The map is a small component: a right click on a never visited room opens a
# menu to mark it (P!, W!) or to remove the mark. The choice comes back to
# Python as the trigger value "mark"; marking is not an action.
GRID_JS = """
export default function(component) {
  const { data, setTriggerValue, parentElement } = component;
  let root = parentElement.querySelector('.wroot');
  if (!root) {
    root = document.createElement('div');
    root.className = 'wroot';
    parentElement.appendChild(root);
  }
  root.innerHTML = data.html + '<div class="wmenu"></div>';
  const menu = root.querySelector('.wmenu');
  const L = data.labels;
  const hide = () => { menu.style.display = 'none'; };

  root.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    const td = e.target.closest('td[data-x]');
    if (!td || !data.marking) { hide(); return; }
    const x = Number(td.dataset.x), y = Number(td.dataset.y), current = td.dataset.mark;
    menu.innerHTML = '';
    const title = document.createElement('div');
    title.className = 'tt';
    title.textContent = L.cell + ' (' + x + ',' + y + ')';
    menu.appendChild(title);
    const items = [['pit', L.pit], ['wumpus', L.wumpus], ['', L.remove]];
    for (const [kind, label] of items) {
      const b = document.createElement('button');
      b.textContent = label;
      b.disabled = kind === '' ? !current : current === kind;
      b.addEventListener('click', (ev) => {
        ev.stopPropagation();
        hide();
        setTriggerValue('mark', { kind: kind, x: x, y: y, n: Date.now() });
      });
      menu.appendChild(b);
    }
    const r = root.getBoundingClientRect();
    menu.style.left = (e.clientX - r.left) + 'px';
    menu.style.top = (e.clientY - r.top) + 'px';
    menu.style.display = 'block';
  });

  const away = (e) => { if (!e.composedPath().includes(menu)) hide(); };
  const esc = (e) => { if (e.key === 'Escape') hide(); };
  document.addEventListener('mousedown', away);
  document.addEventListener('keydown', esc);
  return () => {
    document.removeEventListener('mousedown', away);
    document.removeEventListener('keydown', esc);
  };
}
"""


@st.cache_resource
def grid_component():
    return st.components.v2.component("wumpus_grid", js=GRID_JS)


def map_html(cave, reveal=False):
    lay, rows = cave.layout, []
    for y in range(cave.size - 1, -1, -1):
        cells = [f'<td class="ax">{y}</td>']
        for x in range(cave.size):
            room = (x, y)
            text = cave.label(room)
            cls = "vis" if room in cave.sensed else ("mark" if room in cave.marks else "unk")
            # The glint is felt only where the player stands, so it is drawn
            # there and not remembered once the player moves or grabs the gold.
            if room == cave.room and "Glitter" in cave.senses():
                text = "G" if text == "OK" else f"{text}+G"
                cls = "glit"
            if reveal:
                truth = []
                if room in lay.pits:
                    truth.append(tr("Pozzo", "Pit"))
                    cls = "pit"
                if room == lay.wumpus:
                    truth.append("Wumpus" if cave.wumpus_alive else "Wumpus ✝")
                    cls = "wum"
                if room == lay.gold:
                    truth.append(tr("Oro", "Gold"))
                text = f"{text}<small>{' '.join(truth)}</small>"
            if room == cave.room:
                cls += " here"
                text = f"{ARROW[cave.facing]} {text}"
            attrs = ""
            if not reveal and room not in cave.sensed:
                attrs = f' data-x="{x}" data-y="{y}" data-mark="{cave.marks.get(room, "")}"'
            cells.append(f'<td class="{cls}"{attrs}>{text}</td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    rows.append('<tr><td class="ax"></td>'
                + "".join(f'<td class="ax">{x}</td>' for x in range(cave.size)) + "</tr>")
    return CSS + '<table class="wg">' + "".join(rows) + "</table>"


def show_map(cave):
    if os.environ.get("WUMPUS_APPTEST"):
        # Streamlit's AppTest runs with a mocked runtime that cannot mount
        # st.components.v2 components: tests get the static map.
        st.html(map_html(cave, reveal=cave.over))
        return
    grid_component()(
        key="grid",
        data={"html": map_html(cave, reveal=cave.over),
              "marking": cave.marks_allowed and not cave.over,
              "labels": {"cell": tr("Stanza", "Room"),
                         "pit": tr("P!  segna Pozzo", "P!  mark Pit"),
                         "wumpus": tr("W!  segna Wumpus", "W!  mark Wumpus"),
                         "remove": tr("Togli segno", "Remove mark")}},
        on_mark_change=on_grid_mark,
    )


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------

def heading_name(h):
    return HEADING_IT[h] if ss.get("lang", "it") == "it" else h


def last_result_text():
    code, extra = ss.last
    cave = ss.cave
    room = f"({cave.room[0]},{cave.room[1]})"
    if extra:
        (mx, my), kind = extra
        cell = f"({mx},{my})"
    texts = {
        "start": tr("Inizio partita.", "Game started."),
        "moved": tr(f"Sei avanzato in {room}.", f"You moved to {room}."),
        "bump": tr("BUMP! Hai sbattuto contro il muro.", "BUMP! You hit the wall."),
        "turned": tr(f"Ora guardi a {heading_name(cave.facing)}.",
                     f"You now face {cave.facing}."),
        "scream": tr("Freccia scoccata: hai sentito un urlo, il Wumpus e' morto!",
                     "Arrow shot: you heard a scream, the Wumpus is dead!"),
        "miss": tr("Freccia scoccata: mancato.", "Arrow shot: missed."),
        "no_arrow": tr("Non hai piu' frecce.", "You have no arrows left."),
        "grabbed": tr("Hai preso l'oro!", "You picked up the gold!"),
        "already_have_gold": tr("L'oro ce l'hai gia'.", "You already have the gold."),
        "no_gold_here": tr("Qui non c'e' oro.", "There is no gold here."),
        "not_at_exit": tr("Puoi uscire solo da (0,0).", "You can only climb out at (0,0)."),
        "climbed": tr("Sei uscito dalla caverna.", "You climbed out of the cave."),
        "pit": tr("Sei caduto in un pozzo.", "You fell into a pit."),
        "wumpus": tr("Il Wumpus ti ha mangiato.", "The Wumpus ate you."),
    }
    if extra:
        texts["marked"] = tr(f"Hai segnato {cell} come {MARKS[kind]}.",
                             f"You marked {cell} as {MARKS[kind]}.") if kind else ""
        texts["unmarked"] = tr(f"Hai tolto il segno da {cell}.", f"You removed the mark on {cell}.")
        texts["no_mark"] = tr(f"{cell} non aveva segni.", f"{cell} had no mark.")
    return texts.get(code, code)


ENDINGS = {
    "win": ("Sei uscito con l'oro!", "You climbed out with the gold!"),
    "climbed_without_gold": ("Sei uscito senza l'oro.", "You climbed out without the gold."),
    "pit": ("Sei caduto in un pozzo.", "You fell into a pit."),
    "wumpus": ("Il Wumpus ti ha mangiato.", "The Wumpus ate you."),
}


def legend():
    st.markdown(tr(
        "**Legenda**  \n"
        "`?` mai visitata  \n"
        "`OK` visitata, niente  \n"
        "`B` Breeze · `S` Stench  \n"
        "`G` Glitter, solo dove sei  \n"
        "`P!` `W!` i tuoi segni  \n"
        "bordo blu e freccia: tu",
        "**Legend**  \n"
        "`?` never visited  \n"
        "`OK` visited, nothing  \n"
        "`B` Breeze · `S` Stench  \n"
        "`G` Glitter, only where you stand  \n"
        "`P!` `W!` your marks  \n"
        "blue border and arrow: you"))


def help_panel(size):
    """How to play, in plain words."""
    s = SCORING
    arrows_it = f"{s.arrows} freccia" if s.arrows == 1 else f"{s.arrows} frecce"
    arrows_en = f"{s.arrows} arrow" if s.arrows == 1 else f"{s.arrows} arrows"
    st.markdown(tr(
        f"""**Benvenuto nel Mondo del Wumpus!**

Stai esplorando una caverna buia di {size}x{size} stanze. Non vedi nulla: puoi solo
sentire cosa c'e' intorno alla stanza in cui ti trovi. Entri dall'angolo in basso
a sinistra, la stanza (0,0).

Da qualche parte e' nascosto un **mucchio d'oro**. La caverna pero' e' pericolosa:
in alcune stanze ci sono **pozzi** senza fondo e in altre si nasconde un
**Wumpus**, un mostro che mangia chi entra nella sua tana. Se entri in una di
quelle stanze la partita finisce. Niente si sposta mentre giochi: ne' i pozzi, ne'
il Wumpus, ne' l'oro.

**Cosa senti**
- Un filo d'aria (*Breeze*): accanto a te c'e' almeno un pozzo.
- Una puzza tremenda (*Stench*): accanto a te c'e' un Wumpus vivo.
- Un luccichio (*Glitter*): l'oro e' proprio qui.

"Accanto" vuol dire sopra, sotto, a destra o a sinistra, mai in diagonale. I sensi
non ti dicono da che parte: tocca a te capirlo, confrontando le stanze che hai gia'
visitato. La mappa al centro tiene nota di tutto quello che hai sentito.

**Come ti muovi**
- ↺ e ↻ ti fanno girare su te stesso; ⬆ ti fa avanzare di una stanza nella
  direzione in cui guardi. Se davanti c'e' il muro, sbatti (BUMP) e resti fermo.
- Con 🏹 scocchi una freccia dritta davanti a te: se colpisce un Wumpus lo senti
  urlare. Hai {arrows_it} in tutto.
- Con ✋ raccogli l'oro quando sei nella sua stanza.
- Con 🪜 esci dalla caverna e la partita finisce. Puoi uscire solo da (0,0),
  da dove sei entrato.

**I tuoi appunti**: quando sei sicuro che in una stanza mai visitata ci sia un pozzo
o un Wumpus, fai **clic con il tasto destro** su quella stanza e segnala con P! o W!.
Non costa niente e puoi cambiare idea quando vuoi.

**Il punteggio**: ogni mossa costa {s.action} punto, scoccare la freccia {s.arrow}.
Uccidere un Wumpus vale {s.kill} punti, uscire con l'oro {s.gold}.
Morire costa {s.death} punti. Se esci senza l'oro tieni il punteggio che
hai in quel momento. Lo scopo e' finire con il punteggio piu' alto possibile.""",
        f"""**Welcome to the Wumpus World!**

You are exploring a dark cave of {size}x{size} rooms. You cannot see anything: you can
only sense what is around the room you are in. You come in at the bottom-left
corner, room (0,0).

Somewhere a **pile of gold** is hidden. The cave is dangerous, though: some rooms
hold bottomless **pits**, and in others hides a **Wumpus**, a monster that eats
anyone who walks into its lair. If you enter one of those rooms, the game is over.
Nothing moves while you play: not the pits, not the Wumpus, not the gold.

**What you sense**
- A draft of air (*Breeze*): at least one pit is next to you.
- A terrible smell (*Stench*): a living Wumpus is next to you.
- A glint (*Glitter*): the gold is right here.

"Next to you" means above, below, left or right, never diagonal. Your senses do not
tell you which way: that is for you to work out, by comparing the rooms you have
already visited. The map in the middle keeps track of everything you have sensed.

**How you move**
- ↺ and ↻ turn you on the spot; ⬆ moves you one room forward in the direction you
  face. If a wall is in front of you, you bump into it (BUMP) and stay where you are.
- With 🏹 you shoot an arrow straight ahead: if it hits a Wumpus you hear it
  scream. You have {arrows_en} in all.
- With ✋ you pick up the gold when you are in its room.
- With 🪜 you climb out of the cave and the game ends. You can only climb out at
  (0,0), where you came in.

**Your notes**: when you are sure that a room you have never visited holds a pit or a
Wumpus, **right-click** that room and mark it P! or W!. It costs nothing and you can
change your mind at any time.

**The score**: every move costs {s.action} point, shooting the arrow {s.arrow}.
Killing a Wumpus is worth {s.kill} points, climbing out with the gold {s.gold}.
Dying costs {s.death} points. If you climb out without the gold you keep the score
you have at that moment. The goal is to finish with the highest score you can."""))


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

def page_intro(settings):
    # The widget's own key is dropped once the page is left: the choice is
    # copied into a plain session key.
    ss.lang = st.radio("Lingua / Language", ["it", "en"], horizontal=True,
                       index=0 if ss.get("lang", "it") == "it" else 1,
                       format_func=lambda v: {"it": "Italiano", "en": "English"}[v])
    st.title(tr("Il Mondo del Wumpus — studio con giocatori umani",
                "The Wumpus World — human player study"))
    if not secret("github", "token"):
        st.warning(tr("Archivio online non configurato (sezione [github] dei secrets): le partite "
                      "restano in una cartella locale.",
                      "Online archive not set up ([github] section of the secrets): games stay "
                      "in a local folder."))
    n, sizes = len(settings["sizes"]), ", ".join(map(str, settings["sizes"]))
    st.markdown(tr(
        f"""Giocherai **{n} partite** al Mondo del Wumpus, su griglie di lato {sizes}.
Le stesse caverne sono state esplorate da programmi di intelligenza artificiale:
confrontiamo le loro scelte con le tue.

- Prima delle partite vere puoi fare una **partita di prova**, che non viene salvata.
- Ogni partita dura di solito pochi minuti. **Non ricaricare la pagina**: la partita in corso
  andrebbe persa.
- Durante il gioco vedi il tuo **codice partecipante**. Se ti fermi prima della fine, con quel
  codice puoi riprendere piu' tardi dalle partite che ti mancano.""",
        f"""You will play **{n} games** of the Wumpus World, on grids of side {sizes}.
The same caves were explored by artificial intelligence programs: we compare their
choices with yours.

- Before the real games you can play a **practice game**, which is not saved.
- A game usually takes a few minutes. **Do not reload the page**: the game in progress
  would be lost.
- While playing you see your **participant code**. If you stop before the end, you can use
  that code to come back later and play the games you have not played yet."""))

    with st.expander(tr("Informativa sui dati", "About your data"), expanded=True):
        contact = settings["contact"] or tr("il responsabile dello studio", "the study coordinator")
        st.markdown(tr(
            f"""La partecipazione e' volontaria e puoi smettere quando vuoi. Non chiediamo il
nome ne' altri dati che ti identifichino. Per ogni partita conclusa registriamo le mosse,
i segni sulla mappa, i tempi delle azioni, l'esito e le risposte alle due domande qui sotto,
legati a un codice casuale che vedrai durante il gioco. Le partite non concluse non vengono
salvate.
I dati servono a un articolo scientifico e vengono pubblicati solo in forma aggregata. Alla
fine delle partite vedrai una classifica anonima: ogni partecipante compare solo con un nome
di fantasia, con il punteggio e l'esito delle sue partite. Per chiedere la cancellazione dei
tuoi dati comunica il codice a {contact}.""",
            f"""Participation is voluntary and you can stop at any time. We do not ask for your
name or any other identifying data. For each finished game we record the moves, the marks
on the map, the time of each action, the outcome and your answers to the two questions
below, linked to a random code you will see while playing. Unfinished games are not saved.
The data are used for a scientific paper and published only in aggregate form. After the
games you will see an anonymous leaderboard: each participant appears only under a made-up
name, with the score and outcome of their games. To have your data deleted, send the code
to {contact}."""))

    st.radio(tr("Conoscevi gia' il Mondo del Wumpus?", "Did you already know the Wumpus World?"),
             ["none", "heard", "played"], index=None, key="q_knew",
             format_func=lambda v: {"none": "No",
                                    "heard": tr("Ne ho sentito parlare", "I had heard of it"),
                                    "played": tr("Si', ci ho giocato o l'ho studiato",
                                                 "Yes, I played or studied it")}[v])
    st.radio(tr("Quanto conosci la logica o l'intelligenza artificiale?",
                "How familiar are you with logic or artificial intelligence?"),
             ["none", "some", "expert"], index=None, key="q_logic",
             format_func=lambda v: {"none": tr("Per niente", "Not at all"),
                                    "some": tr("Un po'", "Somewhat"),
                                    "expert": tr("Molto (studio o lavoro)",
                                                 "A lot (study or work)")}[v])
    if settings["access_code"]:
        st.text_input(tr("Codice di accesso (te lo da' chi segue lo studio)",
                         "Access code (given by the study supervisor)"),
                      type="password", key="q_code")
    st.checkbox(tr("Ho letto l'informativa e accetto di partecipare.",
                   "I have read the information above and agree to take part."), key="q_consent")
    ready = (ss.get("q_consent") and ss.get("q_knew") and ss.get("q_logic")
             and (not settings["access_code"] or ss.get("q_code")))
    if ss.get("message"):
        st.error(ss.message)
    st.button(tr("Inizia", "Start"), type="primary", disabled=not ready,
              on_click=start_study, args=(settings,))

    st.divider()
    st.markdown(tr("**Hai gia' iniziato?** Scrivi il tuo codice partecipante per riprendere "
                   "dalle partite che ti mancano.",
                   "**Already started?** Enter your participant code to play the games "
                   "you have not played yet."))
    st.text_input(tr("Codice partecipante", "Participant code"), max_chars=8, key="q_resume")
    if settings["access_code"]:
        st.caption(tr("Serve anche il codice di accesso qui sopra.",
                      "The access code above is needed too."))
    if ss.get("resume_message"):
        st.error(ss.resume_message)
    can_resume = ss.get("q_resume") and (not settings["access_code"] or ss.get("q_code"))
    st.button(tr("Riprendi", "Resume"), disabled=not can_resume,
              on_click=resume_study, args=(settings,))


# Page changes happen in button callbacks: the new page is drawn in the same
# run, with no leftover widgets of the old one.

def access_ok(settings):
    return not settings["access_code"] or str(ss.get("q_code", "")).strip() == settings["access_code"]


def start_study(settings):
    if not access_ok(settings):
        ss.message = tr("Codice di accesso sbagliato.", "Wrong access code.")
        return
    ss.message = ss.resume_message = None
    ss.pid = uuid.uuid4().hex[:8]
    ss.answers = {"knew_wumpus": ss.q_knew, "logic_ai": ss.q_logic}
    ss.consent_at = now()
    ss.resumed_at = None
    ss.plan, ss.plan_note, _ = assign_caves(settings)
    ss.done = set()
    ss.scores = {}             # plan index -> final score of the saved games
    ss.game_index = 0
    ss.page = "practice_offer"


def resume_study(settings):
    """A returning participant: same code, the sizes already played are skipped.

    Answers and consent come from the first game they saved. The game they left
    unfinished, if any, was never saved: that size gets a cave as usual.
    """
    if not access_ok(settings):
        ss.resume_message = tr("Codice di accesso sbagliato.", "Wrong access code.")
        return
    pid = str(ss.get("q_resume", "")).strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}", pid):
        ss.resume_message = tr("Il codice partecipante ha 8 caratteri (cifre e lettere a-f).",
                               "The participant code has 8 characters (digits and letters a-f).")
        return
    plan, note, mine = assign_caves(settings, pid)
    if note:
        ss.resume_message = tr("Non riesco a leggere le partite salvate, riprova tra poco.",
                               "The saved games cannot be read now, please try again later.")
        return
    if not mine:
        ss.resume_message = tr("Nessuna partita salvata con questo codice. Se non avevi finito "
                               "nemmeno la prima partita, inizia da capo qui sopra.",
                               "No saved game with this code. If you had not finished even the "
                               "first game, start again above.")
        return
    if len(mine) == len(plan):
        ss.resume_message = tr("Con questo codice hai gia' giocato tutte le partite. Grazie!",
                               "With this code you have already played all the games. Thank you!")
        return
    try:
        saved = {i: json.loads(storage().read(name)) for i, name in mine.items()}
        first = saved[min(saved)]["participant"]
        scores = {i: game["result"]["score"] for i, game in saved.items()}
    except (StorageError, OSError, ValueError, KeyError) as err:
        ss.resume_message = tr("Non riesco a leggere le partite salvate, riprova tra poco.",
                               "The saved games cannot be read now, please try again later.") + f" ({err})"
        return
    ss.message = ss.resume_message = None
    ss.pid = pid
    ss.answers = first.get("answers", {})
    ss.consent_at = first.get("consent_at")
    ss.resumed_at = now()
    ss.plan, ss.plan_note, ss.done = plan, None, set(mine)
    ss.scores = scores
    ss.game_index = next_index(-1)
    ss.page = "practice_offer"


def next_index(after):
    """The next game of the plan not played yet, or None."""
    return next((i for i in range(after + 1, len(ss.plan)) if i not in ss.done), None)


def start_practice():
    new_game(*PRACTICE, practice=True)
    ss.page = "game"


def start_real_game():
    new_game(*ss.plan[ss.game_index])
    ss.page = "game"


def next_game():
    ss.done.add(ss.game_index)
    following = next_index(ss.game_index)
    if following is None:
        ss.page = "done"
        return
    ss.game_index = following
    start_real_game()


# A button that copies the participant code to the clipboard.
COPY_JS = """
export default function(component) {
  const { data, parentElement } = component;
  let b = parentElement.querySelector('button');
  if (!b) {
    b = document.createElement('button');
    b.style.cssText = 'padding:6px 14px;border:1px solid #999;border-radius:8px;background:#fff;' +
                      'font:inherit;font-size:15px;cursor:pointer;color:#222';
    parentElement.appendChild(b);
  }
  b.textContent = data.label;
  b.onclick = () => {
    const done = () => { b.textContent = data.copied; setTimeout(() => { b.textContent = data.label; }, 2000); };
    if (navigator.clipboard) {
      navigator.clipboard.writeText(data.text).then(done, () => { b.textContent = data.text; });
    } else {
      b.textContent = data.text;
    }
  };
}
"""


@st.cache_resource
def copy_component():
    return st.components.v2.component("copy_code", js=COPY_JS)


def show_code(why=None):
    """The participant code, big, with a copy button."""
    why = why or tr("Copialo e conservalo: ti serve per riprendere piu' tardi le partite "
                    "che ti mancano.",
                    "Copy it and keep it: you need it to come back later and play the "
                    "games you have not played yet.")
    st.html("<style>.st-key-pidbox code{font-size:1.6rem;font-weight:700;letter-spacing:.15em}</style>")
    with st.container(border=True, key="pidbox"):
        with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
            st.markdown("🔑 **" + tr("Il tuo codice partecipante", "Your participant code") + "**",
                        width="content")
            st.code(ss.pid, language=None, width="content")
            if not os.environ.get("WUMPUS_APPTEST"):   # AppTest cannot mount components
                copy_component()(data={"text": ss.pid, "label": "📋 " + tr("Copia", "Copy"),
                                       "copied": "✓ " + tr("Copiato", "Copied")},
                                 key="copy_pid")
        st.caption(why)


def page_practice_offer():
    st.title(tr("Partita di prova", "Practice game"))
    if ss.get("resumed_at"):
        st.success(tr(f"Eccoti di nuovo! Hai gia' giocato {len(ss.done)} partite su {len(ss.plan)}: "
                      "riprendi dalla prossima.",
                      f"Welcome back! You have already played {len(ss.done)} of {len(ss.plan)} "
                      "games: you continue from the next one."))
    show_code()
    if ss.get("plan_note"):
        st.caption(tr("Caverne scelte a caso: archivio non raggiungibile.",
                      "Caves chosen at random: archive not reachable.") + f" ({ss.plan_note})")
    st.write(tr("Una partita su una griglia 4x4 per prendere confidenza con i comandi. "
                "Non viene salvata.",
                "One game on a 4x4 grid to get used to the controls. It is not saved."))
    c1, c2 = st.columns(2)
    c1.button(tr("Gioca la prova", "Play the practice game"), type="primary", width="stretch",
              on_click=start_practice)
    c2.button(tr("Salta, vai alle partite vere", "Skip, go to the real games"), width="stretch",
              on_click=start_real_game)


def page_game():
    cave = ss.cave
    title = tr("Partita di prova", "Practice game") if ss.practice else tr(
        f"Partita {ss.game_index + 1} di {len(ss.plan)}", f"Game {ss.game_index + 1} of {len(ss.plan)}")
    st.subheader(f"{title} — {cave.size}x{cave.size}")
    show_code()

    # Left: what the player senses. Middle: map and commands. Right: how to play.
    left, middle, right = st.columns([1, 1.7, 1.3], gap="large")
    with left:
        senses = ", ".join(cave.senses()) or tr("niente", "nothing")
        yes, no = tr("SI", "YES"), "NO"
        st.markdown(
            f"**{tr('Posizione', 'Position')}:** ({cave.room[0]}, {cave.room[1]})  \n"
            f"**{tr('Direzione', 'Facing')}:** {heading_name(cave.facing)} {ARROW[cave.facing]}  \n"
            f"**{tr('Sensori', 'Senses')}:** [{senses}]")
        st.markdown(
            f"**{tr('Oro', 'Gold')}:** {yes if cave.has_gold else no} | "
            f"**{tr('Freccia', 'Arrow')}:** {yes if cave.arrows > 0 else no}  \n"
            f"**{tr('Punteggio', 'Score')}:** {cave.score}  \n"
            f"**{tr('Ultima azione', 'Last action')}:** {last_result_text()}")
        if not cave.over:
            st.markdown(f"**{tr('Azioni', 'Actions')}** — "
                        f"{tr('ognuna costa 1 punto', 'each costs 1 point')}")
        legend()
    with middle:
        show_map(cave)
        if ss.get("message"):
            st.warning(ss.message)
        if cave.over:
            end_of_game(cave)
        else:
            controls()
    with right:
        help_panel(cave.size)


def controls():
    buttons = [
        ("↺ " + tr("Gira a sinistra", "Turn left"), "left", "secondary"),
        ("⬆ " + tr("Avanti", "Forward"), "forward", "primary"),
        ("↻ " + tr("Gira a destra", "Turn right"), "right", "secondary"),
        ("🏹 " + tr("Scocca", "Shoot"), "shoot", "secondary"),
        ("✋ " + tr("Raccogli", "Grab"), "grab", "secondary"),
        ("🪜 " + tr("Esci", "Climb out"), "climb", "secondary"),
    ]
    for row in (buttons[:3], buttons[3:]):
        for col, (label, action, kind) in zip(st.columns(3), row):
            col.button(label, on_click=act, args=(action,), width="stretch", type=kind)
    st.caption(tr("Segni P! / W!: clic con il tasto destro su una stanza mai visitata. "
                  "Sono gratis, non sono azioni.",
                  "Marks P! / W!: right-click a never visited room. They are free, not actions."))


OUTCOME_ICON = {"win": "🏆", "climbed_without_gold": "🪜", "pit": "🕳️", "wumpus": "👹"}


def clock(seconds):
    minutes, seconds = divmod(int(round(seconds)), 60)
    return f"{minutes}:{seconds:02d}"


def game_card(cave):
    """Summary of the game just finished. Shown only once the game is over, and it
    says nothing about the cave that the revealed map does not already show."""
    if cave.end == "win" and not ss.get("celebrated"):
        st.balloons()
    ss.celebrated = True
    with st.container(border=True):
        st.markdown(f"#### {OUTCOME_ICON[cave.end]} {tr(*ENDINGS[cave.end])}")
        real = not ss.practice
        cols = st.columns(4 if real else 3)
        cols[0].metric(tr("Punteggio", "Score"), cave.score)
        cols[1].metric(tr("Azioni", "Actions"), cave.actions)
        cols[2].metric(tr("Tempo", "Time"), clock(ss.events[-1]["t"] if ss.events else 0))
        if real:
            cols[3].metric(tr("Totale partite", "Total of your games"), sum(ss.scores.values()))
            finished = len(ss.done) + 1
            st.progress(finished / len(ss.plan),
                        text=tr(f"Partite completate: {finished} di {len(ss.plan)}",
                                f"Games completed: {finished} of {len(ss.plan)}"))
        else:
            st.caption(tr("Partita di prova: non conta nel totale.",
                          "Practice game: it does not count in the total."))


def end_of_game(cave):
    if ss.practice:
        game_card(cave)
        st.caption(tr("Sulla mappa ora vedi dove stavano davvero pozzi, Wumpus e oro.",
                      "The map now shows where the pits, the Wumpus and the gold really were."))
        st.button(tr("Inizia le partite vere", "Start the real games"), type="primary",
                  on_click=start_real_game)
        return

    if ss.saved is None and ss.save_error is None:
        with st.spinner(tr("Salvo la partita...", "Saving the game...")):
            save_game()
    if ss.save_error:
        it, en = ENDINGS[cave.end]
        st.info(f"{tr(it, en)} {tr('Punteggio finale', 'Final score')}: **{cave.score}**")
        st.error(tr("La partita non e' stata salvata: ", "The game was not saved: ") + ss.save_error)
        st.button(tr("Riprova a salvare", "Try saving again"), on_click=save_game)
        name, text = game_record()
        st.download_button(tr("Scarica la partita (da dare a chi segue lo studio)",
                              "Download the game (give it to the study supervisor)"),
                           text, file_name=name.replace("/", "_"), mime="application/json")
        return

    ss.scores[ss.game_index] = cave.score
    game_card(cave)
    st.caption(tr("Sulla mappa ora vedi dove stavano davvero pozzi, Wumpus e oro.",
                  "The map now shows where the pits, the Wumpus and the gold really were."))
    if ss.saved == "local":
        st.warning(tr("Partita salvata solo in una cartella locale (local_games/), non "
                      "nell'archivio online.",
                      "Game saved only in a local folder (local_games/), not in the online archive."))
    else:
        st.caption(tr("Partita salvata.", "Game saved."))
    last = next_index(ss.game_index) is None
    st.button(tr("Fine", "Finish") if last else tr("Partita successiva", "Next game"),
              type="primary", on_click=next_game)


def page_done(settings):
    st.title(tr("Grazie!", "Thank you!"))
    st.write(tr(f"Hai finito tutte le partite. Il tuo totale: **{sum(ss.scores.values())}** punti.",
                f"You have finished all the games. Your total: **{sum(ss.scores.values())}** points."))
    show_code(tr("Conservalo se un giorno vuoi chiedere la cancellazione dei tuoi dati.",
                 "Keep it if you ever want your data deleted."))
    leaderboard(settings)


# ---------------------------------------------------------------------------
# Anonymous leaderboard (end of the study only)
# ---------------------------------------------------------------------------
# Shown after the last game, so that it cannot change how anyone plays. Other
# participants appear under a made-up name: their participant code is never shown,
# because it is the key to resume their games.

TOP = 10


@st.cache_resource(show_spinner=False)
def result_cache():
    """Saved games never change: their result is read once, shared by all sessions."""
    return {}


def read_result(store, name):
    try:
        game = json.loads(store.read(name))
        return {"pid": game["participant"]["id"], "score": int(game["result"]["score"]),
                "end": game["result"]["end"]}
    except (StorageError, OSError, ValueError, KeyError, TypeError):
        return None


def saved_results(settings):
    """{size: [{"pid", "score", "end"}, ...]} of every saved game, and how many could not be read."""
    store, cache = storage(), result_cache()
    key = (type(store).__name__, getattr(store, "repo", ""), getattr(store, "branch", ""), store.folder)
    names = [f"{size}x{size}/{n}" for size in settings["sizes"]
             for n in store.names(f"{size}x{size}") if n.endswith(".json")]
    missing = [n for n in names if (key, n) not in cache]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for name, result in zip(missing, pool.map(lambda n: read_result(store, n), missing)):
            if result is not None:
                cache[(key, name)] = result
    results, unread = {size: [] for size in settings["sizes"]}, 0
    for name in names:
        if (key, name) in cache:
            results[int(name.split("x", 1)[0])].append(cache[(key, name)])
        else:
            unread += 1
    return results, unread


def nickname(pid):
    return tr("Esploratore", "Explorer") + " " + hashlib.sha256(pid.encode()).hexdigest()[:4].upper()


def ranking_table(rows, value_name, show_end):
    """rows: [{"pid", "score", "end"?}], best first. Top ten, plus the participant if lower."""
    if not rows:
        st.caption(tr("Ancora nessun risultato.", "No results yet."))
        return
    rows = sorted(rows, key=lambda r: -r["score"])
    ranks = [1 + sum(other["score"] > r["score"] for other in rows) for r in rows]
    mine = next((i for i, r in enumerate(rows) if r["pid"] == ss.pid), None)
    shown = list(range(min(TOP, len(rows))))
    if mine is not None and mine >= TOP:
        shown.append(mine)
    lines = [f"| # | {tr('Giocatore', 'Player')} | {value_name} |" + (f" {tr('Esito', 'Outcome')} |" if show_end else ""),
             "|---:|:---|---:|" + (":---:|" if show_end else "")]
    for i in shown:
        r = rows[i]
        if i == mine and mine >= TOP:
            lines.append("| ⋯ | | |" + (" |" if show_end else ""))
        name = f"**{tr('Tu', 'You')}**" if i == mine else nickname(r["pid"])
        score = f"**{r['score']}**" if i == mine else str(r["score"])
        lines.append(f"| {ranks[i]} | {name} | {score} |" + (f" {OUTCOME_ICON[r['end']]} |" if show_end else ""))
    st.markdown("\n".join(lines))
    if mine is not None and len(rows) > 1:
        below = sum(r["score"] < rows[mine]["score"] for r in rows)
        st.caption(tr(f"Posizione {ranks[mine]} su {len(rows)}: meglio del "
                      f"{round(100 * below / (len(rows) - 1))}% degli altri.",
                      f"Rank {ranks[mine]} of {len(rows)}: better than "
                      f"{round(100 * below / (len(rows) - 1))}% of the others."))


def leaderboard(settings):
    st.subheader("🏅 " + tr("Classifica", "Leaderboard"))
    try:
        with st.spinner(tr("Leggo i risultati...", "Reading the results...")):
            results, unread = saved_results(settings)
    except StorageError:
        st.caption(tr("La classifica non e' disponibile in questo momento.",
                      "The leaderboard is not available right now."))
        return
    sizes = settings["sizes"]
    totals = {}
    for size in sizes:
        for r in results[size]:
            totals.setdefault(r["pid"], {})[size] = r["score"]
    complete = [{"pid": pid, "score": sum(s.values())} for pid, s in totals.items() if len(s) == len(sizes)]
    tabs = st.tabs([tr("Totale", "Total")] + [f"{s}x{s}" for s in sizes])
    with tabs[0]:
        st.caption(tr("Somma dei punteggi di chi ha giocato tutte le partite.",
                      "Sum of the scores of those who played all the games."))
        ranking_table(complete, tr("Totale", "Total"), show_end=False)
    for tab, size in zip(tabs[1:], sizes):
        with tab:
            ranking_table(results[size], tr("Punteggio", "Score"), show_end=True)
    st.caption(tr("Gli altri partecipanti compaiono con un nome di fantasia. 🏆 uscito con l'oro · "
                  "🪜 uscito senza oro · 🕳️ pozzo · 👹 Wumpus.",
                  "The other participants appear under a made-up name. 🏆 out with the gold · "
                  "🪜 out without gold · 🕳️ pit · 👹 Wumpus.")
               + (tr(f" {unread} partite non lette.", f" {unread} games not read.") if unread else ""))


def main():
    page = ss.get("page", "intro")
    # The game page has three columns and needs the full width.
    st.set_page_config(page_title="Wumpus World", page_icon="🕳️",
                       layout="wide" if page == "game" else "centered")
    settings = study_settings()
    {"intro": lambda: page_intro(settings),
     "practice_offer": page_practice_offer,
     "game": page_game,
     "done": lambda: page_done(settings)}[page]()


main()
