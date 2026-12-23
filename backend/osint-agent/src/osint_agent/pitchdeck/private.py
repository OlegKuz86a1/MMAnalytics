import os
import re
from pathlib import Path


def workspace_inference() -> str | None:
    if os.getenv("MMA_WORKSPACE_ENABLED", "").lower() != "true":
        return None
    address = os.getenv("MMA_INFERENCE_URL", "")
    if address not in {"http://inference:8100", "http://127.0.0.1:8100"}:
        raise ValueError("Invalid private MMA_INFERENCE_URL")
    return address + "/v1"


def secret(name, *, required=False):
    path = os.getenv(name + "_FILE")
    if path:
        file = Path(path)
        try:
            if not file.is_absolute() or not file.is_file() or file.stat().st_size > 8192:
                raise ValueError(f"Invalid {name}_FILE")
            value = file.read_bytes().removesuffix(b"\n").removesuffix(b"\r")
        except OSError:
            raise ValueError(f"Cannot read {name}_FILE") from None
        if not re.fullmatch(rb"[!-~]+", value):
            raise ValueError(f"Invalid {name}_FILE")
        return value.decode("ascii")
    if required:
        raise ValueError(f"Missing {name}_FILE")
    return os.getenv(name)
