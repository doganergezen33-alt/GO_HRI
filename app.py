"""
Pygame study application: one decision per position, cached KataGo
classification, a two-second feedback window and the robot command.

Trial flow (proposal, section 5.4):
  position shown -> participant selects one legal move -> the move-quality
  label appears and the robot command is sent at the same moment ->
  2 s feedback window -> short pause -> next position.
Practice trials come first and always use the NEUTRAL robot command.
"""

import os
import time

# Keep stdout free for robot commands (pygame prints a banner otherwise).
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame
import pygame.gfxdraw

import config
from evaluation_cache import STRONG, INTERMEDIATE, WEAK
from go_rules import BLACK, EMPTY, GTP_COLUMNS, to_gtp
from robot_interface import info

# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------
BACKGROUND = (38, 42, 48)
PANEL = (50, 55, 63)
WOOD = (220, 179, 92)
WOOD_EDGE = (176, 136, 60)
LINE = (40, 30, 15)
TEXT = (235, 235, 235)
TEXT_DIM = (165, 170, 180)
RED = (235, 95, 85)
LABEL_COLORS = {STRONG: (110, 200, 110), INTERMEDIATE: (240, 175, 60), WEAK: (235, 95, 85)}

ESC_CONFIRM_SECONDS = 2.0


class StudyApp:
    def __init__(self, trials, cache, robot, logger, condition):
        """trials: list of dicts with keys path, key, phase, problem."""
        self.trials = trials
        self.cache = cache
        self.robot = robot
        self.logger = logger
        self.condition = condition
        self.main_total = sum(1 for t in trials if t["phase"] == "main")
        self.practice_total = len(trials) - self.main_total

        pygame.init()
        pygame.display.set_caption(config.UI_TEXT["title"])
        self.screen = pygame.display.set_mode((config.WINDOW_WIDTH, config.WINDOW_HEIGHT))
        self.clock = pygame.time.Clock()
        family = "arial,helvetica,dejavusans,freesans"
        self.font_title = pygame.font.SysFont(family, 30, bold=True)
        self.font_label = pygame.font.SysFont(family, 40, bold=True)
        self.font = pygame.font.SysFont(family, 22)
        self.font_bold = pygame.font.SysFont(family, 24, bold=True)
        self.font_small = pygame.font.SysFont(family, 16)
        self.font_coord = pygame.font.SysFont(family, 16, bold=True)

        board_side = config.WINDOW_HEIGHT - 40
        self.board_rect = pygame.Rect(20, 20, board_side, board_side)
        panel_x = self.board_rect.right + 20
        self.panel_rect = pygame.Rect(panel_x, 20, config.WINDOW_WIDTH - panel_x - 20, board_side)

        self.state = "start"            # start, trial, feedback, pause, practice_done, finished
        self.index = -1
        self.board = None
        self.record = None              # data of the current trial
        self.label = None               # (text, category) while the feedback window is open
        self.message = ""
        self.deadline = 0.0
        self.next_id = 1
        self.esc_pressed_at = None
        self.status = "terminated"

    # ------------------------------------------------------------------
    # Trial flow
    # ------------------------------------------------------------------
    def current(self):
        return self.trials[self.index]

    def start_trial(self, index):
        self.index = index
        trial = self.current()
        problem = trial["problem"]
        self.board = problem.create_board()
        self.message = ""
        self.label = None
        self.state = "trial"
        phase_index = sum(1 for t in self.trials[:index + 1] if t["phase"] == trial["phase"])
        self.record = {
            "participant_id": self.logger.header["participant_id"],
            "condition": self.condition,
            "order": self.logger.header["order"],
            "phase": trial["phase"],
            "trial_index": phase_index,
            "position_id": trial["key"],
            "to_play": "B" if problem.to_move == BLACK else "W",
            "shown_time": round(time.time(), 4),
            "_shown_monotonic": time.monotonic(),
            "illegal_attempts": 0,
        }
        self.logger.event("trial_shown", phase=trial["phase"], trial_index=phase_index,
                          position_id=trial["key"])

    def on_board_click(self, x, y):
        problem = self.current()["problem"]
        color = problem.to_move
        coord = to_gtp(x, y, self.board.size)
        reason = self.board.illegal_reason(x, y, color)
        if reason:
            self.record["illegal_attempts"] += 1
            self.message = config.UI_TEXT["illegal"]
            self.logger.event("illegal_move", position_id=self.record["position_id"],
                              move=coord, reason=reason)
            return

        self.board.play(x, y, color)
        self.last_move = (x, y)
        move_monotonic = time.monotonic()
        score_loss, category = self.cache.lookup(self.record["position_id"], coord)
        reactive = self.condition == "reactive" and self.record["phase"] == "main"
        command = category if reactive else "NEUTRAL"

        payload = {
            "id": self.next_id,
            "command": command,
            "category": category,
            "condition": self.condition,
            "phase": self.record["phase"],
            "trial": self.record["position_id"],
            "move": coord,
            "stamp": round(time.time(), 4),
        }
        self.next_id += 1
        self.robot.send_feedback(payload)
        self.label = (config.QUALITY_LABELS[category], category)
        self.message = ""

        self.record.update({
            "selected_move": coord,
            "score_loss": round(score_loss, 3),
            "category": category,
            "command": command,
            "move_time": payload["stamp"],
            "decision_time_s": round(move_monotonic - self.record["_shown_monotonic"], 3),
            "feedback_time": payload["stamp"],
            "_command_id": payload["id"],
            "_warned_no_robot": False,
        })
        self.logger.event("move", position_id=self.record["position_id"], move=coord,
                          score_loss=round(score_loss, 3), category=category,
                          decision_time_s=self.record["decision_time_s"])
        self.logger.event("feedback_sent", **payload)
        info(f"{self.record['phase']} {self.record['trial_index']}: {coord} -> {category} "
             f"(loss {score_loss:.1f}), robot command {command}")

        self.state = "feedback"
        self.deadline = time.monotonic() + config.FEEDBACK_WINDOW_MS / 1000.0

    def end_feedback(self):
        self.label = None
        self.state = "pause"
        self.deadline = time.monotonic() + config.INTER_TRIAL_MS / 1000.0
        self.logger.event("feedback_window_end", position_id=self.record["position_id"])

    def finish_trial(self):
        self.drain_robot_events()
        row = {k: v for k, v in self.record.items() if not k.startswith("_")}
        self.logger.trial(row)
        self.record = None
        nxt = self.index + 1
        if nxt >= len(self.trials):
            self.state = "finished"
            self.status = "completed"
            self.logger.event("all_trials_completed")
            info("All trials completed.")
        elif self.trials[nxt]["phase"] == "main" and self.current()["phase"] == "practice":
            self.state = "practice_done"
            self.board = None
            self.logger.event("practice_completed")
        else:
            self.start_trial(nxt)

    # ------------------------------------------------------------------
    # Robot events
    # ------------------------------------------------------------------
    def drain_robot_events(self):
        while not self.robot.events.empty():
            data, received = self.robot.events.get()
            self.logger.event("robot_event", received=round(received, 4), data=data)
            if self.record is None or data.get("id") != self.record.get("_command_id"):
                continue
            kind = data.get("event")
            stamp = data.get("stamp", received)
            if kind == "started":
                self.record["robot_started_time"] = stamp
                self.record["robot_latency_ms"] = round((stamp - self.record["feedback_time"]) * 1000, 1)
            elif kind in ("finished", "interrupted", "rejected"):
                self.record["robot_final_event"] = kind
                self.record["robot_final_time"] = stamp

    def check_robot_timeout(self):
        if (self.robot.name != "ros2" or self.record is None or "_command_id" not in self.record
                or self.record.get("robot_started_time") or self.record.get("_warned_no_robot")):
            return
        if time.time() - self.record["feedback_time"] > config.ROBOT_START_TIMEOUT_MS / 1000.0:
            self.record["_warned_no_robot"] = True
            self.logger.event("robot_no_response", command_id=self.record["_command_id"])
            info(f"WARNING: the robot did not confirm command {self.record['_command_id']}.")

    # ------------------------------------------------------------------
    # Geometry
    # ------------------------------------------------------------------
    def grid_geometry(self):
        size = self.board.size
        margin = 42
        step = (self.board_rect.width - 2 * margin) / (size - 1)
        return self.board_rect.x + margin, self.board_rect.y + margin, step

    def point_to_pixel(self, x, y):
        ox, oy, step = self.grid_geometry()
        return round(ox + x * step), round(oy + y * step)

    def pixel_to_point(self, px, py):
        if self.board is None:
            return None
        ox, oy, step = self.grid_geometry()
        x, y = round((px - ox) / step), round((py - oy) / step)
        if not self.board.on_board(x, y):
            return None
        cx, cy = self.point_to_pixel(x, y)
        if (px - cx) ** 2 + (py - cy) ** 2 > (step * 0.5) ** 2:
            return None
        return x, y

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------
    def draw_stone(self, surface, cx, cy, radius, color, alpha=255):
        if alpha < 255:
            layer = pygame.Surface((radius * 2 + 4, radius * 2 + 4), pygame.SRCALPHA)
            self.draw_stone(layer, radius + 2, radius + 2, radius, color)
            layer.set_alpha(alpha)
            surface.blit(layer, (cx - radius - 2, cy - radius - 2))
            return
        if color == BLACK:
            pygame.gfxdraw.filled_circle(surface, cx + 2, cy + 2, radius, (60, 45, 20))
            pygame.gfxdraw.filled_circle(surface, cx, cy, radius, (25, 25, 28))
            pygame.gfxdraw.aacircle(surface, cx, cy, radius, (10, 10, 10))
            pygame.gfxdraw.filled_circle(surface, cx - radius // 3, cy - radius // 3,
                                         max(2, radius // 4), (75, 75, 80))
        else:
            pygame.gfxdraw.filled_circle(surface, cx + 2, cy + 2, radius, (150, 115, 55))
            pygame.gfxdraw.filled_circle(surface, cx, cy, radius, (242, 242, 238))
            pygame.gfxdraw.aacircle(surface, cx, cy, radius, (120, 120, 120))

    def draw_board(self):
        surface = self.screen
        pygame.draw.rect(surface, WOOD, self.board_rect, border_radius=6)
        pygame.draw.rect(surface, WOOD_EDGE, self.board_rect, width=3, border_radius=6)
        if self.board is None or self.state not in ("trial", "feedback"):
            return
        size = self.board.size
        ox, oy, step = self.grid_geometry()
        for i in range(size):
            width = 2 if i in (0, size - 1) else 1
            pygame.draw.line(surface, LINE, self.point_to_pixel(i, 0), self.point_to_pixel(i, size - 1), width)
            pygame.draw.line(surface, LINE, self.point_to_pixel(0, i), self.point_to_pixel(size - 1, i), width)
        for x, y in star_points(size):
            cx, cy = self.point_to_pixel(x, y)
            r = max(3, int(step * 0.08))
            pygame.gfxdraw.filled_circle(surface, cx, cy, r, LINE)
            pygame.gfxdraw.aacircle(surface, cx, cy, r, LINE)
        for i in range(size):
            letter = self.font_coord.render(GTP_COLUMNS[i], True, LINE)
            cx, _ = self.point_to_pixel(i, 0)
            surface.blit(letter, letter.get_rect(center=(cx, oy - 26)))
            surface.blit(letter, letter.get_rect(center=(cx, oy + (size - 1) * step + 26)))
            number = self.font_coord.render(str(size - i), True, LINE)
            _, cy = self.point_to_pixel(0, i)
            surface.blit(number, number.get_rect(center=(ox - 26, cy)))
            surface.blit(number, number.get_rect(center=(ox + (size - 1) * step + 26, cy)))

        radius = int(step * 0.47)
        for x, y, color in self.board.stones():
            cx, cy = self.point_to_pixel(x, y)
            self.draw_stone(surface, cx, cy, radius, color)

        if self.state == "feedback" and self.board.get(*self.last_move) != EMPTY:
            cx, cy = self.point_to_pixel(*self.last_move)
            marker = (230, 230, 230) if self.board.get(*self.last_move) == BLACK else (30, 30, 30)
            r = max(4, int(step * 0.18))
            pygame.gfxdraw.aacircle(surface, cx, cy, r, marker)
            pygame.gfxdraw.aacircle(surface, cx, cy, r - 1, marker)

        if self.state == "trial":
            point = self.pixel_to_point(*pygame.mouse.get_pos())
            to_move = self.current()["problem"].to_move
            if point is not None and self.board.is_legal(point[0], point[1], to_move):
                cx, cy = self.point_to_pixel(*point)
                self.draw_stone(surface, cx, cy, radius, to_move, alpha=110)

    def draw_panel(self):
        surface = self.screen
        pygame.draw.rect(surface, PANEL, self.panel_rect, border_radius=10)
        x = self.panel_rect.x + 20
        width = self.panel_rect.width - 40
        y = self.panel_rect.y + 20
        surface.blit(self.font_title.render(config.UI_TEXT["title"], True, TEXT), (x, y))
        y += 60
        text = config.UI_TEXT

        if self.state == "start":
            self.draw_wrapped(text["start"], x, y, width, self.font, TEXT)
            return
        if self.state == "practice_done":
            self.draw_wrapped(text["practice_done"], x, y, width, self.font, TEXT)
            return
        if self.state == "finished":
            self.draw_wrapped(text["finished"], x, y, width, self.font, TEXT)
            return
        if self.record is None:
            return

        phase = self.record["phase"]
        heading = text["practice_heading"] if phase == "practice" else text["main_heading"]
        total = self.practice_total if phase == "practice" else self.main_total
        surface.blit(self.font_bold.render(f"{heading} {self.record['trial_index']} / {total}",
                                           True, TEXT), (x, y))
        y += 44
        if self.state == "pause":
            return

        to_move = self.current()["problem"].to_move
        self.draw_stone(surface, x + 12, y + 13, 12, to_move)
        to_play = text["to_play_black"] if to_move == BLACK else text["to_play_white"]
        surface.blit(self.font.render(to_play, True, TEXT), (x + 34, y + 1))
        y += 42
        if self.state == "trial":
            y = self.draw_wrapped(text["instruction"], x, y, width, self.font_small, TEXT_DIM) + 16
            if self.message:
                self.draw_wrapped(self.message, x, y, width, self.font, RED)
        elif self.label is not None:
            label_text, category = self.label
            surface.blit(self.font_label.render(label_text, True, LABEL_COLORS[category]), (x, y + 20))

    def draw_wrapped(self, text, x, y, width, font, color):
        for paragraph in text.splitlines() or [""]:
            line = ""
            for word in paragraph.split():
                candidate = (line + " " + word).strip()
                if font.size(candidate)[0] <= width:
                    line = candidate
                else:
                    self.screen.blit(font.render(line, True, color), (x, y))
                    y += font.get_linesize()
                    line = word
            self.screen.blit(font.render(line, True, color), (x, y))
            y += font.get_linesize()
        return y

    def draw(self):
        self.screen.fill(BACKGROUND)
        self.draw_board()
        self.draw_panel()
        pygame.display.flip()

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def handle_event(self, event):
        if event.type == pygame.QUIT:
            self.logger.event("window_closed")
            return False
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                # Press Esc twice within 2 s to stop the session (participant's right to stop).
                if self.esc_pressed_at and time.monotonic() - self.esc_pressed_at < ESC_CONFIRM_SECONDS:
                    self.logger.event("session_stopped_by_experimenter")
                    return False
                self.esc_pressed_at = time.monotonic()
                info("Press Esc again within 2 seconds to stop the session.")
            elif event.key == pygame.K_SPACE:
                if self.state == "start":
                    self.logger.event("session_started")
                    self.start_trial(0)
                elif self.state == "practice_done":
                    self.start_trial(self.index + 1)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and self.state == "trial":
            point = self.pixel_to_point(*event.pos)
            if point is not None:
                self.on_board_click(*point)
        return True

    def update(self):
        self.drain_robot_events()
        self.check_robot_timeout()
        if self.state == "feedback" and time.monotonic() >= self.deadline:
            self.end_feedback()
        elif self.state == "pause" and time.monotonic() >= self.deadline:
            self.finish_trial()

    def run(self):
        running = True
        try:
            while running:
                for event in pygame.event.get():
                    if not self.handle_event(event):
                        running = False
                self.update()
                self.draw()
                self.clock.tick(config.FPS)
        finally:
            if self.record is not None and "selected_move" in self.record:
                self.finish_trial_row_only()
            pygame.quit()
        return self.status

    def finish_trial_row_only(self):
        """Save the current trial if the session stops during its feedback."""
        self.drain_robot_events()
        self.logger.trial({k: v for k, v in self.record.items() if not k.startswith("_")})
        self.record = None


def star_points(size):
    if size == 9:
        return [(2, 2), (6, 2), (2, 6), (6, 6), (4, 4)]
    if size == 13:
        coords = (3, 6, 9)
    elif size == 19:
        coords = (3, 9, 15)
    elif size >= 11:
        coords = (3, size // 2, size - 4)
    else:
        return []
    return [(x, y) for x in coords for y in coords]
