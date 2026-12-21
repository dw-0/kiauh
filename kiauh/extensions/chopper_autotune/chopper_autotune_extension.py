# Adapted from https://github.com/anton-vinogradov/chopper-autotune
# See LICENSE.txt for the original MIT license.

"""Connect KIAUH's instance discovery and command runner to the Chopper installer."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import urllib.request
from http.client import HTTPException
from pathlib import Path

from components.klipper.klipper import Klipper
from components.moonraker.moonraker import Moonraker
from core.logger import Logger
from core.simple_config_parser.simple_config_parser import SimpleConfigParser
from extensions.base_extension import BaseExtension
from utils.fs_utils import get_data_dir
from utils.input_utils import get_confirm
from utils.instance_utils import get_instances
from utils.sys_utils import run

MIN_PYTHON = (3, 9)
PROJECT = "https://github.com/anton-vinogradov/chopper-autotune"
SETUP = PROJECT + "/blob/main/docs/SETUP.md#installation-and-removal"


def _check_moonraker_config(env_file: Path) -> None:
    # /server/config reports the main filename relative to its own directory.
    # An explicit path could select a different file with the same name.
    if not env_file.is_file():
        raise RuntimeError(f"Cannot verify Moonraker startup settings in {env_file}.")
    for setting in shlex.split(env_file.read_text(), comments=True):
        name, _, value = setting.partition("=")
        if name == "MOONRAKER_CONFIG_PATH" or (
            name == "MOONRAKER_ARGS"
            and any(arg.startswith(("-c", "--config")) for arg in shlex.split(value))
        ):
            raise RuntimeError(
                f"Chopper requires the default config path. Check {env_file}."
            )

    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:7125/server/config", timeout=2
        ) as response:
            files = json.load(response)["result"]["files"]
            active = files[0]["filename"]
    except (OSError, HTTPException, LookupError, TypeError, ValueError) as error:
        raise RuntimeError(
            "Could not verify the active Moonraker config on port 7125."
        ) from error
    if active != "moonraker.conf":
        raise RuntimeError("Moonraker must use moonraker.conf as its main config.")


def _target() -> Path:
    printers: list[Klipper] = get_instances(Klipper)
    servers: list[Moonraker] = get_instances(Moonraker)
    if len(printers) != 1 or len(servers) != 1:
        raise RuntimeError(
            "Chopper requires exactly one Klipper and one Moonraker instance."
        )
    printer, server = printers[0], servers[0]
    data = Path.home() / "printer_data"
    config = data / "config"
    # KIAUH v6 derives Moonraker's base directory from the Klipper service.
    # Check Moonraker's own service file too.
    if (
        printer.suffix
        or server.suffix
        or server.port not in (None, 7125)
        or get_data_dir(Moonraker, "") != data
        or printer.cfg_file != config / "printer.cfg"
        or server.cfg_file != config / "moonraker.conf"
        or not printer.cfg_file.is_file()
        or not server.cfg_file.is_file()
    ):
        raise RuntimeError(
            "Expected klipper.service and moonraker.service on port 7125 "
            "with printer.cfg and moonraker.conf in ~/printer_data/config."
        )
    klippy = (printer.klipper_dir / "klippy").resolve()
    kalico = Path.home() / "kalico/klippy"
    if (
        not (klippy / "extras").is_dir()
        or ((kalico / "extras").is_dir() and kalico.resolve() != klippy)
        or Path(os.environ.get("KLIPPY_DIR", klippy)).expanduser().resolve() != klippy
    ):
        raise RuntimeError(
            "Cannot identify a single active klippy/extras directory. "
            "Check Klipper and Kalico paths."
        )
    _check_moonraker_config(server.env_file)
    return klippy


def _check_installation(action: str) -> None:
    if action == "Install":
        return
    repo = Path.home() / "chopper-autotune"
    if not repo.is_dir():
        raise RuntimeError("No ~/chopper-autotune checkout. Choose Install first.")
    if action == "Update":
        # Removal keeps the checkout and may keep the link for other includes.
        config = Path.home() / "printer_data/config"
        macros = config / "chopper_autotune.cfg"
        printer = SimpleConfigParser()
        printer.read_file(config / "printer.cfg")
        if (
            not macros.is_symlink()
            or not macros.is_file()
            or macros.resolve() != (repo / macros.name).resolve()
            or not printer.has_section("include chopper_autotune.cfg")
        ):
            raise RuntimeError(
                "Chopper macros are not installed. Choose Install to enable them."
            )


def _confirm(action: str) -> bool:
    Logger.print_warn(
        "Keep the printer idle and the print queue empty until setup finishes."
    )
    if action == "Remove":
        question = "Remove Chopper integration and keep measurements and backups?"
    else:
        Logger.print_info(
            "Setup installs packages and shell commands, updates printer.cfg and "
            "moonraker.conf, and enables FORCE_MOVE unless you override it. "
            "Restarting services requires separate confirmation."
        )
        question = f"{action} Chopper Autotune?"
    return bool(get_confirm(question, default_choice=False))


def _download(source: Path) -> None:
    # Older uninstallers can restart Klipper even with --no-restart.
    url = PROJECT + ".git"
    run(
        [
            "git",
            "clone",
            "--branch",
            "main",
            "--single-branch",
            "--depth",
            "1",
            "--no-tags",
            url,
            str(source),
        ],
        check=True,
    )

    def git(*args: str) -> str:
        return run(
            ["git", "-C", str(source), *args],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
        ).stdout.strip()

    if (
        Path(git("rev-parse", "--show-toplevel")).resolve() != source.resolve()
        or git("remote", "get-url", "--all", "origin") != url
        or git("rev-parse", "HEAD") != git("rev-parse", "refs/remotes/origin/main")
        or git("status", "--porcelain", "--untracked-files=all")
    ):
        raise RuntimeError("Could not verify the downloaded Chopper main branch.")


def _restart(source: Path, env: dict) -> None:
    ready = Path(env["CHOPPER_RESTART_FILE"])
    if (
        not ready.is_file()
        or "CI" in env
        or env.get("CHOPPER_SMOKE_THROWAWAY") == "1"
        or not sys.stdin.isatty()
    ):
        Logger.print_warn(
            "No automatic restart. Review the installer output before restarting manually."
        )
        return
    services = ready.read_text().splitlines()
    if services not in (
        ["klipper", "moonraker"],
        ["klipper", "moonraker", "KlipperScreen"],
    ):
        raise RuntimeError(
            "Cannot match the active services to KIAUH. Check them before restarting."
        )
    if not get_confirm(f"Restart {', '.join(services)} now?", default_choice=False):
        Logger.print_info(
            "When the printer is idle, run sudo systemctl try-restart "
            + " ".join(services)
        )
        return
    # Keep temporary installer imports out of the long-running menu process.
    helper = Path(__file__).with_name("restart.py")
    run(
        [sys.executable, "-IB", str(helper), str(source), *services],
        env=env,
        check=True,
    )


class ChopperAutotuneExtension(BaseExtension):
    def install_extension(self, **kwargs) -> None:
        self._apply("Install")

    def update_extension(self, **kwargs) -> None:
        self._apply("Update")

    def remove_extension(self, **kwargs) -> None:
        self._apply("Remove")

    def _apply(self, action: str) -> None:
        step = action
        try:
            if sys.version_info < MIN_PYTHON or os.geteuid() == 0:
                raise RuntimeError(
                    "Run KIAUH as the printer user with Python 3.9 or newer."
                )
            klippy = _target()
            _check_installation(action)
            if not _confirm(action):
                return
            with tempfile.TemporaryDirectory(prefix="chopper-") as temp:
                source = Path(temp) / "source"
                Logger.print_status("Downloading Chopper Autotune from GitHub...")
                _download(source)
                if _target() != klippy:
                    raise RuntimeError(
                        "The firmware changed during download. Check the active instance."
                    )
                _check_installation(action)
                ready = Path(temp) / "services"
                env = dict(
                    os.environ, KLIPPY_DIR=str(klippy), CHOPPER_RESTART_FILE=str(ready)
                )
                script = "uninstall.sh" if action == "Remove" else "scripts/get.sh"
                run(["bash", str(source / script), "--no-restart"], env=env, check=True)
                if action == "Remove":
                    Logger.print_info(
                        "Kept ~/chopper-autotune, the shared shell module, backups "
                        "and ~/printer_data/config/chopper-autotune/ with all measurements."
                    )
                step = "Restart"
                _restart(source, env)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            Logger.print_error(f"{step} stopped. {exc}")
            Logger.print_info(
                f"Review the output above. For manual setup with KLIPPY_DIR see {SETUP}"
            )
