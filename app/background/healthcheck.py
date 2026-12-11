"""Small Celery worker liveness probe for container health checks."""

import socket
import sys

from app.background.celery_app import celery_app


def main() -> None:
    """Exit successfully only when this worker answers its own control ping."""
    replies = celery_app.control.inspect(timeout=3.0).ping() or {}
    expected_worker = f"worker@{socket.gethostname()}"
    if expected_worker not in replies:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(1)
