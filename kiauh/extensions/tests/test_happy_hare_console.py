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
from extensions.extensions_menu import ExtensionsMenu

from kiauh.extensions.happy_hare_console import happy_hare_console_extension as console


@pytest.fixture
def extension(monkeypatch, tmp_path):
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
    monkeypatch.setattr(console, "git_clone_wrapper", Mock())
    monkeypatch.setattr(console, "run", Mock())
    return ext, printers


def test_install_selected_printer(extension, monkeypatch):
    ext, printers = extension
    monkeypatch.setattr(console, "get_number_input", lambda *a, **kw: 2)
    ext.install_extension()
    args, kwargs = console.run.call_args
    assert args[0] == ["sh", "install.sh", "-m", "7126"]
    assert kwargs["env"]["MOONRAKER_CONF"] == str(printers[1].cfg_file)
    assert kwargs["env"]["MOONRAKER_SERVICE"] == "moonraker-2"
    assert not kwargs["cwd"].exists()


def test_remove_registered_printer(extension, monkeypatch):
    ext, printers = extension
    printers[0].cfg_file.write_text("[update_manager happy-hare-console]\n")
    monkeypatch.setattr(console, "get_confirm", lambda *a, **kw: True)
    ext.remove_extension()
    args, kwargs = console.run.call_args
    assert "-u" in args[0]
    assert kwargs["env"]["MOONRAKER_SERVICE"] == "moonraker-1"


def test_cancel_before_download(extension, monkeypatch):
    ext, _ = extension
    monkeypatch.setattr(console, "get_number_input", lambda *a, **kw: None)
    monkeypatch.setattr(console, "get_confirm", lambda *a, **kw: False)
    ext.install_extension()
    ext.remove_extension()
    console.git_clone_wrapper.assert_not_called()
    console.run.assert_not_called()


def test_missing_moonraker(extension):
    ext, printers = extension
    printers.clear()
    ext.install_extension()
    console.git_clone_wrapper.assert_not_called()
