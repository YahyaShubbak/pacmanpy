# pacmanpy

Progress bars for Python that look like `pacman` on EndeavourOS / Arch Linux
with `ILoveCandy` enabled. Several bars can run at once.

```
:: Retrieving packages...
 archlinux-keyring-20261201-... 1228.8 KiB   811 KiB/s 00:02 [--------------------------------] 100%
 linux-firmware-20261110-1-any   136.4 MiB  49.6 MiB/s 00:03 [-------------co  o  o  o  o  o  ]  43%
 Total (1/2)                     137.6 MiB  49.6 MiB/s 00:03 [-------------Co  o  o  o  o  o  ]  44%

:: Processing package changes...
(1/2) upgrading archlinux-keyring                            [--------------------------------] 100%
(2/2) upgrading linux-firmware                               [---------------------C o  o  o  ]  68%
```

## Install

```bash
pip install "pacman-prog-bar @ git+https://github.com/YahyaShubbak/pacmanpy.git"
```

Pin a commit (`...pacmanpy.git@<sha>`) when another project depends on it.
Needs Python 3.8 or newer and [rich](https://github.com/Textualize/rich),
which pip installs along with it.

## Usage

Around a loop:

```python
from pacman_prog_bar import track

for item in track(items, "processing items"):
    ...
```

Several bars, updated from any thread:

```python
from pacman_prog_bar import MultiPacmanProgress

with MultiPacmanProgress(layout="download") as mp:
    bar = mp.add_bar("linux-firmware", total=size_in_bytes)
    mp.advance(bar, len(chunk))    # add to the progress
    mp.update(bar, bytes_so_far)   # or set it
```

Without the context manager: `add_bar()` → `start()` → `update()` → `stop()`.
`python demo.py` shows both layouts.

| Option | Meaning |
|---|---|
| `layout="install"` | `(1/3) label [bar]`, the default |
| `layout="download"` | Size, rate and remaining time; totals are bytes. Finished downloads show average rate and duration. Two or more get a "Total" line. |
| `refresh_hz=15` | Repaints per second |
| `mouth_hz=None` | The mouth moves once per percent, as in pacman. A number makes it move by time instead, in cycles per second. |
| `stream=None` | Where to draw, `sys.stdout` by default |

A `total` of `None` means unknown: the bar then shows `?%`.

## Good to know

- **Other output:** `print()` works while bars are running and appears above
  them; `mp.print()` does the same without wrapping long lines. Log handlers created before `start()` write past the bars; use
  `RichHandler(console=mp.console)` from `rich.logging` for those.
- **No terminal, no bars:** nothing is drawn into a pipe, file or CI log, so
  callers can print their own plain progress.
- **Errors in a `track()` loop:** if you catch an exception from the loop body
  and carry on, the bar may keep running for a while. Use `MultiPacmanProgress`
  with `with` there, which always stops it.
- **`NO_COLOR=1`** turns the colours off.
- **Processes:** the object cannot be passed to another process. Send the
  progress back and call `update()` in the main process.
- **One at a time:** two `MultiPacmanProgress` objects drawing to the same
  terminal at once overwrite each other. Add the bars to one object instead.

## License

MIT, see [LICENSE](LICENSE). Not affiliated with pacman; the look is
reimplemented, no pacman code is used.
