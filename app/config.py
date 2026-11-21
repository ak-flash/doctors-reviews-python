import os


def get_port() -> int:
    value = os.getenv("PORT") or "9000"
    try:
        port = int(value)
    except ValueError:
        raise ValueError("PORT must be an integer between 1 and 65535") from None
    if not 1 <= port <= 65535:
        raise ValueError("PORT must be an integer between 1 and 65535")
    return port
