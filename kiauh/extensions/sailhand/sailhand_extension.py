# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#  Copyright (C) 2026 Frank Roth <github.com/freakydude>                  #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  It integrates Sailhand:                                                #
#  https://github.com/freakydude/sailhand                                 #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

from pathlib import Path
from subprocess import CalledProcessError, run
from tempfile import TemporaryDirectory
from typing import List

from components.klipperscreen import (
    KLIPPERSCREEN_SERVICE_FILE,
    KLIPPERSCREEN_SERVICE_NAME,
)
from components.moonraker.moonraker import Moonraker
from core.instance_manager.instance_manager import InstanceManager
from core.logger import DialogType, Logger
from core.services.backup_service import BackupService
from core.simple_config_parser.simple_config_parser import SimpleConfigParser
from extensions.base_extension import BaseExtension
from extensions.sailhand import (
    SAILHAND_SERVICE_NAME,
    SAILHAND_SETUP_SCRIPT_NAME,
    SAILHAND_SETUP_SCRIPT_URL,
    SAILHAND_UNINSTALL_SCRIPT,
    SAILHAND_UPDATER_SECTION_NAME,
)
from utils.common import check_install_dependencies, moonraker_exists
from utils.fs_utils import check_file_exist
from utils.input_utils import get_confirm, get_number_input
from utils.instance_utils import get_instances
from utils.sys_utils import cmd_sysctl_service, download_file

DEFAULT_MOONRAKER_PORT = 7125


# noinspection PyMethodMayBeStatic
class SailhandExtension(BaseExtension):
    """
    Sailhand's own scripts pick the build for the architecture, install the system
    packages and create the service, the udev and polkit rules and the update
    manager entry. This extension selects the Moonraker instance, backs up
    moonraker.conf and takes care of an installed KlipperScreen.
    """

    def install_extension(self, **kwargs) -> None:
        Logger.print_status("Installing Sailhand ...")

        mr_instances: List[Moonraker] = moonraker_exists("Sailhand")
        if not mr_instances:
            return

        if not self._confirm_install():
            Logger.print_info("Exiting Sailhand installation ...")
            return

        # A second installation would leave the update manager entry of the first
        # one behind, so an existing one keeps its instance.
        moonraker = self._registered_instance(mr_instances) or self._select_instance(
            mr_instances
        )
        if moonraker is None:
            Logger.print_info("Exiting Sailhand installation ...")
            return

        disable_klipperscreen = self._confirm_disable_klipperscreen()
        port = moonraker.port or DEFAULT_MOONRAKER_PORT

        try:
            BackupService().backup_moonraker_conf()
            self._run_setup(moonraker, ["-m", f"http://127.0.0.1:{port}"])
            if disable_klipperscreen:
                cmd_sysctl_service(KLIPPERSCREEN_SERVICE_NAME, "stop")
                cmd_sysctl_service(KLIPPERSCREEN_SERVICE_NAME, "disable")
                cmd_sysctl_service(SAILHAND_SERVICE_NAME, "restart")
        except (CalledProcessError, OSError) as e:
            Logger.print_error(f"Error during Sailhand installation:\n{e}")
            return

        Logger.print_dialog(
            DialogType.SUCCESS,
            [
                "Sailhand successfully installed!",
                "\n\n",
                "It starts on the display at every boot. New versions also appear "
                "in the update manager of Mainsail and Fluidd.",
            ],
            margin_bottom=1,
        )

    def update_extension(self, **kwargs) -> None:
        Logger.print_status("Updating Sailhand ...")

        if not check_file_exist(SAILHAND_UNINSTALL_SCRIPT):
            Logger.print_info("Sailhand does not seem to be installed! Skipping ...")
            return

        moonraker = self._registered_instance(get_instances(Moonraker))
        if moonraker is None:
            Logger.print_warn(
                "Sailhand is not registered in any moonraker.conf! Skipping ..."
            )
            return

        try:
            BackupService().backup_moonraker_conf()
            # without -m the installer keeps the configured Moonraker address
            self._run_setup(moonraker, [])
        except (CalledProcessError, OSError) as e:
            Logger.print_error(f"Error during Sailhand update:\n{e}")
            return

        Logger.print_ok("Sailhand updated successfully.", end="\n\n")

    def remove_extension(self, **kwargs) -> None:
        Logger.print_status("Removing Sailhand ...")

        if not check_file_exist(SAILHAND_UNINSTALL_SCRIPT):
            Logger.print_info("Sailhand does not seem to be installed! Skipping ...")
            return

        if not get_confirm(
            "Do you really want to remove Sailhand?",
            default_choice=True,
            allow_go_back=True,
        ):
            Logger.print_info("Exiting Sailhand removal ...")
            return

        moonraker = self._registered_instance(get_instances(Moonraker))
        command = ["bash", SAILHAND_UNINSTALL_SCRIPT.as_posix()]
        if moonraker is not None:
            command.extend(["-d", moonraker.data_dir.as_posix()])

        try:
            BackupService().backup_moonraker_conf()
            run(command, check=True)
            self._restart_named_instance(moonraker)
            if check_file_exist(KLIPPERSCREEN_SERVICE_FILE) and get_confirm(
                "KlipperScreen is installed. Enable and start it?"
            ):
                cmd_sysctl_service(KLIPPERSCREEN_SERVICE_NAME, "enable")
                cmd_sysctl_service(KLIPPERSCREEN_SERVICE_NAME, "start")
        except (CalledProcessError, OSError) as e:
            Logger.print_error(f"Error during Sailhand removal:\n{e}")
            return

        Logger.print_ok("Sailhand removed successfully.", end="\n\n")

    def _confirm_install(self) -> bool:
        Logger.print_dialog(
            DialogType.INFO,
            [
                "Sailhand runs fullscreen on the display of this host. "
                "The installer will:",
                "● install the required system packages, e.g. the kiosk 'cage'",
                "● install the latest release to ~/sailhand",
                "● create the service 'sailhand' on tty1 in place of the login prompt",
                "● add udev and polkit rules for brightness, touch and network "
                "settings, and add your user to the groups they need",
                "● add Sailhand to the Moonraker update manager and restart Moonraker",
            ],
            margin_bottom=1,
        )
        return bool(
            get_confirm(
                "Continue Sailhand installation?",
                default_choice=True,
                allow_go_back=True,
            )
        )

    def _confirm_disable_klipperscreen(self) -> bool:
        if not check_file_exist(KLIPPERSCREEN_SERVICE_FILE):
            return False

        Logger.print_dialog(
            DialogType.ATTENTION,
            [
                "KlipperScreen is installed. Only one of them can use the display "
                "of this host.",
                "\n\n",
                "KlipperScreen stays installed and can be enabled again when "
                "Sailhand is removed.",
            ],
        )
        return bool(get_confirm("Stop and disable KlipperScreen?"))

    def _select_instance(self, instances: List[Moonraker]) -> Moonraker | None:
        if len(instances) == 1:
            return instances[0]

        Logger.print_info("Sailhand connects to one Moonraker instance:")
        for i, instance in enumerate(instances, start=1):
            print(f"{i}) {instance.data_dir.name}")
        selection = get_number_input(
            "Select the Moonraker instance for Sailhand",
            min_value=1,
            max_value=len(instances),
            default=1,
            allow_go_back=True,
        )
        return None if selection is None else instances[selection - 1]

    def _registered_instance(self, instances: List[Moonraker]) -> Moonraker | None:
        for instance in instances:
            if self._read_config(instance).has_section(SAILHAND_UPDATER_SECTION_NAME):
                return instance
        return None

    def _read_config(self, instance: Moonraker) -> SimpleConfigParser:
        scp = SimpleConfigParser()
        if instance.cfg_file.is_file():
            scp.read_file(instance.cfg_file)
        return scp

    def _run_setup(self, moonraker: Moonraker, options: List[str]) -> None:
        # only KIAUH's global dependencies, which the setup script needs for the
        # download; Sailhand's installer takes care of its own packages
        check_install_dependencies()

        channel = self._read_config(moonraker).getval(
            SAILHAND_UPDATER_SECTION_NAME, "channel", fallback="stable"
        )
        with TemporaryDirectory() as tmp_dir:
            script = Path(tmp_dir).joinpath(SAILHAND_SETUP_SCRIPT_NAME)
            download_file(SAILHAND_SETUP_SCRIPT_URL, script, show_progress=False)
            run(
                [
                    "bash",
                    script.as_posix(),
                    "-d",
                    moonraker.data_dir.as_posix(),
                    "-c",
                    channel,
                    *options,
                ],
                check=True,
            )
        self._restart_named_instance(moonraker)

    def _restart_named_instance(self, moonraker: Moonraker | None) -> None:
        # Sailhand's scripts restart 'moonraker.service' only
        if moonraker is not None and moonraker.suffix:
            InstanceManager.restart(moonraker)
