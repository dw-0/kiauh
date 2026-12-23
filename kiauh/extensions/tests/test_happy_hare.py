# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from unittest.mock import Mock

import pytest
from extensions.happy_hare import happy_hare_extension as hh


@pytest.mark.parametrize("action", ["install_extension", "update_extension"])
@pytest.mark.parametrize(
    "local, installed, backup, recover",
    [
        (".mmu_config", True, False, False),
        (".mmu_config.unit0", True, False, False),
        (None, True, False, True),
        (None, False, False, False),
        (None, False, True, False),
    ],
)
def test_link_recovery(
    tmp_path, monkeypatch, action, local, installed, backup, recover
):
    repo = tmp_path / "Happy-Hare"
    config = tmp_path / "config"
    monkeypatch.setattr(hh, "HAPPY_HARE_DIR", repo)
    monkeypatch.setattr(hh, "HAPPY_HARE_INSTALL_SCRIPT", repo / "install.sh")
    monkeypatch.delenv("TESTDIR", raising=False)
    monkeypatch.setenv("CONFIG_KLIPPER_CONFIG_HOME", str(config))
    monkeypatch.setattr(hh, "git_pull_wrapper", Mock())
    monkeypatch.setattr(hh, "git_clone_wrapper", Mock())
    run = Mock()
    monkeypatch.setattr(hh, "run", run)

    if local or action == "update_extension":
        (repo / ".git").mkdir(parents=True)
    if local:
        (repo / local).write_text("local")
    if installed:
        (config / "mmu").mkdir(parents=True)
        (config / "mmu/.mmu_config").write_text("installed")
    if backup:
        old = config / "HH-backups/mmu.old-20260101-000000"
        old.mkdir(parents=True)
        (old / ".mmu_config").write_text("backup")

    extension = hh.HappyHareExtension({})
    getattr(extension, action)()

    expected = [str(repo / "install.sh"), "-z", "-f"]
    if recover:
        expected.append("--last")
    run.assert_called_once_with(expected, cwd=repo, check=True)
