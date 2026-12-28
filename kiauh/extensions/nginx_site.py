# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path
from subprocess import CalledProcessError, run
from typing import Iterator
from uuid import uuid4

from components.webui_client.client_dialogs import print_client_port_select_dialog
from core.constants import NGINX_CONFD, NGINX_SITES_ENABLED
from core.logger import Logger
from utils.input_utils import get_number_input

LISTEN = re.compile(
    r"^(?P<prefix>[ \t]*listen[ \t]+(?:[^\s;]+:)?)(?P<port>\d+)(?=[\s;])", re.MULTILINE
)


def has_default_site() -> bool:
    default = NGINX_SITES_ENABLED / "default"
    return default.is_symlink() or default.is_file()


@contextmanager
def disable_default_site() -> Iterator[None]:
    """Keep the enabled entry outside the nginx include glob until reload succeeds."""
    if not has_default_site():
        yield
        return

    default = NGINX_SITES_ENABLED / "default"
    backup = NGINX_SITES_ENABLED.parent / f".kiauh-default-{uuid4().hex}"
    run(["sudo", "mv", default, backup], check=True)
    try:
        yield
    except BaseException:
        run(["sudo", "mv", backup, default], check=True)
        raise
    else:
        run(["sudo", "rm", "-f", backup], check=True)


class NginxSite:
    """Optional port controls for extensions with a single nginx site."""

    site: Path
    default_port: int
    metadata: dict

    def current_port(self) -> int | None:
        try:
            ports = {int(m["port"]) for m in LISTEN.finditer(self.site.read_text())}
        except FileNotFoundError:
            return None
        if len(ports) != 1:
            raise ValueError(f"Expected one listen port in {self.site}")
        return ports.pop()

    def select_port(self, current: int | None) -> int | None:
        used = set()
        for path in [
            *NGINX_SITES_ENABLED.glob("*"),
            *NGINX_CONFD.glob("*.conf"),
            NGINX_CONFD.parent / "nginx.conf",
        ]:
            if path == NGINX_SITES_ENABLED / "default":
                continue
            if path.is_file() and path.resolve() != self.site.resolve():
                used.update(int(m["port"]) for m in LISTEN.finditer(path.read_text()))
        default = current or self.default_port
        while default in used and default <= 65535:
            default += 1
        if default > 65535:
            raise ValueError("No available port above the default")
        name = self.metadata["display_name"]
        print_client_port_select_dialog(name, default, sorted(used))
        while True:
            port = get_number_input(
                f"Configure {name} for port",
                min_value=80,
                max_value=65535,
                default=default,
                allow_go_back=True,
            )
            if port not in used:
                return port
            Logger.print_error(
                "This port is already in use. Please select another one."
            )

    def change_listen_port(self, **kwargs) -> None:
        try:
            current = self.current_port()
            if current is None:
                Logger.print_warn("Install the extension first.")
                return
            port = self.select_port(current)
            if port is None or port == current:
                return
            self._apply_port(port)
        except (CalledProcessError, OSError, ValueError) as exc:
            Logger.print_error(f"Port reconfiguration failed: {exc}")

    def _apply_port(self, port: int) -> None:
        original = self.site.read_text()
        updated = LISTEN.sub(lambda m: m["prefix"] + str(port), original)
        with disable_default_site():
            try:
                self._write_site(updated)
                run(["sudo", "nginx", "-t"], check=True)
                run(["sudo", "systemctl", "reload", "nginx"], check=True)
            except (CalledProcessError, OSError):
                self._write_site(original)
                raise
        Logger.print_ok(f"{self.metadata['display_name']} now listens on port {port}.")

    def _write_site(self, content: str) -> None:
        run(
            ["sudo", "tee", str(self.site)],
            input=content,
            text=True,
            capture_output=True,
            check=True,
        )
