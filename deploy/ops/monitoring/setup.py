import argparse
import hashlib
import os
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHARTS = HERE.parent / "grafana"
PACKAGES = {
    "prometheus": ("3.17.0", "9a73a05033c76ccec9dba2285eabdd897d347186908fa79417356f915fdb9427"),
    "grafana": ("13.4.1", "b5b19a018c5cd20bb94b6fdbe248a1572a04a51b060e9cf4ee16275ccc8f32ba"),
}


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def put(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink(), "Invalid destination")
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        out.write(content)
    Path(out.name).replace(path)


def process(*cmd):
    subprocess.run(cmd, check=True)


def install(base, app):
    version, expected = PACKAGES[app]
    archive = base / "downloads" / f"{app}-{version}.tar.gz"
    destination = base / "releases" / version
    with archive.open("rb") as file:
        require(hashlib.file_digest(file, "sha256").hexdigest() == expected, "Unexpected package checksum")
    destination.parent.mkdir(exist_ok=True)
    if not destination.exists():
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            with tarfile.open(archive, "r:gz") as file:
                file.extractall(temp, filter="data")
            roots = list(Path(temp).iterdir())
            require(len(roots) == 1 and roots[0].is_dir() and not roots[0].is_symlink(), "Unexpected release layout")
            roots[0].rename(destination)
    return destination


def service(app, base, command, extra=""):
    unit = f"mma-{app}.service"
    unit_path = Path.home() / ".config/systemd/user" / unit
    header = f"[Unit]\nDescription=MacroMind {app}\n"
    require(not unit_path.exists() or unit_path.read_text().startswith(header), "Existing unrelated unit")
    put(unit_path, header + f"""
[Service]
Type=simple
WorkingDirectory={base}
{extra}
ExecStart={command}
NoNewPrivileges=true
UMask=0077
Restart=on-failure
RestartSec=10
MemoryMax=1G
CPUQuota=100%
TasksMax=256
TimeoutStopSec=45

[Install]
WantedBy=default.target
""")
    process("systemd-analyze", "--user", "verify", unit_path)
    process("systemctl", "--user", "daemon-reload")
    process("systemctl", "--user", "enable", unit)
    process("systemctl", "--user", "restart", unit)


def prometheus(base):
    binary = install(base, "prometheus")
    config = HERE / "prometheus.yml"
    process(binary / "promtool", "check", "config", config)
    put(base / "prometheus.yml", config.read_text())
    (base / "data").mkdir(exist_ok=True)
    service("prometheus", base, f"{binary}/prometheus --config.file={base}/prometheus.yml "
            f"--storage.tsdb.path={base}/data --storage.tsdb.retention.time=15d "
            "--storage.tsdb.retention.size=2GB --web.listen-address=127.0.0.1:9090")


def grafana(base):
    binary = install(base, "grafana")
    for folder in ("data", "logs", "plugins", "credentials", "provisioning/plugins",
                   "provisioning/alerting", "provisioning/notifiers"):
        (base / folder).mkdir(parents=True, exist_ok=True)
    for name in ("admin", "key"):
        secret = base / "credentials" / name
        if not secret.exists():
            require(not (base / "data/grafana.db").exists(), "Restore Grafana credentials first")
            with secret.open("x") as file:
                file.write(secrets.token_hex(32) + "\n")
        require(not secret.is_symlink() and secret.stat().st_mode & 0o077 == 0, "Insecure Grafana secret")
    put(base / "grafana.ini", (HERE / "grafana.ini").read_text().replace("@ROOT@", str(base)))
    put(base / "provisioning/datasources/gpu.yaml", (HERE / "prometheus.yaml").read_text())
    put(base / "provisioning/dashboards/mma.yaml", (CHARTS / "provider.yaml").read_text())
    put(base / "dashboards/gpu.json", (CHARTS / "gpu.json").read_text())
    service("grafana", base, f"{binary}/bin/grafana server --homepath={binary} --config={base}/grafana.ini",
            f"Environment=MMA_GRAFANA_DASHBOARDS={base}/dashboards\n"
            f"EnvironmentFile=-{base}/credentials/audit.env")


def audit(base, port):
    require((base / "grafana.ini").exists(), "Install Grafana first")
    key = sys.stdin.readline().strip()
    require(re.fullmatch(r"[a-f0-9]{64}", key), "Expected the dedicated Grafana reader credential")
    put(base / "credentials/audit.env", f"MMA_GRAFANA_DB_HOST=127.0.0.1:{port}\nMMA_GRAFANA_DB_PASSWORD={key}\n")
    source = (CHARTS / "datasource.yaml").read_text().replace("isDefault: true", "isDefault: false")
    put(base / "provisioning/datasources/audit.yaml", source)
    put(base / "dashboards/dashboard.json", (CHARTS / "dashboard.json").read_text())
    process("systemctl", "--user", "restart", "mma-grafana.service")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("component", choices=("prometheus", "grafana", "audit"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--db-port", type=int, default=15432, choices=(15432, 15433, 15434))
    args = parser.parse_args()
    require(os.getuid() != 0, "Run as the monitoring user")
    os.umask(0o077)
    base = args.root / ("grafana" if args.component == "audit" else args.component)
    require(base.resolve() == base and re.fullmatch(r"/[A-Za-z0-9_/-]+", str(base)), "Invalid path")
    require(base.stat().st_uid == os.getuid() and base.stat().st_mode & 0o077 == 0, "Use a private service directory")
    if args.component == "audit":
        audit(base, args.db_port)
    elif args.component == "prometheus":
        prometheus(base)
    else:
        grafana(base)


if __name__ == "__main__":
    main()
