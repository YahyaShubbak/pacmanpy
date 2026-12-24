"""Pac-Man progress bars that look like pacman's on Arch Linux / EndeavourOS.

Reproduces the look of ``pacman`` with ``ILoveCandy`` enabled. There are two
layouts, as in pacman itself::

    (1/2) installing foo                               [------C  o  o  o  o  ]  30%

     linux-firmware        120.4 MiB  11.6 MiB/s 00:07 [-------------c o  o  ]  61%
     Total (0/2)           120.4 MiB  11.6 MiB/s 00:44 [----co  o  o  o  o  ]  19%

Terminal handling (repainting, wide characters, Windows consoles, Jupyter) is
done by ``rich``; this module only draws the lines.
"""

import atexit
import contextlib
import os
import re
import sys
import threading
import unicodedata
from typing import Any, Iterable, Iterator, List, Optional, TypeVar

from rich.cells import cell_len, set_cell_size
from rich.console import Console, ConsoleOptions, Group, RenderResult
from rich.live import Live
from rich.progress import Progress, Task
from rich.text import Text

__all__ = ["MultiPacmanProgress", "track"]

T = TypeVar("T")

_LAYOUTS = ("install", "download")

# Escape sequences: CSI (colours, cursor), OSC (titles, links), two-character ones.
_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")

# Columns around the bar itself: " [" + "]" + " 100%".
_BAR_FRAME = 8
# Smallest bar area, for terminals too narrow for pacman's own proportions.
_MIN_BAR_AREA = _BAR_FRAME + 10
# Columns of " <name> <size>  <rate> <time>" besides the name.
_DOWNLOAD_STATS = 30


# ---------------------------------------------------------------------------
# Drawing: plain functions from numbers to text
# ---------------------------------------------------------------------------

def _clean_label(label: str, encoding: str) -> str:
    """Return *label* as one printable line: no escapes, no control characters."""
    label = " ".join(_ESCAPES.sub("", label).split())
    label = "".join(ch for ch in label if unicodedata.category(ch) not in ("Cc", "Cf", "Cs"))
    try:
        return label.encode(encoding, "replace").decode(encoding)
    except LookupError:  # unknown encoding name
        return label


def _fit(text: str, width: int) -> str:
    """Pad or shorten *text* to exactly *width* terminal columns."""
    if cell_len(text) > width > 3:
        return set_cell_size(text, width - 3) + "..."
    return set_cell_size(text, max(0, width))


def _percent(completed: float, total: Optional[float]) -> Optional[int]:
    """Whole percent, rounded down, so 100 means done. None if the total is unknown."""
    if total is None:
        return None
    if total <= 0 or completed >= total:
        return 100
    return max(0, min(99, int(completed * 100 / total)))


def _candy(percent: int, width: int, mouth_open: bool) -> Text:
    """The inside of the bar: the eaten track, Pac-Man, and the pellets ahead.

    Pellets sit on every third column, counted from the right end, so they stay
    in place while Pac-Man moves one column at a time.
    """
    eaten = percent * width // 100
    bar = Text("-" * eaten)
    if eaten < width:
        bar.append("C" if mouth_open else "c", style="bold yellow")
        ahead = range(width - eaten - 1, 0, -1)
        bar.append("".join("o" if left % 3 == 0 else " " for left in ahead), style="white")
    return bar


def _size(value: float) -> str:
    """Format bytes in 10 columns: `` 120.4 MiB``."""
    number, unit = _scale(value)
    return f"{number:6.1f} {unit:>3}"


def _rate(value: float) -> str:
    """Format bytes per second in 10 columns: ``1.62 MiB/s``, ``11.6 MiB/s``, `` 116 KiB/s``."""
    number, unit = _scale(value)
    digits = 2 if number < 9.995 else 1 if number < 99.95 else 0
    return f"{number:4.{digits}f} {unit:>3}/s"


def _scale(value: float):
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    for unit in units:
        if value <= 2048 or unit == units[-1]:
            return value, unit
        value /= 1024


def _clock(seconds: Optional[float]) -> str:
    """Format as MM:SS, or ``--:--`` when unknown or 100 minutes and more."""
    if seconds is None or seconds >= 6000:
        return "--:--"
    return f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"


class _Line:
    """One progress line, laid out for whatever width it is rendered at."""

    def __init__(self, label: str, percent: Optional[int], mouth_open: bool,
                 prefix: str = "", stats: Optional[str] = None) -> None:
        self.label = label
        self.percent = percent
        self.mouth_open = mouth_open
        self.prefix = prefix
        self.stats = stats  # download layout only

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        cols = options.max_width
        # pacman gives 60 % of the line, but at least 50 columns, to the text.
        bar_area = max(cols - max(50, cols * 6 // 10), _MIN_BAR_AREA)
        info = max(0, cols - bar_area)

        if self.stats is None:
            text = self.prefix + _fit(self.label, info - len(self.prefix))
        elif info >= _DOWNLOAD_STATS + 8:
            text = f" {_fit(self.label, info - _DOWNLOAD_STATS)} {self.stats}"
        else:  # too narrow for the numbers
            text = " " + _fit(self.label, info - 1)

        line = Text(_fit(text, info), no_wrap=True, overflow="crop")
        line.append(" [")
        line.append_text(_candy(self.percent or 0, bar_area - _BAR_FRAME, self.mouth_open))
        line.append("]")
        line.append("   ?%" if self.percent is None else f" {self.percent:3d}%")
        yield line


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _is_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):  # not a file, or already closed
        return False


class MultiPacmanProgress:
    """Several Pac-Man progress bars, repainted in place.

    Parameters
    ----------
    layout : str
        ``"install"`` (default): ``(1/3) label [bar]``.
        ``"download"``: label, size, rate and remaining time; totals are bytes.
        A finished download shows its average rate and duration, and two or
        more downloads get a "Total" line.
    refresh_hz : float
        Repaint frequency in Hz. Default 15.
    mouth_hz : float, optional
        Mouth open/close cycles per second. By default the mouth moves with the
        progress, once per percent, as in pacman.
    stream :
        Output stream. Defaults to ``sys.stdout``.

    Usage::

        with MultiPacmanProgress() as mp:
            bar = mp.add_bar("installing foo", total=100)
            for i in range(100):
                mp.update(bar, i + 1)  # or mp.advance(bar)

    All methods may be called from any thread. Nothing is drawn unless the
    stream is a terminal (or the code runs in Jupyter).
    """

    def __init__(
        self,
        *,
        layout: str = "install",
        refresh_hz: float = 15.0,
        mouth_hz: Optional[float] = None,
        stream=None,
    ) -> None:
        if layout not in _LAYOUTS:
            raise ValueError(f"layout must be one of {_LAYOUTS}, not {layout!r}")
        self.layout = layout
        self.refresh_hz = max(1.0, float(refresh_hz))
        self.mouth_hz = None if mouth_hz is None else max(0.1, float(mouth_hz))

        tty = _is_tty(sys.stdout if stream is None else stream)
        #: The rich console in use, e.g. for ``RichHandler(console=mp.console)``.
        self.console = Console(
            file=stream,
            force_terminal=True if tty else None,
            force_jupyter=None if stream is None else False,
            highlight=False,
            # Set but empty means "not set"; older rich versions disagree.
            no_color=bool(os.environ.get("NO_COLOR")),
        )
        self._enabled = self.console.is_jupyter or (
            tty and not self.console.is_dumb_terminal
        )
        # Only keeps the numbers (thread-safe, with rates); drawing is up to _live.
        self._progress = Progress(console=self.console, auto_refresh=False)
        self._live: Optional[Live] = None
        self._live_lock = threading.RLock()  # for start() and stop()

    def add_bar(self, label: str, total: Optional[float]) -> int:
        """Register a bar and return its ID. *total* may be None if unknown."""
        if total is not None:
            total = max(0.0, float(total))
        return self._progress.add_task(
            _clean_label(str(label), self.console.encoding), total=total
        )

    def update(self, bar_id: int, current: float) -> None:
        """Set the progress of a bar. Raises KeyError for an unknown *bar_id*.

        Setting it to 0 also restarts the clock, e.g. to retry a download.
        """
        current = float(current)
        if current > 0:
            self._progress.update(bar_id, completed=current)
        else:
            self._progress.reset(bar_id)

    def advance(self, bar_id: int, amount: float = 1) -> None:
        """Add *amount* to the progress of a bar, e.g. from several threads.

        Fractions may add up to slightly less than the total (ten times 0.1 is
        not quite 1.0); end with ``update(bar_id, total)`` in that case.
        """
        self._progress.advance(bar_id, float(amount))

    def print(self, *objects: Any) -> None:
        """Print above the running bars, without wrapping long lines."""
        self.console.print(*objects, markup=False, soft_wrap=True)

    def start(self) -> "MultiPacmanProgress":
        """Start drawing. Does nothing if already started. Returns *self*."""
        with self._live_lock:
            if self._enabled and self._live is None:
                # A new Live each time: after stop(), drawing continues below
                # whatever was printed in between.
                live = Live(
                    console=self.console,
                    get_renderable=self._render,
                    refresh_per_second=self.refresh_hz,
                    redirect_stdout=self._shares_terminal_with(sys.stdout),
                    redirect_stderr=self._shares_terminal_with(sys.stderr),
                )
                try:
                    live.start(refresh=True)
                except Exception:
                    # rich may leave a half-started display registered.
                    with contextlib.suppress(Exception):
                        live.stop()
                    raise
                self._live = live
                # The cursor is hidden while drawing; restore it even if the
                # program ends without stop().
                atexit.register(self.stop)
        return self

    def stop(self) -> None:
        """Paint the final state and stop drawing. Does nothing if not started."""
        with self._live_lock:
            live, self._live = self._live, None
            if live is not None:
                atexit.unregister(self.stop)
                try:
                    if self.console.is_jupyter:  # rich paints no final state there
                        live.refresh()
                finally:
                    live.stop()

    def _shares_terminal_with(self, stream: Any) -> bool:
        """Whether text printed to *stream* has to be moved above the bars.

        Not if it goes to a file or pipe, where it has to arrive, nor if the
        bars are drawn on some other stream.
        """
        if self.console.is_jupyter:
            return True
        return _is_tty(stream) and self.console.file in (sys.stdout, sys.stderr)

    def __enter__(self) -> "MultiPacmanProgress":
        return self.start()

    def __exit__(self, exc_type, *_) -> None:
        try:
            self.stop()
        except Exception:
            # A broken terminal must not hide the error that ended the block.
            if exc_type is None:
                raise

    # ------------------------------------------------------------------
    # Rendering (called by rich, mostly from its refresh thread)
    # ------------------------------------------------------------------

    def _render(self) -> Group:
        tasks = self._progress.tasks
        if self.layout == "install":
            return Group(*self._install_lines(tasks))
        return Group(*self._download_lines(tasks))

    def _mouth_open(self, percent: Optional[int], elapsed: float) -> bool:
        if self.mouth_hz is None:
            return (percent or 0) % 2 == 0
        return (elapsed * self.mouth_hz) % 1.0 < 0.5

    def _install_lines(self, tasks: List[Task]) -> Iterator[_Line]:
        digits = len(str(len(tasks)))
        for number, task in enumerate(tasks, 1):
            percent = _percent(task.completed, task.total)
            yield _Line(
                task.description,
                percent,
                self._mouth_open(percent, task.elapsed or 0.0),
                prefix=f"({number:{digits}d}/{len(tasks)}) ",
            )

    def _download_lines(self, tasks: List[Task]) -> Iterator[_Line]:
        for task in tasks:
            yield self._download_line(
                task.description, task.completed, task.total,
                task.speed or 0.0, task.elapsed or 0.0, task.finished_time,
            )

        totals = [task.total for task in tasks if task.total is not None]
        if len(tasks) < 2 or len(totals) < len(tasks):
            return
        done, running = [], []
        for task in tasks:
            (done if _percent(task.completed, task.total) == 100 else running).append(task)
        begin = min(t.start_time or 0.0 for t in tasks)
        duration = None
        if len(done) == len(tasks):
            duration = max((t.start_time or 0.0) + (t.finished_time or 0.0) for t in tasks) - begin
        digits = len(str(len(tasks)))
        yield self._download_line(
            f"Total ({len(done):{digits}d}/{len(tasks)})",
            sum(min(t.completed, t.total or 0) for t in tasks),
            sum(totals),
            sum(t.speed or 0.0 for t in running),
            tasks[0].get_time() - begin,
            duration,
        )

    def _download_line(self, label: str, completed: float, total: Optional[float],
                       rate: float, elapsed: float, duration: Optional[float]) -> _Line:
        percent = _percent(completed, total)
        if total is not None and percent == 100:
            completed = total
            duration = duration or 0.0
            # Count anything faster than a millisecond as one.
            rate = total / max(duration, 0.001)
            seconds: Optional[float] = duration + 0.5  # round to the nearest second
        elif total is not None and rate > 0:
            seconds = (total - completed) / rate
        else:
            seconds = None
        stats = f"{_size(completed)}  {_rate(rate)} {_clock(seconds)}"
        return _Line(label, percent, self._mouth_open(percent, elapsed), stats=stats)


def track(iterable: Iterable[T], label: str = "", total: Optional[float] = None,
          **options: Any) -> Iterator[T]:
    """Yield the items of *iterable* while showing a bar for them.

    *total* defaults to ``len(iterable)`` where that exists. *options* are
    those of :class:`MultiPacmanProgress`.
    """
    if total is None:
        try:
            total = len(iterable)  # type: ignore[arg-type]
        except TypeError:
            pass
    with MultiPacmanProgress(**options) as mp:
        bar = mp.add_bar(label, total)
        count = 0
        for item in iterable:
            yield item
            count += 1
            mp.update(bar, count)
        if total is None:  # known now
            mp._progress.update(bar, total=count)
