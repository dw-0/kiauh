# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from subprocess import CalledProcessError
from unittest.mock import Mock

import pytest
from extensions import nginx_site


@pytest.fixture
def site(tmp_path, monkeypatch):
    obj = nginx_site.NginxSite()
    obj.site = tmp_path / "test"
    obj.default_port = 8090
    obj.metadata = {"display_name": "Test"}
    monkeypatch.setattr(nginx_site, "NGINX_SITES_ENABLED", tmp_path)
    monkeypatch.setattr(nginx_site, "NGINX_CONFD", tmp_path / "conf.d")
    return obj


def test_default_and_collision(site, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert site.select_port(None) == 8090
    (site.site.parent / "other").write_text("listen 8090;\nlisten [::]:8091 ssl;")
    assert site.select_port(None) == 8092
    monkeypatch.setattr("builtins.input", lambda _: "b")
    assert site.select_port(None) is None


@pytest.mark.parametrize("fail", [True, False])
def test_change_or_restore(site, monkeypatch, fail):
    original = "listen 8090;\nlisten [::]:8090;\nproxy_pass http://localhost:8090;"
    site.site.write_text(original)
    monkeypatch.setattr(site, "_write_site", site.site.write_text)
    monkeypatch.setattr("builtins.input", lambda _: "8100")
    command = Mock(side_effect=CalledProcessError(1, "nginx") if fail else None)
    monkeypatch.setattr(nginx_site, "run", command)
    site.change_listen_port()
    assert site.current_port() == (8090 if fail else 8100)
    assert site.site.read_text().endswith("localhost:8090;")
    assert command.call_count == (1 if fail else 2)


@pytest.mark.parametrize("name", ["mainsail", "fluidd", "happy-hare-console"])
def test_only_default_is_excluded(site, monkeypatch, name):
    enabled = site.site.parent
    (enabled / "default").write_text("listen 80 default_server;\nlisten [::]:80;")
    answers = iter(["80", "80", "8123"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert site.select_port(None) == 80
    (enabled / name).write_text("listen 80;")
    assert site.select_port(8090) == 8123


@pytest.mark.parametrize("fail", [False, True])
def test_default_link_removed_or_restored(site, monkeypatch, fail):
    target = site.site.parent / "stock.conf"
    target.write_text("listen 80;")
    # Keep the target outside sites-enabled.
    enabled = site.site.parent / "enabled"
    enabled.mkdir()
    monkeypatch.setattr(nginx_site, "NGINX_SITES_ENABLED", enabled)
    default = enabled / "default"
    default.symlink_to(target)
    site.site.write_text("listen 8090;")
    monkeypatch.setattr(site, "_write_site", site.site.write_text)
    monkeypatch.setattr("builtins.input", lambda _: "80")

    def command(args, check):
        if args[1] == "mv":
            args[2].rename(args[3])
        elif args[1] == "rm":
            args[-1].unlink()
        else:
            assert not default.is_symlink()
            if fail:
                raise CalledProcessError(1, args)

    monkeypatch.setattr(nginx_site, "run", command)
    site.change_listen_port()
    assert default.is_symlink() == fail
    assert site.current_port() == (8090 if fail else 80)
    assert target.read_text() == "listen 80;"
