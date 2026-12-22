# Chess Insights

A self-updating site that pulls every game for a chess.com account, runs Stockfish over them,
sorts each game into a category, and ranks what to work on next.

**Live site:** see the repo's GitHub Pages link (Settings → Pages).

## How it works

- `scripts/analyze.py` fetches all games from the chess.com public API, analyses each one with
  Stockfish (cached in `data/engine_cache.json`, so a game is only analysed once), and writes
  `docs/data/summary.json` and `docs/data/games.json`.
- `docs/` is a static site (no build step) that reads those files.
- `.github/workflows/update.yml` runs every day at 05:17 UTC: new games are pulled in, insights
  are recomputed, and the site is redeployed. Run it any time from the Actions tab
  ("Run workflow").

## Settings (`config.json`)

| key | meaning |
|---|---|
| `username` | chess.com handle |
| `since` / `until` | only include games in this date range (`"YYYY-MM-DD"` or `null`) |
| `engine.depth` | Stockfish depth (12 is a good balance of speed and accuracy) |
| `engine.max_new_games_per_run` / `max_minutes_per_run` | caps per run |
| `min_sample` | minimum games before a split is used for an insight |

## Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
brew install stockfish        # or apt install stockfish
.venv/bin/python scripts/analyze.py
python3 -m http.server -d docs 8000
```
