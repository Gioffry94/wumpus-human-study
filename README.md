# Wumpus World: human player study

A Streamlit page where people play the Wumpus World by hand. Each participant
gives consent, answers two short questions, may play a practice game, and then
plays one cave for each grid size. Every finished game is saved as one JSON file.

## Files

| File | What it does |
| --- | --- |
| `app.py` | the page: consent, questions, practice game, games, saving |
| `cave.py` | the rules of the game (standard library only) |
| `caves.json` | fingerprints of the caves used in the study (sizes 4, 5, 6; seeds 42-71) |
| `storage.py` | saves games on a GitHub branch, or in a local folder |
| `requirements.txt` | dependencies (Streamlit) |
| `.streamlit/secrets.toml.example` | template of the settings; copy it to `.streamlit/secrets.toml` |
| `test_cave.py`, `test_app.py` | tests of the rules and of the page |

## The game

- The cave is a square grid of rooms. The player enters at the bottom-left room (0,0), facing east.
- Some rooms hold a pit, one holds a Wumpus, one holds the gold.
- The layout depends only on the grid size and the seed (`cave.layout`).
- Before each game the app checks the layout against `caves.json`, and refuses any cave that is
  not in the study.
- The player senses three things:
  - a Breeze next to a pit;
  - a Stench next to a living Wumpus;
  - a Glitter on the gold.
- The player has six actions: forward, turn left, turn right, shoot (one arrow), grab and climb
  out at (0,0).
- Marks: the player can mark a never visited room as a pit (P!) or a Wumpus (W!) with a right
  click on the map. A mark is free and is not an action.
- Score:
  - every action −1;
  - each shot −10;
  - killing the Wumpus +30;
  - climbing out with the gold +1000;
  - death −1000.
- The page never states how many pits or Wumpus there are. The true cave is shown only when the
  game ends.
- After each game a card shows the outcome, score, actions, time and the participant's running
  total. After the last game the participant sees an anonymous leaderboard (total and per grid
  size). Other participants appear under a nickname derived from a hash of their code; the code
  itself is never shown, because it lets anyone resume those games. Games saved from this
  version on have `app_version` "2".

## Run

You need Python 3.10 or newer.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # then edit it
.venv/bin/streamlit run app.py
```

On Streamlit Community Cloud, set the main file to `app.py` and paste the settings in the
app's *Secrets*.

If the page is reachable from the Internet, set `study.access_code`. Without a code, anyone
with the link can add games.

## Where the games go

- With a `[github]` section in the settings: in `<folder>/<n>x<n>/s<seed>_<code>.json` on the
  given branch, one commit per game.
  - The branch is created from the default branch at the first save.
  - The token needs "Contents: Read and write" on that repository only.
- Without a token: in `local_games/`.

Each file holds:

- the participant's random code, language, answers and time of consent;
- the cave;
- the scoring;
- every action and mark, with its time in seconds from the start;
- the end of the game, the score and the number of actions.

The app stores no name and no address. Unfinished games are not saved. If saving fails, the
page offers to retry and to download the file.

## Choosing the caves

Each participant plays one cave per size, in the order 4, 5, 6. For each size the app picks
the seed played the fewest times so far, with ties broken at random. The practice game
(4x4, seed 7) is not a study cave and is not saved.

## Coming back later

The participant code is shown on every game page. A participant who stops before the end
can enter the code on the first page and press *Riprendi* / *Resume*:

- the sizes already saved under that code are skipped;
- answers and consent time are taken from their first saved game (the language is the one
  chosen on the page now);
- an unfinished game was never saved, so that size gets a new cave as usual;
- the new files carry `"resumed": true` and `"resumed_at"` in `participant`.

If an access code is set, it is needed to resume too.

## Tests

```bash
python test_cave.py   # rules, one by one
python test_app.py    # a full session through the page (needs Streamlit)
```
