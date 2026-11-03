# pacmanpy

Pac-Man style console progress bars, in the look of Arch Linux / EndeavourOS
`pacman` (with `ILoveCandy`). Several bars can run at once and are redrawn
in place from a background thread. Single module, standard library only.

```
installing foo   00:05 [----C o  o  o  o  o  o  o  o  o  o  ]  12%
downloading bar  00:12 [------------------------------------------] 100%
```

## Install

```bash
pip install "pacman-prog-bar @ git+https://github.com/YahyaShubbak/pacmanpy.git"
```

Pin a commit (`...pacmanpy.git@<sha>`) when another project depends on it.
Python 3.8 or newer.

## Usage

```python
from pacman_prog_bar import MultiPacmanProgress

with MultiPacmanProgress() as mp:
    bar = mp.add_bar("Downloading", total=1000)
    for i in range(1000):
        mp.update(bar, i + 1)  # thread-safe, call from any thread
```

Without the context manager: `add_bar()` → `start()` → `update()` → `stop()`.
`refresh_hz` (default 15) sets the repaint rate, `mouth_hz` (default 3) the
mouth animation. `python demo.py` shows three bars in parallel.

- Output only goes to a terminal: when the stream is not a TTY (pipe, file,
  CI log), nothing is drawn, so callers can print their own plain progress.
- `NO_COLOR=1` turns the orange Pac-Man off.
- Labels are shortened so a bar never wraps in a narrow terminal.

## Windows

The bars use ANSI escape sequences (colour and cursor movement). Windows
Terminal handles them out of the box. The classic console (`conhost`,
default on Windows 10) shows them as `←[...` garbage unless the calling
program enables virtual terminal processing first, e.g. with
`os.system("")` or `SetConsoleMode(..., ENABLE_VIRTUAL_TERMINAL_PROCESSING)`.

## License

MIT, see [LICENSE](LICENSE).
