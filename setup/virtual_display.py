#!/usr/bin/env python3
"""Authenticated virtual X11 desktop. Run as the same Linux user as AstrBot."""

import os
import secrets
import shutil
import signal
import subprocess
import time
from pathlib import Path


def main():
    directory = Path.home() / ".local/share/astrbot-browserkit"
    directory.mkdir(parents=True, exist_ok=True)
    auth = directory / "Xauthority"
    for binary in ("Xvfb", "xauth", "openbox"):
        if not shutil.which(binary):
            raise RuntimeError(f"Missing {binary}; install xvfb xauth openbox first")
    if Path("/tmp/.X11-unix/X99").exists():
        raise RuntimeError(
            "Display :99 already exists. Use it explicitly or choose another display; no existing display was stopped."
        )
    auth.touch(mode=0o600, exist_ok=True)
    auth.chmod(0o600)
    subprocess.run(
        ["xauth", "-f", str(auth), "add", ":99", ".", secrets.token_hex(16)], check=True
    )
    env = {**os.environ, "DISPLAY": ":99", "XAUTHORITY": str(auth)}
    xvfb = subprocess.Popen(
        [
            "Xvfb",
            ":99",
            "-screen",
            "0",
            "1440x1000x24",
            "-nolisten",
            "tcp",
            "-auth",
            str(auth),
        ]
    )
    wm = None

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        for _ in range(50):
            if xvfb.poll() is not None:
                raise RuntimeError("Xvfb exited during startup")
            if Path("/tmp/.X11-unix/X99").exists():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Xvfb did not become ready")
        wm = subprocess.Popen(["openbox"], env=env)
        while xvfb.poll() is None and wm.poll() is None:
            time.sleep(1)
        raise RuntimeError("Virtual display or window manager exited")
    except KeyboardInterrupt:
        pass
    finally:
        for process in (wm, xvfb):
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
