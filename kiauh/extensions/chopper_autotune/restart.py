# Adapted from https://github.com/anton-vinogradov/chopper-autotune
# See LICENSE.txt for the original MIT license.

"""Run the shared restart checks in a fresh interpreter after confirmation in KIAUH."""

import os
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    if len(sys.argv) < 4 or "CHOPPER_RESTART_FILE" not in os.environ:
        raise SystemExit("Confirm the restart in the KIAUH menu.")
    kiauh = Path(__file__).resolve().parents[2]
    sys.path[:0] = [sys.argv[1], str(kiauh), str(kiauh.parent)]
    from extensions.chopper_autotune.chopper_autotune_extension import _target
    from scripts import installer
    from utils.sys_utils import run

    def check_idle():
        installer.lock_results(locks)
        if _target() != Path(os.environ["KLIPPY_DIR"]):
            raise RuntimeError("The firmware changed. Check the active instance.")
        return installer.require_idle()

    try:
        # KIAUH's restart_all can start stopped services. The installer uses
        # try-restart and rechecks the printer after sudo authentication.
        with installer.install_lock() as locks:
            installer.restart_services(check_idle, tuple(sys.argv[2:]), run=run)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Restart stopped. {error}")
