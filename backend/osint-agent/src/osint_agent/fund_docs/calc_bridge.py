"""Run Calc on a temporary, read-only copy. No unconfined fallback."""

import json
import math
import os
import subprocess
import tempfile
import threading
from collections import defaultdict
from pathlib import Path

from openpyxl.utils import coordinate_to_tuple

_LOCK = threading.Lock()


def command(path):
    worker = Path(__file__).with_name("calc_worker.py")
    if os.getenv("MMA_CALC_ENGINE") == "docker":
        # Only the disposable workbook and the fixed helper are visible to Calc.
        return [
            "/usr/bin/docker",
            "run",
            "--rm",
            "--pull=never",
            "-i",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=1536m",
            "--cpus=2",
            "--pids-limit=128",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,nodev,size=512m",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--mount",
            f"type=bind,src={path.resolve()},dst=/input.xlsx,readonly",
            "--mount",
            f"type=bind,src={worker.resolve()},dst=/run.py,readonly",
            "--entrypoint",
            "/usr/bin/timeout",
            "mma-local-calc:1",
            "-k",
            "2",
            "58",
            "/usr/bin/python3",
            "-I",
            "/run.py",
        ]
    engine = Path(os.environ.get("MMA_CALC_HOME", "/usr/lib/libreoffice"))
    if not (engine / "program/libsclo.so").is_file():
        raise FileNotFoundError("Calc")
    mount = (
        []
        if engine == Path("/usr/lib/libreoffice")
        else ["--ro-bind", str(engine), "/usr/lib/libreoffice"]
    )
    return [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--symlink",
        "usr/bin",
        "/bin",
        "--ro-bind",
        "/etc/fonts",
        "/etc/fonts",
        "--ro-bind",
        "/etc/libreoffice",
        "/etc/libreoffice",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(path),
        "/input.xlsx",
        "--ro-bind",
        str(worker),
        "/run.py",
        "--chdir",
        "/tmp",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/bin",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "SAL_USE_VCLPLUGIN",
        "svp",
        "--cap-drop",
        "ALL",
        *mount,
        "/usr/bin/prlimit",
        "--as=3221225472",
        "--cpu=50",
        "--fsize=134217728",
        "--",
        "/usr/bin/python3",
        "-I",
        "/run.py",
    ]


def evaluate(data, positions):
    if not positions:
        return {}
    if len(positions) > 100000:
        raise ValueError("too_many_formulas")
    tiles = defaultdict(lambda: defaultdict(dict))
    for name, cell in positions:
        r, c = coordinate_to_tuple(cell)
        tiles[name][r // 64, c // 32][r - 1, c - 1] = (name, cell)
    order = []
    request = []
    total = 0
    for name, blocks in tiles.items():
        queries = []
        for points in blocks.values():
            rows, cols = zip(*points, strict=True)
            total += (max(cols) - min(cols) + 1) * (max(rows) - min(rows) + 1)
            if total > 1500000 or len(blocks) > 1500:
                raise ValueError("sparse")
            queries.append([min(cols), min(rows), max(cols), max(rows), list(points)])
            order.extend(points.values())
        request.append([name, queries])
    with _LOCK, tempfile.TemporaryDirectory(prefix="mma-calc-") as private:
        path = Path(private) / "input.xlsx"
        path.write_bytes(data)
        path.chmod(0o400)
        p = subprocess.run(
            command(path),
            input=json.dumps(request).encode(),
            timeout=65,
            check=True,
            capture_output=True,
            env={"PATH": "/usr/bin"},
        )
        values = json.loads(p.stdout)
        if not isinstance(values, list) or any(
            v not in ("unsupported", "text", "error")
            and not (type(v) in (float, int) and math.isfinite(v))
            for v in values
        ):
            raise ValueError("invalid result")
        return dict(zip(order, values, strict=True))
