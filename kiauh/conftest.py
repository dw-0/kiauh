# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def silence_logger(monkeypatch: pytest.MonkeyPatch) -> None:
    """Suppress logger output so tests produce clean, assertion-focused output."""
    for name in (
        "print_info",
        "print_ok",
        "print_warn",
        "print_error",
        "print_status",
        "print_dialog",
    ):
        monkeypatch.setattr(f"core.logger.Logger.{name}", lambda *a, **k: None)

@pytest.fixture(autouse=True)
def default_test_distro(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep host /etc/os-release from affecting distro-agnostic unit tests."""
    monkeypatch.setattr(
        "utils.sys_utils._OS_RELEASE_PATH", Path("/nonexistent-test-os-release")
    )
