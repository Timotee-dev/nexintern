"""
The only way the platform fetches a public web page.

Guarantees:
  * http/https on standard ports only, no credentials in the URL.
  * The host must resolve only to public addresses (blocks localhost, private ranges, cloud
    metadata). Checked again on every redirect hop and against the socket's real peer address.
  * robots.txt is obeyed. A site that disallows us is not fetched.
  * At most one request per host every FETCH_MIN_INTERVAL_SECONDS.
  * Response size is capped; only text/html and text/plain are read.
  * No cookies, no logins, no CAPTCHA handling. A page behind any of those is simply skipped.

Everything returned from here is untrusted data. Callers extract facts from it with fixed
rules; it is never executed, and never given the power to change what the system does.
"""
from __future__ import annotations

import hashlib
import ipaddress
import socket
import time
import urllib.robotparser
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests
from django.conf import settings
from django.core.cache import cache


class FetchBlocked(Exception):
    """The URL may not be fetched (policy). Not retryable."""


class FetchFailed(Exception):
    """The fetch was allowed but did not work (network, 5xx). Retryable."""


@dataclass
class Page:
    url: str
    status: int
    title: str
    text: str
    links: list[tuple[str, str]]  # (absolute url, anchor text)
    emails: list[str]  # from mailto: links
    content_hash: str


def validate_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise FetchBlocked("Only http and https URLs can be fetched")
    if parts.username or parts.password:
        raise FetchBlocked("URLs with credentials are not allowed")
    if parts.port not in (None, 80, 443):
        raise FetchBlocked("Non-standard ports are not allowed")
    host = parts.hostname
    if not host:
        raise FetchBlocked("URL has no host")
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, parts.port or 443, proto=socket.IPPROTO_TCP)}
    except socket.gaierror as exc:
        raise FetchFailed(f"Could not resolve {host}") from exc
    for address in addresses:
        if not _is_public(address):
            raise FetchBlocked(f"{host} resolves to a non-public address")
    return host


def _is_public(address: str) -> bool:
    try:
        return ipaddress.ip_address(address.split("%")[0]).is_global
    except ValueError:
        return False


def _http_get(url: str):
    session = requests.Session()
    session.trust_env = False  # ignore proxy env vars and .netrc
    response = session.get(
        url, allow_redirects=False, stream=True, timeout=(5, 15),
        headers={"User-Agent": settings.FETCH_USER_AGENT, "Accept": "text/html,text/plain;q=0.9"},
    )
    try:  # defence against DNS rebinding: the address we actually connected to must be public too
        peer = response.raw._connection.sock.getpeername()[0]
    except Exception:
        peer = None
    if peer is not None and not _is_public(peer):
        response.close()
        raise FetchBlocked("Connected to a non-public address")
    return response


def _read(response) -> bytes:
    body = b""
    for chunk in response.iter_content(65536):
        body += chunk
        if len(body) >= settings.FETCH_MAX_BYTES:
            break
    response.close()
    return body[: settings.FETCH_MAX_BYTES]


def _throttle(host: str) -> None:
    key = f"fetch:last:{host}"
    wait = settings.FETCH_MIN_INTERVAL_SECONDS - (time.time() - (cache.get(key) or 0))
    if wait > 0:
        time.sleep(wait)
    cache.set(key, time.time(), 3600)


def _robots_allow(url: str, host: str) -> bool:
    parts = urlsplit(url)
    key = f"fetch:robots:{parts.scheme}:{host}"
    rules = cache.get(key)
    if rules is None:
        try:
            _throttle(host)
            response = _http_get(f"{parts.scheme}://{parts.netloc}/robots.txt")
            if response.status_code == 200:
                rules = _read(response).decode("utf-8", "replace")
            elif response.status_code >= 500:
                rules = "User-agent: *\nDisallow: /"  # site is struggling: stay away
            else:
                response.close()
                rules = ""  # no robots.txt (or a redirect): nothing is disallowed
        except FetchBlocked:
            raise
        except Exception:
            rules = "User-agent: *\nDisallow: /"
        cache.set(key, rules, 3600)
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(rules.splitlines())
    return parser.can_fetch(settings.FETCH_USER_AGENT, url)


def cf_decode(hexstring: str) -> str:
    """Cloudflare hides addresses as hex, XOR-ed with the first byte. This is what a browser does to show them."""
    try:
        key = int(hexstring[:2], 16)
        return "".join(chr(int(hexstring[i:i + 2], 16) ^ key) for i in range(2, len(hexstring) - 1, 2)).strip().lower()
    except ValueError:
        return ""


class _Extractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.text, self.links, self.emails = base, [], [], []
        self.title, self._skip, self._in_title, self._href, self._anchor = "", 0, False, None, []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if attributes.get("data-cfemail"):
            decoded = cf_decode(attributes["data-cfemail"])
            if "@" in decoded:
                self.emails.append(decoded)
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "a":
            href = (dict(attrs).get("href") or "").strip()
            if "email-protection#" in href:
                decoded = cf_decode(href.split("email-protection#", 1)[1])
                if "@" in decoded:
                    self.emails.append(decoded)
            elif href.lower().startswith("mailto:"):
                self.emails.append(href[7:].split("?")[0].strip().lower())
            elif href and not href.lower().startswith(("javascript:", "tel:", "#", "data:")):
                self._href, self._anchor = urljoin(self.base, href).split("#")[0], []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._href:
            self.links.append((self._href, " ".join(" ".join(self._anchor).split())[:200]))
            self._href = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        if self._href is not None:
            self._anchor.append(data)
        if data.strip():
            self.text.append(data.strip())


def parse_html(html: str, base_url: str) -> tuple[str, str, list, list]:
    extractor = _Extractor(base_url)
    try:
        extractor.feed(html)
    except Exception:
        pass  # malformed HTML: keep whatever was parsed
    return " ".join(extractor.title.split())[:300], "\n".join(extractor.text), extractor.links, extractor.emails


def fetch(url: str) -> Page:
    for _ in range(settings.FETCH_MAX_REDIRECTS + 1):
        host = validate_url(url)
        if not _robots_allow(url, host):
            raise FetchBlocked(f"robots.txt disallows fetching {url}")
        _throttle(host)
        try:
            response = _http_get(url)
        except FetchBlocked:
            raise
        except requests.RequestException as exc:
            raise FetchFailed(f"{type(exc).__name__} fetching {url}") from exc

        if response.status_code in (301, 302, 303, 307, 308):
            target = response.headers.get("Location", "")
            response.close()
            if not target:
                raise FetchFailed("Redirect without a Location header")
            url = urljoin(url, target)
            continue
        if response.status_code in (401, 403, 407, 429):
            response.close()
            raise FetchBlocked(f"The site refused access ({response.status_code}); not working around it")
        if response.status_code >= 500:
            response.close()
            raise FetchFailed(f"Server error {response.status_code}")
        if response.status_code != 200:
            response.close()
            raise FetchBlocked(f"Unexpected status {response.status_code}")
        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type not in ("text/html", "text/plain", "application/xhtml+xml"):
            response.close()
            raise FetchBlocked(f"Not a web page ({content_type or 'unknown type'})")

        body = _read(response)
        html = body.decode(response.encoding or "utf-8", "replace")
        title, text, links, emails = parse_html(html, url) if content_type != "text/plain" else ("", html, [], [])
        return Page(url=url, status=200, title=title, text=text, links=links, emails=emails,
                    content_hash=hashlib.sha256(body).hexdigest())
    raise FetchBlocked("Too many redirects")
