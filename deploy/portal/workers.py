"""Each workspace owns its backend process, on-disk files and in-memory jobs."""
import asyncio
import contextlib
import os
import re
import shutil
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent


class CapacityError(Exception):
    pass


def private_command(base: Path, folder: Path, guest: bool):
    env = {k: v for k, v in os.environ.items()
           if k.startswith(("MMA_DECK_", "MMA_TOOLS_", "MMA_SLIDE_", "PITCHDECK_"))
           or k in ("PATH", "LANG", "TESSDATA_PREFIX", "MMA_LOCAL_TOOLS", "MMA_PUBLIC_LIVE")}
    env.update(HOME=str(folder / "home"), TMPDIR=str(folder / "tmp"),
               PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=f"{HERE}:{HERE}/src",
               PITCHDECK_DATA_DIR=str(folder / "projects"),
               MMA_PUBLIC_RESEARCH_DIR=str(folder / "public"),
               MMA_DEMO_SPACE="1" if guest else "0",
               OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="2")
    # The gateway's credentials and all sibling workspaces lie outside this allowlist.
    home = Path.home()
    args = ["/usr/bin/setpriv", "--no-new-privs", "--landlock-access", "fs"]
    ro = "read-file,read-dir"
    rw = f"{ro},write-file,make-dir,make-reg,make-sock,remove-file,remove-dir,refer,truncate"
    for access, paths in [
        ("execute," + ro, (Path("/usr"), Path(sys.prefix), home / ".local/share/uv/python",
                           home / "apps/mma-harness/tools")),
        (ro, (Path("/etc"), Path("/run/systemd/resolve"), HERE, home / ".cache/mma2/eis")),
        (rw, (folder,)),
        ("read-file,write-file", (Path("/dev/null"),)),
        ("read-file", (Path("/dev/urandom"),)),
    ]:
        for path in paths:
            if path.exists():
                args.extend(["--landlock-rule", f"path-beneath:{access}:{path}"])
    args.extend([sys.executable, "-m", "uvicorn", "worker:app", "--uds", str(folder / "api.sock"),
                 "--no-access-log", "--no-proxy-headers", "--log-level", "warning"])
    return args, env


@dataclass
class Worker:
    process: asyncio.subprocess.Process
    client: httpx.AsyncClient
    touched: float
    pending: int = 0

    async def close(self):
        await self.client.aclose()
        if self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(self.process.wait(), 4)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(self.process.pid, signal.SIGKILL)
                await self.process.wait()


class Pool:
    def __init__(self, store, maximum=12):
        self.store = store
        self.maximum = maximum
        self.running = {}
        self.locks = {}
        self.slots = asyncio.Lock()

    def folder(self, space):
        if not re.fullmatch("[a-f0-9]{32}", space):
            raise ValueError("Invalid workspace")
        return self.store.base / "spaces" / space

    async def stop(self, key):
        worker = self.running.pop(key, None)
        if worker:
            await worker.close()

    async def prune(self, idle=600):
        for key, worker in list(self.running.items()):
            if worker.pending or time.monotonic() - worker.touched < idle:
                continue
            try:
                res = await worker.client.get("/internal/idle", timeout=1)
                if res.status_code != 204:
                    continue
            except httpx.HTTPError:
                if worker.process.returncode is None:
                    continue
            if (not worker.pending and self.running.get(key) is worker
                    and time.monotonic() - worker.touched >= idle):
                await self.stop(key)

    async def reap(self):
        for space in self.store.expired():
            async with self.locks.setdefault(space, asyncio.Lock()):
                await self.stop(space)
                folder = self.folder(space)
                if folder.exists():
                    await asyncio.to_thread(shutil.rmtree, folder)
                self.store.forget(space)
            self.locks.pop(space, None)
        await self.prune()

    async def launch(self, key, guest):
        folder = self.folder(key)
        for part in ["home", "tmp", "projects", "public"]:
            (folder / part).mkdir(mode=0o700, parents=True, exist_ok=True)
        sock = folder / "api.sock"
        sock.unlink(missing_ok=True)
        args, env = private_command(self.store.base, folder, guest)
        process = await asyncio.create_subprocess_exec(*args, env=env, cwd=folder,
            start_new_session=True, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        client = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(sock)),
                                   base_url="http://127.0.0.1", timeout=3900, trust_env=False)
        worker = Worker(process, client, time.monotonic())
        self.running[key] = worker
        try:
            for _ in range(300):
                if process.returncode is not None:
                    break
                if sock.exists():
                    try:
                        if (await client.get("/health", timeout=2)).status_code == 200:
                            return worker
                    except httpx.HTTPError:
                        pass
                await asyncio.sleep(.1)
            raise CapacityError()
        except BaseException:
            await self.stop(key)
            raise

    @contextlib.asynccontextmanager
    async def lease(self, session):
        key = session["id"]
        guest = session["owner"] is None
        async with self.locks.setdefault(key, asyncio.Lock()):
            if session["deadline"] <= self.store.clock():
                raise CapacityError()
            worker = self.running.get(key)
            if worker is None or worker.process.returncode is not None:
                async with self.slots:
                    await self.stop(key)
                    if len(self.running) >= self.maximum:
                        await self.prune(20)
                    if len(self.running) >= self.maximum + (0 if guest else 1):
                        raise CapacityError()
                    worker = await self.launch(key, guest)
            worker.pending += 1
        try:
            yield worker.client
        finally:
            worker.pending -= 1
            worker.touched = time.monotonic()

    async def close(self):
        await asyncio.gather(*(self.stop(key) for key in list(self.running)))
