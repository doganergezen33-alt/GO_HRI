"""
Go HRI study - start one participant session.

    python3 main.py --participant P01 --condition reactive --order A
    python3 main.py --participant P02 --condition neutral  --order B
    python3 main.py --participant TEST --condition reactive --order A --robot print

Before the first session, create the engine cache once:
    python3 precompute.py
"""

import argparse
import os
import re
import sys

# pygame prints a banner on stdout when it is imported; keep stdout clean.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import config
from evaluation_cache import CacheError, EvaluationCache, file_sha256, position_key
from go_rules import to_gtp
from robot_interface import create_robot, info
from session_logger import SessionLogger
from sgf_parser import Problem, SGFError, list_sgf_files


def parse_args():
    parser = argparse.ArgumentParser(description="Go HRI study session (reactive vs neutral robot).")
    parser.add_argument("--participant", required=True, help="Participant ID, e.g. P07 (no names)")
    parser.add_argument("--condition", required=True, choices=["reactive", "neutral"])
    parser.add_argument("--order", required=True, choices=["A", "B"], help="Position order")
    parser.add_argument("--robot", default=config.ROBOT_BACKEND, choices=["ros2", "print"],
                        help="ros2 = publish on ROS 2 topics, print = terminal only (testing)")
    parser.add_argument("--no-practice", action="store_true", help="Skip the practice positions")
    parser.add_argument("--sgf-dir", default=config.SGF_DIR)
    parser.add_argument("--practice-dir", default=config.PRACTICE_DIR)
    parser.add_argument("--cache", default=config.CACHE_FILE)
    return parser.parse_args()


def main_order(files, order):
    names = [os.path.basename(p) for p in files]
    by_name = dict(zip(names, files))
    custom = config.ORDER_A if order == "A" else config.ORDER_B
    if custom is None:
        chosen = sorted(names) if order == "A" else sorted(names, reverse=True)
    else:
        unknown = [n for n in custom if n not in by_name]
        if unknown:
            raise SystemExit(f"[ERROR] ORDER_{order} in config.py lists unknown files: {unknown}")
        chosen = list(custom)
    return [by_name[n] for n in chosen]


def load_trials(paths, phase, cache):
    trials = []
    for path in paths:
        key = position_key(path, practice=(phase == "practice"))
        try:
            problem = Problem(path)
        except (SGFError, ValueError, OSError) as e:
            raise SystemExit(f"[ERROR] Could not load {path}: {e}")
        board = problem.create_board()
        legal = [to_gtp(x, y, problem.size) for y in range(problem.size) for x in range(problem.size)
                 if board.is_legal(x, y, problem.to_move)]
        cache.check_position(key, path, legal)
        trials.append({"path": path, "key": key, "phase": phase, "problem": problem})
    return trials


def main():
    args = parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.participant):
        print("[ERROR] Use only letters, digits, '-' and '_' in the participant ID.", file=sys.stderr)
        return 1

    try:
        cache = EvaluationCache(args.cache)
        main_files = list_sgf_files(args.sgf_dir)
        if not main_files:
            raise SystemExit(f"[ERROR] No .sgf files in {args.sgf_dir}")
        practice_files = [] if args.no_practice else list_sgf_files(args.practice_dir)
        trials = load_trials(practice_files, "practice", cache) + \
                 load_trials(main_order(main_files, args.order), "main", cache)
    except CacheError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1

    main_count = sum(1 for t in trials if t["phase"] == "main")
    if main_count != config.EXPECTED_MAIN_TRIALS:
        info(f"Note: the protocol expects {config.EXPECTED_MAIN_TRIALS} main positions, found {main_count}.")

    try:
        robot = create_robot(args.robot)
    except RuntimeError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1

    header = {
        "participant_id": args.participant,
        "condition": args.condition,
        "order": args.order,
        "robot_backend": robot.name,
        "practice_positions": [t["key"] for t in trials if t["phase"] == "practice"],
        "main_positions": [t["key"] for t in trials if t["phase"] == "main"],
        "sgf_sha256": {t["key"]: file_sha256(t["path"]) for t in trials},
        "engine": cache.engine,
        "cache_file": os.path.basename(args.cache),
        "cache_sha256": file_sha256(args.cache),
        "thresholds": {"strong_max_score_loss": config.STRONG_MAX_SCORE_LOSS,
                       "weak_min_score_loss": config.WEAK_MIN_SCORE_LOSS},
        "timing_ms": {"feedback_window": config.FEEDBACK_WINDOW_MS,
                      "inter_trial": config.INTER_TRIAL_MS},
        "quality_labels": config.QUALITY_LABELS,
    }
    logger = SessionLogger(config.LOG_DIR, args.participant, header)
    info(f"Participant {args.participant}, condition {args.condition}, order {args.order}, "
         f"{len(trials) - main_count} practice + {main_count} main positions.")
    info(f"Logs: {logger.session_path}")

    status = "terminated"
    try:
        from app import StudyApp          # imports pygame
        status = StudyApp(trials, cache, robot, logger, args.condition).run()
    finally:
        logger.close(status)
        robot.close()
        info(f"Session {status}. Logs saved in {config.LOG_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
