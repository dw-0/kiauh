# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

import os
from pathlib import Path
from subprocess import CalledProcessError, run
from tempfile import TemporaryDirectory

from components.moonraker.moonraker import Moonraker
from core.constants import NGINX_SITES_AVAILABLE
from core.logger import Logger
from extensions.base_extension import BaseExtension
from extensions.nginx_site import NginxSite, disable_default_site, has_default_site
from utils.common import check_install_dependencies
from utils.git_utils import GitException, git_clone_wrapper
from utils.input_utils import get_confirm, get_number_input
from utils.instance_utils import get_instances

UPDATE_SECTION = "[update_manager happy-hare-console]"


class HappyHareConsoleExtension(NginxSite, BaseExtension):
    site = NGINX_SITES_AVAILABLE / "happy-hare-console"
    default_port = 8090

    def _apply_port(self, port: int) -> None:
        # The Console installer manages both the nginx site and Mainsail link.
        self._run_installer(remove=False, reconfigure_port=port)

    def install_extension(self, **kwargs) -> None:
        self._run_installer(remove=False)

    def remove_extension(self, **kwargs) -> None:
        if get_confirm(
            "Remove Happy Hare Console, its nginx site and update entry?",
            default_choice=False,
            allow_go_back=True,
        ):
            self._run_installer(remove=True)

    def _run_installer(
        self, remove: bool, *, reconfigure_port: int | None = None
    ) -> None:
        try:
            instance = self._select_moonraker(remove)
            if instance is None and not remove:
                return

            options = ["-u"] if remove else []
            env = os.environ.copy()
            if instance:
                env["MOONRAKER_CONF"] = str(instance.cfg_file)
                env["MOONRAKER_SERVICE"] = instance.service_file_path.stem
                options.extend(["-m", str(instance.port or 7125)])
                Logger.print_info(f"Using {instance.cfg_file}")

            if reconfigure_port is not None:
                options = ["-y", "-p", str(reconfigure_port), *options]
            elif not remove:
                port = self.select_port(self.current_port())
                if port is None:
                    return
                options.extend(["-p", str(port)])
                # Installing nginx can enable a default site on port 80.
                check_install_dependencies({"nginx"})

            # Keep source separate from the web root managed by Moonraker.
            # The installer prints the actual site URL, including any port fallback.
            with TemporaryDirectory() as tmp:
                checkout = Path(tmp) / "Happy-Hare-Console"
                git_clone_wrapper(self.metadata["repo"] + ".git", checkout)
                command = ["sh", "install.sh", *options]
                if remove or not has_default_site():
                    run(command, cwd=checkout, env=env, check=True)
                    return

                # install.sh checks nginx ports before asking for confirmation.
                # Confirm here first so cancellation leaves the default site enabled.
                if reconfigure_port is None:
                    if not get_confirm(
                        "Disable the default nginx site, install the Console and reload services?",
                        default_choice=False,
                        allow_go_back=True,
                    ):
                        return
                    command.insert(2, "-y")
                with disable_default_site():
                    run(command, cwd=checkout, env=env, check=True)
                    if not self.site.is_file():
                        raise OSError("Console installer did not create the nginx site")
        except (GitException, CalledProcessError, OSError, ValueError) as exc:
            Logger.print_error(f"Happy Hare Console installer failed:\n{exc}")

    @staticmethod
    def _select_moonraker(remove: bool) -> Moonraker | None:
        instances: list[Moonraker] = get_instances(Moonraker)
        available = [mr for mr in instances if mr.cfg_file.is_file()]
        if not available:
            Logger.print_warn("No Moonraker configuration found.")
            return None

        # The Console has one nginx site. Reuse its existing printer on reinstall.
        for mr in available:
            if UPDATE_SECTION in mr.cfg_file.read_text().splitlines():
                return mr
        if remove:
            # No registered instance. The script can still remove the site.
            return None
        if len(available) == 1:
            return available[0]

        for index, mr in enumerate(available, 1):
            Logger.print_info(f"{index}) {mr.cfg_file}")
        choice = get_number_input(
            "Select the Moonraker instance for Happy Hare Console",
            min_value=1,
            max_value=len(available),
            allow_go_back=True,
        )
        return available[choice - 1] if choice is not None else None
