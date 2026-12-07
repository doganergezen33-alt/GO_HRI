"""
Offline KataGo analysis of all study positions.

    python3 precompute.py
    python3 precompute.py --visits 1000

For every position (practice and main) this script asks KataGo for the
engine's preferred move and evaluates the position after every legal move.
The score loss of each move is written to cache/evaluations.json together
with the engine version, model checksum, search budget, rules and komi.

Run it again whenever an SGF file, the model or the search budget changes,
then freeze the resulting file before the main study.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import config
from evaluation_cache import classify, file_sha256, position_key, STRONG, INTERMEDIATE, WEAK
from go_rules import COLOR_LETTERS, to_gtp
from katago_engine import KataGoEngine, KataGoError, find_katago, find_model
from sgf_parser import Problem, list_sgf_files


def katago_version(katago_path):
    try:
        out = subprocess.run([katago_path, "version"], capture_output=True,
                             text=True, timeout=60).stdout
        for line in out.splitlines():
            if line.startswith("KataGo"):
                return line.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def analyse_position(engine, problem, visits):
    size = problem.size
    initial = [[COLOR_LETTERS[c], to_gtp(x, y, size)] for x, y, c in problem.initial_stones]
    player = COLOR_LETTERS[problem.to_move]
    sign = 1.0 if player == "B" else -1.0

    board = problem.create_board()
    legal = [to_gtp(x, y, size) for y in range(size) for x in range(size)
             if board.is_legal(x, y, problem.to_move)]

    def run(moves):
        return engine.analyze(size, initial, moves, player, rules=config.RULES,
                              komi=config.KOMI, max_visits=visits)

    with ThreadPoolExecutor(max_workers=16) as pool:
        root_future = pool.submit(run, [])
        child_futures = {m: pool.submit(run, [[player, m]]) for m in legal}
        root = root_future.result()
        children = {m: f.result() for m, f in child_futures.items()}

    infos = sorted(root.get("moveInfos", []), key=lambda m: m.get("order", 0))
    best = infos[0]["move"] if infos else legal[0]
    if best not in children:            # e.g. the engine prefers to pass
        children[best] = run([[player, best]])

    def player_score(analysis):
        return sign * analysis["rootInfo"]["scoreLead"]

    reference = player_score(children[best])
    moves = {}
    for m, analysis in children.items():
        if m == "pass" and m not in legal:
            continue
        loss = max(0.0, reference - player_score(analysis))
        moves[m] = {"score_loss": round(loss, 3),
                    "score_lead_black": round(analysis["rootInfo"]["scoreLead"], 3)}

    return {
        "board_size": size,
        "to_play": player,
        "best_move": best,
        "root_score_lead_black": round(root["rootInfo"]["scoreLead"], 3),
        "root_winrate_black": round(root["rootInfo"]["winrate"], 4),
        "engine_top_moves": [m["move"] for m in infos[:5]],
        "moves": moves,
    }


def main():
    parser = argparse.ArgumentParser(description="Precompute KataGo evaluations for all study positions.")
    parser.add_argument("--katago", default=config.KATAGO_PATH)
    parser.add_argument("--model", default=config.KATAGO_MODEL)
    parser.add_argument("--config", default=config.KATAGO_CONFIG)
    parser.add_argument("--sgf-dir", default=config.SGF_DIR)
    parser.add_argument("--practice-dir", default=config.PRACTICE_DIR)
    parser.add_argument("--visits", type=int, default=config.PRECOMPUTE_VISITS)
    parser.add_argument("--output", default=config.CACHE_FILE)
    args = parser.parse_args()

    katago_path = find_katago(args.katago, config.KATAGO_DIR)
    model_path = find_model(args.model, config.KATAGO_DIR)
    if not katago_path or not model_path:
        print("[ERROR] KataGo executable or model not found. See README.md.", file=sys.stderr)
        return 1

    files = [(p, True) for p in list_sgf_files(args.practice_dir)] + \
            [(p, False) for p in list_sgf_files(args.sgf_dir)]
    if not files:
        print(f"[ERROR] No SGF files found in {args.sgf_dir}", file=sys.stderr)
        return 1

    print(f"Model: {model_path} (computing checksum...)", file=sys.stderr)
    engine_info = {
        "katago_version": katago_version(katago_path),
        "model_file": os.path.basename(model_path),
        "model_sha256": file_sha256(model_path),
        "config_file": os.path.basename(args.config),
        "config_sha256": file_sha256(args.config),
        "visits": args.visits,
        "rules": config.RULES,
        "komi": config.KOMI,
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    print(f"Engine: {engine_info['katago_version']}, {args.visits} visits, "
          f"{config.RULES} rules, komi {config.KOMI}", file=sys.stderr)

    try:
        engine = KataGoEngine(katago_path, model_path, args.config)
    except KataGoError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1

    positions = {}
    try:
        engine.wait_until_ready()
        for path, practice in files:
            key = position_key(path, practice)
            problem = Problem(path)
            start = time.time()
            entry = analyse_position(engine, problem, args.visits)
            entry["sgf_sha256"] = file_sha256(path)
            positions[key] = entry
            counts = {c: 0 for c in (STRONG, INTERMEDIATE, WEAK)}
            for info in entry["moves"].values():
                counts[classify(info["score_loss"])] += 1
            print(f"{key:28s} {entry['to_play']} to play  best {entry['best_move']:4s}  "
                  f"strong {counts[STRONG]:2d}  intermediate {counts[INTERMEDIATE]:2d}  "
                  f"weak {counts[WEAK]:2d}  ({time.time() - start:.0f} s)", file=sys.stderr)
    except KataGoError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1
    finally:
        engine.close()

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump({"engine": engine_info,
                   "thresholds_at_creation": {"strong_max_score_loss": config.STRONG_MAX_SCORE_LOSS,
                                              "weak_min_score_loss": config.WEAK_MIN_SCORE_LOSS},
                   "positions": positions}, f, indent=1)
    print(f"Saved {len(positions)} positions to {args.output}", file=sys.stderr)
    print("Check the strong/intermediate/weak counts above: replace ambiguous positions "
          "and calibrate the thresholds in config.py, then freeze the cache.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
