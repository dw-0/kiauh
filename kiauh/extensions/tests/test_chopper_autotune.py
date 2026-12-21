# SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

import io
import json
import os
import runpy
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from core import backends
from extensions.chopper_autotune import chopper_autotune_extension as chopper
from extensions.extensions_menu import ExtensionsMenu, ExtensionSubmenu

URL = "https://github.com/anton-vinogradov/chopper-autotune.git"


def test_chopper_is_a_separate_extension(capsys):
    menu = ExtensionsMenu(previous_menu=ExtensionsMenu)
    menu.print_menu()
    assert "18) Chopper Autotune" in capsys.readouterr().out
    assert menu.extensions["13"].metadata["display_name"] == "Klipper TMC Autotune"
    extension = menu.options["18"].opt_data
    actions = ExtensionSubmenu(extension).options
    assert [actions[key].method for key in ("1", "2", "3")] == [
        extension.install_extension,
        extension.update_extension,
        extension.remove_extension,
    ]


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in ("CI", "KLIPPY_DIR", "CHOPPER_SMOKE_THROWAWAY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setattr(
        chopper,
        "sys",
        SimpleNamespace(
            version_info=(3, 9),
            executable=sys.executable,
            stdin=SimpleNamespace(isatty=lambda: True),
        ),
    )
    config = tmp_path / "printer_data/config"
    config.mkdir(parents=True)
    klippy = tmp_path / "klipper/klippy"
    (klippy / "extras").mkdir(parents=True)
    printer = SimpleNamespace(
        suffix="", klipper_dir=klippy.parent, cfg_file=config / "printer.cfg"
    )
    printer.cfg_file.write_text("[printer]\n")
    server = SimpleNamespace(suffix="", port=7125, cfg_file=config / "moonraker.conf")
    server.cfg_file.touch()
    server.env_file = config.parent / "systemd/moonraker.env"
    server.env_file.parent.mkdir()
    server.env_file.write_text(
        f'MOONRAKER_ARGS="/home/pi/moonraker/moonraker/moonraker.py -d {config.parent}"\n'
    )
    instances = {chopper.Klipper: [printer], chopper.Moonraker: [server]}
    monkeypatch.setattr(chopper, "get_instances", instances.__getitem__)
    monkeypatch.setattr(chopper, "get_data_dir", lambda cls, suffix: config.parent)
    host = SimpleNamespace(
        config=config,
        repo=tmp_path / "chopper-autotune",
        klippy=klippy,
        instances=instances,
        active="moonraker.conf",
        extension=chopper.ChopperAutotuneExtension({}),
        confirm=Mock(return_value=False),
        run=Mock(),
    )

    def config_response(url, timeout):
        assert url == "http://127.0.0.1:7125/server/config"
        return io.BytesIO(
            json.dumps({"result": {"files": [{"filename": host.active}]}}).encode()
        )

    monkeypatch.setattr("urllib.request.urlopen", config_response)
    monkeypatch.setattr(chopper, "get_confirm", host.confirm)
    monkeypatch.setattr(backends, "command_runner", SimpleNamespace(run=host.run))
    monkeypatch.setattr(chopper.Logger, "print_error", print)
    return host


@pytest.mark.parametrize("leftover", ["checkout", "symlink", "commented"])
def test_update_cannot_reenable_removed_macros(host, leftover, capsys):
    host.repo.mkdir()
    macros = host.repo / "chopper_autotune.cfg"
    macros.touch()
    if leftover != "checkout":
        (host.config / macros.name).symlink_to(macros)
    if leftover == "commented":
        (host.config / "printer.cfg").write_text("# [include chopper_autotune.cfg]\n")
    host.extension.update_extension()
    host.run.assert_not_called()
    host.confirm.assert_not_called()
    assert "Install" in capsys.readouterr().out


def test_update_cannot_install_into_an_empty_home(host, capsys):
    host.extension.update_extension()
    assert "Choose Install" in capsys.readouterr().out
    host.run.assert_not_called()


def test_refuse_inactive_moonraker_config(host, capsys):
    host.active = "custom.conf"
    host.extension.install_extension()
    host.run.assert_not_called()
    host.confirm.assert_not_called()
    assert "moonraker.conf" in capsys.readouterr().out


@pytest.mark.parametrize(
    "line",
    [
        'MOONRAKER_CONFIG_PATH="/other/moonraker.conf"',
        'MOONRAKER_ARGS="-m moonraker -c /other/moonraker.conf"',
        'MOONRAKER_ARGS="-m moonraker --configfile=/other/moonraker.conf"',
    ],
)
def test_moonraker_reports_the_same_filename_in_a_different_directory(host, line):
    host.instances[chopper.Moonraker][0].env_file.write_text(line)
    host.extension.install_extension()
    host.confirm.assert_not_called()
    host.run.assert_not_called()


def test_python_38_can_load_the_menu_but_cannot_install(host, capsys, monkeypatch):
    monkeypatch.setattr(chopper.sys, "version_info", (3, 8))
    host.extension.install_extension()
    assert "Python 3.9" in capsys.readouterr().out
    host.run.assert_not_called()


@pytest.mark.parametrize(
    "problem",
    ["two_printers", "kalico", "port", "wrong_data_dir", "missing_env", "offline"],
)
def test_uncertain_target_stops_before_download(host, monkeypatch, problem):
    if problem == "two_printers":
        host.instances[chopper.Klipper] *= 2
    elif problem == "kalico":
        (Path.home() / "kalico/klippy/extras").mkdir(parents=True)
    elif problem == "missing_env":
        host.instances[chopper.Moonraker][0].env_file.unlink()
    elif problem == "port":
        host.instances[chopper.Moonraker][0].port = 7126
    elif problem == "wrong_data_dir":
        monkeypatch.setattr(
            chopper, "get_data_dir", lambda cls, suffix: Path.home() / "other"
        )
    else:
        monkeypatch.setattr("urllib.request.urlopen", Mock(side_effect=TimeoutError))
    host.extension.install_extension()
    host.confirm.assert_not_called()
    host.run.assert_not_called()


@pytest.fixture
def installed(host):
    host.repo.mkdir()
    macros = host.repo / "chopper_autotune.cfg"
    macros.touch()
    (host.config / macros.name).symlink_to(macros)
    (host.config / "printer.cfg").write_text(
        "[include chopper_autotune.cfg]\n[printer]\n"
    )
    return host


@pytest.mark.parametrize("action", ["install", "update", "remove"])
def test_decline_before_download(installed, action):
    getattr(installed.extension, action + "_extension")()
    installed.confirm.assert_called_once()
    assert installed.confirm.call_args.kwargs["default_choice"] is False
    installed.run.assert_not_called()


@pytest.fixture
def download(host):
    def run(cmd, *, check, **kwargs):
        assert check
        if cmd[:2] == ["git", "clone"]:
            assert cmd[-2] == URL
            host.source = Path(cmd[-1])
            host.source.mkdir()
        elif cmd[0] == "git":
            assert cmd[1:3] == ["-C", str(host.source)]
            output = {
                "--show-toplevel": str(host.source),
                "origin": host.origin,
                "HEAD": "abc",
                "refs/remotes/origin/main": "abc",
                "--untracked-files=all": "",
            }[cmd[-1]]
            return subprocess.CompletedProcess(cmd, 0, stdout=output)
        elif cmd[0] == "bash":
            assert kwargs["env"]["KLIPPY_DIR"] == str(host.klippy.resolve())
            if host.services:
                Path(kwargs["env"]["CHOPPER_RESTART_FILE"]).write_text(host.services)
        return subprocess.CompletedProcess(cmd, 0)

    host.origin = URL
    host.services = "klipper\nmoonraker\n"
    host.run.side_effect = run
    host.confirm.side_effect = [True, False]
    return host


@pytest.mark.parametrize(
    "action,script",
    [
        ("install", "scripts/get.sh"),
        ("update", "scripts/get.sh"),
        ("remove", "uninstall.sh"),
    ],
)
def test_use_fresh_scripts_and_decline_the_separate_restart(
    installed, download, action, script
):
    getattr(installed.extension, action + "_extension")(opt_index=None, opt_data=None)
    assert installed.run.call_args.args[0] == [
        "bash",
        str(installed.source / script),
        "--no-restart",
    ]
    installed.confirm.assert_called_with(
        "Restart klipper, moonraker now?", default_choice=False
    )
    assert not installed.source.exists()


def test_unexpected_download_cannot_run_setup(download):
    download.origin = "https://example.org/other.git"
    download.extension.install_extension()
    assert all(call.args[0][0] == "git" for call in download.run.call_args_list)
    assert not download.source.exists()


def test_firmware_change_during_download_blocks_the_installer(download, monkeypatch):
    other = download.klippy.parent / "other"
    monkeypatch.setattr(chopper, "_target", Mock(side_effect=[download.klippy, other]))
    download.extension.install_extension()
    assert all(call.args[0][0] == "git" for call in download.run.call_args_list)
    assert not download.source.exists()


def test_failed_installer_cannot_offer_restart(host, monkeypatch):
    monkeypatch.setattr(chopper, "_download", lambda path: None)
    host.confirm.return_value = True
    host.run.side_effect = subprocess.CalledProcessError(1, "bash")
    host.extension.install_extension()
    assert host.run.call_args.args[0][0] == "bash"
    host.confirm.assert_called_once()


@pytest.mark.parametrize("services", ["", "klipper\nunknown\n"])
def test_restart_requires_verified_services(download, services):
    download.services = services
    download.extension.install_extension()
    assert download.run.call_args.args[0][0] == "bash"
    download.confirm.assert_called_once()


def test_confirmation_passes_only_verified_services_to_restart_helper(download):
    download.confirm.side_effect = [True, True]
    download.services += "KlipperScreen\n"
    download.extension.install_extension()
    command = download.run.call_args.args[0]
    assert command == [
        sys.executable,
        "-IB",
        str(Path(chopper.__file__).with_name("restart.py")),
        str(download.source),
        "klipper",
        "moonraker",
        "KlipperScreen",
    ]


@pytest.mark.parametrize("changed", [False, True])
def test_restart_rechecks_the_target_under_the_chopper_lock(host, monkeypatch, changed):
    helper = Path(chopper.__file__).with_name("restart.py")
    services = ("klipper", "moonraker")
    monkeypatch.setenv("CHOPPER_RESTART_FILE", str(host.config / "services"))
    monkeypatch.setenv("KLIPPY_DIR", str(host.klippy.resolve()))
    monkeypatch.setattr(sys, "argv", [str(helper), str(host.repo), *services])
    monkeypatch.setattr(sys, "path", sys.path.copy())
    locks = object()
    locked = False

    @contextmanager
    def install_lock():
        nonlocal locked
        locked = True
        try:
            yield locks
        finally:
            locked = False

    installer = Mock()
    installer.install_lock = install_lock
    installer.require_idle.return_value = services
    monkeypatch.setitem(sys.modules, "scripts", SimpleNamespace(installer=installer))

    def restart(check_idle, requested, run):
        assert locked and requested == services
        if changed:
            host.active = "other.conf"
        assert check_idle() == services

    installer.restart_services.side_effect = restart
    if changed:
        with pytest.raises(SystemExit, match="moonraker.conf"):
            runpy.run_path(str(helper), run_name="__main__")
        installer.require_idle.assert_not_called()
    else:
        runpy.run_path(str(helper), run_name="__main__")
        installer.require_idle.assert_called_once()
    assert not locked
    installer.lock_results.assert_called_once_with(locks)
