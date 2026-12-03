# Drehzyklen - lathe cycle programming for LinuxCNC (gmoccapy)
# Copyright (C) 2026  nieson@web.de
#
# This program is free software; you can redistribute it and/or modify it under the terms of
# the GNU General Public License as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY;
# without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
# See the GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along with this program;
# if not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Syntax highlighting of G-code in Gtk.TextView widgets.

The words are grouped like in the LinuxCNC language definition (gcode.lang): motion,
other modal G codes, spindle, coolant, program stop, tool, coordinates, feed and speed, other
parameters, line numbers, O-word flow control, #parameters and math functions, comments and
messages (MSG, DEBUG, PRINT …).

``tokenize(line)`` splits one line into (start, end, kind) and needs no GTK; ``GCodeHighlighter``
colours a text view with it, follows changes of the text (debounced) and chooses a palette for
light or dark themes. The colours can be changed in PALETTES.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------- word groups
MOTION_G = {0, 1, 2, 3, 5, 5.1, 5.2, 33, 33.1, 38.2, 38.3, 38.4, 38.5, 73, 74, 76, 80, 81,
            82, 83, 84, 85, 86, 87, 88, 89}
STOP_M = {0, 1, 2, 30, 60}
SPINDLE_M = {3, 4, 5, 19}
COOLANT_M = {7, 8, 9}
TOOL_M = {6, 61}
COORDINATE_LETTERS = set("XYZABCUVWIJKR")
FEED_LETTERS = set("FS")
PARAMETER_LETTERS = set("PQLEHD$")
O_KEYWORDS = ("sub", "endsub", "call", "do", "while", "endwhile", "if", "elseif", "else",
              "endif", "repeat", "endrepeat", "return", "break", "continue")
MATH_FUNCTIONS = ("atan", "asin", "acos", "sin", "cos", "tan", "abs", "exp", "fix", "fup",
                  "round", "ln", "sqrt", "mod", "and", "xor", "or", "eq", "ne", "gt", "ge",
                  "lt", "le", "exists")
MESSAGE_WORDS = ("msg", "debug", "print", "probeopen", "probeclose", "logopen", "logappend",
                 "logclose", "log")

# ---------------------------------------------------------------- patterns (anchored)
PAREN_COMMENT = re.compile(r"\([^)]*\)?")
SEMICOLON_COMMENT = re.compile(r";.*")
MESSAGE_START = re.compile(r"\(\s*(" + "|".join(MESSAGE_WORDS) + r")\s*,", re.IGNORECASE)
O_WORD = re.compile(r"[oO]\s*(\d+|<[^>]*>)(\s*(" + "|".join(O_KEYWORDS) + r")\b)?",
                    re.IGNORECASE)
PARAMETER = re.compile(r"#\s*(<[^>]*>|\d+)")
MATH = re.compile(r"(" + "|".join(MATH_FUNCTIONS) + r")(?![a-z])", re.IGNORECASE)
WORD = re.compile(r"([A-Za-z])\s*([-+]?\s*(\d+\.?\d*|\.\d+))")
WORD_WITH_EXPRESSION = re.compile(r"([A-Za-z])\s*(?=[\[#])")


def _word_kind(letter: str, number_text: str) -> str:
    letter = letter.upper()
    try:
        number = round(float(number_text.replace(" ", "")), 1)
    except ValueError:
        number = None
    if letter == "G":
        if number in MOTION_G:
            return "motion"
        return "modal"
    if letter == "M":
        if number in STOP_M:
            return "stop"
        if number in SPINDLE_M:
            return "spindle"
        if number in COOLANT_M:
            return "coolant"
        if number in TOOL_M:
            return "tool"
        return "other_m"
    if letter == "T":
        return "tool"
    if letter == "N":
        return "line_number"
    if letter in COORDINATE_LETTERS:
        return "coordinate"
    if letter in FEED_LETTERS:
        return "feed"
    return "parameter"


def tokenize(line: str) -> List[Tuple[int, int, str]]:
    """Coloured parts of one G-code line: [(start, end, kind)], kinds as in PALETTES."""
    tokens = []
    position = 0
    length = len(line)
    while position < length:
        character = line[position]
        if character == "(":
            match = PAREN_COMMENT.match(line, position)
            if MESSAGE_START.match(line, position):
                kind = "message"
            else:
                kind = "comment"
            tokens.append((position, match.end(), kind))
            position = match.end()
            continue
        if character == ";":
            tokens.append((position, length, "comment"))
            break
        if character in "oO":
            match = O_WORD.match(line, position)
            if match and (match.group(3) or position == _first_word(line)):
                tokens.append((position, match.end(), "flow"))
                position = match.end()
                continue
        if character == "#":
            match = PARAMETER.match(line, position)
            if match:
                tokens.append((position, match.end(), "variable"))
                position = match.end()
                continue
        if character.isalpha():
            match = MATH.match(line, position)
            if match and _inside_brackets(line, position):
                tokens.append((position, match.end(), "math"))
                position = match.end()
                continue
            match = WORD.match(line, position)
            if match:
                tokens.append((position, match.end(), _word_kind(match.group(1),
                                                                   match.group(2))))
                position = match.end()
                continue
            match = WORD_WITH_EXPRESSION.match(line, position)
            if match:
                kind = _word_kind(match.group(1), "")
                tokens.append((position, position + 1, kind))
                position = match.end()
                continue
        position += 1
    return tokens


def _first_word(line: str) -> int:
    """Position of the first non-blank character after an optional line number N…"""
    stripped = re.match(r"\s*([nN]\s*\d+\s*)?", line)
    return stripped.end()


def _inside_brackets(line: str, position: int) -> bool:
    return line.count("[", 0, position) > line.count("]", 0, position)


# ---------------------------------------------------------------- colours
# kind: (colour on a light background, colour on a dark background, bold, italic)
PALETTES: Dict[str, Tuple[str, str, bool, bool]] = {
    "comment": ("#7a7a7a", "#8f8f8f", False, True),
    "message": ("#a0522d", "#f0b37e", False, True),
    "motion": ("#0b5ed7", "#6cb6ff", True, False),
    "modal": ("#7b3fb5", "#c792ea", False, False),
    "spindle": ("#c0392b", "#ff7b72", True, False),
    "stop": ("#c0392b", "#ff7b72", True, False),
    "coolant": ("#1f7a8c", "#4fc1d9", True, False),
    "tool": ("#c25400", "#ffa657", True, False),
    "other_m": ("#a05a00", "#f0a050", False, False),
    "coordinate": ("#1a7f37", "#7ee787", False, False),
    "feed": ("#8a6d00", "#e3c26b", False, False),
    "parameter": ("#5b4b8a", "#b4a7d6", False, False),
    "line_number": ("#999999", "#777777", False, False),
    "flow": ("#b5179e", "#ff79c6", True, False),
    "variable": ("#00838f", "#56d4dd", False, False),
    "math": ("#00838f", "#56d4dd", True, False),
}
# marked program step (whole lines)
CURRENT_LINE = ("#fff1b8", "#4a3f14")
TAG_PREFIX = "gcode-"


class GCodeHighlighter:
    """Colours the G-code of a Gtk.TextView and keeps it coloured while the text changes."""

    def __init__(self, text_view, delay_ms: int = 150):
        # GTK is imported here so that tokenize() can be used (and tested) without it
        from gi.repository import GLib
        self.glib = GLib
        self.view = text_view
        self.buffer = text_view.get_buffer()
        self.delay_ms = delay_ms
        self.timer: Optional[int] = None
        self.dark: Optional[bool] = None
        self.tags = {}
        self.current_tag = None
        self.create_tags()
        self.buffer.connect("changed", self.on_changed)
        text_view.connect("style-updated", self.on_style_updated)
        text_view.connect("destroy", self.on_destroy)
        self.highlight_now()

    # ---------------------------------------------------------------- colours
    def theme_is_dark(self) -> bool:
        """Dark theme: the base colour of the text view is dark."""
        context = self.view.get_style_context()
        found, color = context.lookup_color("theme_base_color")
        if not found:
            return False
        luminance = 0.2126 * color.red + 0.7152 * color.green + 0.0722 * color.blue
        return luminance < 0.5

    def create_tags(self):
        dark = self.theme_is_dark()
        if dark == self.dark:
            return
        self.dark = dark
        if dark:
            column = 1
        else:
            column = 0
        for kind, style in PALETTES.items():
            tag = self.tags.get(kind)
            if tag is None:
                tag = self.buffer.create_tag(TAG_PREFIX + kind)
                self.tags[kind] = tag
            tag.set_property("foreground", style[column])
            if style[2]:
                tag.set_property("weight", 700)
            if style[3]:
                tag.set_property("style", 2)            # Pango.Style.ITALIC
        if self.current_tag is None:
            self.current_tag = self.buffer.create_tag(TAG_PREFIX + "current")
        self.current_tag.set_property("paragraph-background", CURRENT_LINE[column])
        # the marked step lies under the colours of the words
        self.current_tag.set_priority(0)

    def on_style_updated(self, _widget):
        self.create_tags()

    # ---------------------------------------------------------------- colouring
    def on_changed(self, _buffer):
        if self.timer is not None:
            self.glib.source_remove(self.timer)
        self.timer = self.glib.timeout_add(self.delay_ms, self.on_timer)

    def on_timer(self):
        self.timer = None
        self.highlight_now()
        return False

    def on_destroy(self, _widget):
        if self.timer is not None:
            self.glib.source_remove(self.timer)
            self.timer = None

    def highlight_now(self):
        """Colour the whole text right away (e.g. after set_text)."""
        if self.timer is not None:
            self.glib.source_remove(self.timer)
            self.timer = None
        buffer = self.buffer
        start, end = buffer.get_bounds()
        for tag in self.tags.values():
            buffer.remove_tag(tag, start, end)
        text = buffer.get_text(start, end, True)
        for line_number, line in enumerate(text.split("\n")):
            if not line:
                continue
            line_start = buffer.get_iter_at_line(line_number)
            for token_start, token_end, kind in tokenize(line):
                first = line_start.copy()
                first.set_line_offset(token_start)
                last = line_start.copy()
                last.set_line_offset(token_end)
                buffer.apply_tag(self.tags[kind], first, last)

    def mark_lines(self, first_line: int, end_line: int):
        """Mark lines first_line … end_line - 1 (the program step chosen on the left)."""
        buffer = self.buffer
        start, end = buffer.get_bounds()
        buffer.remove_tag(self.current_tag, start, end)
        buffer.apply_tag(self.current_tag, buffer.get_iter_at_line(first_line),
                         buffer.get_iter_at_line(end_line))
