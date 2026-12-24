"""Local portal configuration. Never derive the trusted origin from a request."""
import os
import re
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

PRIVATE_NETWORKS = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def domain():
    name = os.environ["MMA_PORTAL_DOMAIN"].strip().lower()
    labels = name.split(".")
    if (len(name) > 253 or len(labels) < 2 or labels[-1].isdigit()
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                       for part in labels)):
        raise ValueError("MMA_PORTAL_DOMAIN must contain only the DNS name")
    return name


def private_ip(key):
    address = IPv4Address(os.environ[key])
    if not any(address in net for net in PRIVATE_NETWORKS):
        raise ValueError(f"{key} must be a private IPv4 address")
    return str(address)


def render_link():
    app = private_ip("MMA_APP_IP")
    edge = private_ip("MMA_EDGE_LINK_IP")
    if app == edge:
        raise ValueError("Portal and gateway need different addresses")
    name = domain()
    conf = Path(__file__).with_name("link.conf").read_text()
    return (conf.replace("@APP_IP@", app).replace("@EDGE_LINK_IP@", edge)
            .replace("@DOMAIN@", name)), f"MMA_PORTAL_DOMAIN={name}\n"


if __name__ == "__main__":
    nginx, settings = render_link()
    directory = Path(__file__).resolve().parents[1] / "link"
    (directory / "nginx.conf").write_text(nginx)
    (directory / "portal.env").write_text(settings)
