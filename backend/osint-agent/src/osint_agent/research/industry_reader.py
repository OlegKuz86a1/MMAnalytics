"""Bounded public HTTPS reader. No redirects outside an authorised company domain."""

import asyncio
import hashlib
import os
import re
import ssl
import subprocess
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import urljoin, urlsplit

import httpx
from lxml import html

from .memo_links import pinned
from .memo_sources import source_url

ROS = "rosstat.gov.ru"
LIMIT = 12 * 1024 * 1024


def scoped(url, domain):
    host = urlsplit(url).hostname or ""
    return bool(domain) and (host == domain or host.endswith("." + domain))


def tls(host):
    if host not in (ROS, "www." + ROS):
        return True
    return russian_tls()


def russian_tls():
    # gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt; scoped to Rosstat and EIS.
    data = Path(__file__).with_name("rosstat-root.pem").read_text()
    if (
        hashlib.sha256(ssl.PEM_cert_to_DER_cert(data)).hexdigest()
        != "d26d2d0231b7c39f92cc738512ba54103519e4405d68b5bd703e9788ca8ecf31"
    ):
        raise ValueError("Unexpected root")
    return ssl.create_default_context(cadata=data)


def safe_link(base, href):
    try:
        url = urljoin(base, href.strip())
    except (ValueError, TypeError):
        return ""
    if url.startswith("http://"):
        url = "https://" + url[7:]
    url = source_url(url)
    if not url or re.search(
        r"/(?:logout|signin|register|cart|basket|login|unsubscribe|order)(?:[/?]|$)|[?&](?:action|add|delete|buy|download_token)=",
        url,
        re.I,
    ):
        return ""
    return url


async def download(url, domain=None, *, workbook=False):
    for _ in range(4):
        url = source_url(url)
        if not url or (domain and not scoped(url, domain)):
            raise ValueError("domain")
        endpoint, host = await pinned(url)
        if workbook and host not in (ROS, "www." + ROS):
            raise ValueError("publisher")
        if workbook:
            endpoint = url
        async with httpx.AsyncClient(
            trust_env=False, verify=tls(host), timeout=20 if workbook else 7
        ) as c:
            async with c.stream(
                "GET",
                endpoint,
                headers={
                    "Host": host,
                    "User-Agent": "MacroMind-Research/1.0",
                    "Accept-Encoding": "identity",
                },
                extensions={"sni_hostname": host},
            ) as resp:
                if resp.is_redirect and resp.headers.get("location"):
                    url = safe_link(url, resp.headers["location"])
                    continue
                resp.raise_for_status()
                if resp.headers.get("content-encoding", "identity") != "identity":
                    raise ValueError("encoding")
                buf = bytearray()
                async for part in resp.aiter_raw(chunk_size=65536):
                    if len(buf) + len(part) > LIMIT:
                        raise ValueError("size")
                    buf.extend(part)
                return url, bytes(buf), resp.headers.get("content-type", "").lower()
    raise ValueError("redirect")


def pdf_pages(data):
    # Local poppler, no shell or file paths from a site. Do not retain the original in the KB.
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    binary = "pdftotext"
    if (root := os.getenv("MMA_LOCAL_TOOLS")) and (Path(root) / "usr/bin/pdftotext").is_file():
        binary = str(Path(root) / "usr/bin/pdftotext")
        env["LD_LIBRARY_PATH"] = str(Path(root) / "usr/lib/x86_64-linux-gnu")
    command = [
        "prlimit",
        "--as=536870912",
        "--cpu=6",
        "--fsize=12000000",
        "--",
        binary,
        "-enc",
        "UTF-8",
        "-layout",
        "-f",
        "1",
        "-l",
        "80",
        "-",
        "-",
    ]
    with (
        TemporaryFile() as output,
        subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=subprocess.DEVNULL,
            env=env,
        ) as p,
    ):
        try:
            p.communicate(data, timeout=9)
            output.seek(0)
            raw = output.read(3_000_000)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise ValueError("pdf-timeout") from None
        if p.returncode:
            raise ValueError("pdf")
    return [s[:45000] for s in raw[:3_000_000].decode("utf8", "replace").split("\f")[:80]]


def parse(url, data, mime):
    doc = dict(url=url, sha=hashlib.sha256(data).hexdigest(), links=[], title="", status="read")
    if data.startswith(b"%PDF-"):
        pages = pdf_pages(data)
        if not any(len(s.strip()) > 40 for s in pages):
            doc["status"] = "needs_ocr"
        return dict(doc, format="pdf", pages=pages)
    if "text/html" not in mime and "application/xhtml" not in mime:
        raise ValueError("format")
    charset = (
        "windows-1251"
        if re.search(rb"(?:windows-|cp)1251", data[:2500].lower()) or "1251" in mime
        else "utf-8"
    )
    page = html.fromstring(
        data[:3_000_000], parser=html.HTMLParser(no_network=True, encoding=charset)
    )
    for el in page.xpath("//style|//script|//noscript|//form|//iframe|//svg"):
        el.drop_tree()
    for a in page.xpath("//a[@href]")[:1800]:
        dest = safe_link(url, a.get("href"))
        if dest and dest != url:
            label = " ".join(a.text_content().split())[:135]
            doc["links"].append((label, dest))
    # Keep only labelled corporate identifiers separately. Avoid adding footer text
    # to the evidence used for market and product analysis.
    for el in page.xpath("//footer"):
        text = " ".join(el.itertext())[:20000]
        labels = re.findall(
            r"\b(?:ИНН(?:\s*/\s*КПП)?|ОГРН|INN|Tax ID)\s*[:№-]?\s*(?:\d{10}|\d{13})(?!\d)",
            text,
            re.I,
        )
        if labels:
            doc.setdefault("legal_labels", []).extend(labels[:8])
    for el in page.xpath("//footer|//header|//nav|//aside"):
        if el.getparent() is not None:
            el.drop_tree()
    title = " ".join((page.findtext(".//title") or "").split())[:160]
    for el in page.xpath("//p|//h1|//h2|//h3|//li|//tr|//div|//br|//section"):
        el.tail = "\n" + (el.tail or "")
    text = page.text_content()
    return dict(doc, title=title, format="html", pages=[text[:640000]])


async def read(url, domain=None):
    from ..pitchdeck import report_schedule
    from . import search_session

    session = search_session.current()

    if session and report_schedule.enabled():
        return await session.read_page(url, domain, lambda: _read(url, domain))
    return await _read(url, domain)


async def _read(url, domain):
    try:
        args = await asyncio.wait_for(download(url, domain), timeout=13)
        return await asyncio.to_thread(parse, *args)
    except (
        ValueError,
        TypeError,
        OSError,
        asyncio.TimeoutError,
        httpx.HTTPError,
        html.etree.LxmlError,
    ) as exc:
        status = "unavailable"
        if isinstance(exc, httpx.HTTPStatusError):
            status = "http_" + str(exc.response.status_code)
        elif isinstance(exc, ValueError) and str(exc) in (
            "size",
            "format",
            "domain",
            "pdf",
            "encoding",
        ):
            status = str(exc)
        return dict(url=url, status=status, pages=[], links=[])
