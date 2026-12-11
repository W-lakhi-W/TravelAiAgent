"""Windows Uvicorn entry point using a selector loop required by psycopg's async pool."""

import asyncio

import uvicorn


def main() -> None:
    """Run the ASGI server with one explicit selector loop on Windows."""
    config = uvicorn.Config("app.main:app", host="127.0.0.1", port=8000, loop="none")
    server = uvicorn.Server(config)
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(server.serve())


if __name__ == "__main__":
    main()
