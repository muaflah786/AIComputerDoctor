"""Online research in official sources, only with permission, never running anything it reads.

Rules (product decision 3 and the safety directive):
- Asked before every research session; the exact words that will be sent are shown first.
- Only HTTPS to Microsoft and official device-maker websites; every redirect is checked against the same list.
- The search words are built from the diagnosis (symptoms, error codes, device names), never from the
  person's own sentence, user name, computer name, file paths or network addresses.
- What is read is used only to point at repairs that already exist in this app's catalogue. Those still go
  through the normal explain -> confirm -> restore point -> backup -> verify path. Commands or scripts in
  articles are never run, and nothing is downloaded or installed.
"""
from __future__ import annotations

import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

from .. import __version__
from ..core.logger import get_logger
from ..core.models import Finding

log = get_logger("research")

MICROSOFT_HOSTS = ("learn.microsoft.com", "support.microsoft.com")
# official support sites of computer and component makers: (words in the maker name, host, search page or None)
MAKERS = [
    (("hp", "hewlett"), "support.hp.com", "https://support.hp.com/us-en/search?q={q}"),
    (("dell",), "www.dell.com", "https://www.dell.com/support/search/en-us#q={q}"),
    (("lenovo",), "pcsupport.lenovo.com", "https://pcsupport.lenovo.com/us/en/search?query={q}"),
    (("asus", "asustek"), "www.asus.com", "https://www.asus.com/support/search-result/?searchKey={q}"),
    (("acer",), "www.acer.com", "https://www.acer.com/us-en/search?q={q}"),
    (("msi", "micro-star"), "www.msi.com", "https://www.msi.com/search/{q}"),
    (("samsung",), "www.samsung.com", "https://www.samsung.com/us/search/searchMain?searchTerm={q}"),
    (("microsoft", "surface"), "support.microsoft.com", "https://support.microsoft.com/search/results?query={q}"),
    (("intel",), "www.intel.com", "https://www.intel.com/content/www/us/en/search.html#q={q}"),
    (("amd", "advanced micro"), "www.amd.com", "https://www.amd.com/en/search/site-search.html#q={q}"),
    (("nvidia",), "www.nvidia.com", "https://www.nvidia.com/en-us/search/?q={q}"),
    (("realtek",), "www.realtek.com", None),
]
LEARN_SEARCH = "https://learn.microsoft.com/api/search?search={q}&locale=en-us&$top=8"
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 15

# Phrases an official article uses for a fix that this app's catalogue already has. Only repairs that need no
# target details are listed, so a suggestion can run exactly as tested, through the normal safety path.
CATALOGUE_PHRASES = {
    "sys.sfc": ("sfc /scannow", "system file checker"),
    "sys.dism": ("dism ", "restorehealth"),
    "net.reset_stack": ("network reset", "reset network", "winsock reset", "reset tcp/ip", "netsh int ip reset"),
    "net.flush_dns": ("flushdns", "flush dns", "clear the dns cache", "clear dns cache"),
    "net.renew_ip": ("ipconfig /renew", "renew the ip", "renew ip", "release and renew"),
    "update.reset_components": ("reset windows update components", "softwaredistribution", "catroot2"),
    "search.rebuild_index": ("rebuild the index", "rebuild index", "rebuild the search index"),
    "sys.restart_explorer": ("restart windows explorer", "restart explorer"),
    "time.sync_now": ("sync now", "w32tm /resync", "synchronize your clock", "synchronize with an internet time"),
    "display.reset_graphics": ("ctrl + shift + b", "ctrl+shift+b", "restart the graphics driver", "restart your graphics driver"),
    "apps.reset_store": ("wsreset", "reset the microsoft store", "reset microsoft store"),
    "device.rescan": ("scan for hardware changes",),
    "security.quick_scan": ("quick scan", "run a virus scan", "scan your device"),
    "sys.memory_diagnostic": ("windows memory diagnostic",),
}
# repairs that are sensible for any problem area; the others only for their own area
ANY_AREA = {"sys.sfc", "sys.dism"}

UNSOLVED = ("failed", "partial", "manual", "unverified")


class ResearchBlocked(Exception):
    """A request was refused before anything was sent (host not allowed, not HTTPS)."""


@dataclass
class Article:
    title: str
    url: str
    summary: str = ""
    body: str = ""          # plain text of the page, read only for matching (never run)


@dataclass
class Suggestion:
    finding: Finding            # the unsolved problem, with this repair as its only repair
    repair_id: str
    article: Article
    phrase: str


@dataclass
class ResearchResult:
    query: str
    articles: list[Article] = field(default_factory=list)
    suggestions: list[Suggestion] = field(default_factory=list)
    maker_links: list[tuple[str, str]] = field(default_factory=list)    # (label, url) to open in the browser
    error: str = ""
    asked: bool = False
    allowed: bool = False


def allowed_hosts(makers: list[str]) -> set[str]:
    hosts = set(MICROSOFT_HOSTS)
    for words, host, _ in MAKERS:
        if any(_maker_match(m, words) for m in makers):
            hosts.add(host)
    return hosts


def _maker_match(name: str, words) -> bool:
    n = " " + re.sub(r"[^a-z0-9-]+", " ", (name or "").lower()) + " "
    return any(f" {w} " in n or n.strip().startswith(w) for w in words)


# ---------------------------------------------------------------------------- privacy
def _personal_words() -> set[str]:
    out = set()
    for var in ("USERNAME", "USER", "LOGNAME", "COMPUTERNAME", "USERDOMAIN", "HOSTNAME"):
        v = os.environ.get(var)
        if v:
            out.add(v.lower())
    try:
        out.add(socket.gethostname().lower())
    except OSError:
        pass
    return {w for w in out if len(w) >= 2}


_CODE = re.compile(r"\b(0x[0-9a-f]{6,8}|kb\d{6,8}|[A-Z][A-Z0-9]+(?:_[A-Z0-9]+){2,})\b", re.I)


def clean_words(text: str, personal: Optional[set[str]] = None) -> list[str]:
    """Words safe to send: no paths, addresses, e-mails, long numbers, user or computer names."""
    personal = personal if personal is not None else _personal_words()
    out = []
    for w in re.split(r"\s+", text or ""):
        w = w.strip(".,;:()[]{}'\"!?")
        lw = w.lower()
        if not w or len(w) > 40 or lw in personal or any(p and p in lw for p in personal if len(p) >= 4):
            continue
        if any(c in w for c in "\\/@=%&#$~") or re.search(r"\d+\.\d+\.\d+\.\d+|([0-9a-f]{2}[:-]){3,}", lw):
            continue
        if re.fullmatch(r"\d{5,}", w) or re.fullmatch(r"[0-9a-f]{12,}", lw):
            continue
        out.append(w)
    return out


def build_query(f: Finding, symptoms: list[str], kb: dict) -> str:
    """Search words for one unsolved problem, built only from the diagnosis."""
    by_id = {s["id"]: s for s in kb.get("symptoms", [])}
    phrase = ""
    for s in list(f.symptoms) + list(symptoms):
        if s in by_id and by_id[s].get("phrases"):
            phrase = by_id[s]["phrases"][0]
            break
    codes = []
    for text in (f.title, f.detail):
        codes += [m.group(1) for m in _CODE.finditer(text or "")]
    m = re.search(r"problem code (\d{1,2})\b|code (\d{1,2})\b", f.detail or "", re.I)
    if m:
        codes.append(f"Device Manager error code {m.group(1) or m.group(2)}")
    device = str((f.evidence or {}).get("device") or (f.evidence or {}).get("name") or "")
    words = clean_words(" ".join([phrase] + codes[:3] + [device]))
    seen, out = set(), []
    for w in words:
        if w.lower() not in seen:
            seen.add(w.lower())
            out.append(w)
    return " ".join(out[:14] + ["Windows 11"]).strip()


# ---------------------------------------------------------------------------- network
class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts: set[str]):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_url(url: str, hosts: set[str]) -> str:
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https":
        raise ResearchBlocked(f"Not a secure (https) address: {p.scheme}://{p.hostname}")
    if (p.hostname or "").lower() not in hosts:
        raise ResearchBlocked(f"{p.hostname} is not an official source on the allowed list")
    return url


def fetch_json(url: str, hosts: set[str], opener=None) -> dict:
    check_url(url, hosts)
    opener = opener or urllib.request.build_opener(_CheckedRedirects(hosts))
    req = urllib.request.Request(url, headers={"User-Agent": f"AIComputerDoctor/{__version__}",
                                               "Accept": "application/json"})
    with opener.open(req, timeout=TIMEOUT) as resp:
        check_url(resp.geturl(), hosts)
        raw = resp.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("The answer was too large.")
    return json.loads(raw.decode("utf-8", "replace"))


def fetch_text(url: str, hosts: set[str], opener=None) -> str:
    """Plain text of an official page (tags, scripts and styles removed). Used only to look for known fixes."""
    import html as html_mod
    check_url(url, hosts)
    opener = opener or urllib.request.build_opener(_CheckedRedirects(hosts))
    req = urllib.request.Request(url, headers={"User-Agent": f"AIComputerDoctor/{__version__}", "Accept": "text/html"})
    with opener.open(req, timeout=TIMEOUT) as resp:
        check_url(resp.geturl(), hosts)
        raw = resp.read(MAX_BYTES).decode("utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|nav|header|footer)\b.*?</\1>", " ", raw)
    text = html_mod.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", text)[:200_000]


TROUBLESHOOT_WORDS = ("fix", "troubleshoot", "resolve", "problem", "issue", "error", "not working", "fails", "can't", "cannot")


def worth_reading(a: Article) -> bool:
    t = a.title.lower()
    return "/troubleshoot/" in a.url or "support.microsoft.com" in a.url or any(w in t for w in TROUBLESHOOT_WORDS)


def read_articles(articles: list[Article], limit: int = 3, fetch=fetch_text) -> None:
    for a in [a for a in articles if worth_reading(a)][:limit]:
        try:
            a.body = fetch(a.url, set(MICROSOFT_HOSTS))
        except Exception as exc:
            log.info("could not read %s: %s", a.url, exc)


def search_microsoft(query: str, fetch=fetch_json) -> list[Article]:
    url = LEARN_SEARCH.format(q=urllib.parse.quote(query))
    data = fetch(url, set(MICROSOFT_HOSTS))
    out = []
    for r in (data or {}).get("results") or []:
        link = str(r.get("url") or "")
        try:
            check_url(link, set(MICROSOFT_HOSTS))
        except ResearchBlocked:
            continue
        summary = re.sub(r"\s+", " ", str(r.get("description") or "")).strip()
        out.append(Article(str(r.get("title") or link)[:160], link, summary[:600]))
    return out


def maker_links(query: str, makers: list[str]) -> list[tuple[str, str]]:
    out = []
    for words, host, template in MAKERS:
        if template and any(_maker_match(m, words) for m in makers) and host not in MICROSOFT_HOSTS:
            out.append((f"Search {host} (the maker's official support site)", template.format(q=urllib.parse.quote(query))))
    return out


# ---------------------------------------------------------------------------- matching
def suggestions_for(f: Finding, articles: list[Article], tried: set[str]) -> list[Suggestion]:
    from ..modules import REPAIRS
    out, used = [], set()
    for a in articles:
        text = f" {a.title} {a.summary} {a.body} ".lower()
        for rid, phrases in CATALOGUE_PHRASES.items():
            if rid in tried or rid in used or rid not in REPAIRS:
                continue
            if rid not in ANY_AREA and REPAIRS[rid].category != f.category:
                continue
            hit = next((p for p in phrases if p in text), None)
            if hit:
                used.add(rid)
                out.append(Suggestion(f, rid, a, hit.strip()))
    return out[:2]
