# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#  Copyright (C) 2026 Frank Roth <github.com/freakydude>                  #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

import json
from pathlib import Path
from subprocess import CalledProcessError
from types import SimpleNamespace
from typing import List

import pytest
from extensions import EXTENSION_ROOT
from extensions.sailhand.sailhand_extension import SailhandExtension

MODULE = "extensions.sailhand.sailhand_extension"
UPDATER_SECTION = "[update_manager sailhand]\ntype: zip\nchannel: {channel}\n"


class Host:
    """Records what the extension would do on the printer host."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.instances: List[SimpleNamespace] = []
        self.scripts: List[List[str]] = []
        self.services: List[str] = []
        self.confirms: List[str] = []
        self.declined: List[str] = []
        self.errors: List[str] = []
        self.selection: int | None = 1
        self.backups = 0
        self.script_fails = False

        self.uninstall_script = tmp_path.joinpath("sailhand", "uninstall.sh")
        self.klipperscreen = tmp_path.joinpath("KlipperScreen.service")

        host = self

        class FakeBackupService:
            def backup_moonraker_conf(self) -> None:
                host.backups += 1

        class FakeInstanceManager:
            @staticmethod
            def restart(instance: SimpleNamespace) -> None:
                host.services.append(f"restart moonraker-{instance.suffix}")

        for name, value in {
            "moonraker_exists": lambda _: self.instances,
            "get_instances": lambda _: self.instances,
            "get_confirm": self._confirm,
            "get_number_input": lambda *_, **__: self.selection,
            "check_install_dependencies": lambda: None,
            "download_file": lambda *_, **__: None,
            "run": self._run,
            "cmd_sysctl_service": lambda n, a: self.services.append(f"{a} {n}"),
            "BackupService": FakeBackupService,
            "InstanceManager": FakeInstanceManager,
            "SAILHAND_UNINSTALL_SCRIPT": self.uninstall_script,
            "KLIPPERSCREEN_SERVICE_FILE": self.klipperscreen,
        }.items():
            monkeypatch.setattr(f"{MODULE}.{name}", value)
        monkeypatch.setattr(f"{MODULE}.Logger.print_error", self.errors.append)

    def add_instance(
        self, suffix: str = "", port: int | None = 7125, channel: str | None = None
    ) -> SimpleNamespace:
        name = f"printer_{suffix}_data" if suffix else "printer_data"
        data_dir = self.tmp_path.joinpath(name)
        data_dir.mkdir()
        cfg_file = data_dir.joinpath("moonraker.conf")
        cfg_file.write_text(
            UPDATER_SECTION.format(channel=channel) if channel else "[server]\n"
        )
        instance = SimpleNamespace(
            suffix=suffix, port=port, data_dir=data_dir, cfg_file=cfg_file
        )
        self.instances.append(instance)
        return instance

    def set_installed(self) -> None:
        self.uninstall_script.parent.mkdir()
        self.uninstall_script.touch()

    def _confirm(self, question: str, *_, **__) -> bool:
        self.confirms.append(question)
        return not any(text in question for text in self.declined)

    def _run(self, command: List[str], check: bool) -> None:
        assert check
        # the setup script lies in a temporary directory
        self.scripts.append([command[0], Path(command[1]).name, *command[2:]])
        if self.script_fails:
            raise CalledProcessError(1, command)


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Host:
    return Host(monkeypatch, tmp_path)


@pytest.fixture
def extension() -> SailhandExtension:
    return SailhandExtension({})


def test_metadata_index_is_unique() -> None:
    indices = [
        json.loads(file.read_text())["metadata"]["index"]
        for file in EXTENSION_ROOT.glob("*/metadata.json")
    ]
    assert len(indices) == len(set(indices))


class TestInstall:
    def test_requires_moonraker(self, host: Host, extension: SailhandExtension) -> None:
        extension.install_extension()
        assert host.scripts == []

    def test_does_nothing_when_declined(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance()
        host.declined = ["Continue Sailhand installation"]
        extension.install_extension()
        assert host.scripts == []
        assert host.backups == 0

    def test_single_instance(self, host: Host, extension: SailhandExtension) -> None:
        mr = host.add_instance(port=7130)
        extension.install_extension()
        assert host.backups == 1
        assert host.scripts == [
            [
                "bash",
                "get-sailhand.sh",
                "-d",
                mr.data_dir.as_posix(),
                "-c",
                "stable",
                "-m",
                "http://127.0.0.1:7130",
            ]
        ]
        assert host.services == []

    def test_default_port_without_port_in_config(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance(port=None)
        extension.install_extension()
        assert host.scripts[0][-1] == "http://127.0.0.1:7125"

    def test_selected_instance_is_used_and_restarted(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance("1")
        second = host.add_instance("2", port=7126)
        host.selection = 2
        extension.install_extension()
        assert second.data_dir.as_posix() in host.scripts[0]
        assert host.scripts[0][-1] == "http://127.0.0.1:7126"
        assert host.services == ["restart moonraker-2"]

    def test_go_back_in_instance_selection(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance("1")
        host.add_instance("2")
        host.selection = None
        extension.install_extension()
        assert host.scripts == []

    def test_reinstall_keeps_instance_and_channel(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance("1")
        registered = host.add_instance("2", channel="beta")
        host.selection = 1
        extension.install_extension()
        assert registered.data_dir.as_posix() in host.scripts[0]
        assert "beta" in host.scripts[0]

    def test_disables_klipperscreen_after_setup(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance()
        host.klipperscreen.touch()
        extension.install_extension()
        assert host.services == [
            "stop KlipperScreen.service",
            "disable KlipperScreen.service",
            "restart sailhand.service",
        ]

    def test_keeps_klipperscreen_when_declined(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance()
        host.klipperscreen.touch()
        host.declined = ["disable KlipperScreen"]
        extension.install_extension()
        assert len(host.scripts) == 1
        assert host.services == []

    def test_keeps_klipperscreen_when_setup_fails(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance()
        host.klipperscreen.touch()
        host.script_fails = True
        extension.install_extension()
        assert host.services == []
        assert len(host.errors) == 1


class TestUpdate:
    def test_skips_when_not_installed(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.add_instance(channel="stable")
        extension.update_extension()
        assert host.scripts == []

    def test_skips_when_not_registered(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.set_installed()
        host.add_instance()
        extension.update_extension()
        assert host.scripts == []

    def test_keeps_channel_and_moonraker_address(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.set_installed()
        mr = host.add_instance(channel="beta")
        extension.update_extension()
        assert host.scripts == [
            ["bash", "get-sailhand.sh", "-d", mr.data_dir.as_posix(), "-c", "beta"]
        ]


class TestRemove:
    def test_skips_when_not_installed(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        extension.remove_extension()
        assert host.confirms == []
        assert host.scripts == []

    def test_does_nothing_when_declined(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.set_installed()
        host.declined = ["remove Sailhand"]
        extension.remove_extension()
        assert host.scripts == []

    def test_uses_registered_instance(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.set_installed()
        host.add_instance("1")
        registered = host.add_instance("2", channel="stable")
        extension.remove_extension()
        assert host.backups == 1
        assert host.scripts == [
            ["bash", "uninstall.sh", "-d", registered.data_dir.as_posix()]
        ]
        assert host.services == ["restart moonraker-2"]

    def test_works_without_moonraker(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.set_installed()
        extension.remove_extension()
        assert host.scripts == [["bash", "uninstall.sh"]]

    def test_offers_klipperscreen(
        self, host: Host, extension: SailhandExtension
    ) -> None:
        host.set_installed()
        host.add_instance(channel="stable")
        host.klipperscreen.touch()
        extension.remove_extension()
        assert host.services == [
            "enable KlipperScreen.service",
            "start KlipperScreen.service",
        ]
