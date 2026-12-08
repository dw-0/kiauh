# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

import os
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from subprocess import DEVNULL, PIPE, CalledProcessError, Popen
from typing import Dict, Iterable, List, Literal, Set, Tuple

from core import backends
from core.constants import SYSTEMD
from core.logger import Logger
from utils.fs_utils import check_file_exist, remove_with_sudo
from utils.input_utils import get_confirm


def get_current_user() -> str:
    """Return the current user's login name (cross-platform)."""
    if os.name == "posix":
        import pwd

        return pwd.getpwuid(os.getuid())[0]

    import getpass

    return getpass.getuser()


def get_user_groups() -> List[str]:
    """Return the current user's group names (empty on non-Unix)."""
    if os.name != "posix":
        return []

    import grp

    return [grp.getgrgid(gid).gr_name for gid in os.getgroups()]


SysCtlServiceAction = Literal[
    "start",
    "stop",
    "restart",
    "reload",
    "enable",
    "disable",
    "mask",
    "unmask",
]
SysCtlManageAction = Literal["daemon-reload", "reset-failed"]

# Delegate to the shared backends module so tests can substitute command_runner
# from one location instead of patching module globals.


def run(cmd: str | List[str], **kwargs) -> subprocess.CompletedProcess[str]:
    """Run a command through the shared command runner."""
    return backends.command_runner.run(cmd, **kwargs)


def check_output(cmd: str | List[str], **kwargs) -> str | bytes:
    """Run a command and return its output through the shared command runner."""
    return backends.command_runner.check_output(cmd, **kwargs)


def call(cmd: str | List[str], **kwargs) -> int:
    """Run a command and return its exit code through the shared command runner."""
    return backends.command_runner.call(cmd, **kwargs)


def popen(cmd: str | List[str], **kwargs) -> Popen:
    """Start a process through the shared command runner."""
    return backends.command_runner.popen(cmd, **kwargs)


class VenvCreationFailedException(Exception):
    pass


def kill(opt_err_msg: str = "") -> None:
    """
    Kills the application |
    :param opt_err_msg: an optional, additional error message
    :return: None
    """

    if opt_err_msg:
        Logger.print_error(opt_err_msg)
    Logger.print_error("A critical error has occured. KIAUH was terminated.")
    sys.exit(1)


def check_python_version(major: int, minor: int) -> bool:
    """
    Checks the python version and returns True if it's at least the given version
    :param major: the major version to check
    :param minor: the minor version to check
    :return: bool
    """
    if not (sys.version_info.major >= major and sys.version_info.minor >= minor):
        Logger.print_error("Versioncheck failed!")
        Logger.print_error(f"Python {major}.{minor} or newer required.")
        return False
    return True


def parse_packages_from_file(source_file: Path) -> List[str]:
    """
    Read the package names from bash scripts, when defined like:
    PKGLIST="package1 package2 package3" |
    :param source_file: path of the sourcefile to read from
    :return: A list of package names
    """

    packages = []
    with open(source_file, "r") as file:
        for line in file:
            line = line.strip()
            if line.startswith("PKGLIST="):
                line = line.replace('"', "")
                line = line.replace("PKGLIST=", "")
                line = line.replace("${PKGLIST}", "")
                packages.extend(line.split())

    return packages


def create_python_venv(
    target: Path,
    force: bool = False,
    allow_access_to_system_site_packages: bool = False,
    use_python_binary: str | None = None,
    interactive: bool = True,
) -> bool:
    """
    Create a python 3 virtualenv at the provided target destination.
    Returns True if the virtualenv was created successfully.
    Returns False if the virtualenv already exists, recreation was declined or creation failed.
    :param target: Path where to create the virtualenv at
    :param force: Force recreation of the virtualenv
    :param allow_access_to_system_site_packages: give the virtual environment access to the system site-packages dir
    :param use_python_binary: allows to override default python binary
    :param interactive: When False (headless), an existing venv is left untouched
        instead of prompting for confirmation: a non-interactive run must never
        destroy a working venv, and must never block on ``read``.
    :return: bool
    """
    Logger.print_status("Set up Python virtual environment ...")
    # If binarry override is not set, we use default defined here
    python_binary = use_python_binary if use_python_binary else "/usr/bin/python3"
    cmd = ["virtualenv", "-p", python_binary, target.as_posix()]
    cmd.append(
        "--system-site-packages"
    ) if allow_access_to_system_site_packages else None

    n = 2
    while n > 0:
        if not target.exists():
            try:
                run(cmd, check=True)
                Logger.print_ok("Setup of virtualenv successful!")
                return True
            except CalledProcessError as e:
                Logger.print_error(f"Error setting up virtualenv:\n{e}")
                return False
        else:
            if n == 1:
                # This case should never happen,
                # but the function should still behave correctly
                Logger.print_error("Virtualenv still exists after deletion.")
                return False
            if not force:
                if not interactive:
                    # Headless mode must never destroy an existing venv or block
                    # on input; skip it so requirements are only installed into
                    # freshly created environments.
                    Logger.print_info(
                        "Virtualenv already exists; skipping re-creation ..."
                    )
                    return False
                if not get_confirm(
                    "Virtualenv already exists. Re-create?", default_choice=False
                ):
                    Logger.print_info("Skipping re-creation of virtualenv ...")
                    return False

            try:
                shutil.rmtree(target)
                n -= 1
            except OSError as e:
                log = f"Error removing existing virtualenv: {e.strerror}"
                Logger.print_error(log, False)
                return False


def update_python_pip(target: Path) -> None:
    """
    Updates pip in the provided target destination |
    :param target: Path of the virtualenv
    :return: None
    """
    Logger.print_status("Updating pip ...")
    try:
        pip_location: Path = target.joinpath("bin/pip")
        pip_exists: bool = check_file_exist(pip_location)

        if not pip_exists:
            raise FileNotFoundError("Error updating pip! Not found.")

        command = [pip_location.as_posix(), "install", "-U", "pip"]
        result = run(command, stderr=PIPE, text=True)
        if result.returncode != 0 or result.stderr:
            Logger.print_error(f"{result.stderr}", False)
            Logger.print_error("Updating pip failed!")
            raise RuntimeError("Updating pip failed!")

        Logger.print_ok("Updating pip successful!")
    except FileNotFoundError as e:
        Logger.print_error(e)
        raise
    except CalledProcessError as e:
        Logger.print_error(f"Error updating pip:\n{e.output.decode()}")
        raise


def install_python_requirements(target: Path, requirements: Path) -> None:
    """
    Installs the python packages based on a provided requirements.txt |
    :param target: Path of the virtualenv
    :param requirements: Path to the requirements.txt file
    :return: None
    """
    try:
        Logger.print_status("Installing Python requirements ...")
        command = [
            target.joinpath("bin/pip").as_posix(),
            "install",
            "-r",
            f"{requirements}",
        ]
        result = run(command, stderr=PIPE, text=True)

        if result.returncode != 0:
            Logger.print_error(f"{result.stderr}", False)
            raise VenvCreationFailedException("Installing Python requirements failed!")

        Logger.print_ok("Installing Python requirements successful!")

    except Exception as e:
        log = f"Error installing Python requirements: {e}"
        Logger.print_error(log)
        raise VenvCreationFailedException(log)


def install_python_packages(target: Path, packages: List[str]) -> None:
    """
    Installs the python packages based on a provided packages list |
    :param target: Path of the virtualenv
    :param packages: str list of required packages
    :return: None
    """
    try:
        Logger.print_status("Installing Python requirements ...")
        command = [
            target.joinpath("bin/pip").as_posix(),
            "install",
        ]
        for pkg in packages:
            command.append(pkg)
        result = run(command, stderr=PIPE, text=True)

        if result.returncode != 0:
            Logger.print_error(f"{result.stderr}", False)
            raise VenvCreationFailedException("Installing Python requirements failed!")

        Logger.print_ok("Installing Python requirements successful!")

    except Exception as e:
        log = f"Error installing Python requirements: {e}"
        Logger.print_error(log)
        raise VenvCreationFailedException(log)


FEDORA_DISTRO_IDS = {
    "fedora",
    "rhel",
    "centos",
    "rocky",
    "almalinux",
    "nobara",
    "ultramarine",
    "bazzite",
}

DEBIAN_TO_FEDORA_PKG_MAP: Dict[str, List[str]] = {
    "build-essential": ["gcc", "gcc-c++", "make"],
    "dpkg-dev": [],
    "python3-dev": ["python3-devel"],
    "python3-all-dev": ["python3-devel"],
    "virtualenv": ["python3-virtualenv"],
    "libffi-dev": ["libffi-devel"],
    "libncurses-dev": ["ncurses-devel"],
    "libncurses5-dev": ["ncurses-devel"],
    "libusb-dev": ["libusb-compat-0.1-devel"],
    "libusb-1.0": ["libusb1-devel"],
    "libusb-1.0-0": ["libusb1"],
    "libusb-1.0-0-dev": ["libusb1-devel"],
    "libnewlib-arm-none-eabi": ["arm-none-eabi-newlib"],
    "gcc-arm-none-eabi": ["arm-none-eabi-gcc-cs"],
    "binutils-arm-none-eabi": ["arm-none-eabi-binutils-cs"],
    "gcc-avr": ["avr-gcc"],
    "binutils-avr": ["avr-binutils"],
    "pkg-config": ["pkgconf-pkg-config"],
    "libopenblas-dev": ["openblas-devel"],
    "avahi-daemon": ["avahi"],
    "libjpeg-dev": ["libjpeg-turbo-devel"],
    "libjpeg8-dev": ["libjpeg-turbo-devel"],
    "zlib1g-dev": ["zlib-devel"],
    "libssl-dev": ["openssl-devel"],
    "libcurl4-openssl-dev": ["libcurl-devel"],
    "liblmdb-dev": ["lmdb-devel"],
    "libopenjp2-7": ["openjpeg2"],
    "libsodium23": ["libsodium"],
    "libyaml-dev": ["libyaml-devel"],
    "gpiod": ["libgpiod-utils"],
    "libgpiod-dev": ["libgpiod-devel"],
    "python3-gpiod": ["python3-libgpiod"],
    "libnss-mdns": ["nss-mdns"],
    "stm32flash": [],
    "packagekit": ["PackageKit"],
    "wireless-tools": ["iw"],
    "iproute2": ["iproute"],
    "libdbus-1-dev": ["dbus-devel"],
    "libglib2.0-dev": ["glib2-devel"],
    "systemd-dev": ["systemd-devel"],
    "libjpeg62-turbo-dev": ["libjpeg-turbo-devel"],
    "libtiff5-dev": ["libtiff-devel"],
    "libtiff-dev": ["libtiff-devel"],
    "libwebp-dev": ["libwebp-devel"],
    "liblcms2-dev": ["lcms2-devel"],
    "libfreetype6-dev": ["freetype-devel"],
    "libharfbuzz-dev": ["harfbuzz-devel"],
    "libfribidi-dev": ["fribidi-devel"],
    "libxcb1-dev": ["libxcb-devel"],
    "libxslt1-dev": ["libxslt-devel"],
    "libxml2-dev": ["libxml2-devel"],
    "libopenjp2-7-dev": ["openjpeg2-devel"],
    "libgpiod2": ["libgpiod"],
    "libgpiod3": ["libgpiod"],
    "libtiff5": ["libtiff"],
    "libtiff6": ["libtiff"],
    "libsodium-dev": ["libsodium-devel"],
    "python3-setuptools": ["python3-setuptools"],
    "python3-wheel": ["python3-wheel"],
    "python3-pip": ["python3-pip"],
    "adb": ["android-tools"],
    "x11-utils": ["xorg-x11-utils"],
}


_OS_RELEASE_PATH = Path("/etc/os-release")


def get_distro_family() -> Literal["debian", "fedora"]:
    """
    Determine whether the current Linux distribution is Debian-based or Fedora-based
    by inspecting ``/etc/os-release``. Defaults to ``"debian"`` if unknown.
    """
    os_release = _OS_RELEASE_PATH
    if not os_release.is_file():
        return "debian"

    try:
        content = os_release.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "debian"

    distro_id = ""
    id_like: List[str] = []
    for line in content.splitlines():
        if line.startswith("ID="):
            distro_id = line.split("=", 1)[1].strip().strip("\"'").lower()
        elif line.startswith("ID_LIKE="):
            id_like = line.split("=", 1)[1].strip().strip("\"'").lower().split()

    if distro_id in FEDORA_DISTRO_IDS or any(
        alias in FEDORA_DISTRO_IDS for alias in id_like
    ):
        return "fedora"

    return "debian"


def is_fedora() -> bool:
    """Return True if running on Fedora or a Fedora-derived distribution."""
    return get_distro_family() == "fedora"


def translate_packages_for_distro(packages: Iterable[str]) -> List[str]:
    """
    Translate Debian package names to Fedora RPM package names when running on
    Fedora; returns the original package list (deduplicated, order-preserving)
    on Debian-based systems.
    """
    if not is_fedora():
        return list(dict.fromkeys(packages))

    translated: List[str] = []
    for pkg in packages:
        mapped = DEBIAN_TO_FEDORA_PKG_MAP.get(pkg)
        if mapped is not None:
            for item in mapped:
                if item not in translated:
                    translated.append(item)
        elif pkg not in translated:
            translated.append(pkg)

    return translated


def update_system_package_lists(silent: bool, rls_info_change=False) -> None:
    """
    Updates the systems package list |
    :param silent: Log info to the console or not
    :param rls_info_change: Flag for "--allow-releaseinfo-change"
    :return: None
    """
    fedora = is_fedora()
    cache_mtime: float = 0
    cache_files: List[Path] = (
        [
            Path("/var/cache/dnf"),
            Path("/var/cache/libdnf5"),
        ]
        if fedora
        else [
            Path("/var/lib/apt/periodic/update-success-stamp"),
            Path("/var/lib/apt/lists"),
        ]
    )
    for cache_file in cache_files:
        if cache_file.exists():
            cache_mtime = max(cache_mtime, os.path.getmtime(cache_file))

    update_age = int(time.time() - cache_mtime)
    update_interval = 6 * 3600  # 48hrs

    if update_age <= update_interval:
        return

    if not silent:
        Logger.print_status("Updating package list...")

    try:
        if fedora:
            command = ["sudo", "dnf", "makecache"]
            result = run(command, stderr=PIPE, text=True)
            if result.returncode != 0:
                Logger.print_error(f"{result.stderr}", False)
                Logger.print_error("Updating system package list failed!")
                raise RuntimeError("Updating system package list failed!")
        else:
            command = ["sudo", "apt-get", "update"]
            if rls_info_change:
                command.append("--allow-releaseinfo-change")

            result = run(command, stderr=PIPE, text=True)
            if result.returncode != 0 or result.stderr:
                Logger.print_error(f"{result.stderr}", False)
                Logger.print_error("Updating system package list failed!")
                raise RuntimeError("Updating system package list failed!")

        Logger.print_ok("System package list update successful!")
    except CalledProcessError as e:
        Logger.print_error(f"Error updating system package list:\n{e.stderr.decode()}")
        raise


def get_upgradable_packages() -> List[str]:
    """
    Reads all system packages that can be upgraded.
    :return: A list of package names available for upgrade
    """
    if is_fedora():
        result = run(
            ["dnf", "check-update", "-q"],
            stdout=PIPE,
            stderr=DEVNULL,
            text=True,
            encoding="utf-8",
        )
        # dnf check-update returns 0 when no updates, 100 when updates exist,
        # and 1 on error.
        if result.returncode not in (0, 100):
            raise Exception(
                f"Error reading upgradable packages: exit code {result.returncode}"
            )
        pkglist: List[str] = []
        for line in result.stdout.splitlines():
            stripped = line.strip()
            if (
                not stripped
                or stripped.startswith("Obsoleting Packages")
                or stripped.startswith("Security:")
            ):
                continue
            parts = stripped.split()
            if len(parts) >= 2 and "." in parts[0]:
                pkglist.append(parts[0].rsplit(".", 1)[0])
        return pkglist

    try:
        command = ["apt", "list", "--upgradable"]
        output: str = check_output(command, stderr=DEVNULL, text=True, encoding="utf-8")
        pkglist = []

        for line in output.split("\n"):
            if "/" not in line:
                continue
            pkg = line.split("/")[0]
            pkglist.append(pkg)

        return pkglist
    except CalledProcessError as e:
        raise Exception(f"Error reading upgradable packages: {e}")


def check_package_install(packages: Set[str]) -> List[str]:
    """
    Checks the system for installed packages |
    :param packages: List of strings of package names
    :return: A list containing the names of packages that are not installed
    """
    not_installed: List[str] = []
    if is_fedora():
        for package in translate_packages_for_distro(packages):
            result = run(
                ["rpm", "-q", "--whatprovides", package],
                stdout=PIPE,
                stderr=DEVNULL,
                text=True,
            )
            if result.returncode != 0:
                not_installed.append(package)
        return not_installed

    for package in packages:
        command = ["dpkg-query", "-f'${Status}'", "--show", package]
        result = run(
            command,
            stdout=PIPE,
            stderr=DEVNULL,
            text=True,
        )
        if "installed" not in result.stdout.strip("'").split():
            not_installed.append(package)

    return not_installed


def install_system_packages(packages: List[str]) -> None:
    """
    Installs a list of system packages |
    :param packages: List of system package names
    :return: None
    """
    try:
        if is_fedora():
            pkgs = translate_packages_for_distro(packages)
            if not pkgs:
                return
            command = ["sudo", "dnf", "install", "-y", *pkgs]
        else:
            command = ["sudo", "apt-get", "install", "-y", *packages]

        run(command, stderr=PIPE, check=True)

        Logger.print_ok("Packages successfully installed.")
    except CalledProcessError as e:
        Logger.print_error(f"Error installing packages:\n{e.stderr.decode()}")
        raise


def upgrade_system_packages(packages: List[str]) -> None:
    """
    Updates a list of system packages |
    :param packages: List of system package names
    :return: None
    """
    try:
        if is_fedora():
            command = ["sudo", "dnf", "upgrade", "-y", *packages]
        else:
            command = ["sudo", "apt-get", "upgrade", "-y", *packages]

        run(command, stderr=PIPE, check=True)

        Logger.print_ok("Packages successfully upgraded.")
    except CalledProcessError as e:
        raise Exception(f"Error upgrading packages:\n{e.stderr.decode()}")


# this feels hacky and not quite right, but for now it works
# see: https://stackoverflow.com/questions/166506/finding-local-ip-addresses-using-pythons-stdlib
def get_ipv4_addr() -> str:
    """
    Helper function that returns the IPv4 of the current machine
    by opening a socket and sending a package to an arbitrary IP. |
    :return: Local IPv4 of the current machine
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0)
    try:
        # doesn't even have to be reachable
        s.connect(("192.255.255.255", 1))
        ipv4: str = str(s.getsockname()[0])
        s.close()
        return ipv4
    except Exception:
        s.close()
        return "127.0.0.1"


def download_file(url: str, target: Path, show_progress=True) -> None:
    """
    Helper method for downloading files from a provided URL |
    :param url: the url to the file
    :param target: the target path incl filename
    :param show_progress: show download progress or not
    :return: None
    """
    try:
        if show_progress:
            urllib.request.urlretrieve(url, target, download_progress)
            sys.stdout.write("\n")
        else:
            urllib.request.urlretrieve(url, target)
    except urllib.error.HTTPError as e:
        Logger.print_error(f"Download failed! HTTP error occured: {e}")
        raise
    except urllib.error.URLError as e:
        Logger.print_error(f"Download failed! URL error occured: {e}")
        raise
    except Exception as e:
        Logger.print_error(f"Download failed! An error occured: {e}")
        raise


def download_progress(block_num, block_size, total_size) -> None:
    """
    Reporthook method for urllib.request.urlretrieve() method call in download_file() |
    :param block_num:
    :param block_size:
    :param total_size: total filesize in bytes
    :return: None
    """
    downloaded = block_num * block_size
    percent = 100 if downloaded >= total_size else downloaded / total_size * 100
    mb = 1024 * 1024
    progress = int(percent / 5)
    remaining = "-" * (20 - progress)
    dl = f"\rDownloading: [{'#' * progress}{remaining}]{percent:.2f}% ({downloaded / mb:.2f}/{total_size / mb:.2f}MB)"
    sys.stdout.write(dl)
    sys.stdout.flush()


def set_nginx_permissions() -> None:
    """
    Check if permissions of the users home directory
    grant execution rights to group and other and set them if not set.
    Required permissions for NGINX to be able to serve Mainsail/Fluidd.
    This seems to have become necessary with Ubuntu 21+. |
    :return: None
    """
    cmd = f"ls -ld {Path.home()} | cut -d' ' -f1"
    homedir_perm = run(cmd, shell=True, stdout=PIPE, text=True)
    permissions = homedir_perm.stdout

    if permissions.count("x") < 3:
        Logger.print_status("Granting NGINX the required permissions ...")
        run(["chmod", "og+x", Path.home()])
        Logger.print_ok("Permissions granted.")

    if is_fedora() and shutil.which("getenforce"):
        selinux_state = run(
            ["getenforce"], stdout=PIPE, stderr=DEVNULL, text=True
        ).stdout.strip()
        if selinux_state in ("Enforcing", "Permissive"):
            Logger.print_status("Configuring SELinux booleans for NGINX ...")
            for boolean in (
                "httpd_can_network_connect",
                "httpd_read_user_content",
                "httpd_enable_homedirs",
            ):
                run(
                    ["sudo", "setsebool", "-P", boolean, "1"],
                    stderr=PIPE,
                    check=False,
                )
            Logger.print_ok("SELinux permissions configured.")


_FEDORA_SYSTEMD_CIL = """(allow init_t user_home_dir_t (dir (getattr open read search)))
(allow init_t user_home_t (dir (getattr open read search)))
(allow init_t user_home_t (file (getattr ioctl lock open read)))
(allow init_t user_home_t (lnk_file (getattr read)))
"""
_FEDORA_SELINUX_MODULE_READY = False


def ensure_fedora_systemd_selinux() -> None:
    """
    Ensure SELinux on Fedora allows systemd (``init_t``) to read
    ``EnvironmentFile`` units and traverse/resolve virtualenv symlinks inside
    ``/home/<user>`` for KIAUH-managed services (Klipper, Moonraker, etc.).
    """
    global _FEDORA_SELINUX_MODULE_READY
    if _FEDORA_SELINUX_MODULE_READY or not is_fedora():
        return
    if not shutil.which("getenforce") or not shutil.which("semodule"):
        return

    selinux_state = run(
        ["getenforce"], stdout=PIPE, stderr=DEVNULL, text=True
    ).stdout.strip()
    if selinux_state not in ("Enforcing", "Permissive"):
        _FEDORA_SELINUX_MODULE_READY = True
        return

    listed = run(
        ["sudo", "semodule", "-l"],
        stdout=PIPE,
        stderr=DEVNULL,
        text=True,
    )
    if listed.returncode == 0 and any(
        line.strip().split()[0] == "kiauh-systemd"
        for line in listed.stdout.splitlines()
        if line.strip()
    ):
        _FEDORA_SELINUX_MODULE_READY = True
        return

    Logger.print_status("Configuring SELinux policy for systemd services ...")
    with tempfile.TemporaryDirectory() as tmpdir:
        cil_path = Path(tmpdir).joinpath("kiauh-systemd.cil")
        cil_path.write_text(_FEDORA_SYSTEMD_CIL, encoding="utf-8")
        result = run(
            ["sudo", "semodule", "-i", cil_path.as_posix()],
            stderr=PIPE,
            text=True,
        )
        if result.returncode != 0:
            Logger.print_warn(
                "Could not install SELinux module 'kiauh-systemd': "
                f"{result.stderr.strip()}"
            )
            return

    _FEDORA_SELINUX_MODULE_READY = True
    Logger.print_ok("SELinux policy for systemd services configured.")


def cmd_sysctl_service(name: str, action: SysCtlServiceAction) -> None:
    """
    Helper method to execute several actions for a specific systemd service. |
    :param name: the service name
    :param action: Either "start", "stop", "restart" or "disable"
    :return: None
    """
    if is_fedora() and action in ("start", "restart") and not name.startswith("nginx"):
        ensure_fedora_systemd_selinux()

    try:
        Logger.print_status(f"{action.capitalize()} {name} ...")
        run(["sudo", "systemctl", action, name], stderr=PIPE, check=True)
        Logger.print_ok("OK!")
    except CalledProcessError as e:
        log = f"Failed to {action} {name}: {e.stderr.decode()}"
        Logger.print_error(log)
        if action in ("start", "restart") and shutil.which("journalctl"):
            journal = run(
                ["sudo", "journalctl", "-u", name, "-n", "15", "--no-pager"],
                stdout=PIPE,
                stderr=DEVNULL,
                text=True,
            )
            if journal.stdout and journal.stdout.strip():
                Logger.print_error(f"Journal output for {name}:\n{journal.stdout.strip()}")
        raise


def cmd_sysctl_manage(action: SysCtlManageAction) -> None:
    try:
        run(["sudo", "systemctl", action], stderr=PIPE, check=True)
    except CalledProcessError as e:
        log = f"Failed to run {action}: {e.stderr.decode()}"
        Logger.print_error(log)
        raise


def unit_file_exists(
    name: str, suffix: Literal["service", "timer"], exclude: List[str] | None = None
) -> bool:
    """
    Checks if a systemd unit file of the provided suffix exists.
    :param name: the name of the unit file
    :param suffix: suffix of the unit file, either "service" or "timer"
    :param exclude: List of strings of names to exclude
    :return: True if the unit file exists, False otherwise
    """
    exclude = exclude or []
    pattern = re.compile(f"^{name}(-[0-9a-zA-Z]+)?.{suffix}$")
    service_list = [
        Path(SYSTEMD, service)
        for service in SYSTEMD.iterdir()
        if pattern.search(service.name) and not any(s in service.name for s in exclude)
    ]
    return any(service_list)


def log_process(process: Popen) -> None:
    """
    Helper method to print stdout of a process in near realtime to the console.
    :param process: Process to log the output from
    :return: None
    """
    while True:
        if process.stdout is not None:
            reads = [process.stdout.fileno()]
            ret = select.select(reads, [], [])
            for fd in ret[0]:
                if fd == process.stdout.fileno():
                    line = process.stdout.readline()
                    if line:
                        print(line.strip(), flush=True)
                    else:
                        break

        if process.poll() is not None:
            break


def create_service_file(name: str, content: str) -> None:
    """
    Creates a service file at the provided path with the provided content.
    :param name: the name of the service file
    :param content: the content of the service file
    :return: None
    """
    try:
        unit_path = SYSTEMD.joinpath(name)
        run(
            ["sudo", "tee", unit_path],
            input=content.encode(),
            stdout=DEVNULL,
            check=True,
        )
        if is_fedora():
            if shutil.which("restorecon"):
                run(["sudo", "restorecon", unit_path], stderr=DEVNULL, check=False)
            ensure_fedora_systemd_selinux()
        Logger.print_ok(f"Service file created: {unit_path}")
    except CalledProcessError as e:
        Logger.print_error(f"Error creating service file: {e}")
        raise


def create_env_file(path: Path, content: str) -> None:
    """
    Creates an env file at the provided path with the provided content.
    :param path: the path of the env file
    :param content: the content of the env file
    :return: None
    """
    try:
        with open(path, "w") as env_file:
            env_file.write(content)
        Logger.print_ok(f"Env file created: {path}")
    except OSError as e:
        Logger.print_error(f"Error creating env file: {e}")
        raise


def remove_system_service(service_name: str) -> None:
    """
    Disables and removes a systemd service
    :param service_name: name of the service unit file - must end with '.service'
    :return: None
    """
    try:
        if not service_name.endswith(".service"):
            raise ValueError(f"service_name '{service_name}' must end with '.service'")

        file: Path = SYSTEMD.joinpath(service_name)
        if not file.exists() or not file.is_file():
            Logger.print_info(f"Service '{service_name}' does not exist! Skipped ...")
            return

        Logger.print_status(f"Removing {service_name} ...")
        cmd_sysctl_service(service_name, "stop")
        cmd_sysctl_service(service_name, "disable")
        remove_with_sudo(file)
        cmd_sysctl_manage("daemon-reload")
        cmd_sysctl_manage("reset-failed")
        Logger.print_ok(f"{service_name} successfully removed!")
    except Exception as e:
        Logger.print_error(f"Error removing {service_name}: {e}")
        raise


def get_service_file_path(instance_type: type, suffix: str) -> Path:
    from utils.common import convert_camelcase_to_kebabcase

    if not isinstance(instance_type, type):
        raise ValueError("instance_type must be a class")

    name: str = convert_camelcase_to_kebabcase(instance_type.__name__)
    if suffix != "":
        name += f"-{suffix}"

    file_path: Path = SYSTEMD.joinpath(f"{name}.service")

    return file_path


def get_distro_info() -> Tuple[str, str]:
    distro_info: str = check_output(["cat", "/etc/os-release"]).decode().strip()

    if not distro_info:
        raise ValueError("Error reading distro info!")

    distro_id: str = ""
    distro_id_like: str = ""
    distro_version: str = ""

    for line in distro_info.split("\n"):
        if line.startswith("ID="):
            distro_id = line.split("=")[1].strip('"').strip()
        if line.startswith("ID_LIKE="):
            distro_id_like = line.split("=")[1].strip('"').strip()
        if line.startswith("VERSION_ID="):
            distro_version = line.split("=")[1].strip('"').strip()

    if distro_id == "raspbian":
        distro_id = distro_id_like

    if not distro_id:
        raise ValueError("Error reading distro id!")
    if not distro_version:
        raise ValueError("Error reading distro version!")

    return distro_id.lower(), distro_version


def get_system_timezone() -> str:
    timezone = "UTC"
    try:
        with open("/etc/timezone", "r") as f:
            timezone = f.read().strip()
    except FileNotFoundError:
        # fallback to reading timezone from timedatectl
        try:
            result = run(
                ["timedatectl", "show", "--property=Timezone"],
                capture_output=True,
                text=True,
                check=True,
            )
            timezone = result.stdout.strip().split("=")[1]
        except CalledProcessError:
            # fallback if timedatectl fails, try reading from readlink
            try:
                result = run(
                    ["readlink", "-f", "/etc/localtime"],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                timezone = result.stdout.strip().split("zoneinfo/")[1]
            except (CalledProcessError, IndexError):
                Logger.print_warn("Could not determine system timezone, using UTC")
    return timezone
