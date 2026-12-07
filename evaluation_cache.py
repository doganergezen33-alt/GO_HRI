"""
Cached KataGo evaluations and move classification.

precompute.py analyses every legal move of every position once, offline,
and stores the score loss of each move in cache/evaluations.json. During a
session the application only looks moves up in this file, so every
participant gets exactly the same classification and the same timing.

Score loss = score of the engine's preferred move - score of the played
move, both from the player's perspective, in points (never negative).
"""

import hashlib
import json
import os

import config

STRONG = "STRONG"
INTERMEDIATE = "INTERMEDIATE"
WEAK = "WEAK"


class CacheError(Exception):
    pass


def file_sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def classify(score_loss):
    """Score loss (points) -> STRONG / INTERMEDIATE / WEAK."""
    if score_loss <= config.STRONG_MAX_SCORE_LOSS:
        return STRONG
    if score_loss >= config.WEAK_MIN_SCORE_LOSS:
        return WEAK
    return INTERMEDIATE


def position_key(path, practice=False):
    """Key of a position in the cache, e.g. 'problem_03.sgf' or
    'practice/practice_01.sgf'."""
    name = os.path.basename(path)
    return f"practice/{name}" if practice else name


class EvaluationCache:
    def __init__(self, path):
        self.path = path
        try:
            with open(path, "r", encoding="utf-8") as f:
                self.data = json.load(f)
        except FileNotFoundError:
            raise CacheError(f"Cache file not found: {path}\n"
                             f"Run 'python3 precompute.py' first.")
        except json.JSONDecodeError as e:
            raise CacheError(f"Cache file is damaged: {path} ({e})")
        self.engine = self.data.get("engine", {})
        self.positions = self.data.get("positions", {})

    def check_position(self, key, sgf_path, legal_moves):
        """Make sure the cache matches the SGF file and covers every legal
        move. Raises CacheError otherwise."""
        entry = self.positions.get(key)
        if entry is None:
            raise CacheError(f"{key} is not in the cache. Run precompute.py again.")
        if entry.get("sgf_sha256") != file_sha256(sgf_path):
            raise CacheError(f"{key} has changed since the cache was made. "
                             f"Run precompute.py again.")
        missing = [m for m in legal_moves if m not in entry["moves"]]
        if missing:
            raise CacheError(f"{key}: no cached evaluation for {', '.join(missing[:5])}"
                             f"{' ...' if len(missing) > 5 else ''}. Run precompute.py again.")

    def lookup(self, key, move):
        """Return (score_loss, category) for a move, e.g. 'E4'."""
        info = self.positions[key]["moves"][move]
        loss = float(info["score_loss"])
        return loss, classify(loss)

    def best_move(self, key):
        return self.positions[key].get("best_move")
