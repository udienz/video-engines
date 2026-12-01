from __future__ import annotations

import logging
import sys

from ve_dispatch_agent import SERVICE_NAME
from ve_dispatch_agent.app import create_app
from ve_dispatch_agent.config import DispatchAgentSettings
from ve_shared.config import load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging
from ve_shared.service import run_service

EXIT_CONFIG_ERROR = 2


def main() -> int:
    configure_logging(SERVICE_NAME)
    try:
        settings = load_settings(DispatchAgentSettings)
    except ConfigurationError as exc:
        logging.getLogger(SERVICE_NAME).error(
            exc.message, extra={"fields": {"code": exc.code, **exc.details}}
        )
        return EXIT_CONFIG_ERROR
    configure_logging(SERVICE_NAME, settings.log_level, settings.log_format)
    run_service(create_app(settings), settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
