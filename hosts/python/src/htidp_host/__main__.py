"""Run the host in the foreground: python -m htidp_host (see hosts/README.md for the settings)."""

import logging

import uvicorn

from .app import create_app
from .config import Config


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    config = Config.from_env()
    if not config.accounts:
        logging.getLogger("htidp").warning("HTIDP_ACCOUNTS is empty: nobody can sign in")
    # The access log is off: it would write whole secret URLs (00, section 10).
    uvicorn.run(create_app(config), host="127.0.0.1" if config.dev else "0.0.0.0", port=config.port,
                access_log=False, log_level="info")


if __name__ == "__main__":
    main()
