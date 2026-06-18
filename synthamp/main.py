import uvicorn

from .api import app


def main() -> None:
    import os
    host = os.environ.get("SYNTHAMP_HOST", "0.0.0.0")
    port = int(os.environ.get("SYNTHAMP_PORT", "8000"))
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
