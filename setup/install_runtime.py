#!/usr/bin/env python3
"""Install the pinned backend in this Linux user's ~/.local/bin."""

import argparse
import hashlib
import platform
import shutil
import subprocess
import urllib.request
from pathlib import Path

VERSION = "0.39.1"
ASSETS = {
    "x86_64": (
        "agent-browser-linux-x64",
        "6906d3a2a67b05809932a93d99e53d1132373f0a52a617b2d6032dbb954df6fc",
    ),
    "aarch64": (
        "agent-browser-linux-arm64",
        "9d8fdc586056df65747927ae166157c83af91b52cea287175e5544afd2591d33",
    ),
}


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--install-display-service",
        action="store_true",
        help="Install and start a systemd USER service on display :99",
    )
    p.add_argument(
        "--skip-browser-download",
        action="store_true",
        help="Use an already installed Chrome executable instead",
    )
    args = p.parse_args()
    if platform.system() != "Linux" or platform.machine() not in ASSETS:
        p.error("This installer supports Linux x86_64 and aarch64")
    asset, expected = ASSETS[platform.machine()]
    binary = Path.home() / ".local/bin/agent-browser"
    binary.parent.mkdir(parents=True, exist_ok=True)
    if (
        not binary.exists()
        or hashlib.sha256(binary.read_bytes()).hexdigest() != expected
    ):
        print(f"Downloading agent-browser {VERSION} ({asset})", flush=True)
        url = f"https://github.com/vercel-labs/agent-browser/releases/download/v{VERSION}/{asset}"
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise RuntimeError(
                "Downloaded binary checksum does not match the release manifest"
            )
        tmp = binary.with_suffix(".download")
        tmp.write_bytes(data)
        tmp.chmod(0o755)
        tmp.replace(binary)
    subprocess.run([str(binary), "--version"], check=True)
    if not args.skip_browser_download:
        if platform.machine() == "aarch64":
            print(
                "ARM64: install a supported system Chromium and set chrome_path in BrowserKit; Chrome for Testing is x64 on Linux."
            )
        else:
            subprocess.run([str(binary), "install"], check=True)
    if args.install_display_service:
        missing = [
            name
            for name in ("Xvfb", "xauth", "openbox", "systemctl")
            if not shutil.which(name)
        ]
        if missing:
            raise RuntimeError("Install these first: " + ", ".join(missing))
        target = Path.home() / ".local/share/astrbot-browserkit"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(
            Path(__file__).with_name("virtual_display.py"),
            target / "virtual_display.py",
        )
        units = Path.home() / ".config/systemd/user"
        units.mkdir(parents=True, exist_ok=True)
        unit = units / "astrbot-browserkit-display.service"
        unit.write_text(
            """[Unit]
Description=AstrBot BrowserKit virtual X11 display

[Service]
Type=simple
ExecStart=/usr/bin/python3 %h/.local/share/astrbot-browserkit/virtual_display.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
""",
            encoding="utf-8",
        )
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
        subprocess.run(
            ["systemctl", "--user", "enable", "--now", unit.name], check=True
        )
        print("Virtual display service started: :99")
    print("Backend:", binary)
    print(
        "Set the executable path in BrowserKit, reload the plugin, and ask the bot to open a page."
    )


if __name__ == "__main__":
    main()
