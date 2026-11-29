"""Start the local web application.

    python -m eventwise.api

Host, port and storage come from ``.env`` / ``EVENTWISE_*`` variables; the
server always binds to a loopback address.
"""

import uvicorn

from ..settings import Settings


def main() -> None:
    settings = Settings.from_env()
    settings.validate()
    uvicorn.run("eventwise.api.app:create_app", factory=True, host=settings.host, port=settings.port,
                log_level=settings.log_level.lower(), access_log=False, timeout_graceful_shutdown=10)


if __name__ == "__main__":
    main()
