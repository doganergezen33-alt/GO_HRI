"""
Timestamped experiment logs.

Every session writes three files to logs/ (prefix = participant ID + start time):
  *_session.json  protocol snapshot: participant, condition, order, positions,
                  engine information, thresholds, timing, final status
  *_events.jsonl  every event with wall-clock and monotonic time stamps
  *_trials.csv    one row per trial (practice rows have phase = practice)
"""

import csv
import datetime
import json
import os
import time

TRIAL_FIELDS = [
    "participant_id", "condition", "order", "phase", "trial_index", "position_id",
    "to_play", "selected_move", "score_loss", "category", "command",
    "shown_time", "move_time", "decision_time_s", "feedback_time",
    "robot_started_time", "robot_final_event", "robot_final_time",
    "robot_latency_ms", "illegal_attempts",
]


def now():
    return time.time()


class SessionLogger:
    def __init__(self, log_dir, participant_id, header):
        os.makedirs(log_dir, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        prefix = os.path.join(log_dir, f"{participant_id}_{stamp}")
        self.session_path = prefix + "_session.json"
        self.events_path = prefix + "_events.jsonl"
        self.trials_path = prefix + "_trials.csv"

        self.header = dict(header)
        self.header["session_start"] = datetime.datetime.now().isoformat(timespec="seconds")
        self.header["status"] = "running"
        self._write_session()

        self._events = open(self.events_path, "a", encoding="utf-8")
        self._trials_file = open(self.trials_path, "w", newline="", encoding="utf-8")
        self._trials = csv.DictWriter(self._trials_file, fieldnames=TRIAL_FIELDS)
        self._trials.writeheader()
        self._trials_file.flush()
        self.trial_count = {"practice": 0, "main": 0}
        self.robot_ok = {"practice": 0, "main": 0}

    def _write_session(self):
        with open(self.session_path, "w", encoding="utf-8") as f:
            json.dump(self.header, f, indent=1, ensure_ascii=False)

    def event(self, kind, **data):
        record = {"time": round(now(), 4), "monotonic": round(time.monotonic(), 4), "event": kind}
        record.update(data)
        self._events.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._events.flush()

    def trial(self, row):
        self._trials.writerow({k: row.get(k, "") for k in TRIAL_FIELDS})
        self._trials_file.flush()
        phase = row.get("phase", "main")
        self.trial_count[phase] = self.trial_count.get(phase, 0) + 1
        if row.get("robot_final_event") == "finished":
            self.robot_ok[phase] = self.robot_ok.get(phase, 0) + 1

    def close(self, status):
        self.header["status"] = status
        self.header["session_end"] = datetime.datetime.now().isoformat(timespec="seconds")
        self.header["completed_trials"] = dict(self.trial_count)
        self.header["robot_feedback_confirmed"] = dict(self.robot_ok)
        self._write_session()
        self.event("session_end", status=status)
        self._events.close()
        self._trials_file.close()
