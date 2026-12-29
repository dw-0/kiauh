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

from pathlib import Path

# release files
SAILHAND_SETUP_SCRIPT_NAME = "get-sailhand.sh"
SAILHAND_SETUP_SCRIPT_URL = (
    "https://github.com/freakydude/sailhand/releases/latest/download/"
    f"{SAILHAND_SETUP_SCRIPT_NAME}"
)

# directories
SAILHAND_DIR = Path.home().joinpath("sailhand")

# files
SAILHAND_UNINSTALL_SCRIPT = SAILHAND_DIR.joinpath("uninstall.sh")

# names
SAILHAND_SERVICE_NAME = "sailhand.service"
SAILHAND_UPDATER_SECTION_NAME = "update_manager sailhand"
