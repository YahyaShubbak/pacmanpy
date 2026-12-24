"""Demo: a fake system update in the style of EndeavourOS / Arch pacman.

Run:
    python demo.py

Disable colours:
    NO_COLOR=1 python demo.py
"""

import random
import threading
import time

from pacman_prog_bar import MultiPacmanProgress

MIB = 1024 * 1024

# (package, download size in bytes, simulated download time in seconds)
PACKAGES = [
    ("archlinux-keyring-20261201-1-any", 1.2 * MIB, 1.5),
    ("linux-firmware-20261110-1-any", 310.0 * MIB, 6.0),
    ("python-3.14.10-1-x86_64", 14.5 * MIB, 3.5),
]


def _download(mp: MultiPacmanProgress, bar: int, size: float, duration: float) -> None:
    steps = int(duration * 25)
    for _ in range(steps):
        time.sleep(duration / steps * random.uniform(0.5, 1.5))
        mp.advance(bar, size / steps)
    mp.update(bar, size)


def main() -> None:
    print(":: Retrieving packages...")
    with MultiPacmanProgress(layout="download") as mp:
        threads = [
            threading.Thread(target=_download, args=(mp, mp.add_bar(name, size), size, duration))
            for name, size, duration in PACKAGES
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    print(":: Processing package changes...")
    with MultiPacmanProgress() as mp:
        names = [name.rsplit("-", 3)[0] for name, _, _ in PACKAGES]
        bars = [mp.add_bar(f"upgrading {name}", total=100) for name in names]
        for bar in bars:
            for _ in range(100):
                time.sleep(0.015)
                mp.advance(bar)


if __name__ == "__main__":
    main()
