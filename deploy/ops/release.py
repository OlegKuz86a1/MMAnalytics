import argparse
import fcntl
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

OPS = Path(__file__).resolve().parent
PROFILES = ("qwen4", "qwen3.5:27b-q4_K_M")
TAG = re.compile(r"[a-f0-9]{12}-[0-9]{1,20}")
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def run(*args, cwd=None, capture=False, env=None):
    child = dict(os.environ)
    for key in list(child):
        if key.startswith(("COMPOSE_", "TF_VAR_", "TF_CLI_ARGS", "TF_DATA_DIR")):
            del child[key]
    child.update({"CHECKPOINT_DISABLE": "1", "TF_IN_AUTOMATION": "true", **(env or {})})
    result = subprocess.run(args, cwd=cwd or OPS, check=True, text=True, env=child,
                            stdout=subprocess.PIPE if capture else None)
    if capture:
        return result.stdout.strip()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def as_bool(text):
    if text not in ("true", "false"):
        raise ValueError("Invalid boolean")
    return text == "true"


def parse(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["plan", "deploy", "rollback", "stop"])
    parser.add_argument("--target", choices=["demo", "production"], default="demo")
    parser.add_argument("--model", choices=PROFILES, default="qwen4")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--live", type=as_bool, default=False)
    parser.add_argument("--gliner", type=as_bool, default=False)
    parser.add_argument("--nli", type=as_bool, default=False)
    parser.add_argument("--concurrency", type=int, choices=[1, 2, 3], default=1)
    return parser.parse_args(argv)


def settings(args, tag):
    prefix = "MMA_QWEN4" if args.model == "qwen4" else "MMA_QWEN27"
    revision = os.getenv(prefix + "_SHA256", "") if args.live else ""
    port = int(os.getenv(prefix + "_PORT") or "8090")
    require(port in (8090, 11434), "Choose a supported local model endpoint")
    require(not (args.nli or args.gliner) or args.live, "Select live mode for NLP")
    require(not args.live or re.fullmatch("[a-f0-9]{64}", revision), "Set the trusted model fingerprint")
    require(args.target != "production" or os.getenv("MMA_DEMO_HOST"), "Set the public demo hostname")
    persistent = as_bool(os.getenv("MMA_PERSISTENCE") or ("true" if args.target == "production" else "false"))
    return dict(target=args.target, release=tag, live=args.live, persistent=persistent, model=args.model, revision=revision,
                gliner=args.gliner, nli=args.nli, concurrency=args.concurrency, llm_port=port,
                hostname=os.getenv("MMA_DEMO_HOST", "example.invalid") if args.target == "production" else "example.invalid",
                weights=os.getenv("MMA_WEIGHTS_DIR", "/srv/mma-expert/weights"))


def render(directory, variables, apply):
    for name in ("*.tf", "*.tftpl", ".terraform.lock.hcl"):
        for path in (OPS / "terraform").glob(name):
            shutil.copyfile(path, directory / path.name)
    if variables.get("persistent"):
        shutil.copyfile(OPS / "grafana" / "prepare.sql", directory / "prepare.sql")
    shutil.copyfile(OPS / "smoke.py", directory / "smoke.py")
    path = directory / "profile.tfvars.json"
    path.write_text(json.dumps(variables))
    run("terraform", "init", "-lockfile=readonly", "-input=false", "-no-color", cwd=directory)
    run("terraform", "validate", "-no-color", cwd=directory)
    run("terraform", "plan", "-input=false", "-no-color", "-out=deploy.tfplan",
        "-var-file=profile.tfvars.json", cwd=directory, capture=True)
    if apply:
        run("terraform", "apply", "-input=false", "-no-color", "deploy.tfplan", cwd=directory, capture=True)
        (directory / "deploy.tfplan").unlink()
        for config in [*directory.glob("*.conf"), *directory.glob("*.sql")]:
            config.chmod(0o644)
        profile = json.loads(run("terraform", "output", "-json", "profile", cwd=directory, capture=True))
        (directory / "release.json").write_text(json.dumps(profile))
    print("Validated", variables["target"], variables["release"], variables["model"],
          "live", variables["live"], "GLiNER", variables["gliner"], "NLI", variables["nli"],
          "jobs", variables["concurrency"], flush=True)


def ensure_audit_key(path):
    existing = path.read_bytes()
    prefix = b"MMA_AUDIT_HMAC_KEY="
    keys = re.findall(rb"(?m)^[ \t]*(?:export[ \t]+)?MMA_AUDIT_HMAC_KEY[ \t]*=([^\r\n]*)", existing)
    require(len(keys) <= 1, "Duplicate audit signing keys")
    if keys:
        require(bool(keys[0].strip()) and keys[0].strip() not in (b"''", b'""'), "Restore the audit signing key")
        return
    line = prefix + secrets.token_hex(32).encode("ascii") + b"\n"
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        updated = Path(temp) / "audit.env"
        with updated.open("xb") as stream:
            updated.chmod(0o600)
            stream.write(existing)
            if not existing.endswith(b"\n"):
                stream.write(b"\n")
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())
        updated.replace(path)


def validate_reader_key(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_uid == os.getuid()
            and path.stat().st_mode & 0o777 == 0o444 and path.stat().st_size == 64
            and re.fullmatch(rb"[0-9a-f]{64}", path.read_bytes()),
            "Restore the original database reader credential")


def create_credentials(root, target):
    folder = root / "credentials"
    require(not any((path / ".git").exists() for path in (root, *root.parents)),
            "Place the release directory outside Git")
    require(root.is_dir() and not root.is_symlink() and root.stat().st_uid == os.getuid()
            and root.stat().st_mode & 0o077 == 0, "Protect the release directory")
    require(not folder.is_symlink(), "Invalid credential path")
    names = ("db_admin", "db_gateway", "db_writer", "redis_password", "s3_admin_key", "s3_secret")
    if not folder.exists():
        existing = run("docker", "volume", "ls", "--quiet", "--filter",
                       f"label=com.docker.compose.project=mma-expert-{target}", capture=True)
        require(not any(line.endswith(("_db_data", "_redis_data", "_object_data")) for line in existing.splitlines()),
                "Restore the original credentials before mounting existing volumes")
        staging = Path(tempfile.mkdtemp(dir=root))
        try:
            values = {key: secrets.token_hex(24) for key in names}
            values["db_grafana"] = secrets.token_hex(32)
            values["s3_admin"] = secrets.token_hex(10)
            values["s3_access"] = secrets.token_hex(10)
            values["redis_config"] = ("bind 0.0.0.0\nprotected-mode yes\nappendonly yes\n"
                                      "maxmemory 256mb\nmaxmemory-policy noeviction\n"
                                      f"requirepass {values['redis_password']}\n")
            port = 15432 if target == "production" else 15433
            values["audit.env"] = ("MMA_AUDIT_DATABASE_URL=postgresql://mma_writer:"
                                   f"{values['db_writer']}@127.0.0.1:{port}/mma_audit\n")
            for key, value in values.items():
                path = staging / key
                path.write_text(value)
                path.chmod(0o600 if key == "audit.env" else 0o444)
            ensure_audit_key(staging / "audit.env")
            staging.rename(folder)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    require(folder.is_dir() and folder.stat().st_uid == os.getuid()
            and folder.stat().st_mode & 0o077 == 0, "Protect the credential directory")
    for key in (*names, "s3_admin", "s3_access", "redis_config", "audit.env"):
        path = folder / key
        mode = 0o600 if key == "audit.env" else 0o444
        require(not path.is_symlink() and path.is_file() and path.stat().st_uid == os.getuid()
                and path.stat().st_mode & 0o777 == mode and path.stat().st_size > 0,
                "Restore missing or invalid release credentials")
    ensure_audit_key(folder / "audit.env")
    reader = folder / "db_grafana"
    if not reader.exists() and not reader.is_symlink():
        require(not any(read_profile(path).get("prepare_reader") for path in versions(root) if path),
                "Restore the original database reader credential")
        with reader.open("x") as stream:
            stream.write(secrets.token_hex(32))
        reader.chmod(0o444)
    validate_reader_key(reader)


def play(book, **values):
    run("ansible-playbook", "-i", "localhost,", str(OPS / book),
        "--extra-vars", json.dumps(values), env={"ANSIBLE_NOCOLOR": "1"})


def read_profile(directory):
    require(directory.is_dir() and TAG.fullmatch(directory.name), "Invalid release path")
    data = json.loads((directory / "release.json").read_text())
    require(data["release"] == directory.name, "Release metadata mismatch")
    return data


def ensure_idle(directory):
    data = read_profile(directory)
    url = f"http://127.0.0.1:{data['port']}/health"
    try:
        stream = LOCAL.open(url, timeout=9)
    except urllib.error.HTTPError as error:
        if error.code != 503:
            raise
        stream = error
    except urllib.error.URLError as error:
        if not isinstance(error.reason, ConnectionRefusedError):
            raise
        running = run("docker", "compose", "-f", str(directory / "compose.json"), "ps",
                      "--status", "running", "-q", "gateway", capture=True)
        require(not running, "Gateway is running but unavailable")
        return
    with stream:
        require(json.load(stream).get("busy") is False, "Wait for jobs to finish before release")


def change(directory, target, infer):
    data = read_profile(directory)
    prepare_reader = data.get("persistent", False) and data.get("prepare_reader", False)
    if data.get("persistent"):
        require((directory.parent / "credentials").is_dir(), "Restore the release credential directory")
    if prepare_reader:
        require((directory / "prepare.sql").is_file(), "Restore the database reader setup script")
        validate_reader_key(directory.parent / "credentials/db_grafana")
    play("switch.yml", directory=str(directory), target=target, infer=infer and data["live"],
         prepare_reader=prepare_reader,
         **{k: data[k] for k in ("model", "live", "origin", "port")})


def stop(directory, target):
    run("docker", "compose", "--project-name", "mma-expert-" + target, "-f",
        str(directory / "compose.json"), "down", "--remove-orphans", "--timeout", "30")


def record(root, active, previous):
    temporary = root / ".next"
    temporary.write_text(json.dumps({"active": active.name if active else None,
                                     "previous": previous.name if previous else None}))
    temporary.replace(root / "state.json")


def switch(root, candidate, active, target, infer=True):
    if active:
        ensure_idle(active)
    try:
        change(candidate, target, infer)
        record(root, candidate, active)
    except (Exception, KeyboardInterrupt):
        print("Activation failed. Restoring the previous state.", flush=True)
        if active:
            change(active, target, False)
        else:
            stop(candidate, target)
        raise


def versions(root):
    path = root / "state.json"
    history = json.loads(path.read_text()) if path.exists() else {}
    output = []
    for key in ("active", "previous"):
        value = history.get(key)
        require(not value or TAG.fullmatch(value), "Invalid release history")
        output.append(root / value if value else None)
    return output


def build(args, root):
    require(args.source is not None, "Select an application checkout")
    source = args.source.resolve()
    require((source / "expert/gateway/pom.xml").is_file(), "Selected commit does not contain the demo")
    sha = run("git", "rev-parse", "HEAD", cwd=source, capture=True)
    require(re.fullmatch(r"[a-f0-9]{40}", sha), "Invalid application SHA")
    require(not run("git", "status", "--porcelain", "--untracked-files=normal", cwd=source, capture=True),
            "Use a clean checkout")
    tag = sha[:12] + "-" + str(time.time_ns())
    spec = settings(args, tag)
    if args.action == "plan":
        with tempfile.TemporaryDirectory() as working:
            render(Path(working), spec, False)
        return
    folder = root / tag
    folder.mkdir(mode=0o700)
    render(folder, spec, True)
    (folder / "commit").write_text(sha)
    for part in ("gliner", "nli"):
        if spec[part]:
            require((Path(spec["weights"]) / part / "model.safetensors").is_file(), "Missing weights for " + part)
    if spec["persistent"]:
        create_credentials(root, args.target)
    play("build.yml", source=str(source), directory=str(folder), tag=tag, target=args.target, persistent=spec["persistent"],
         live=args.live, nlp=args.gliner or args.nli)
    return folder


def release(args):
    os.umask(0o077)
    base = Path(os.getenv("MMA_RELEASE_HOME", str(Path.home() / ".local/share/mma-expert"))).expanduser().resolve()
    root = base / args.target
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    with (base / ".release.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        active, previous = versions(root)
        if args.action == "stop":
            if active:
                ensure_idle(active)
                stop(active, args.target)
                record(root, None, active)
            return
        if args.action == "rollback":
            require(previous, "No previous known-good release")
            switch(root, previous, active, args.target, False)
            return
        candidate = build(args, root)
        if candidate:
            switch(root, candidate, active, args.target)


if __name__ == "__main__":
    try:
        release(parse())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(str(error) if isinstance(error, ValueError) else "Release failed: " + type(error).__name__, file=sys.stderr)
        sys.exit(1)
