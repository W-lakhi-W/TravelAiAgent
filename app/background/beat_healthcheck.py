"""Celery Beat liveness probe for the container health check."""

from pathlib import Path


def main() -> None:
    """Exit successfully only while a Celery Beat process exists in this container."""
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal() or process.name == "1":
            continue
        try:
            command = (process / "cmdline").read_bytes().lower()
        except OSError:
            continue
        if b"celery" in command and b"beat" in command:
            return
    raise SystemExit(1)


if __name__ == "__main__":
    main()
