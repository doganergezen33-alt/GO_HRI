"""
Minimal SGF reader that turns an .sgf file into a Go problem (a start
position plus the color to move).

Supported properties:
  SZ           board size (square boards up to 19x19)
  AB / AW / AE setup stones (also compressed point lists like "aa:cc")
  B / W        moves of the main line (played with captures)
  PL           player to move
  C / GN       comment and game name (shown in the side panel)
Only the main line (first variation) of the first game tree is used.
"""

import glob
import os

from go_rules import (BLACK, WHITE, EMPTY, Board, IllegalMoveError,
                      LETTER_TO_COLOR, from_sgf, opponent)


class SGFError(Exception):
    pass


# ---------------------------------------------------------------------------
# Low level parser
# ---------------------------------------------------------------------------

def _parse_tree(text, i):
    """Parse a game tree starting at text[i] == '('.
    Returns (nodes_of_main_line, new_index)."""
    assert text[i] == "("
    i += 1
    nodes = []
    first_child_line = None
    while i < len(text):
        ch = text[i]
        if ch == ";":
            node, i = _parse_node(text, i + 1)
            nodes.append(node)
        elif ch == "(":
            child_line, i = _parse_tree(text, i)
            if first_child_line is None:
                first_child_line = child_line
        elif ch == ")":
            return nodes + (first_child_line or []), i + 1
        else:
            i += 1
    raise SGFError("Unexpected end of file (missing ')')")


def _parse_node(text, i):
    node = {}
    n = len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n or text[i] in ";()":
            return node, i
        # Property identifier (lowercase letters are allowed in old SGF files
        # and are ignored, e.g. "AddBlack" -> "AB").
        start = i
        while i < n and text[i].isalpha():
            i += 1
        ident = "".join(c for c in text[start:i] if c.isupper())
        if start == i:
            raise SGFError(f"Unexpected character {text[i]!r} at position {i}")
        values = []
        while True:
            while i < n and text[i].isspace():
                i += 1
            if i >= n or text[i] != "[":
                break
            i += 1
            value = []
            while i < n and text[i] != "]":
                if text[i] == "\\" and i + 1 < n:
                    i += 1
                value.append(text[i])
                i += 1
            if i >= n:
                raise SGFError("Unexpected end of file inside a property value")
            values.append("".join(value))
            i += 1  # skip ']'
        node.setdefault(ident, []).extend(values)
    return node, i


def parse_sgf_main_line(text):
    """Return the list of nodes (dicts: property -> list of values) of the
    main line of the first game tree in the SGF text."""
    start = text.find("(")
    if start < 0:
        raise SGFError("No game tree found")
    nodes, _ = _parse_tree(text, start)
    if not nodes:
        raise SGFError("Empty game tree")
    return nodes


def _expand_points(value, size):
    """Expand an SGF point or compressed rectangle ("aa:cc")."""
    if ":" in value:
        a, b = value.split(":")
        x1, y1 = from_sgf(a, size)
        x2, y2 = from_sgf(b, size)
        return [(x, y) for x in range(min(x1, x2), max(x1, x2) + 1)
                for y in range(min(y1, y2), max(y1, y2) + 1)]
    p = from_sgf(value, size)
    return [] if p is None else [p]


# ---------------------------------------------------------------------------
# Problem
# ---------------------------------------------------------------------------

class Problem:
    """A Go problem: the start position and the color to move."""

    def __init__(self, path):
        self.path = path
        self.filename = os.path.basename(path)
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            nodes = parse_sgf_main_line(f.read())

        root = nodes[0]
        size_text = root.get("SZ", ["19"])[0].split(":")[0]
        self.size = int(size_text)
        self.name = root.get("GN", [os.path.splitext(self.filename)[0]])[0].strip()
        self.comment = root.get("C", [""])[0].strip()

        board = Board(self.size)
        to_move = BLACK
        explicit_player = None
        for node in nodes:
            for prop, color in (("AE", EMPTY), ("AB", BLACK), ("AW", WHITE)):
                for value in node.get(prop, []):
                    for x, y in _expand_points(value, self.size):
                        board.place_setup_stone(x, y, color)
            for prop in ("B", "W"):
                if prop in node:
                    color = LETTER_TO_COLOR[prop]
                    point = from_sgf(node[prop][0], self.size)
                    if point is None:
                        board.play_pass()
                    else:
                        try:
                            board.play(point[0], point[1], color)
                        except IllegalMoveError as e:
                            raise SGFError(f"Illegal move {prop}[{node[prop][0]}] "
                                           f"in {self.filename}: {e}")
                    to_move = opponent(color)
                    explicit_player = None
            if "PL" in node:
                explicit_player = LETTER_TO_COLOR.get(node["PL"][0].strip().upper()[:1])

        if explicit_player is not None:
            to_move = explicit_player

        if board.groups_without_liberties():
            raise SGFError(f"{self.filename}: the setup contains a group without liberties")

        # The start position is given to KataGo as "initial stones".
        self.initial_stones = board.stones()          # list of (x, y, color)
        self.to_move = to_move

    def create_board(self):
        board = Board(self.size)
        for x, y, color in self.initial_stones:
            board.place_setup_stone(x, y, color)
        return board


def list_sgf_files(folder):
    """All .sgf files in the folder, sorted by name (problem_01, problem_02, ...)."""
    files = glob.glob(os.path.join(folder, "*.sgf")) + glob.glob(os.path.join(folder, "*.SGF"))
    return sorted(set(files), key=lambda p: os.path.basename(p).lower())
