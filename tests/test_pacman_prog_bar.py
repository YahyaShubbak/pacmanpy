#!/usr/bin/env python3
"""Unit tests for pacman_prog_bar: drawing, layouts, labels, life cycle, TTY detection."""

import io
import os
import re
import sys
import threading
import time
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.cells import cell_len

import pacman_prog_bar as ppb
from pacman_prog_bar import MultiPacmanProgress, track

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
CURSOR_UP = re.compile(r"\x1b\[\d*A")
MIB = 1024 * 1024


class _FakeTerminal(io.StringIO):
    """A stream that claims to be a terminal."""

    def isatty(self):
        return True


class _AsciiTerminal(io.TextIOWrapper):
    def __init__(self):
        super().__init__(io.BytesIO(), encoding="ascii")

    def isatty(self):
        return True


class _TerminalTestCase(unittest.TestCase):
    """Fixed terminal size and type, whatever the tests run in."""

    columns = 100
    rows = 24

    def setUp(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ("NO_COLOR", "FORCE_COLOR", "COLORTERM", "TTY_COMPATIBLE")}
        env.update(TERM="xterm", COLUMNS=str(self.columns), LINES=str(self.rows))
        for patcher in (
            patch.dict(os.environ, env, clear=True),
            patch("rich.console.detect_legacy_windows", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def lines(self, mp, columns=100):
        """The current lines of *mp*, without colours, at a given width."""
        options = mp.console.options.update(width=columns)
        return ["".join(segment.text for segment in line)
                for line in mp.console.render_lines(mp._render(), options, pad=False)]


class TestCandy(unittest.TestCase):
    def candy(self, percent, width, mouth_open=True):
        return ppb._candy(percent, width, mouth_open).plain

    def test_pellets_on_every_third_column_from_the_right(self):
        self.assertEqual(self.candy(0, 12), "C  o  o  o  ")

    def test_pellets_stay_in_place_while_pacman_moves(self):
        self.assertEqual(self.candy(50, 12), "------C  o  ")
        self.assertEqual(self.candy(59, 12), "-------C o  ")

    def test_complete(self):
        self.assertEqual(self.candy(100, 12), "-" * 12)

    def test_width_is_constant(self):
        for percent in range(101):
            self.assertEqual(len(self.candy(percent, 32)), 32, percent)

    def test_mouth(self):
        self.assertTrue(self.candy(0, 12, mouth_open=False).startswith("c"))


class TestNumbers(unittest.TestCase):
    def test_percent(self):
        for completed, total, expected in (
            (0, 100, 0), (999, 1000, 99), (1000, 1000, 100), (150, 100, 100),
            (0.5, 1.0, 50), (0, 0, 100), (5, None, None),
        ):
            with self.subTest(completed=completed, total=total):
                self.assertEqual(ppb._percent(completed, total), expected)

    def test_columns_are_constant(self):
        for value in (0, 1, 999, 2048, 2049, 9.996 * MIB, 99.96 * MIB, 1500 * MIB, 5e12):
            with self.subTest(value=value):
                self.assertEqual(len(ppb._size(value)), 10)
                self.assertEqual(len(ppb._rate(value)), 10)

    def test_rate_precision(self):
        self.assertEqual(ppb._rate(2.5 * MIB), "2.50 MiB/s")
        self.assertEqual(ppb._rate(11.6 * MIB), "11.6 MiB/s")
        self.assertEqual(ppb._rate(1116 * 1024), "1116 KiB/s")

    def test_clock(self):
        self.assertEqual(ppb._clock(65), "01:05")
        self.assertEqual(ppb._clock(5999), "99:59")
        self.assertEqual(ppb._clock(6000), "--:--")
        self.assertEqual(ppb._clock(None), "--:--")


class TestLayouts(_TerminalTestCase):
    def test_install(self):
        mp = MultiPacmanProgress(stream=_FakeTerminal())
        for label, current in (("installing foo", 50), ("installing bar", 0)):
            mp.update(mp.add_bar(label, 100), current)
        first, second = self.lines(mp)
        # 60 columns of text, then the bar.
        self.assertEqual(first, "(1/2) installing foo".ljust(60) + " [" + "-" * 16
                         + "Co  o  o  o  o  " + "]  50%")
        self.assertTrue(second.startswith("(2/2) installing bar "))

    def test_install_numbers_are_aligned(self):
        mp = MultiPacmanProgress(stream=_FakeTerminal())
        for _ in range(10):
            mp.add_bar("x", 1)
        lines = self.lines(mp)
        self.assertTrue(lines[0].startswith("( 1/10) x"))
        self.assertTrue(lines[9].startswith("(10/10) x"))

    def test_download(self):
        mp = MultiPacmanProgress(layout="download", stream=_FakeTerminal())
        mp.update(mp.add_bar("linux", 100 * MIB), 25 * MIB)
        (line,) = self.lines(mp)  # a single download has no total
        self.assertTrue(line.startswith(" linux "))
        self.assertIn("  25.0 MiB ", line)
        self.assertTrue(line.endswith("]  25%"))

    def test_download_total(self):
        mp = MultiPacmanProgress(layout="download", stream=_FakeTerminal())
        a, b = mp.add_bar("a", 30 * MIB), mp.add_bar("b", 10 * MIB)
        mp.update(b, 10 * MIB)
        total = self.lines(mp)[-1]
        self.assertTrue(total.startswith(" Total (1/2) "))
        self.assertTrue(total.endswith("]  25%"))
        mp.update(a, 30 * MIB)
        self.assertTrue(self.lines(mp)[-1].endswith("] 100%"))

    def test_finished_download_keeps_its_time(self):
        mp = MultiPacmanProgress(layout="download", stream=_FakeTerminal())
        for name in "ab":
            mp.update(mp.add_bar(name, MIB), MIB)
        before = self.lines(mp)
        clock = mp._progress.get_time
        for task in mp._progress.tasks:
            task._get_time = lambda: clock() + 60
        self.assertEqual(self.lines(mp), before)

    def test_unknown_layout(self):
        with self.assertRaises(ValueError):
            MultiPacmanProgress(layout="upload")

    def test_lines_fill_the_terminal_exactly(self):
        labels = ["x" * 200, "short", "下载文件" * 30, "📦" * 80, ""]
        for layout in ("install", "download"):
            mp = MultiPacmanProgress(layout=layout, stream=_FakeTerminal())
            for label in labels:
                mp.add_bar(label, 100)
            for columns in (30, 45, 58, 80, 81, 200):
                with self.subTest(layout=layout, columns=columns):
                    for line in self.lines(mp, columns):
                        self.assertEqual(cell_len(line.rstrip("\n")), columns)

    def test_tiny_terminal_never_wraps(self):
        mp = MultiPacmanProgress(stream=_FakeTerminal())
        mp.add_bar("installing foo", 100)
        for columns in (1, 5, 17, 20):
            with self.subTest(columns=columns):
                (line,) = self.lines(mp, columns)
                self.assertLessEqual(cell_len(line), columns)

    def test_mouth_follows_progress_or_time(self):
        by_percent = MultiPacmanProgress(stream=_FakeTerminal())
        self.assertTrue(by_percent._mouth_open(2, 0.0))
        self.assertFalse(by_percent._mouth_open(3, 0.0))
        by_time = MultiPacmanProgress(stream=_FakeTerminal(), mouth_hz=1)
        self.assertTrue(by_time._mouth_open(3, 0.2))
        self.assertFalse(by_time._mouth_open(3, 0.7))


class TestLabels(unittest.TestCase):
    def test_cleaned(self):
        for label, expected in (
            ("a\nb\tc", "a b c"),
            ("x\x1b[2Jy", "xy"),
            ("\x1b[31mred\x1b[0m", "red"),
            ("\x1b]0;title\x07name", "name"),
            ("a\x07\x00b\u202e", "ab"),
            ("[bold]kept[/bold]", "[bold]kept[/bold]"),
        ):
            with self.subTest(label=label):
                self.assertEqual(ppb._clean_label(label, "utf-8"), expected)

    def test_unencodable_characters_are_replaced(self):
        self.assertEqual(ppb._clean_label("Übertragung", "ascii"), "?bertragung")


class TestLifeCycle(_TerminalTestCase):
    def test_non_ascii_label_does_not_hide_the_callers_error(self):
        with self.assertRaisesRegex(RuntimeError, "user error"):
            with MultiPacmanProgress(stream=_AsciiTerminal()) as mp:
                mp.add_bar("Übertragung", 10)
                raise RuntimeError("user error")

    def test_broken_stream_does_not_hide_the_callers_error(self):
        stream = _FakeTerminal()
        with self.assertRaisesRegex(RuntimeError, "user error"):
            with MultiPacmanProgress(stream=stream, refresh_hz=1) as mp:
                mp.add_bar("a", 10)
                stream.close()
                raise RuntimeError("user error")

    def test_start_twice_uses_one_thread(self):
        before = set(threading.enumerate())
        mp = MultiPacmanProgress(stream=_FakeTerminal())
        self.assertIs(mp.start(), mp)
        mp.start()
        self.assertEqual(len(set(threading.enumerate()) - before), 1)
        mp.stop()

    def test_stop_twice_draws_once(self):
        stream = _FakeTerminal()
        mp = MultiPacmanProgress(stream=stream)
        mp.add_bar("a", 10)
        mp.start()
        mp.stop()
        before = stream.getvalue()
        mp.stop()
        self.assertEqual(stream.getvalue(), before)

    def test_restart_continues_below_other_output(self):
        stream = _FakeTerminal()
        mp = MultiPacmanProgress(stream=stream, refresh_hz=1)
        bar = mp.add_bar("a", 10)
        mp.start()
        mp.stop()
        stream.write("RESULT: 42\n")
        mark = len(stream.getvalue())
        mp.start()
        self.assertIsNotNone(mp._live)
        first_paint = stream.getvalue()[mark:]
        mp.update(bar, 10)
        mp.stop()
        self.assertIn("(1/1) a", first_paint)
        self.assertIsNone(CURSOR_UP.search(first_paint))
        self.assertIn("100%", stream.getvalue()[mark:])

    def test_print_while_running(self):
        stream = _FakeTerminal()
        with MultiPacmanProgress(stream=stream) as mp:
            mp.add_bar("a", 10)
            mp.print("LOG [bold]hello", 42)
        self.assertIn("LOG [bold]hello 42\n", ANSI.sub("", stream.getvalue()))

    def test_more_bars_than_rows_never_scrolls_while_running(self):
        stream = _FakeTerminal()
        mp = MultiPacmanProgress(stream=stream, refresh_hz=1)
        for i in range(self.rows + 10):
            mp.add_bar(f"bar {i}", 10)
        mp.start()
        running = stream.getvalue()
        mp.stop()
        self.assertLess(running.count("\n"), self.rows)
        self.assertIn(f"bar {self.rows + 9} ", stream.getvalue())  # all shown at the end

    def test_piped_stdout_is_not_swallowed(self):
        piped = io.StringIO()
        with patch.object(sys, "stdout", piped):
            with MultiPacmanProgress(stream=_FakeTerminal()):
                print("data")
        self.assertEqual(piped.getvalue(), "data\n")

    def test_cursor_is_restored(self):
        stream = _FakeTerminal()
        with MultiPacmanProgress(stream=stream) as mp:
            mp.add_bar("a", 10)
        output = stream.getvalue()
        self.assertGreater(output.rfind("\x1b[?25h"), output.rfind("\x1b[?25l"))

    def test_advance_from_several_threads(self):
        with MultiPacmanProgress(stream=_FakeTerminal()) as mp:
            bar = mp.add_bar("a", 4000)
            threads = [threading.Thread(target=lambda: [mp.advance(bar) for _ in range(1000)])
                       for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertTrue(self.lines(mp)[0].endswith("100%"))

    def test_stop_while_another_thread_is_starting(self):
        starting = threading.Event()

        class SlowLive(ppb.Live):
            def start(self, *args, **kwargs):
                starting.set()
                time.sleep(0.1)
                super().start(*args, **kwargs)

        before = set(threading.enumerate())
        mp = MultiPacmanProgress(stream=_FakeTerminal())
        with patch.object(ppb, "Live", SlowLive):
            starter = threading.Thread(target=mp.start)
            starter.start()
            starting.wait(5)
            mp.stop()
            starter.join()
        left = set(threading.enumerate()) - before
        for thread in left:  # older rich versions do not wait for their thread
            thread.join(timeout=1)
        self.assertFalse([thread for thread in left if thread.is_alive()])

    def test_failed_start_can_be_repeated(self):
        broken, working = _FakeTerminal(), _FakeTerminal()
        mp = MultiPacmanProgress(stream=broken)
        mp.add_bar("a", 10)
        broken.close()
        with self.assertRaises(ValueError):
            mp.start()
        mp.console.file = working
        mp.start()
        mp.stop()
        self.assertIn("(1/1) a", working.getvalue())

    def test_print_is_not_sent_to_another_terminal(self):
        mine, other = _FakeTerminal(), _FakeTerminal()
        with patch.object(sys, "stdout", mine):
            with MultiPacmanProgress(stream=other):
                print("for my terminal")
        self.assertEqual(mine.getvalue(), "for my terminal\n")

    def test_setting_a_bar_to_zero_restarts_its_clock(self):
        mp = MultiPacmanProgress(layout="download", stream=_FakeTerminal())
        bar = mp.add_bar("retried", 100)
        mp.update(bar, 100)
        self.assertTrue(mp._progress.tasks[0].finished)
        mp.update(bar, 0)
        self.assertFalse(mp._progress.tasks[0].finished)

    def test_other_number_types(self):
        for total, half in ((Decimal(10), Decimal(5)), ("10", "5"), (Fraction(10), Fraction(5))):
            with self.subTest(total=total):
                mp = MultiPacmanProgress(layout="download", stream=_FakeTerminal())
                bar = mp.add_bar("a", total)
                mp.update(bar, half)
                mp.advance(bar, type(half)(1))
                self.assertTrue(self.lines(mp)[0].endswith(" 60%"))

    def test_unknown_bar(self):
        with self.assertRaises(KeyError):
            MultiPacmanProgress(stream=_FakeTerminal()).update(99, 1)


class TestTrack(_TerminalTestCase):
    def test_items_and_completion(self):
        for iterable in ([1, 2, 3], iter([1, 2, 3]), []):
            stream = _FakeTerminal()
            expected = [1, 2, 3] if iterable else []
            self.assertEqual(list(track(iterable, "work", stream=stream)), expected)
            self.assertIn("100%", stream.getvalue())

    def test_leaving_the_loop_early_stops_drawing(self):
        before = set(threading.enumerate())
        for _ in track(range(10), "work", stream=_FakeTerminal()):
            break
        for thread in set(threading.enumerate()) - before:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())


class TestTerminalDetection(_TerminalTestCase):
    def draw(self, stream):
        with MultiPacmanProgress(stream=stream) as mp:
            mp.update(mp.add_bar("work", 10), 5)
        return stream.getvalue()

    def test_silent_when_not_a_tty(self):
        self.assertEqual(self.draw(io.StringIO()), "")

    def test_silent_when_not_a_tty_despite_force_color(self):
        with patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            self.assertEqual(self.draw(io.StringIO()), "")

    def test_silent_on_dumb_terminal(self):
        with patch.dict(os.environ, {"TERM": "dumb"}):
            self.assertEqual(self.draw(_FakeTerminal()), "")

    def test_no_stdout(self):  # e.g. pythonw on Windows
        with patch.object(sys, "stdout", None):
            with MultiPacmanProgress() as mp:
                mp.add_bar("work", 10)

    def test_colour(self):
        yellow = "\x1b[1;33m"
        self.assertIn(yellow, self.draw(_FakeTerminal()))
        with patch.dict(os.environ, {"NO_COLOR": ""}):
            self.assertIn(yellow, self.draw(_FakeTerminal()))
        with patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertNotIn(yellow, self.draw(_FakeTerminal()))


if __name__ == "__main__":
    unittest.main()
