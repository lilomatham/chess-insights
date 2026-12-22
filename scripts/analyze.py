#!/usr/bin/env python3
"""Fetch a player's chess.com games, run Stockfish over them, categorise each
game, and write the JSON the static site in docs/ reads.

Usage:  python scripts/analyze.py [--no-engine] [--max-games N] [--depth D]

Engine results are cached in data/engine_cache.json so each game is only
analysed once; every run picks up new games and refreshes the insights.
"""
import argparse
import datetime as dt
import io
import json
import math
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

import chess
import chess.engine
import chess.pgn

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
CACHE_PATH = ROOT / "data" / "engine_cache.json"
OUT_DIR = ROOT / "docs" / "data"
UA = "chess-insights-site/1.0 (personal stats page)"

DRAW_CODES = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}
HOW_LABEL = {
    "checkmated": "Checkmate", "resigned": "Resignation", "timeout": "Time",
    "abandoned": "Abandoned", "agreed": "Agreement", "repetition": "Repetition",
    "stalemate": "Stalemate", "insufficient": "Insufficient material",
    "50move": "50-move rule", "timevsinsufficient": "Time vs insufficient",
}
PIECE_VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
PIECE_NAME = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook", chess.QUEEN: "queen"}


# ---------------------------------------------------------------- fetching

def http_json(url, retries=4):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 404:
                raise
            time.sleep(3 * (attempt + 1))
        except Exception as e:  # network blips
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last}")


def fetch_games(user, since, until):
    archives = http_json(f"https://api.chess.com/pub/player/{user}/games/archives")["archives"]
    games = []
    for url in archives:
        y, m = url.rstrip("/").split("/")[-2:]
        key = f"{y}-{m}"
        if since and key < since[:7]:
            continue
        if until and key > until[:7]:
            continue
        games.extend(http_json(url).get("games", []))
        time.sleep(0.3)  # be polite to the public API
    return games


# ---------------------------------------------------------------- parsing

def opening_names(eco_url, pgn_headers):
    slug = (eco_url or "").rstrip("/").split("/openings/")[-1] if eco_url else ""
    if not slug:
        slug = pgn_headers.get("Opening", "") or "Unknown"
    slug = slug.split("...")[0]
    slug = re.split(r"-\d+\.", slug)[0]
    name = slug.replace("-", " ").strip()
    name = re.sub(r"\bKings\b", "King's", name)
    name = re.sub(r"\bQueens\b", "Queen's", name)
    name = name or "Unknown"
    words = name.split()
    family = None
    for i, w in enumerate(words):
        if w in {"Opening", "Defense", "Defence", "Game", "Attack", "Gambit", "System", "Countergambit"}:
            family = " ".join(words[: i + 1])
            break
    if not family:
        family = " ".join(words[:2])
    return name, family


def parse_time_control(tc):
    if "/" in tc:  # daily e.g. 1/86400
        return int(tc.split("/")[1]), 0
    if "+" in tc:
        b, i = tc.split("+")
        return int(b), int(i)
    try:
        return int(tc), 0
    except ValueError:
        return 0, 0


def parse_game(raw, user, tz):
    if raw.get("rules") != "chess" or not raw.get("pgn"):
        return None
    me_white = raw["white"]["username"].lower() == user.lower()
    me = raw["white"] if me_white else raw["black"]
    opp = raw["black"] if me_white else raw["white"]
    pgn = chess.pgn.read_game(io.StringIO(raw["pgn"]))
    if pgn is None:
        return None
    h = pgn.headers
    nodes = list(pgn.mainline())
    moves = [n.move.uci() for n in nodes]
    clocks = [n.clock() for n in nodes]

    if me["result"] == "win":
        result, how = "win", opp["result"]
    elif me["result"] in DRAW_CODES:
        result, how = "draw", me["result"]
    else:
        result, how = "loss", me["result"]

    try:
        start = dt.datetime.strptime(f'{h.get("UTCDate")} {h.get("UTCTime")}', "%Y.%m.%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        start = dt.datetime.fromtimestamp(raw["end_time"], dt.timezone.utc)
    end = dt.datetime.fromtimestamp(raw["end_time"], dt.timezone.utc)
    local = start.astimezone(tz)
    base, inc = parse_time_control(raw.get("time_control", ""))
    opening, family = opening_names(raw.get("eco"), h)

    my_clocks = [c for i, c in enumerate(clocks) if (i % 2 == 0) == me_white and c is not None]
    gid = raw.get("uuid") or raw["url"].rsplit("/", 1)[-1]
    return {
        "id": gid,
        "url": raw["url"],
        "start": start.isoformat(),
        "end_ts": raw["end_time"],
        "date": local.strftime("%Y-%m-%d"),
        "hour": local.hour,
        "weekday": local.weekday(),
        "time_class": raw.get("time_class", "unknown"),
        "time_control": raw.get("time_control", ""),
        "base": base,
        "inc": inc,
        "rated": raw.get("rated", False),
        "color": "white" if me_white else "black",
        "my_rating": me.get("rating"),
        "opp_rating": opp.get("rating"),
        "opponent": opp.get("username"),
        "result": result,
        "how": how,
        "eco": h.get("ECO", ""),
        "opening": opening,
        "family": family,
        "plies": len(moves),
        "moves_n": (len(moves) + 1) // 2,
        "end_clock": my_clocks[-1] if my_clocks else None,
        # private fields (not written to the site)
        "_initial": raw.get("initial_setup") or chess.STARTING_FEN,
        "_moves": moves,
        "_clocks": clocks,
    }


# ---------------------------------------------------------------- engine

_local = threading.local()


def _engine(path):
    eng = getattr(_local, "engine", None)
    if eng is None:
        eng = chess.engine.SimpleEngine.popen_uci(path)
        eng.configure({"Threads": 1, "Hash": 64})
        _local.engine = eng
        _local.all.append(eng)
    return eng


def analyse_moves(engine_path, fen, moves, depth):
    eng = _engine(engine_path)
    board = chess.Board(fen)
    evals, bests = [], []
    for i in range(len(moves) + 1):
        if board.is_checkmate():
            cp = -10000 if board.turn == chess.WHITE else 10000
            best = None
        elif board.is_game_over():
            cp, best = 0, None
        else:
            info = eng.analyse(board, chess.engine.Limit(depth=depth))
            cp = info["score"].white().score(mate_score=10000)
            pv = info.get("pv") or [None]
            best = pv[0].uci() if pv[0] else None
        evals.append(max(-10000, min(10000, cp)))
        bests.append(best)
        if i < len(moves):
            board.push_uci(moves[i])
    return {"evals": evals, "best": bests, "depth": depth}


def run_engine(games, cache, cfg, args):
    path = shutil.which("stockfish") or os.environ.get("STOCKFISH_PATH")
    if not path:
        print("! stockfish not found: skipping engine analysis")
        return
    depth = args.depth or cfg["engine"]["depth"]
    limit = args.max_games if args.max_games is not None else cfg["engine"]["max_new_games_per_run"]
    deadline = time.time() + 60 * cfg["engine"]["max_minutes_per_run"]
    todo = [g for g in sorted(games, key=lambda g: -g["end_ts"]) if g["id"] not in cache][:limit]
    if not todo:
        print("engine: nothing new to analyse")
        return
    print(f"engine: analysing {len(todo)} games at depth {depth} with stockfish {path}")
    _local.all = []
    workers = max(1, (os.cpu_count() or 2))
    done = 0
    stop = threading.Event()

    def job(g):
        if stop.is_set() or time.time() > deadline:
            stop.set()
            return g["id"], None
        return g["id"], analyse_moves(path, g["_initial"], g["_moves"], depth)

    all_engines = []
    _local.all = all_engines
    with ThreadPoolExecutor(max_workers=workers, initializer=lambda: setattr(_local, "all", all_engines)) as pool:
        futures = [pool.submit(job, g) for g in todo]
        for fut in as_completed(futures):
            gid, res = fut.result()
            if res:
                cache[gid] = res
                done += 1
                if done % 25 == 0:
                    print(f"  {done}/{len(todo)}")
                    save_cache(cache)
    for eng in all_engines:
        try:
            eng.quit()
        except Exception:
            pass
    print(f"engine: analysed {done} games" + (" (stopped at time budget)" if stop.is_set() else ""))


def load_cache():
    if CACHE_PATH.exists():
        return json.loads(CACHE_PATH.read_text())
    return {}


def save_cache(cache):
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(cache, separators=(",", ":")))


# ---------------------------------------------------------------- per-game metrics

def win_pct(cp):
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def move_accuracy(drop):
    return max(0.0, min(100.0, 103.1668 * math.exp(-0.04354 * drop) - 3.1669))


def phase_of(board):
    if board.fullmove_number <= 10:
        return "opening"
    material = sum(PIECE_VALUE[p.piece_type] for p in board.piece_map().values() if p.piece_type != chess.PAWN)
    return "endgame" if material <= 13 else "middlegame"


def enrich_with_engine(g, ev):
    evals, bests = ev["evals"], ev["best"]
    if len(evals) != g["plies"] + 1:
        return
    board = chess.Board(g["_initial"])
    me_white = g["color"] == "white"
    sign = 1 if me_white else -1
    accs, puzzles = [], []
    counts = Counter()
    phase_blunders = Counter()
    phase_mistakes = Counter()
    tags = Counter()
    first_blunder = None
    my_wp = []
    pressure_blunders = 0
    for i, uci in enumerate(g["_moves"]):
        mover_white = board.turn == chess.WHITE
        if mover_white == me_white:
            before = win_pct(sign * evals[i])
            after = win_pct(sign * evals[i + 1])
            drop = max(0.0, before - after)
            accs.append(move_accuracy(drop))
            my_wp.append(before)
            phase = phase_of(board)
            kind = None
            if drop >= 30:
                kind = "blunder"
            elif drop >= 20:
                kind = "mistake"
            elif drop >= 10:
                kind = "inaccuracy"
            if kind:
                counts[kind] += 1
            if kind in ("blunder", "mistake"):
                phase_mistakes[phase] += 1
            if kind == "blunder":
                phase_blunders[phase] += 1
                if first_blunder is None:
                    first_blunder = i
                move = chess.Move.from_uci(uci)
                san = board.san(move)
                best_uci = bests[i]
                best_san = board.san(chess.Move.from_uci(best_uci)) if best_uci else None
                clock = g["_clocks"][i] if i < len(g["_clocks"]) else None
                tag = "positional"
                after_board = board.copy()
                after_board.push(move)
                reply = bests[i + 1]
                captured = None
                if reply:
                    rm = chess.Move.from_uci(reply)
                    if after_board.is_capture(rm) and not after_board.is_en_passant(rm):
                        p = after_board.piece_at(rm.to_square)
                        if p and p.piece_type != chess.PAWN:
                            captured = p.piece_type
                if sign * evals[i + 1] <= -9000 and sign * evals[i] > -9000:
                    tag = "allowed_mate"
                elif sign * evals[i] >= 9000 and sign * evals[i + 1] < 9000:
                    tag = "missed_mate"
                elif captured:
                    tag = "hung_piece"
                elif before >= 80:
                    tag = "threw_advantage"
                elif best_uci and board.is_capture(chess.Move.from_uci(best_uci)):
                    tag = "missed_capture"
                tags[tag] += 1
                low_time = clock is not None and g["base"] and g["time_class"] != "daily" and clock < max(15, 0.1 * g["base"])
                if low_time:
                    pressure_blunders += 1
                puzzles.append({
                    "fen": board.fen(),
                    "played": san,
                    "best": best_san,
                    "played_uci": uci,
                    "best_uci": best_uci,
                    "reply": after_board.san(chess.Move.from_uci(reply)) if reply else None,
                    "drop": round(drop, 1),
                    "tag": tag,
                    "piece": PIECE_NAME.get(captured) if captured else None,
                    "phase": phase,
                    "move_no": board.fullmove_number,
                    "clock": round(clock) if clock is not None else None,
                    "eval_before": evals[i],
                    "eval_after": evals[i + 1],
                })
        board.push_uci(uci)

    ply20 = min(len(evals) - 1, 20)
    g["engine"] = {
        "accuracy": round(mean(accs), 1) if accs else None,
        "blunders": counts["blunder"],
        "mistakes": counts["mistake"],
        "inaccuracies": counts["inaccuracy"],
        "phase_blunders": dict(phase_blunders),
        "phase_mistakes": dict(phase_mistakes),
        "tags": dict(tags),
        "first_blunder_move": (first_blunder // 2 + 1) if first_blunder is not None else None,
        "max_wp": round(max(my_wp), 1) if my_wp else 50,
        "min_wp": round(min(my_wp), 1) if my_wp else 50,
        "wp_move10": round(win_pct(sign * evals[ply20]), 1),
        "pressure_blunders": pressure_blunders,
    }
    puzzles.sort(key=lambda p: -p["drop"])
    g["_puzzles"] = puzzles[:3]


def categorise(g):
    e = g.get("engine")
    r, how = g["result"], g["how"]
    if r == "draw":
        return "Draw"
    if r == "loss":
        if how == "abandoned":
            return "Abandoned"
        if e and e["max_wp"] >= 80:
            return "Lost on time while winning" if how == "timeout" else "Threw a winning position"
        if how == "timeout":
            return "Lost on time"
        if e is None:
            return {"checkmated": "Got checkmated", "resigned": "Resigned"}.get(how, "Loss")
        if e["wp_move10"] <= 25:
            return "Opening collapse"
        if e["blunders"] == 0:
            return "Slowly outplayed"
        fb = e["phase_blunders"]
        if fb.get("endgame") and not fb.get("middlegame"):
            return "Endgame slip"
        return "Middlegame blunder"
    # wins
    if how == "abandoned":
        return "Opponent abandoned"
    if e and e["min_wp"] <= 20:
        return "Comeback win"
    if how == "timeout":
        return "Won on time"
    if g["moves_n"] <= 25 and how in ("checkmated", "resigned"):
        return "Quick knockout"
    if e and e["blunders"] == 0:
        return "Clean win"
    return "Converted advantage"


# ---------------------------------------------------------------- aggregation

def wdl(games):
    c = Counter(g["result"] for g in games)
    n = len(games)
    return {
        "n": n, "w": c["win"], "d": c["draw"], "l": c["loss"],
        "score": round(100 * (c["win"] + 0.5 * c["draw"]) / n, 1) if n else None,
    }


def group(games, key, order=None):
    buckets = defaultdict(list)
    for g in games:
        k = key(g)
        if k is not None:
            buckets[k].append(g)
    out = []
    for k, gs in buckets.items():
        row = {"key": k, **wdl(gs)}
        eng = [g["engine"] for g in gs if g.get("engine")]
        if eng:
            row["accuracy"] = round(mean(e["accuracy"] for e in eng if e["accuracy"] is not None), 1)
            row["blunders_pg"] = round(mean(e["blunders"] for e in eng), 2)
        out.append(row)
    if order:
        out.sort(key=lambda r: order.index(r["key"]) if r["key"] in order else 99)
    else:
        out.sort(key=lambda r: -r["n"])
    return out


def pre_game_ratings(games):
    """chess.com reports ratings *after* the game. Recover pre-game ratings from the
    previous rated game in the same time class (rating changes are symmetric)."""
    last = {}
    for g in sorted(games, key=lambda g: g["end_ts"]):
        g["rating_diff"] = None
        if not g["rated"] or g["my_rating"] is None or g["opp_rating"] is None:
            continue
        prev = last.get(g["time_class"])
        if prev is not None and abs(g["my_rating"] - prev) < 60:
            change = g["my_rating"] - prev
            g["rating_diff"] = (g["opp_rating"] + change) - prev
        last[g["time_class"]] = g["my_rating"]


def rating_bucket(g):
    d = g.get("rating_diff")
    if d is None:
        return None
    if d < -100:
        return "Opp 100+ lower"
    if d < -25:
        return "Opp 25–100 lower"
    if d <= 25:
        return "Even (±25)"
    if d <= 100:
        return "Opp 25–100 higher"
    return "Opp 100+ higher"


RATING_ORDER = ["Opp 100+ lower", "Opp 25–100 lower", "Even (±25)", "Opp 25–100 higher", "Opp 100+ higher"]
LENGTH_ORDER = ["1–20", "21–30", "31–40", "41–60", "60+"]
HOUR_ORDER = ["Night (0–6)", "Morning (6–12)", "Afternoon (12–18)", "Evening (18–24)"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SESSION_ORDER = ["1st", "2nd", "3rd", "4th", "5th+"]


def length_bucket(g):
    m = g["moves_n"]
    return "1–20" if m <= 20 else "21–30" if m <= 30 else "31–40" if m <= 40 else "41–60" if m <= 60 else "60+"


def hour_bucket(g):
    h = g["hour"]
    return HOUR_ORDER[h // 6]


def mark_sessions(games, gap_min):
    """Annotate live games with their position in a playing session and the previous result."""
    live = sorted([g for g in games if g["time_class"] != "daily"], key=lambda g: g["start"])
    prev = None
    for g in live:
        start = dt.datetime.fromisoformat(g["start"])
        if prev and (start - dt.datetime.fromtimestamp(prev["end_ts"], dt.timezone.utc)).total_seconds() <= gap_min * 60:
            g["session_idx"] = prev["session_idx"] + 1
            g["prev_result"] = prev["result"]
            g["prev_prev_loss"] = prev["result"] == "loss" and prev.get("prev_result") == "loss"
        else:
            g["session_idx"] = 1
            g["prev_result"] = None
            g["prev_prev_loss"] = False
        prev = g


def aggregate(games):
    games = sorted(games, key=lambda g: g["start"])
    eng = [g for g in games if g.get("engine")]
    agg = {"totals": wdl(games)}
    agg["by_color"] = group(games, lambda g: g["color"], ["white", "black"])
    agg["by_time_class"] = group(games, lambda g: g["time_class"])
    agg["by_family"] = group(games, lambda g: g["family"])
    agg["by_opening"] = group(games, lambda g: f'{g["family"]} · {g["color"]}')
    agg["by_first_move"] = []
    agg["by_rating_diff"] = group(games, rating_bucket, RATING_ORDER)
    agg["by_length"] = group(games, length_bucket, LENGTH_ORDER)
    agg["by_hour"] = group(games, hour_bucket, HOUR_ORDER)
    agg["by_weekday"] = group(games, lambda g: WEEKDAYS[g["weekday"]], WEEKDAYS)
    agg["by_session_idx"] = group(games, lambda g: (SESSION_ORDER[min(g["session_idx"], 5) - 1] if g.get("session_idx") else None), SESSION_ORDER)
    agg["by_prev_result"] = group(games, lambda g: {"win": "After a win", "loss": "After a loss", "draw": "After a draw"}.get(g.get("prev_result")),
                                  ["After a win", "After a draw", "After a loss"])
    agg["by_category"] = sorted(Counter(g["category"] for g in games).items(), key=lambda kv: -kv[1])
    agg["wins_by"] = sorted(Counter(HOW_LABEL.get(g["how"], g["how"]) for g in games if g["result"] == "win").items(), key=lambda kv: -kv[1])
    agg["losses_by"] = sorted(Counter(HOW_LABEL.get(g["how"], g["how"]) for g in games if g["result"] == "loss").items(), key=lambda kv: -kv[1])
    agg["draws_by"] = sorted(Counter(HOW_LABEL.get(g["how"], g["how"]) for g in games if g["result"] == "draw").items(), key=lambda kv: -kv[1])

    # monthly trend
    months = defaultdict(list)
    for g in games:
        months[g["date"][:7]].append(g)
    trend = []
    for m in sorted(months):
        gs = months[m]
        e = [g["engine"] for g in gs if g.get("engine")]
        trend.append({
            "month": m, **wdl(gs),
            "accuracy": round(mean(x["accuracy"] for x in e if x["accuracy"] is not None), 1) if e else None,
            "blunders_pg": round(mean(x["blunders"] for x in e), 2) if e else None,
        })
    agg["trend"] = trend

    # rating history: last rating of each day per time class
    hist = defaultdict(dict)
    for g in games:
        if g["rated"] and g["my_rating"]:
            hist[g["time_class"]][g["date"]] = g["my_rating"]
    agg["rating_history"] = {tc: [[d, r] for d, r in sorted(v.items())] for tc, v in hist.items()}
    agg["current_rating"] = {tc: v[-1][1] for tc, v in agg["rating_history"].items() if v}
    agg["peak_rating"] = {tc: max(r for _, r in v) for tc, v in agg["rating_history"].items() if v}

    # engine summary
    if eng:
        es = [g["engine"] for g in eng]
        tags = Counter()
        phase_b = Counter()
        for e in es:
            tags.update(e["tags"])
            phase_b.update(e["phase_blunders"])
        agg["engine"] = {
            "analysed": len(eng),
            "accuracy": round(mean(e["accuracy"] for e in es if e["accuracy"] is not None), 1),
            "blunders_pg": round(mean(e["blunders"] for e in es), 2),
            "mistakes_pg": round(mean(e["mistakes"] for e in es), 2),
            "inaccuracies_pg": round(mean(e["inaccuracies"] for e in es), 2),
            "clean_games_pct": round(100 * sum(1 for e in es if e["blunders"] == 0) / len(es), 1),
            "tags": dict(tags.most_common()),
            "phase_blunders": {p: round(phase_b[p] / len(es), 2) for p in ("opening", "middlegame", "endgame")},
            "pressure_blunder_share": round(100 * sum(e["pressure_blunders"] for e in es) / max(1, sum(e["blunders"] for e in es)), 1),
            "threw_winning": sum(1 for g in eng if g["result"] != "win" and g["engine"]["max_wp"] >= 80),
            "had_winning": sum(1 for g in eng if g["engine"]["max_wp"] >= 80),
            "converted_winning": sum(1 for g in eng if g["result"] == "win" and g["engine"]["max_wp"] >= 80),
        }
        acc_by_res = defaultdict(list)
        for g in eng:
            if g["engine"]["accuracy"] is not None:
                acc_by_res[g["result"]].append(g["engine"]["accuracy"])
        agg["engine"]["accuracy_by_result"] = {k: round(mean(v), 1) for k, v in acc_by_res.items()}

    # clock
    live = [g for g in games if g["time_class"] != "daily"]
    losses = [g for g in live if g["result"] == "loss"]
    agg["clock"] = {
        "timeout_loss_pct": round(100 * sum(1 for g in losses if g["how"] == "timeout") / len(losses), 1) if losses else None,
        "timeout_win_pct": round(100 * sum(1 for g in live if g["result"] == "win" and g["how"] == "timeout") / max(1, sum(1 for g in live if g["result"] == "win")), 1),
        "avg_clock_left_pct_losses": round(mean(100 * g["end_clock"] / g["base"] for g in losses if g["end_clock"] is not None and g["base"]), 1) if losses else None,
        "avg_clock_left_pct_wins": round(mean([100 * g["end_clock"] / g["base"] for g in live if g["result"] == "win" and g["end_clock"] is not None and g["base"]] or [0]), 1),
    }

    # recent form: last 50 games (or last third) vs everything before
    n = len(games)
    k = min(50, max(10, n // 3))
    recent, before = games[-k:], games[:-k]
    def summ(gs):
        e = [g["engine"] for g in gs if g.get("engine")]
        return {**wdl(gs),
                "accuracy": round(mean(x["accuracy"] for x in e if x["accuracy"] is not None), 1) if e else None,
                "blunders_pg": round(mean(x["blunders"] for x in e), 2) if e else None,
                "timeout_losses": sum(1 for g in gs if g["result"] == "loss" and g["how"] == "timeout"),
                "hung_pieces_pg": round(mean(x["tags"].get("hung_piece", 0) for x in e), 2) if e else None}
    agg["recent"] = {"window": k, "recent": summ(recent), "before": summ(before) if before else None}
    return agg


# ---------------------------------------------------------------- insights

def insights(agg, games, min_sample):
    out = []
    t = agg["totals"]
    if not t["n"]:
        return out
    base_score = t["score"]

    def add(key, title, detail, action, impact, tone="fix"):
        out.append({"id": key, "title": title, "detail": detail, "action": action, "impact": round(impact, 1), "tone": tone})

    e = agg.get("engine")
    if e:
        tags = e["tags"]
        total_blunders = sum(tags.values()) or 1
        hung = tags.get("hung_piece", 0)
        if hung / total_blunders >= 0.2:
            add("hung", "You're leaving pieces hanging",
                f"{hung} of your {total_blunders} blunders ({round(100*hung/total_blunders)}%) let the opponent simply take a piece next move.",
                "Before every move, ask: 'what does my opponent capture or check after this?' Do a 2-second scan of every piece you just moved away from or left undefended. Daily tactics puzzles on 'hanging pieces' build the reflex.",
                30 * hung / total_blunders + 10 * min(e["blunders_pg"], 3))
        if tags.get("allowed_mate", 0) >= 3:
            add("mate", "Watch your king: you're walking into mates",
                f"{tags['allowed_mate']} blunders allowed a forced checkmate.",
                "Check for checks first: before moving, list every check your opponent has. Keep a pawn shield (don't push the pawns in front of your castled king) and make 'luft' (h3/h6) once the back rank is a risk.",
                8 + 60 * tags["allowed_mate"] / total_blunders)
        if tags.get("missed_capture", 0) + tags.get("missed_mate", 0) >= 4:
            m = tags.get("missed_capture", 0) + tags.get("missed_mate", 0)
            add("missed", "Free material and mates are slipping past you",
                f"{m} times the best move was a capture or mate you didn't play.",
                "On each move, look at every capture and check you have before thinking about plans ('checks, captures, threats'). Opponent blunders at this level are frequent: punish them.",
                6 + 60 * m / total_blunders)
        if e["had_winning"] >= 5:
            thrown = e["threw_winning"]
            rate = 100 * thrown / e["had_winning"]
            if rate >= 25:
                add("convert", "You're failing to convert winning positions",
                    f"You reached a clearly winning position (80%+ win chance) in {e['had_winning']} games but didn't win {thrown} of them ({round(rate)}%).",
                    "When ahead, simplify: trade pieces (not pawns), remove your opponent's counterplay, and stop looking for brilliancies. Practise winning K+Q vs K and K+R vs K until automatic.",
                    rate * 0.6)
        pb = e["phase_blunders"]
        worst_phase = max(pb, key=pb.get)
        if pb[worst_phase] > 0:
            tips = {
                "opening": "Stick to 1–2 openings per colour and learn the first 6–8 moves and the main ideas. Develop knights and bishops, castle early, don't move the same piece twice or grab pawns with your queen.",
                "middlegame": "Most of your damage happens in the middlegame. Slow down when the position gets sharp: after your opponent's move ask what it threatens before making your plan.",
                "endgame": "Your endgames leak points. Learn the basics: king activity, opposition, passed pawns, and rook-behind-the-passed-pawn. 10 minutes of endgame drills a few times a week pays off quickly.",
            }
            add(f"phase_{worst_phase}", f"Most blunders happen in the {worst_phase}",
                f"Blunders per game: opening {pb['opening']}, middlegame {pb['middlegame']}, endgame {pb['endgame']}.",
                tips[worst_phase], 5 + 10 * pb[worst_phase])
        if e["pressure_blunder_share"] >= 30:
            add("pressure", "Time pressure is causing your blunders",
                f"{e['pressure_blunder_share']}% of your blunders were made with less than 10% of your clock left.",
                "Spend less time in the opening and on obvious moves so you have time when it matters. If this persists, try a time control with increment (e.g. 10+5 or 15+10).",
                e["pressure_blunder_share"] * 0.3)

    c = agg["clock"]
    if c["timeout_loss_pct"] is not None and c["timeout_loss_pct"] >= 20:
        add("timeouts", "You lose too many games on time",
            f"{c['timeout_loss_pct']}% of your live losses are on time.",
            "Set a budget: aim to have at least half your clock left after move 15. Pre-move obvious recaptures and play forcing, simple moves when under 30 seconds.",
            c["timeout_loss_pct"] * 0.5)

    # openings
    fam = [r for r in agg["by_opening"] if r["n"] >= min_sample]
    if fam:
        worst = min(fam, key=lambda r: r["score"])
        best = max(fam, key=lambda r: r["score"])
        if worst["score"] < base_score - 10:
            name, col = worst["key"].split(" · ")
            add("opening_worst", f"Your weakest opening: {name} as {col}",
                f"You score {worst['score']}% in {worst['n']} games, versus {base_score}% overall.",
                f"Look up the main line and the most common traps of the {name}, or switch to a simpler system as {col}. Review your last few losses in it to see where it goes wrong.",
                (base_score - worst["score"]) * min(1, worst["n"] / 30) * 0.8)
        if best["score"] > base_score + 8:
            name, col = best["key"].split(" · ")
            add("opening_best", f"Strong record: {name} as {col}",
                f"You score {best['score']}% in {best['n']} games, well above your {base_score}% average.",
                "Whatever you do against this works. Note what your plans are in these games and reuse them; learn one level deeper so it stays an edge as your rating rises.",
                (best["score"] - base_score) * 0.3, tone="keep")

    # colour gap
    cols = {r["key"]: r for r in agg["by_color"]}
    if "white" in cols and "black" in cols and min(cols["white"]["n"], cols["black"]["n"]) >= min_sample:
        gap = cols["white"]["score"] - cols["black"]["score"]
        if abs(gap) >= 10:
            weak = "black" if gap > 0 else "white"
            add("colour", f"Big gap between colours: weaker as {weak}",
                f"White {cols['white']['score']}% vs black {cols['black']['score']}%.",
                f"Your {weak} repertoire needs attention. Pick one reply to 1.e4 and one to 1.d4 as black (or one solid first move as white) and learn it properly." if weak == "black"
                else "Pick one opening as white and learn its first 8 moves and typical plans.",
                abs(gap) * 0.5)

    # tilt
    prev = {r["key"]: r for r in agg["by_prev_result"]}
    if "After a loss" in prev and "After a win" in prev and min(prev["After a loss"]["n"], prev["After a win"]["n"]) >= min_sample:
        gap = prev["After a win"]["score"] - prev["After a loss"]["score"]
        if gap >= 8:
            two = [g for g in games if g.get("prev_prev_loss")]
            extra = f" After two losses in a row you score {wdl(two)['score']}% ({len(two)} games)." if len(two) >= 5 else ""
            add("tilt", "You tilt after losses",
                f"You score {prev['After a loss']['score']}% straight after a loss, vs {prev['After a win']['score']}% after a win.{extra}",
                "Make a stop rule: after two losses in a row, take a 15-minute break or stop for the day. Never hit 'rematch' straight after a painful loss.",
                gap * 0.6)
    sess = {r["key"]: r for r in agg["by_session_idx"]}
    late = [sess[k] for k in ("4th", "5th+") if k in sess]
    if "1st" in sess and late and sum(r["n"] for r in late) >= min_sample:
        late_n = sum(r["n"] for r in late)
        late_score = sum(r["score"] * r["n"] for r in late) / late_n
        if sess["1st"]["score"] - late_score >= 8:
            add("session", "Long sessions cost you points",
                f"You score {sess['1st']['score']}% in your first game of a session but {round(late_score,1)}% from game 4 onwards ({late_n} games).",
                "Cap sessions at 3 games, or take a proper break between batches.",
                (sess["1st"]["score"] - late_score) * 0.5)

    # time of day
    hrs = [r for r in agg["by_hour"] if r["n"] >= min_sample]
    if len(hrs) >= 2:
        worst = min(hrs, key=lambda r: r["score"])
        best = max(hrs, key=lambda r: r["score"])
        if best["score"] - worst["score"] >= 12:
            add("hour", f"You play worst in the {worst['key'].split(' ')[0].lower()}",
                f"{worst['key']}: {worst['score']}% ({worst['n']} games) vs {best['key']}: {best['score']}% ({best['n']} games).",
                f"Save rated games for the {best['key'].split(' ')[0].lower()}; play puzzles or unrated games at other times.",
                (best["score"] - worst["score"]) * 0.35)

    # time control
    tcs = [r for r in agg["by_time_class"] if r["n"] >= min_sample]
    if len(tcs) >= 2:
        accs = [r for r in tcs if r.get("accuracy")]
        if len(accs) >= 2:
            best = max(accs, key=lambda r: r["accuracy"])
            worst = min(accs, key=lambda r: r["accuracy"])
            if best["accuracy"] - worst["accuracy"] >= 4:
                add("tc", f"You play much better in {best['key']} than {worst['key']}",
                    f"Accuracy {best['accuracy']}% in {best['key']} vs {worst['accuracy']}% in {worst['key']}.",
                    f"Faster games reinforce bad habits. To improve, play more {best['key']}, review the games, and treat {worst['key']} as practice rather than the main event." if best["key"] in ("rapid", "daily") else
                    f"Your {worst['key']} games are less accurate. Slow down there or play it less.",
                    (best["accuracy"] - worst["accuracy"]) * 0.8)

    # recent form
    rec = agg["recent"]
    if rec["before"] and rec["recent"].get("blunders_pg") is not None and rec["before"].get("blunders_pg") is not None:
        r, b = rec["recent"], rec["before"]
        if b["blunders_pg"] - r["blunders_pg"] >= 0.2:
            add("trend_good", "Blunders are going down",
                f"Last {rec['window']} games: {r['blunders_pg']} blunders/game, down from {b['blunders_pg']}.",
                "Whatever you've changed is working. Keep the blunder-check habit.", 3, tone="keep")
        elif r["blunders_pg"] - b["blunders_pg"] >= 0.2:
            add("trend_bad", "Blunders have crept up recently",
                f"Last {rec['window']} games: {r['blunders_pg']} blunders/game, up from {b['blunders_pg']}.",
                "Slow down for a week: play longer time controls and do 10 minutes of puzzles before playing.",
                8 + 10 * (r["blunders_pg"] - b["blunders_pg"]))

    out.sort(key=lambda x: (x["tone"] == "keep", -x["impact"]))
    return out


def training_queue(games, n=12):
    recent = sorted([g for g in games if g.get("_puzzles")], key=lambda g: -g["end_ts"])
    q = []
    for g in recent:
        for p in g["_puzzles"]:
            if p["best"] and p["drop"] >= 30:
                q.append({**p, "url": g["url"], "date": g["date"], "color": g["color"], "opponent": g["opponent"],
                          "opening": g["opening"], "time_class": g["time_class"], "result": g["result"]})
                break
        if len(q) >= n:
            break
    return q


def public_game(g):
    keep = {k: v for k, v in g.items() if not k.startswith("_") and k not in ("start", "end_ts", "session_idx", "prev_prev_loss")}
    if g.get("engine"):
        e = g["engine"]
        keep["engine"] = {k: e[k] for k in ("accuracy", "blunders", "mistakes", "inaccuracies", "first_blunder_move", "tags")}
    return keep


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-engine", action="store_true")
    ap.add_argument("--max-games", type=int)
    ap.add_argument("--depth", type=int)
    args = ap.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text())
    user = cfg["username"]
    tz = ZoneInfo(cfg.get("timezone", "UTC"))
    print(f"fetching games for {user}...")
    raw = fetch_games(user, cfg.get("since"), cfg.get("until"))
    games = [g for g in (parse_game(r, user, tz) for r in raw) if g]
    if cfg.get("until"):
        games = [g for g in games if g["date"] <= cfg["until"]]
    if cfg.get("since"):
        games = [g for g in games if g["date"] >= cfg["since"]]
    print(f"parsed {len(games)} standard chess games")

    cache = load_cache()
    if not args.no_engine:
        run_engine(games, cache, cfg, args)
        save_cache(cache)

    for g in games:
        if g["id"] in cache:
            enrich_with_engine(g, cache[g["id"]])
        g["category"] = categorise(g)
    mark_sessions(games, cfg.get("session_gap_minutes", 45))
    pre_game_ratings(games)

    min_sample = cfg.get("min_sample", 8)
    views = {"all": games}
    for tc in sorted({g["time_class"] for g in games}):
        if sum(1 for g in games if g["time_class"] == tc) >= min_sample:
            views[tc] = [g for g in games if g["time_class"] == tc]

    summary = {
        "username": user,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        "range": {"first": min(g["date"] for g in games), "last": max(g["date"] for g in games)} if games else None,
        "config": {k: cfg.get(k) for k in ("since", "until")},
        "views": {},
    }
    for name, gs in views.items():
        agg = aggregate(gs)
        summary["views"][name] = {"agg": agg, "insights": insights(agg, gs, min_sample), "training": training_queue(gs)}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, separators=(",", ":")))
    pub = [public_game(g) for g in sorted(games, key=lambda g: -g["end_ts"])]
    (OUT_DIR / "games.json").write_text(json.dumps(pub, separators=(",", ":")))
    an = sum(1 for g in games if g.get("engine"))
    print(f"wrote {OUT_DIR}/summary.json and games.json ({len(games)} games, {an} engine-analysed)")


if __name__ == "__main__":
    main()
