# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

import pytest
from components.crowsnest import crowsnest


@pytest.mark.parametrize(
    "branch, expected",
    [
        (None, 0),
        ("master", 4),
        ("v5", 5),
        ("develop", 0),
        ("legacy/v3", 0),
    ],
)
def test_get_crowsnest_version(monkeypatch, branch, expected) -> None:
    monkeypatch.setattr(crowsnest, "get_current_branch", lambda _: branch)
    assert crowsnest.get_crowsnest_version() == expected
