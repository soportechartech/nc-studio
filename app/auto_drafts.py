import hashlib
import html
import ipaddress
import json
import os
import random
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.captions import generate_similar_caption

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DRAFTS_FILE = DATA_DIR / "drafts.json"
CONFIG_FILE = DATA_DIR / "auto_config.json"
SEEN_FILE = DATA_DIR / "auto_seen.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 NCStudio/1.0"
)

# Free, public Argentine RSS feeds (no API keys needed)
CATEGORY_FEEDS = {
    "sociedad": {
        "label": "Sociedad & Viral",
        "feeds": [
            ("Infobae", "https://www.infobae.com/arc/outboundfeeds/rss/category/sociedad/"),
            ("Clarín", "https://www.clarin.com/rss/sociedad/"),
            ("Clarín Viral", "https://www.clarin.com/rss/viste/"),
            ("Google News", "https://news.google.com/rss/search?q=viral+OR+pol%C3%A9mica+OR+redes+argentina&hl=es-419&gl=AR&ceid=AR:es-419"),
        ],
    },
    "argentina": {
        "label": "Portada Argentina",
        "feeds": [
            ("Infobae", "https://www.infobae.com/arc/outboundfeeds/rss/"),
            ("Clarín", "https://www.clarin.com/rss/lo-ultimo/"),
            ("Google News", "https://news.google.com/rss?hl=es-419&gl=AR&ceid=AR:es-419"),
        ],
    },
    "economia": {
        "label": "Economía & Bolsillo",
        "feeds": [
            ("Infobae", "https://www.infobae.com/arc/outboundfeeds/rss/category/economia/"),
            ("Clarín", "https://www.clarin.com/rss/economia/"),
            ("Google News", "https://news.google.com/rss/search?q=econom%C3%ADa+OR+precios+OR+d%C3%B3lar+argentina&hl=es-419&gl=AR&ceid=AR:es-419"),
        ],
    },
    "politica": {
        "label": "Política",
        "feeds": [
            ("Infobae", "https://www.infobae.com/arc/outboundfeeds/rss/category/politica/"),
            ("Clarín", "https://www.clarin.com/rss/politica/"),
        ],
    },
    "deportes": {
        "label": "Deportes & Fútbol",
        "feeds": [
            ("Infobae", "https://www.infobae.com/arc/outboundfeeds/rss/category/deportes/"),
            ("Clarín", "https://www.clarin.com/rss/deportes/"),
        ],
    },
    "espectaculos": {
        "label": "Espectáculos & TV",
        "feeds": [
            ("Infobae", "https://www.infobae.com/arc/outboundfeeds/rss/category/teleshow/"),
            ("Clarín", "https://www.clarin.com/rss/espectaculos/"),
        ],
    },
}

DEFAULT_CONFIG = {
    "enabled": False,
    "interval_hours": 4,
    "batch_size": 5,
    "categories": ["sociedad", "argentina", "economia"],
    "keywords": "",
    "custom_feeds": "",
    "tone": "debate",
    "preset": "jn",
    "last_run_at": None,
    "last_run_summary": "Todavía no se ejecutó ninguna búsqueda.",
}

KICKERS_BY_TONE = {
    "debate": [
        "¿Estás de acuerdo?",
        "Debate en redes",
        "¿Qué opinás?",
        "Polémica del día",
        "Generó debate",
    ],
    "noticias": [
        "ÚLTIMO MOMENTO",
        "ATENCIÓN",
        "AHORA",
        "ACTUALIDAD",
        "NOTICIA DEL DÍA",
    ],
    "humor": [
        "INSÓLITO",
        "SOLO PASA ACÁ",
        "NO SE PUEDE CREER",
        "VIRAL EN REDES",
    ],
    "reels": [
        "MIRÁ ESTO",
        "¿QUÉ OPINÁS?",
        "VIRAL",
        "DEBATE ABIERTO",
    ],
}

CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


# ---------------- SSRF-SAFE NETWORK HELPERS ----------------
def is_safe_public_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = parsed.hostname
    if not host:
        return False
    if host.lower() in ("localhost", "localhost.localdomain"):
        return False
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except Exception:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
            or (ip.version == 4 and ip in CGNAT_NET)
        ):
            return False
    return True


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        if not is_safe_public_url(resolved):
            raise urllib.error.URLError("Redirección bloqueada por seguridad")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def safe_fetch_bytes(url: str, timeout: int = 10, max_bytes: int = 8 * 1024 * 1024) -> tuple[bytes, str]:
    if not is_safe_public_url(url):
        raise ValueError("URL no permitida o inaccesible")
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with opener.open(req, timeout=timeout) as resp:
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        chunks = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("Archivo remoto demasiado grande")
            chunks.append(chunk)
        return b"".join(chunks), ctype


# ---------------- PERSISTENCE ----------------
def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg.update(saved)
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> dict:
    merged = load_config()
    for key in ("enabled", "interval_hours", "batch_size", "categories", "keywords", "custom_feeds", "tone", "preset", "last_run_at", "last_run_summary"):
        if key in cfg:
            merged[key] = cfg[key]
    merged["enabled"] = bool(merged.get("enabled", False))
    merged["interval_hours"] = max(1, min(48, int(merged.get("interval_hours") or 4)))
    merged["batch_size"] = max(1, min(15, int(merged.get("batch_size") or 5)))
    cats = [c for c in (merged.get("categories") or []) if c in CATEGORY_FEEDS]
    merged["categories"] = cats or ["sociedad", "argentina"]
    if merged.get("tone") not in ("debate", "noticias", "humor", "reels"):
        merged["tone"] = "debate"
    if merged.get("preset") not in ("jn", "tn", "debate"):
        merged["preset"] = "jn"
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)
    return merged


def load_drafts() -> list:
    if not DRAFTS_FILE.exists():
        return []
    try:
        items = json.loads(DRAFTS_FILE.read_text(encoding="utf-8"))
        return items if isinstance(items, list) else []
    except Exception:
        return []


def save_drafts(items: list) -> None:
    # Keep at most 80 drafts to keep disk usage tiny
    trimmed = items[:80]
    tmp = DRAFTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DRAFTS_FILE)


def _load_seen() -> list:
    if not SEEN_FILE.exists():
        return []
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_seen(hashes: list) -> None:
    tmp = SEEN_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(hashes[-500:], ensure_ascii=False), encoding="utf-8")
    tmp.replace(SEEN_FILE)


# ---------------- RSS PARSING ----------------
def _strip_html(text: str) -> str:
    if not text:
        return ""
    clean = re.sub(r"<[^>]+>", " ", text)
    clean = html.unescape(clean)
    return re.sub(r"\s+", " ", clean).strip()


def _extract_img_from_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    m = re.search(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', raw_html, flags=re.IGNORECASE)
    return html.unescape(m.group(1)) if m else ""


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _parse_feed_xml(xml_bytes: bytes, fallback_source: str, category: str) -> list[dict]:
    articles = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return []

    # Support both RSS (<item>) and Atom (<entry>)
    nodes = [el for el in root.iter() if _local_tag(el.tag) in ("item", "entry")]
    for node in nodes[:15]:
        title = ""
        link = ""
        desc_raw = ""
        source_name = fallback_source
        image_url = ""
        pub_date = ""

        for child in node:
            tag = _local_tag(child.tag)
            if tag == "title" and not title:
                title = _strip_html("".join(child.itertext()))
            elif tag == "link" and not link:
                href = child.attrib.get("href")
                link = (href or "".join(child.itertext()) or "").strip()
            elif tag in ("description", "summary", "encoded") and not desc_raw:
                desc_raw = "".join(child.itertext())
            elif tag == "source":
                src_txt = _strip_html("".join(child.itertext()))
                if src_txt:
                    source_name = src_txt
            elif tag in ("pubdate", "published", "updated") and not pub_date:
                pub_date = ("".join(child.itertext()) or "").strip()
            elif tag in ("content", "thumbnail"):
                u = child.attrib.get("url", "").strip()
                t = (child.attrib.get("type") or "").lower()
                med = (child.attrib.get("medium") or "").lower()
                if u.startswith(("http://", "https://")) and (
                    not t or t.startswith("image/") or med == "image" or tag == "thumbnail"
                ):
                    if not image_url:
                        image_url = u
            elif tag == "enclosure":
                u = child.attrib.get("url", "").strip()
                t = (child.attrib.get("type") or "").lower()
                if u.startswith(("http://", "https://")) and (not t or t.startswith("image/")):
                    if not image_url:
                        image_url = u

        if not title or len(title) < 14:
            continue

        # Clean Google News trailing " - MediaName"
        m_src = re.search(r"\s+[-|–—]\s+([A-ZÁÉÍÓÚÑ][^|–—-]{1,35})$", title)
        if m_src:
            if fallback_source == "Google News":
                source_name = m_src.group(1).strip()
            title = title[: m_src.start()].strip()

        if not image_url and desc_raw:
            image_url = _extract_img_from_html(desc_raw)

        summary = _strip_html(desc_raw)
        if summary.lower() == title.lower():
            summary = ""
        if len(summary) > 320:
            summary = summary[:317].rsplit(" ", 1)[0] + "…"

        articles.append({
            "title": title,
            "summary": summary,
            "link": link,
            "source": source_name[:40],
            "category": category,
            "image_url": image_url,
            "pub_date": pub_date,
        })
    return articles


def _condense_for_plate(title: str, max_len: int = 110) -> str:
    t = re.sub(r"\s+", " ", (title or "").strip())
    # Strip clickbait prefixes
    t = re.sub(r"(?i)^(video|foto|fotos|en vivo|urgente|mirá|insólito)\s*[:|–—-]\s*", "", t).strip()
    if len(t) <= max_len:
        return t
    # Prefer cutting at colon/semicolon/comma if still substantial
    for sep in (": ", "; ", " — ", " - "):
        if sep in t:
            part = t.split(sep, 1)[0].strip()
            if 35 <= len(part) <= max_len:
                return part
    return t[: max_len - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _fingerprint(article: dict) -> str:
    norm = re.sub(r"[^a-z0-9]+", "", (article.get("title") or "").lower())[:72]
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def build_draft_from_article(article: dict, tone: str = "debate", preset: str = "jn") -> dict:
    seed = random.randint(1, 999999)
    rng = random.Random(seed)
    headline = _condense_for_plate(article["title"])
    kicker = rng.choice(KICKERS_BY_TONE.get(tone, KICKERS_BY_TONE["debate"]))

    ref_text = article["title"]
    if article.get("summary") and article["summary"].lower() not in article["title"].lower():
        ref_text = f"{article['title']}. {article['summary']}"

    cap_res = generate_similar_caption(
        reference=ref_text,
        tone=tone,
        headline=headline,
        include_satire=False,
        variation_seed=seed,
    )

    return {
        "id": uuid.uuid4().hex[:10],
        "status": "pending",
        "preset": preset,
        "tone": tone,
        "kicker": kicker,
        "headline": headline,
        "caption": cap_res["caption"],
        "caption_engine": cap_res["engine"],
        "source": article.get("source") or "Noticias",
        "category": article.get("category") or "argentina",
        "link": article.get("link") or "",
        "image_url": article.get("image_url") or "",
        "raw_title": article.get("title") or headline,
        "raw_summary": article.get("summary") or "",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def create_manual_draft(
    topic_or_text: str,
    tone: str = "debate",
    preset: str = "jn",
    image_url: str = "",
    source: str = "Idea propia",
) -> dict:
    clean = re.sub(r"\s+", " ", (topic_or_text or "").strip())
    first_sentence = re.split(r"(?<=[.!?])\s+", clean)[0] if clean else "Tema de actualidad en debate"
    article = {
        "title": first_sentence[:140],
        "summary": clean[len(first_sentence):].strip()[:300],
        "link": "",
        "source": source,
        "category": "propia",
        "image_url": image_url.strip() if image_url and is_safe_public_url(image_url) else "",
    }
    draft = build_draft_from_article(article, tone=tone, preset=preset)
    drafts = load_drafts()
    drafts.insert(0, draft)
    save_drafts(drafts)
    return draft


def run_auto_fetch(override_config: Optional[dict] = None) -> dict:
    cfg = load_config()
    if override_config:
        cfg.update(override_config)

    batch_size = max(1, min(15, int(cfg.get("batch_size") or 5)))
    tone = cfg.get("tone") or "debate"
    preset = cfg.get("preset") or "jn"
    categories = cfg.get("categories") or ["sociedad", "argentina"]
    keywords_raw = (cfg.get("keywords") or "").strip()
    custom_feeds_raw = (cfg.get("custom_feeds") or "").strip()

    feed_jobs: list[tuple[str, str, str]] = []  # (source_label, url, category)

    # Custom keywords -> Google News AR Search RSS
    if keywords_raw:
        for kw in [k.strip() for k in re.split(r"[,;\n]+", keywords_raw) if k.strip()][:5]:
            q = urllib.parse.quote_plus(f"{kw} Argentina")
            url = f"https://news.google.com/rss/search?q={q}&hl=es-419&gl=AR&ceid=AR:es-419"
            feed_jobs.append((f"Tema: {kw}", url, "tema"))

    # Custom user RSS URLs
    if custom_feeds_raw:
        for line in custom_feeds_raw.splitlines():
            u = line.strip()
            if u.startswith(("http://", "https://")):
                host = urllib.parse.urlparse(u).hostname or "RSS"
                feed_jobs.append((host.replace("www.", ""), u, "custom"))

    # Selected Argentine category feeds
    for cat in categories:
        cat_info = CATEGORY_FEEDS.get(cat)
        if not cat_info:
            continue
        for src_name, url in cat_info["feeds"]:
            feed_jobs.append((src_name, url, cat))

    random.shuffle(feed_jobs)

    seen_list = _load_seen()
    seen_set = set(seen_list)
    existing_drafts = load_drafts()
    for d in existing_drafts:
        seen_set.add(_fingerprint({"title": d.get("raw_title") or d.get("headline") or ""}))

    candidates: list[dict] = []
    sources_ok: set[str] = set()
    feed_errors: list[str] = []

    for src_name, url, cat in feed_jobs:
        if len(candidates) >= batch_size * 4:
            break
        try:
            raw_bytes, _ = safe_fetch_bytes(url, timeout=8, max_bytes=3 * 1024 * 1024)
            parsed = _parse_feed_xml(raw_bytes, src_name, cat)
            if parsed:
                sources_ok.add(src_name)
                for art in parsed:
                    fp = _fingerprint(art)
                    if fp in seen_set:
                        continue
                    seen_set.add(fp)
                    candidates.append(art)
        except Exception as exc:
            feed_errors.append(f"{src_name}: {str(exc)[:60]}")

    # Prefer articles that already include an image so cards look great right away
    candidates.sort(key=lambda a: (0 if a.get("image_url") else 1, random.random()))
    selected = candidates[:batch_size]

    new_drafts = []
    for art in selected:
        draft = build_draft_from_article(art, tone=tone, preset=preset)
        new_drafts.append(draft)
        seen_list.append(_fingerprint(art))

    if new_drafts:
        save_drafts(new_drafts + existing_drafts)
        _save_seen(seen_list)

    now_iso = datetime.now(timezone.utc).isoformat()
    if new_drafts:
        src_str = ", ".join(sorted(sources_ok)[:4])
        summary = f"{len(new_drafts)} borradores nuevos ({src_str})"
    elif sources_ok:
        summary = "Sin noticias nuevas desde la última búsqueda (todas ya estaban cargadas)."
    else:
        summary = "No se pudo conectar con los feeds RSS en este intento. Verificá la conexión a internet."

    save_config({"last_run_at": now_iso, "last_run_summary": summary})
    return {
        "created": len(new_drafts),
        "drafts": new_drafts,
        "summary": summary,
        "sources": sorted(sources_ok),
        "errors_count": len(feed_errors),
    }


def is_due_for_auto_run(cfg: dict) -> bool:
    if not cfg.get("enabled"):
        return False
    last_at = cfg.get("last_run_at")
    if not last_at:
        return True
    try:
        last_dt = datetime.fromisoformat(last_at)
        elapsed_sec = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return elapsed_sec >= int(cfg.get("interval_hours") or 4) * 3600
    except Exception:
        return True
