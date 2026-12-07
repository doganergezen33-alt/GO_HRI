"""
Go rules: board representation, move legality and captures.

Rules implemented (Japanese style):
  * A stone may only be placed on an empty intersection.
  * Opponent groups left without liberties are captured.
  * Suicide is illegal (a move that leaves its own group without
    liberties and captures nothing).
  * Simple ko: a single stone that captured a single stone cannot be
    recaptured immediately.
Scoring is intentionally NOT implemented.

Coordinates: (x, y) with x = column from the left (0-based) and
y = row from the top (0-based). GTP coordinates such as "D4" are used for
KataGo and for terminal output (columns skip the letter "I", rows count
from the bottom).
"""

EMPTY = 0
BLACK = 1
WHITE = 2

COLOR_NAMES = {BLACK: "Black", WHITE: "White"}
COLOR_LETTERS = {BLACK: "B", WHITE: "W"}
LETTER_TO_COLOR = {"B": BLACK, "W": WHITE}

GTP_COLUMNS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"
MAX_BOARD_SIZE = 19


def opponent(color):
    """Return the opposite color."""
    return WHITE if color == BLACK else BLACK


class IllegalMoveError(Exception):
    """Raised when a move breaks the rules of Go."""


# ---------------------------------------------------------------------------
# Coordinate helpers
# ---------------------------------------------------------------------------

def to_gtp(x, y, size):
    """(x, y) -> GTP string, e.g. (3, 5) on 9x9 -> 'D4'."""
    return f"{GTP_COLUMNS[x]}{size - y}"


def from_gtp(text, size):
    """GTP string -> (x, y). Returns None for 'pass'."""
    text = text.strip().upper()
    if text == "PASS":
        return None
    x = GTP_COLUMNS.index(text[0])
    y = size - int(text[1:])
    if not (0 <= x < size and 0 <= y < size):
        raise ValueError(f"Coordinate {text} is outside a {size}x{size} board")
    return x, y


def from_sgf(text, size):
    """SGF point string -> (x, y). Returns None for a pass ('' or 'tt')."""
    if text == "" or (text == "tt" and size <= 19):
        return None
    x = ord(text[0]) - ord("a")
    y = ord(text[1]) - ord("a")
    if not (0 <= x < size and 0 <= y < size):
        raise ValueError(f"SGF point '{text}' is outside a {size}x{size} board")
    return x, y


# ---------------------------------------------------------------------------
# Board
# ---------------------------------------------------------------------------

class Board:
    def __init__(self, size=19):
        if not 2 <= size <= MAX_BOARD_SIZE:
            raise ValueError(f"Unsupported board size: {size}")
        self.size = size
        self.grid = [[EMPTY] * size for _ in range(size)]   # grid[y][x]
        self.ko_point = None                                  # (x, y) or None
        self.captures = {BLACK: 0, WHITE: 0}                  # stones captured BY each color

    # -- basic access -------------------------------------------------------
    def on_board(self, x, y):
        return 0 <= x < self.size and 0 <= y < self.size

    def get(self, x, y):
        return self.grid[y][x]

    def neighbors(self, x, y):
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < self.size and 0 <= ny < self.size:
                yield nx, ny

    def stones(self):
        """List of (x, y, color) for every stone on the board."""
        return [(x, y, self.grid[y][x])
                for y in range(self.size) for x in range(self.size)
                if self.grid[y][x] != EMPTY]

    def copy(self):
        new = Board(self.size)
        new.grid = [row[:] for row in self.grid]
        new.ko_point = self.ko_point
        new.captures = dict(self.captures)
        return new

    # -- groups -------------------------------------------------------------
    def group_and_liberties(self, x, y):
        """Return (set of stones, set of liberties) of the group at (x, y)."""
        color = self.grid[y][x]
        stones, liberties = set(), set()
        stack = [(x, y)]
        while stack:
            p = stack.pop()
            if p in stones:
                continue
            stones.add(p)
            for n in self.neighbors(*p):
                c = self.grid[n[1]][n[0]]
                if c == EMPTY:
                    liberties.add(n)
                elif c == color and n not in stones:
                    stack.append(n)
        return stones, liberties

    # -- legality -----------------------------------------------------------
    def illegal_reason(self, x, y, color):
        """Return None if the move is legal, otherwise a short reason."""
        if not self.on_board(x, y):
            return "Point is outside the board"
        if self.grid[y][x] != EMPTY:
            return "Point is already occupied"
        if self.ko_point == (x, y):
            return "Ko: you cannot retake the ko immediately"

        # Try the move on a scratch copy of the grid.
        self.grid[y][x] = color
        try:
            captures_something = False
            for n in self.neighbors(x, y):
                if self.grid[n[1]][n[0]] == opponent(color):
                    _, libs = self.group_and_liberties(*n)
                    if not libs:
                        captures_something = True
                        break
            if not captures_something:
                _, own_libs = self.group_and_liberties(x, y)
                if not own_libs:
                    return "Suicide is not allowed"
        finally:
            self.grid[y][x] = EMPTY
        return None

    def is_legal(self, x, y, color):
        return self.illegal_reason(x, y, color) is None

    # -- playing ------------------------------------------------------------
    def play(self, x, y, color):
        """Play a move. Returns the list of captured points.
        Raises IllegalMoveError if the move is not allowed."""
        reason = self.illegal_reason(x, y, color)
        if reason:
            raise IllegalMoveError(reason)

        self.grid[y][x] = color
        captured = []
        for n in self.neighbors(x, y):
            if self.grid[n[1]][n[0]] == opponent(color):
                group, libs = self.group_and_liberties(*n)
                if not libs:
                    for gx, gy in group:
                        self.grid[gy][gx] = EMPTY
                    captured.extend(group)
        self.captures[color] += len(captured)

        # Simple ko detection.
        self.ko_point = None
        if len(captured) == 1:
            group, libs = self.group_and_liberties(x, y)
            if len(group) == 1 and len(libs) == 1:
                self.ko_point = captured[0]
        return captured

    def play_pass(self):
        self.ko_point = None

    def place_setup_stone(self, x, y, color):
        """Place (or remove, with EMPTY) a stone without applying any rules.
        Used for SGF setup properties (AB / AW / AE)."""
        self.grid[y][x] = color
        self.ko_point = None

    def groups_without_liberties(self):
        """Return groups that have no liberties (should never exist in a
        valid position). Used to sanity check SGF setups."""
        seen, bad = set(), []
        for x, y, _ in self.stones():
            if (x, y) in seen:
                continue
            group, libs = self.group_and_liberties(x, y)
            seen |= group
            if not libs:
                bad.append(group)
        return bad
