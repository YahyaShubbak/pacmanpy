#!/usr/bin/env python3
"""Unit tests for pacman_prog_bar: rendering, slot sizing, line width, TTY detection."""

import io
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pacman_prog_bar
from pacman_prog_bar import MultiPacmanProgress, _compute_slots, _render_bar_content

ANSI = re.compile(r"\033\[[0-9;]*[A-Za-z]")


class _FakeTerminal(io.StringIO):
    """A stream that claims to be a terminal."""

    def isatty(self):
        return True

    def fileno(self):
        return 1


class TestRenderBarContent(unittest.TestCase):
    def test_start(self):
        content = _render_bar_content(0, 100, 10, 0.0, 3.0, colorize=False)
        self.assertEqual(content, "C " + "o " * 9)

    def test_half(self):
        content = _render_bar_content(50, 100, 10, 0.0, 3.0, colorize=False)
        self.assertEqual(content, "--" * 5 + "C " + "o " * 4)

    def test_complete(self):
        content = _render_bar_content(100, 100, 10, 0.0, 3.0, colorize=False)
        self.assertEqual(content, "-" * 20)

    def test_width_is_constant(self):
        for current in (0, 1, 33, 50, 99, 100, 150):
            content = _render_bar_content(current, 100, 12, 0.0, 3.0, colorize=False)
            self.assertEqual(len(content), 24, current)

    def test_mouth_closes(self):
        # Half a mouth cycle later the mouth is closed.
        content = _render_bar_content(0, 100, 5, 0.2, 3.0, colorize=False)
        self.assertTrue(content.startswith("c "))

    def test_zero_total_does_not_divide_by_zero(self):
        self.assertEqual(_render_bar_content(0, 0, 5, 0.0, 3.0, colorize=False), "C " + "o " * 4)


class TestComputeSlots(unittest.TestCase):
    def test_clamped_to_minimum(self):
        self.assertEqual(_compute_slots(20, 30), 5)

    def test_clamped_to_maximum(self):
        self.assertEqual(_compute_slots(400, 10), 20)

    def test_fits_in_between(self):
        # (60 - 20 - 14) // 2 = 13
        self.assertEqual(_compute_slots(60, 20), 13)


class TestPaint(unittest.TestCase):
    def _paint(self, labels, columns):
        stream = _FakeTerminal()
        mp = MultiPacmanProgress(stream=stream)
        for label in labels:
            mp.add_bar(label, 100)
        with patch.object(pacman_prog_bar.os, "get_terminal_size",
                          return_value=os.terminal_size((columns, 24))):
            mp._paint()
        lines = [ANSI.sub("", line).replace("\r", "") for line in stream.getvalue().split("\n") if line]
        return lines

    def test_long_label_never_wraps(self):
        for columns in (40, 60, 80, 120):
            with self.subTest(columns=columns):
                lines = self._paint(["x" * 200, "short"], columns)
                self.assertEqual(len(lines), 2)
                for line in lines:
                    self.assertLess(len(line), columns)

    def test_short_labels_kept(self):
        lines = self._paint(["installing foo", "bar"], 80)
        self.assertTrue(lines[0].startswith("installing foo "))
        self.assertTrue(lines[1].startswith("bar            "))

    def test_repaint_moves_cursor_up_by_bar_count(self):
        stream = _FakeTerminal()
        mp = MultiPacmanProgress(stream=stream)
        mp.add_bar("a", 10)
        mp.add_bar("b", 10)
        mp._paint()
        mp._paint()
        self.assertIn("\033[2A", stream.getvalue())


class TestTtyDetection(unittest.TestCase):
    def test_disabled_when_not_a_tty(self):
        stream = io.StringIO()
        mp = MultiPacmanProgress(stream=stream)
        bar = mp.add_bar("work", 10)
        mp.start()
        mp.update(bar, 5)
        mp.stop()
        self.assertEqual(stream.getvalue(), "")
        self.assertIsNone(mp._thread)

    def test_no_color_env(self):
        with patch.dict(os.environ, {"NO_COLOR": "1"}):
            mp = MultiPacmanProgress(stream=_FakeTerminal())
        self.assertFalse(mp._colorize)


if __name__ == "__main__":
    unittest.main()
