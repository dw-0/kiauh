# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from extensions import nginx_site
from extensions.extensions_menu import ExtensionsMenu

from kiauh.extensions.happy_hare_console import happy_hare_console_extension as console


@pytest.fixture
def extension(monkeypatch, tmp_path):
    monkeypatch.setattr(nginx_site, "NGINX_SITES_ENABLED", tmp_path / "enabled")
    monkeypatch.setattr(nginx_site, "NGINX_CONFD", tmp_path / "conf.d")
    ext = ExtensionsMenu().extensions["18"]
    assert ext.metadata["display_name"] == "Happy Hare Console"
    assert not ext.metadata["updates"]
    printers = []
    for n in (1, 2):
        cfg = tmp_path / f"printer{n}" / "moonraker.conf"
        cfg.parent.mkdir()
        cfg.write_text("[server]\n")
        printers.append(
            SimpleNamespace(
                cfg_file=cfg,
                service_file_path=tmp_path / f"moonraker-{n}.service",
                port=7124 + n,
            )
        )
    monkeypatch.setattr(console, "get_instances", lambda cls: printers)
    monkeypatch.setattr(console, "check_install_dependencies", Mock())
    monkeypatch.setattr(console, "git_clone_wrapper", Mock())
    monkeypatch.setattr(console, "run", Mock())
    return ext, printers


def test_install_selected_printer(extension, monkeypatch):
    ext, printers = extension
    monkeypatch.setattr(console, "get_number_input", lambda *a, **kw: 2)
    monkeypatch.setattr(ext, "select_port", lambda current: 8092)
    ext.install_extension()
    args, kwargs = console.run.call_args
    assert args[0] == ["sh", "install.sh", "-m", "7126", "-p", "8092"]
    assert kwargs["env"]["MOONRAKER_CONF"] == str(printers[1].cfg_file)
    assert kwargs["env"]["MOONRAKER_SERVICE"] == "moonraker-2"
    assert not kwargs["cwd"].exists()


def test_remove_registered_printer(extension, monkeypatch):
    ext, printers = extension
    printers[0].cfg_file.write_text("[update_manager happy-hare-console]\n")
    monkeypatch.setattr(console, "get_confirm", lambda *a, **kw: True)
    ext.remove_extension()
    args, kwargs = console.run.call_args
    console.check_install_dependencies.assert_not_called()
    assert "-u" in args[0]
    assert kwargs["env"]["MOONRAKER_SERVICE"] == "moonraker-1"


def test_cancel_before_download(extension, monkeypatch):
    ext, _ = extension
    monkeypatch.setattr(console, "get_number_input", lambda *a, **kw: None)
    monkeypatch.setattr(console, "get_confirm", lambda *a, **kw: False)
    ext.install_extension()
    ext.remove_extension()
    console.check_install_dependencies.assert_not_called()
    console.git_clone_wrapper.assert_not_called()
    console.run.assert_not_called()


def test_missing_moonraker(extension):
    ext, printers = extension
    printers.clear()
    ext.install_extension()
    console.check_install_dependencies.assert_not_called()
    console.git_clone_wrapper.assert_not_called()


def test_port_menu_runs_installer_for_registered_printer(
    extension, tmp_path, capsys, monkeypatch
):
    from extensions.extensions_menu import ExtensionSubmenu

    ext, printers = extension
    ext.site = tmp_path / "console"
    ext.site.write_text("listen 8090;")
    menu = ExtensionSubmenu(ext)
    menu.print_menu()
    assert "3) Reconfigure Listen Port (Current: 8090)" in capsys.readouterr().out
    assert menu.options["3"].method == ext.change_listen_port
    cfg = printers[1].cfg_file
    cfg.write_text(console.UPDATE_SECTION)
    select = Mock(return_value=8123)
    monkeypatch.setattr(ext, "select_port", select)
    menu.options["3"].method()
    select.assert_called_once_with(8090)
    console.run.assert_called_once()
    args, kwargs = console.run.call_args
    assert args[0] == ["sh", "install.sh", "-y", "-p", "8123", "-m", "7126"]
    assert kwargs["env"]["MOONRAKER_CONF"] == str(cfg)
    assert kwargs["env"]["MOONRAKER_SERVICE"] == "moonraker-2"
    assert ext.site.read_text() == "listen 8090;"


@pytest.mark.parametrize("port", [None, 8090])
def test_cancel_or_unchanged_port_skips_installer(
    extension, tmp_path, monkeypatch, port
):
    ext, printers = extension
    printers[0].cfg_file.write_text(console.UPDATE_SECTION)
    ext.site = tmp_path / "console"
    ext.site.write_text("listen 8090;")
    monkeypatch.setattr(ext, "select_port", lambda current: port)
    ext.change_listen_port()
    console.check_install_dependencies.assert_not_called()
    console.git_clone_wrapper.assert_not_called()
    console.run.assert_not_called()


@pytest.mark.parametrize("action", ["cancel", "install", "reconfigure"])
def test_console_default_site(extension, monkeypatch, tmp_path, action):
    ext, printers = extension
    printers[0].cfg_file.write_text(console.UPDATE_SECTION)
    ext.site = tmp_path / "console"
    default = nginx_site.NGINX_SITES_ENABLED / "default"

    def install_nginx(packages):
        assert packages == {"nginx"}
        default.parent.mkdir()
        default.write_text("listen 80;")

    if action == "reconfigure":
        install_nginx({"nginx"})
    else:
        console.check_install_dependencies.side_effect = install_nginx
    monkeypatch.setattr("builtins.input", lambda _: "80")
    monkeypatch.setattr(console, "get_confirm", Mock(return_value=action != "cancel"))

    def command(args, check):
        if args[1] == "mv":
            args[2].rename(args[3])
        elif args[1] == "rm":
            args[-1].unlink()

    def installer(args, **kwargs):
        assert not default.exists()
        assert "-y" in args and args[args.index("-p") + 1] == "80"
        ext.site.write_text("listen 80;")

    monkeypatch.setattr(nginx_site, "run", command)
    console.run.side_effect = installer
    if action == "reconfigure":
        ext.site.write_text("listen 8090;")
        ext.change_listen_port()
    else:
        ext.install_extension()
    if action == "reconfigure":
        console.check_install_dependencies.assert_not_called()
    else:
        console.check_install_dependencies.assert_called_once_with({"nginx"})
    assert default.exists() == (action == "cancel")
    assert console.run.call_count == (0 if action == "cancel" else 1)


def test_nginx_install_failure_stops_console_setup(extension, monkeypatch):
    ext, printers = extension
    printers.pop()
    monkeypatch.setattr(ext, "select_port", lambda current: 8090)
    console.check_install_dependencies.side_effect = console.CalledProcessError(
        1, "apt-get"
    )
    ext.install_extension()
    console.git_clone_wrapper.assert_not_called()
    console.run.assert_not_called()
