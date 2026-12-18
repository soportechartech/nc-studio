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
BROLL_DIR = DATA_DIR / "broll"
DRAFTS_FILE = DATA_DIR / "drafts.json"
CONFIG_FILE = DATA_DIR / "auto_config.json"
SEEN_FILE = DATA_DIR / "auto_seen.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
BROLL_DIR.mkdir(parents=True, exist_ok=True)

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
    "content_mode": "satire",    # "satire" | "mixed" | "news"
    "draft_format": "mixed",     # "image" | "video" | "mixed"
    "video_aspect": "9:16",      # "9:16" | "4:5"
    "categories": ["sociedad", "argentina", "economia"],
    "keywords": "",
    "custom_feeds": "",
    "tone": "humor",
    "preset": "jn",
    "last_run_at": None,
    "last_run_summary": "Todavía no se ejecutó ninguna generación.",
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
        "¿ESTÁS DE ACUERDO?",
        "SOLO PASA ACÁ",
        "DEBATE EN REDES",
        "HUMOR COTIDIANO",
        "¿VOS QUÉ DECÍS?",
    ],
    "reels": [
        "MIRÁ ESTO",
        "¿QUÉ OPINÁS?",
        "DEBATE ABIERTO",
        "¿TE PASÓ?",
    ],
}

# Everyday Argentine humorous/satirical fictional debate scenarios (always labeled as satire)
SATIRE_TEMPLATES = [
    ("Proponen cobrar multa en el consorcio al vecino que pasa la aspiradora un domingo antes de las 11 de la mañana",
     "En redes ya debaten si el silencio del domingo a la mañana debería ser sagrado en todos los edificios.", "vecinos"),
    ("Analizan crear un carril exclusivo en la vereda para la gente que camina mirando el celular a 2 km/h",
     "La idea humorística apunta a separar a quienes van apurados de los que chatean en cámara lenta en hora pico.", "calle"),
    ("Plantean cobrar recargo simbólico a quienes mandan audios de WhatsApp de más de 4 minutos sin avisar",
     "Miles de usuarios discuten si un audio tan largo debería venir con resumen escrito o directamente ser una llamada.", "tecnologia"),
    ("Evalúan suspender del grupo familiar a quien reenvía cadenas de 'buen día' antes de las 7 de la mañana",
     "El debate divide a tías madrugadoras y sobrinos que se despiertan pensando que pasó algo urgente.", "familia"),
    ("Proponen prohibir la pregunta '¿y el novio o la novia para cuándo?' en los asados de domingo",
     "Quienes bancan la ocurrencia dicen que ahorraría horas de explicaciones incómodas entre el chorizo y el vacío.", "asado"),
    ("Estudian crear un feriado puente emocional para el lunes siguiente a un fin de semana largo",
     "El argumento humorístico es simple: nadie logra arrancar con normalidad después de cuatro días de descanso.", "trabajo"),
    ("Sugieren tarjeta amarilla para el amigo que dice 'ya estoy saliendo' cuando todavía ni se bañó",
     "En los comentarios aseguran que todos tienen al menos un integrante del grupo que maneja su propio huso horario.", "amigos"),
    ("Debaten si llevar fernet sin hielo al asado debería ser motivo suficiente para no volver a ser invitado",
     "Algunos dicen que se perdona si trae carbón, pero los más estrictos no aceptan excusas.", "asado"),
    ("Proponen agregar un botón de salida silenciosa en los grupos de WhatsApp para irse sin dar explicaciones",
     "La iniciativa ficticia busca terminar con la incomodidad de quedar expuesto cuando abandonás un chat de 2019.", "tecnologia"),
    ("Plantean que quien se duerme en el colectivo apoyado en tu hombro te tenga que invitar el café",
     "Viajeros habituales aseguran que al menos deberían compartir los auriculares o el asiento al bajar.", "transporte"),
    ("Analizan prohibir la frase 'después coordinamos' si no incluye día y hora dentro de los próximos 30 días",
     "Muchos reconocen usarla como forma elegante de no verse nunca más hasta el año siguiente.", "amigos"),
    ("Evalúan crear un registro de personas que piden 'solo una papita' y se terminan comiendo medio plato",
     "El clásico conflicto de las salidas nocturnas volvió a encender el debate sobre compartir comida.", "salidas"),
    ("Proponen horario protegido en el gimnasio para quienes solo van a sacarse foto frente al espejo",
     "De un lado piden liberar las máquinas; del otro defienden el derecho a documentar el esfuerzo.", "rutina"),
    ("Plantean cobrar estacionamiento medido al que deja el changuito atravesado en medio del pasillo del súper",
     "En redes coinciden en que esquivar carritos abandonados ya parece una prueba de manejo urbano.", "compras"),
    ("Sugieren que el mate lavado después de la tercera cebada habilite el cambio inmediato de cebador",
     "El reglamento imaginario del mate volvió a dividir a quienes lo toman dulce, amargo o con yuyos.", "mate"),
    ("Debaten si poner música con parlante a todo volumen en la playa merece tarjeta roja directa",
     "Veraneantes piden paz para escuchar el mar, mientras otros sostienen que la playa es para armar fiesta.", "verano"),
    ("Proponen multa humorística al compañero de oficina que calienta pescado en el microondas a las 13 hs",
     "El aroma persistente en el comedor laboral se convirtió en el mayor foco de tensión de media jornada.", "trabajo"),
    ("Analizan obligar a los restaurantes a aclarar si la 'porción para compartir' alcanza realmente para dos",
     "Clientes cuentan anécdotas de platos mínimos que apenas sirven de entrada para una sola persona.", "salidas"),
    ("Evalúan entregar medalla al mérito a quien logra despegar el film adherente de cocina sin arruinarlo",
     "En comentarios admiten que casi nadie consiguió sacar una tira pareja en toda su vida adulta.", "casa"),
    ("Plantean prohibir las reuniones de trabajo de una hora que podían resolverse con un mensaje de dos líneas",
     "La propuesta en broma generó adhesión casi unánime entre empleados remotos y presenciales.", "trabajo"),
    ("Proponen crear un botón de 'me arrepentí de confirmar' para salidas de viernes a la noche con lluvia",
     "Quienes lo apoyan dicen que cancelar en pijama y con mantita debería ser un derecho universal.", "salidas"),
    ("Sugieren recargo al integrante de la casa que deja la pava eléctrica sin agua tras cebarse el último mate",
     "El pequeño gesto cotidiano divide familias enteras entre olvidadizos y defensores del agua caliente.", "mate"),
    ("Debaten si contestar 'ok' a secas en WhatsApp debería considerarse una señal oficial de enojo",
     "Mientras unos aseguran que es práctico y rápido, otros juran que ese 'ok' sin emoji arruina la tarde.", "tecnologia"),
    ("Analizan crear una app para puntuar a los amigos que se llevan un tupper y nunca lo devuelven",
     "Miles de usuarios confesaron haber perdido recipientes queridos en juntadas de años anteriores.", "casa"),
    ("Proponen turno prioritario en la fila del banco para quien llega con la carpeta perfectamente ordenada",
     "El humor apunta a premiar a quienes todavía imprimen cada comprobante por las dudas.", "tramites"),
    ("Plantean que el que prende el aire acondicionado en 16 grados en la oficina deba traer abrigo para todos",
     "La eterna guerra del control remoto laboral divide oficinas entre equipo verano y equipo pingüino.", "trabajo"),
    ("Sugieren crear un carnet habilitante para manejar el control remoto en reuniones familiares frente al televisor",
     "Cambiar de canal justo en la mejor parte fue elegido como el mayor generador de discusiones de sobremesa.", "familia"),
    ("Debaten si guardar las bolsas de plástico dentro de otra bolsa debería declararse patrimonio cultural",
     "Casi todos admitieron tener un cajón entero lleno de bolsas 'por si algún día hacen falta'.", "casa"),
    ("Proponen multa simbólica al que pregunta '¿qué pasó?' después de no prestar atención a media película",
     "En redes discuten si conviene pausar y explicar todo o seguir mirando en silencio absoluto.", "pareja"),
    ("Analizan crear un servicio de alertas para avisar cuándo tu amigo está por contar la misma anécdota por quinta vez",
     "El debate divide a quienes la escuchan con paciencia y quienes ya se la saben de memoria.", "amigos"),
]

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
    for key in (
        "enabled", "interval_hours", "batch_size", "content_mode", "draft_format",
        "video_aspect", "categories", "keywords", "custom_feeds", "tone", "preset",
        "last_run_at", "last_run_summary",
    ):
        if key in cfg:
            merged[key] = cfg[key]
    merged["enabled"] = bool(merged.get("enabled", False))
    merged["interval_hours"] = max(1, min(48, int(merged.get("interval_hours") or 4)))
    merged["batch_size"] = max(1, min(15, int(merged.get("batch_size") or 5)))
    if merged.get("content_mode") not in ("satire", "mixed", "news"):
        merged["content_mode"] = "satire"
    if merged.get("draft_format") not in ("image", "video", "mixed"):
        merged["draft_format"] = "mixed"
    if merged.get("video_aspect") not in ("9:16", "4:5"):
        merged["video_aspect"] = "9:16"
    cats = [c for c in (merged.get("categories") or []) if c in CATEGORY_FEEDS]
    merged["categories"] = cats or ["sociedad", "argentina"]
    if merged.get("tone") not in ("debate", "noticias", "humor", "reels"):
        merged["tone"] = "humor"
    if merged.get("preset") not in ("jn", "tn", "debate"):
        merged["preset"] = "jn"
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)
    return merged


def list_broll_clips() -> list[dict]:
    BROLL_DIR.mkdir(parents=True, exist_ok=True)
    allowed = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
    clips = []
    for p in sorted(BROLL_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file() and p.suffix.lower() in allowed:
            st = p.stat()
            clips.append({
                "filename": p.name,
                "size_bytes": st.st_size,
                "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
            })
    return clips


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


def _pick_draft_type(draft_format: str, idx: int) -> str:
    if draft_format == "video":
        return "video"
    if draft_format == "image":
        return "image"
    # Mixed: alternate image and video drafts
    return "video" if (idx % 2 == 1) else "image"


def _pick_broll_filename(broll_list: list[dict], idx: int) -> str:
    if not broll_list:
        return ""
    return broll_list[idx % len(broll_list)]["filename"]


def _generate_satire_with_gemini(count: int, keywords: str) -> list[dict]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return []
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    kw_hint = f" Inspirate especialmente en estos temas cotidianos: {keywords}." if keywords.strip() else ""
    prompt = (
        f"Generá {count} ideas originales de HUMOR Y SÁTIRA COTIDIANA ARGENTINA para placas/Reels de entretenimiento "
        f"(estilo debates absurdos de barrio, vecinos, oficina, WhatsApp, transporte, mates, asado, supermercado).{kw_hint}\n"
        f"REGLAS ESTRICTAS DE SEGURIDAD:\n"
        f"- SOLO humor cotidiano ficticio y claramente absurdo/exagerado (sátira inofensiva).\n"
        f"- PROHIBIDO mencionar políticos reales, partidos, personas reales, salud/medicina, catástrofes o delitos reales.\n"
        f"- Cada titular debe tener entre 10 y 18 palabras en español argentino natural.\n"
        f"- Devolvé SOLO un JSON válido con un array de objetos: "
        f'[{{"title": "...", "summary": "..."}}], sin texto extra ni markdown.'
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.95, "maxOutputTokens": 900},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=18) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        raw_txt = "".join(p.get("text", "") for p in parts).strip()
        raw_txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_txt).strip()
        parsed = json.loads(raw_txt)
        out = []
        if isinstance(parsed, list):
            for row in parsed:
                t = str(row.get("title", "")).strip()
                s = str(row.get("summary", "")).strip()
                if len(t) >= 18:
                    out.append({
                        "title": t[:135],
                        "summary": s[:260],
                        "link": "",
                        "source": "🎭 Humor / Sátira (IA)",
                        "category": "satira",
                        "image_url": "",
                        "is_satire": True,
                    })
        return out
    except Exception:
        return []


def _generate_satire_candidates(count: int, keywords: str, seen_set: set) -> list[dict]:
    results = _generate_satire_with_gemini(count, keywords)
    # Filter duplicates & fallback/supplement with offline Argentine everyday satire bank
    filtered = []
    for item in results:
        fp = _fingerprint(item)
        if fp not in seen_set:
            seen_set.add(fp)
            filtered.append(item)

    if len(filtered) < count:
        pool = list(SATIRE_TEMPLATES)
        kw_tokens = [k.strip().lower() for k in re.split(r"[,;\n]+", keywords or "") if k.strip()]
        random.shuffle(pool)
        # Prioritize templates matching user keywords if provided
        if kw_tokens:
            pool.sort(key=lambda tup: 0 if any(k in tup[0].lower() or k in tup[2].lower() for k in kw_tokens) else 1)

        # First pass: unseen templates; second pass: allow fresh remix if all 30 were already used
        for allow_repeat in (False, True):
            for title, summary, tag in pool:
                if len(filtered) >= count:
                    break
                art = {
                    "title": title,
                    "summary": summary,
                    "link": "",
                    "source": "🎭 Humor / Sátira",
                    "category": f"satira:{tag}",
                    "image_url": "",
                    "is_satire": True,
                }
                fp = _fingerprint(art)
                if not allow_repeat and fp in seen_set:
                    continue
                seen_set.add(fp)
                filtered.append(art)
            if len(filtered) >= count:
                break
    return filtered[:count]


def build_draft_from_article(
    article: dict,
    tone: str = "debate",
    preset: str = "jn",
    draft_type: str = "image",
    video_aspect: str = "9:16",
    broll_clip: str = "",
    is_satire: Optional[bool] = None,
) -> dict:
    seed = random.randint(1, 999999)
    rng = random.Random(seed)
    satire_flag = bool(article.get("is_satire", False) if is_satire is None else is_satire)
    effective_tone = "reels" if (draft_type == "video" and tone not in ("humor", "reels")) else tone
    if satire_flag and effective_tone == "noticias":
        effective_tone = "humor"

    headline = _condense_for_plate(article["title"])
    kicker_pool = KICKERS_BY_TONE.get("humor" if satire_flag else effective_tone, KICKERS_BY_TONE["debate"])
    kicker = rng.choice(kicker_pool)

    ref_text = article["title"]
    if article.get("summary") and article["summary"].lower() not in article["title"].lower():
        ref_text = f"{article['title']}. {article['summary']}"

    cap_res = generate_similar_caption(
        reference=ref_text,
        tone=effective_tone,
        headline=headline,
        include_satire=satire_flag,
        variation_seed=seed,
    )

    return {
        "id": uuid.uuid4().hex[:10],
        "status": "pending",
        "draft_type": "video" if draft_type == "video" else "image",
        "video_aspect": video_aspect if video_aspect in ("9:16", "4:5") else "9:16",
        "broll_clip": broll_clip if draft_type == "video" else "",
        "is_satire": satire_flag,
        "preset": preset,
        "tone": effective_tone,
        "kicker": kicker,
        "headline": headline,
        "caption": cap_res["caption"],
        "caption_engine": cap_res["engine"],
        "source": article.get("source") or ("🎭 Humor / Sátira" if satire_flag else "Noticias"),
        "category": article.get("category") or ("satira" if satire_flag else "argentina"),
        "link": article.get("link") or "",
        "image_url": article.get("image_url") or "",
        "raw_title": article.get("title") or headline,
        "raw_summary": article.get("summary") or "",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def create_manual_draft(
    topic_or_text: str,
    tone: str = "humor",
    preset: str = "jn",
    image_url: str = "",
    source: str = "Idea propia",
    draft_type: str = "image",
    video_aspect: str = "9:16",
    is_satire: bool = True,
) -> dict:
    clean = re.sub(r"\s+", " ", (topic_or_text or "").strip())
    first_sentence = re.split(r"(?<=[.!?])\s+", clean)[0] if clean else "Tema cotidiano en debate"
    broll_list = list_broll_clips()
    broll_clip = _pick_broll_filename(broll_list, random.randint(0, 99)) if draft_type == "video" else ""
    article = {
        "title": first_sentence[:140],
        "summary": clean[len(first_sentence):].strip()[:300],
        "link": "",
        "source": "🎭 Humor / Sátira (propia)" if is_satire else source,
        "category": "satira" if is_satire else "propia",
        "image_url": image_url.strip() if image_url and is_safe_public_url(image_url) else "",
        "is_satire": is_satire,
    }
    draft = build_draft_from_article(
        article,
        tone=tone,
        preset=preset,
        draft_type=draft_type,
        video_aspect=video_aspect,
        broll_clip=broll_clip,
        is_satire=is_satire,
    )
    drafts = load_drafts()
    drafts.insert(0, draft)
    save_drafts(drafts)
    return draft


def _fetch_rss_candidates(cfg: dict, needed: int, seen_set: set) -> tuple[list[dict], set[str], list[str]]:
    categories = cfg.get("categories") or ["sociedad", "argentina"]
    keywords_raw = (cfg.get("keywords") or "").strip()
    custom_feeds_raw = (cfg.get("custom_feeds") or "").strip()

    feed_jobs: list[tuple[str, str, str]] = []
    if keywords_raw:
        for kw in [k.strip() for k in re.split(r"[,;\n]+", keywords_raw) if k.strip()][:5]:
            q = urllib.parse.quote_plus(f"{kw} Argentina")
            url = f"https://news.google.com/rss/search?q={q}&hl=es-419&gl=AR&ceid=AR:es-419"
            feed_jobs.append((f"Tema: {kw}", url, "tema"))

    if custom_feeds_raw:
        for line in custom_feeds_raw.splitlines():
            u = line.strip()
            if u.startswith(("http://", "https://")):
                host = urllib.parse.urlparse(u).hostname or "RSS"
                feed_jobs.append((host.replace("www.", ""), u, "custom"))

    for cat in categories:
        cat_info = CATEGORY_FEEDS.get(cat)
        if not cat_info:
            continue
        for src_name, url in cat_info["feeds"]:
            feed_jobs.append((src_name, url, cat))

    random.shuffle(feed_jobs)
    candidates: list[dict] = []
    sources_ok: set[str] = set()
    feed_errors: list[str] = []

    for src_name, url, cat in feed_jobs:
        if len(candidates) >= needed * 4:
            break
        try:
            raw_bytes, _ = safe_fetch_bytes(url, timeout=8, max_bytes=3 * 1024 * 1024)
            parsed = _parse_feed_xml(raw_bytes, src_name, cat)
            if parsed:
                sources_ok.add(src_name)
                for art in parsed:
                    art["is_satire"] = False
                    fp = _fingerprint(art)
                    if fp in seen_set:
                        continue
                    seen_set.add(fp)
                    candidates.append(art)
        except Exception as exc:
            feed_errors.append(f"{src_name}: {str(exc)[:60]}")

    candidates.sort(key=lambda a: (0 if a.get("image_url") else 1, random.random()))
    return candidates[:needed], sources_ok, feed_errors


def run_auto_fetch(override_config: Optional[dict] = None) -> dict:
    cfg = load_config()
    if override_config:
        cfg.update(override_config)

    batch_size = max(1, min(15, int(cfg.get("batch_size") or 5)))
    content_mode = cfg.get("content_mode") or "satire"
    draft_format = cfg.get("draft_format") or "mixed"
    video_aspect = cfg.get("video_aspect") or "9:16"
    tone = cfg.get("tone") or "humor"
    preset = cfg.get("preset") or "jn"
    keywords_raw = (cfg.get("keywords") or "").strip()

    seen_list = _load_seen()
    seen_set = set(seen_list)
    existing_drafts = load_drafts()
    for d in existing_drafts:
        seen_set.add(_fingerprint({"title": d.get("raw_title") or d.get("headline") or ""}))

    selected: list[dict] = []
    sources_ok: set[str] = set()
    feed_errors: list[str] = []

    if content_mode == "satire":
        sat_items = _generate_satire_candidates(batch_size, keywords_raw, seen_set)
        selected.extend(sat_items)
        if sat_items:
            sources_ok.add("🎭 Humor / Sátira")
    elif content_mode == "news":
        news_items, srcs, errs = _fetch_rss_candidates(cfg, batch_size, seen_set)
        selected.extend(news_items)
        sources_ok.update(srcs)
        feed_errors.extend(errs)
    else:  # mixed
        sat_n = max(1, batch_size // 2)
        news_n = max(1, batch_size - sat_n)
        sat_items = _generate_satire_candidates(sat_n, keywords_raw, seen_set)
        news_items, srcs, errs = _fetch_rss_candidates(cfg, news_n, seen_set)
        sources_ok.update(srcs)
        if sat_items:
            sources_ok.add("🎭 Humor / Sátira")
        feed_errors.extend(errs)
        # Interleave satire and news cleanly
        for i in range(max(len(sat_items), len(news_items))):
            if i < len(sat_items):
                selected.append(sat_items[i])
            if i < len(news_items):
                selected.append(news_items[i])
        selected = selected[:batch_size]

    broll_list = list_broll_clips()
    random.shuffle(broll_list)

    new_drafts = []
    for idx, art in enumerate(selected):
        dtype = _pick_draft_type(draft_format, idx)
        bclip = _pick_broll_filename(broll_list, idx) if dtype == "video" else ""
        draft = build_draft_from_article(
            art,
            tone=tone,
            preset=preset,
            draft_type=dtype,
            video_aspect=video_aspect,
            broll_clip=bclip,
            is_satire=bool(art.get("is_satire", False)),
        )
        new_drafts.append(draft)
        seen_list.append(_fingerprint(art))

    if new_drafts:
        save_drafts(new_drafts + existing_drafts)
        _save_seen(seen_list)

    now_iso = datetime.now(timezone.utc).isoformat()
    if new_drafts:
        n_vid = sum(1 for d in new_drafts if d["draft_type"] == "video")
        n_img = len(new_drafts) - n_vid
        parts = []
        if n_img:
            parts.append(f"{n_img} placa{'s' if n_img != 1 else ''}")
        if n_vid:
            parts.append(f"{n_vid} video{'s' if n_vid != 1 else ''}")
        src_str = ", ".join(sorted(sources_ok)[:4])
        summary = f"{' + '.join(parts)} ({src_str})"
    elif sources_ok:
        summary = "Sin temas nuevos desde la última búsqueda."
    else:
        summary = "No se pudo conectar con los feeds RSS. Probá el modo Humor / Sátira o verificá internet."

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
