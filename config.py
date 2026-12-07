"""
Configuration of the Go HRI study application.

Everything that defines the experiment protocol is in this file. Freeze it
(together with cache/evaluations.json and the SGF files) before the main
study, as required by the project proposal.
"""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KATAGO_DIR = os.path.join(BASE_DIR, "katago")

# ---------------------------------------------------------------------------
# Positions
# ---------------------------------------------------------------------------
# Main trials: every *.sgf file directly inside SGF_DIR.
SGF_DIR = os.path.join(BASE_DIR, "sgf")
# Practice trials (familiarization, excluded from analysis): *.sgf in this folder.
PRACTICE_DIR = os.path.join(SGF_DIR, "practice")

# Two prespecified position orders (counterbalancing).
# None = automatic: order A is alphabetical, order B is the reverse of A.
# To use fixed custom orders, list the SGF file names, e.g.
#   ORDER_A = ["problem_01.sgf", "problem_02.sgf", ...]
ORDER_A = None
ORDER_B = None
EXPECTED_MAIN_TRIALS = 12

# ---------------------------------------------------------------------------
# KataGo (used only offline by precompute.py)
# ---------------------------------------------------------------------------
KATAGO_PATH = os.path.join(KATAGO_DIR, "katago.exe" if os.name == "nt" else "katago")
KATAGO_MODEL = os.path.join(KATAGO_DIR, "model.bin.gz")
KATAGO_CONFIG = os.path.join(KATAGO_DIR, "analysis.cfg")
PRECOMPUTE_VISITS = 500          # search budget per evaluated position
RULES = "japanese"
KOMI = 6.5

# Cached engine results used during the sessions.
CACHE_FILE = os.path.join(BASE_DIR, "cache", "evaluations.json")

# ---------------------------------------------------------------------------
# Move classification (score loss relative to the engine's preferred move,
# from the player's perspective, in points). Calibrate, then freeze.
# ---------------------------------------------------------------------------
STRONG_MAX_SCORE_LOSS = 1.0      # loss <= this           -> STRONG
WEAK_MIN_SCORE_LOSS = 3.0        # loss >= this           -> WEAK
                                 # everything in between  -> INTERMEDIATE

# ---------------------------------------------------------------------------
# Timing (milliseconds)
# ---------------------------------------------------------------------------
FEEDBACK_WINDOW_MS = 2000        # label + robot gesture, including return to neutral
INTER_TRIAL_MS = 1000            # empty pause before the next position appears

# ---------------------------------------------------------------------------
# Robot connection
# ---------------------------------------------------------------------------
# "ros2":  publish on ROS 2 topics (needs a sourced ROS 2 installation)
# "print": print the commands on the terminal (development without ROS)
ROBOT_BACKEND = "ros2"
ROS_FEEDBACK_TOPIC = "/go_hri/feedback"
ROS_EVENT_TOPIC = "/go_hri/robot_event"
# Log a warning if the robot does not report "started" within this time.
ROBOT_START_TIMEOUT_MS = 500

# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------
LOG_DIR = os.path.join(BASE_DIR, "logs")

# ---------------------------------------------------------------------------
# Participant-facing text. The study materials are administered in Turkish
# (project proposal, section 5.6); the label is identical in both groups.
# ---------------------------------------------------------------------------
QUALITY_LABELS = {
    "STRONG": "Güçlü hamle",
    "INTERMEDIATE": "Orta hamle",
    "WEAK": "Zayıf hamle",
}
UI_TEXT = {
    "title": "Go Alıştırması",
    "start": "Hazır olduğunuzda başlamak için BOŞLUK tuşuna basın.",
    "practice_heading": "Alıştırma",
    "main_heading": "Pozisyon",
    "practice_done": "Alıştırma bitti. Asıl bölüme başlamak için BOŞLUK tuşuna basın.",
    "to_play_black": "Sıra sizde: Siyah",
    "to_play_white": "Sıra sizde: Beyaz",
    "instruction": "Tahtada bir noktaya tıklayarak hamlenizi seçin.",
    "illegal": "Bu hamle kurallara uygun değil. Başka bir nokta seçin.",
    "finished": "Teşekkürler! Bu bölüm tamamlandı. Lütfen deney sorumlusuna haber verin.",
}

# ---------------------------------------------------------------------------
# Window
# ---------------------------------------------------------------------------
WINDOW_WIDTH = 1100
WINDOW_HEIGHT = 780
FPS = 60
