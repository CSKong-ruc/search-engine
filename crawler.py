"""Bounded, single-origin crawler for small, authorized sites."""
import codecs
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http.client import HTTPException
from threading import Event, Lock
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

AGENT = "NotebookSearch"
MAX_BYTES = 1024 * 1024


def normalize(url, base=""):
    """Drop fragments. Refuse credentials, query strings and ambiguous paths."""
    try:
        if len(url) > 2048 or "\\" in url or any(ord(c) < 32 for c in url):
            return None
        u = urlsplit(urljoin(base, url))
        if u.scheme not in ("http", "https") or not u.hostname or u.username is not None or u.query:
            return None
        host = u.hostname.encode("idna").decode("ascii")
        if ":" in host:
            host = f"[{host}]"
        elif not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            return None
        if u.port is not None and u.port != (443 if u.scheme == "https" else 80):
            host += f":{u.port}"
        path = unquote(u.path, errors="strict") or "/"
        if (any(c in path for c in "\\%?#;") or any(ord(c) < 32 for c in path)
                or "//" in path or any(part in (".", "..") for part in path.split("/"))
                or re.search(r"%2f", u.path, re.I)):
            return None
        return f"{u.scheme}://{host}" + quote(path, safe="/-._~")
    except ValueError:
        return None


class Robots:
    """Read relevant agent groups, then choose the longest matching rule."""
    def __init__(self, text):
        self.rules = []
        self.delay = 0.0
        groups = []
        agents, directives = [], []
        for line in text.lstrip("\ufeff").splitlines():
            name, sep, value = line.partition("#")[0].partition(":")
            name, value = name.strip().lower(), value.strip()
            if not sep:
                continue
            if name == "user-agent":
                if directives:
                    groups.append((agents, directives))
                    agents, directives = [], []
                agents.append(value.lower())
            elif agents:
                directives.append((name, value))
        groups.append((agents, directives))
        selected = AGENT.lower() if any(AGENT.lower() in a for a, _ in groups) else "*"
        for agents, directives in groups:
            if selected not in agents:
                continue
            for key, value in directives:
                if key in ("disallow", "allow") and value:
                    path = unquote(value.removesuffix("$"))
                    pattern = re.escape(path).replace(r"\*", ".*") + ("$" if value.endswith("$") else "")
                    self.rules.append((re.compile(pattern), len(path.replace("*", "").encode()), key == "allow"))
                elif key in ("crawl-delay", "request-rate"):
                    try:
                        if key == "request-rate":
                            count, seconds = value.split("/")
                            pause = float(seconds) / int(count)
                        else:
                            pause = float(value)
                    except (ValueError, ZeroDivisionError):
                        raise ValueError("无法解析 robots.txt 的访问间隔，已停止抓取。") from None
                    if not math.isfinite(pause) or pause < 0 or pause > 60:
                        raise ValueError("robots.txt 的访问间隔超出支持范围，已停止抓取。")
                    self.delay = max(self.delay, pause)

    def allowed(self, url):
        path = unquote(urlsplit(url).path)
        return max(((size, allow) for rule, size, allow in self.rules if rule.match(path)),
                   default=(0, True))[1]


class Page(HTMLParser):
    """Extract title, main text, links and per-page crawl directives."""
    def __init__(self, html, headers):
        super().__init__()
        self.parts, self.headline, self.links = [], [], []
        self.directives = set()
        self.hidden = []
        self.in_title = False
        for value in headers.get_all("X-Robots-Tag", []):
            self.add_rules(value)
        self.feed(html)
        self.close()
        self.title = " ".join("".join(self.headline).split())
        self.text = " ".join("".join(self.parts).split())
        if {"nofollow", "none"} & self.directives:
            self.links.clear()

    def add_rules(self, value):
        self.directives.update(re.findall("[a-z]+", value.lower()))

    def handle_starttag(self, tag, attrs):
        a = {key: value or "" for key, value in attrs}
        if tag == "meta" and a.get("name", "").lower() in ("robots", AGENT.lower()):
            self.add_rules(a.get("content", ""))
        if tag == "a" and a.get("href") and "nofollow" not in a.get("rel", "").lower().split():
            self.links.append(a["href"])
        if tag in ("script", "style", "nav", "header", "footer", "aside", "template", "noscript", "svg"):
            self.hidden.append(tag)
        if tag == "title":
            self.in_title = True
        if tag in ("p", "li", "div", "br", "h1", "h2", "h3", "section", "article", "tr", "td"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if not self.hidden:
            (self.headline if self.in_title else self.parts).append(data)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # A redirect could leave the site or bypass robots.txt.


class Backoff(ValueError):
    """Stop queueing requests after a server asks clients to slow down."""


def download(url, robots=False):
    request = Request(url, headers={"User-Agent": AGENT + "/1.0", "Accept-Encoding": "identity"})
    try:
        with build_opener(NoRedirect).open(request, timeout=8) as response:
            if response.status != 200:
                return None
            headers = response.headers
            if not robots and headers.get_content_type() not in ("text/html", "application/xhtml+xml"):
                return None
            data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES or headers.get("Content-Encoding", "identity") != "identity":
                return None
            if robots:
                if headers.get_content_type() == "text/html":
                    return None
                return data.decode("utf-8-sig")
            charset = headers.get_content_charset()
            if not charset:
                match = re.search(rb"""charset\s*=\s*["']?([\w.-]+)""", data[:2048], re.I)
                charset = match[1].decode("ascii") if match else "utf-8"
            if codecs.lookup(charset).name == "gb2312":
                charset = "gb18030"
            return Page(data.decode(charset, "replace"), headers)
    except HTTPError as error:
        error.close()
        if error.code in (429, 503):
            raise Backoff(f"站点返回 HTTP {error.code}，已停止抓取。") from None
        if robots and error.code in (404, 410):
            return ""
    except (OSError, HTTPException, ValueError, LookupError):
        pass
    return None


def crawl(seed, limit=30, depth=2, workers=4, delay=1.0):
    seed = normalize(seed)
    if not seed:
        raise ValueError("起始地址须是无查询参数、无账号信息的 HTTP(S) 地址。")
    if not (1 <= limit <= 500 and 0 <= depth <= 8 and 1 <= workers <= 8 and 0.05 <= delay <= 60):
        raise ValueError("需要 limit 1–500、depth 0–8、workers 1–8、delay 0.05–60 秒。")
    origin = urljoin(seed, "/")
    rules = download(origin + "robots.txt", robots=True)
    if rules is None:
        raise ValueError("无法可靠读取 robots.txt，已停止抓取。")
    policy = Robots(rules)
    if not policy.allowed(seed):
        raise ValueError("robots.txt 不允许抓取起始地址。")
    interval = max(delay, policy.delay)
    lock = Lock()
    stopped = Event()
    next_start = time.monotonic() + interval

    def fetch(url):
        nonlocal next_start
        with lock:
            if stopped.wait(max(0, next_start - time.monotonic())):
                return None
            next_start = time.monotonic() + interval
        try:
            return download(url)
        except Backoff:
            stopped.set()
            raise

    seen, frontier, docs = {seed}, [seed], []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for level in range(depth + 1):
            following = []
            for url, page in zip(frontier, pool.map(fetch, frontier)):
                if not page:
                    continue
                if page.text and not {"noindex", "none"} & page.directives:
                    docs.append({"title": page.title or url, "text": page.text, "url": url})
                if level < depth:
                    for href in page.links:
                        if len(seen) >= limit:
                            break
                        link = normalize(href, url)
                        if (link and link.startswith(origin) and link not in seen
                                and policy.allowed(link)):
                            seen.add(link)
                            following.append(link)
            frontier = following
            if not frontier:
                break
    return docs
