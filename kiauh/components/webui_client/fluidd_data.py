# ======================================================================= #
#  Copyright (C) 2020 - 2026 Dominik Willner <dev.dw-0@proton.me>         #
#                                                                         #
#  This file is part of KIAUH - Klipper Installation And Update Helper    #
#  https://github.com/dw-0/kiauh                                          #
#                                                                         #
#  This file may be distributed under the terms of the GNU GPLv3 license  #
# ======================================================================= #

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from components.webui_client.base_data import (
    BaseWebClient,
    BaseWebClientConfig,
    WebClientConfigType,
    WebClientType,
)
from core.constants import NGINX_SITES_AVAILABLE


@dataclass()
class FluiddConfigWeb(BaseWebClientConfig):
    client_config: WebClientConfigType = WebClientConfigType.FLUIDD
    name: str = client_config.value
    display_name: str = name.title()
    config_dir: Path = Path.home().joinpath("fluidd-config")
    config_filename: str = "fluidd.cfg"
    config_section: str = f"include {config_filename}"
    repo_url: str = "https://github.com/fluidd-core/fluidd-config.git"


@dataclass()
class FluiddData(BaseWebClient):
    BASE_DL_URL = "https://github.com/fluidd-core/fluidd/releases"

    client: WebClientType = WebClientType.FLUIDD
    name: str = client.value
    display_name: str = name.capitalize()
    client_dir: Path = Path.home().joinpath("fluidd")
    config_file: Path = client_dir.joinpath("config.json")
    repo_path: str = "fluidd-core/fluidd"
    nginx_config: Path = NGINX_SITES_AVAILABLE.joinpath("fluidd")
    nginx_access_log: Path = Path("/var/log/nginx/fluidd-access.log")
    nginx_error_log: Path = Path("/var/log/nginx/fluidd-error.log")
    client_config: BaseWebClientConfig = None
    download_url: str | None = None

    def __post_init__(self):
        from components.webui_client.client_utils import (
            get_download_url,
            get_nginx_config_path,
        )

        self.nginx_config = get_nginx_config_path(self.name)
        self.client_config = FluiddConfigWeb()
        self.download_url = get_download_url(self.BASE_DL_URL, self)
