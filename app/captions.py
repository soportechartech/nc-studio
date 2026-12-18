import json
import os
import random
import re
import urllib.error
import urllib.request
from typing import Optional

# Engagement-bait phrases penalized by Facebook
BAIT_PATTERNS = [
    r"(?i)(?:\by\s+)?etiquet[aá]\s+a\b[^.?!\n]*[.?!]*",
    r"(?i)(?:\by\s+)?coment[aá]\s+(s[ií]|yo|am[eé]n|quiero|ac[aá]|abajo|\d+)[^.?!\n]*[.?!]*",
    r"(?i)(?:\by\s+)?compart[ií]\s+si\b[^.?!\n]*[.?!]*",
    r"(?i)(?:\by\s+)?dale\s+(like|me\s+gusta)\s+si\b[^.?!\n]*[.?!]*",
    r"(?i)(?:\by\s+)?seguinos\s+para\s+m[aá]s[^.?!\n]*[.?!]*",
]

CLICKBAIT_LEADINS = re.compile(
    r"(?i)^(?:[¡!]?\s*(?:"
    r"no\s+lo\s+vas\s+a\s+creer|incre[ií]ble|ins[oó]lito|esc[aá]ndalo|bomba|"
    r"urgente|atenci[oó]n|[uú]ltimo\s+momento|mir[aá]\s+esto|imperdible|"
    r"pol[eé]mica|debate|viral|terrible|fuerte"
    r")\s*[!¡:.\-–—]*\s*|¿est[aá]s\s+de\s+acuerdo\?\s*|¿apoy[aá]s\s+esta\s+medida\?\s*)+",
)

OPENERS = {
    "debate": [
        "🔥 Polémica abierta:",
        "📲 Debate en redes:",
        "⚖️ La discusión que divide a todos:",
        "🤔 ¿Qué opinás de esto?",
        "🚨 Tema caliente del día:",
    ],
    "humor": [
        "😂 No se puede creer:",
        "🎙️ Último momento (o casi):",
        "🤣 Solo pasa acá:",
        "👀 Mirá con lo que salieron ahora:",
        "🧉 Para charlar en la sobremesa:",
    ],
    "reels": [
        "🎬 Mirá hasta el final 👇",
        "⚡ ¿Te pasó alguna vez?",
        "🔥 Esto está dando que hablar:",
        "👀 Decime si no es tal cual:",
    ],
    "noticias": [
        "📢 Fuerte repercusión en redes:",
        "🗞️ Crece la discusión:",
        "📍 Así se vivió el debate hoy:",
        "🔎 Un tema que genera posturas encontradas:",
    ],
}

TRANSITIONS = [
    "El tema despertó todo tipo de reacciones: mientras una parte banca la idea sin dudarlo, del otro lado aseguran que no sirve y proponen otro enfoque.",
    "En cuestión de minutos se armó debate: muchos sostienen que hace falta un cambio firme, aunque otros creen que la solución pasa por otro lado.",
    "Las opiniones están totalmente divididas entre quienes apoyan la postura y quienes la consideran exagerada o difícil de aplicar en la práctica.",
    "La discusión escaló rápido en redes, con miles de usuarios defendiendo puntos de vista completamente opuestos sobre cómo debería resolverse.",
]

HUMOR_TRANSITIONS = [
    "Como siempre, en los comentarios ya se armó tribuna: mitad se lo toma con humor y la otra mitad se indigna como si fuera cadena nacional.",
    "En redes ya empezaron las teorías, los memes y las discusiones de sobremesa que no se terminan más.",
    "Algunos dicen que es una genialidad y otros que ya perdimos completamente el rumbo, pero nadie se queda callado.",
]

CLOSERS = {
    "debate": [
        "¿De qué lado estás vos en esta discusión? 👇",
        "¿Te parece una buena medida o creés que es exagerada? Te leemos 👇",
        "¿Qué cambiarías vos si tuvieras que decidir? Contanos abajo 👇",
        "¿Bancás esta postura o pensás totalmente distinto? 🤔",
    ],
    "humor": [
        "¿Te la creíste por un segundo o te diste cuenta al toque? 😂👇",
        "¿Vos qué harías en esa situación? Te leemos en comentarios 👇",
        "¿Exageraron o tiraron la posta? Contanos 👇",
    ],
    "reels": [
        "¿Qué opinás de lo que viste? Contanos abajo 👇",
        "¿Te sentís identificado o nada que ver? 👇",
        "¿Bancarías algo así? Te leemos 👇",
    ],
    "noticias": [
        "¿Cuál es tu postura frente a este tema? 👇",
        "¿Creés que una medida así funcionaría en la práctica? 🤔",
        "¿Cómo lo ves vos? Dejanos tu mirada en los comentarios 👇",
    ],
}

SYNONYMS = [
    (r"\bse volvi[oó] furor\b", ["explotó en redes", "se hizo viral", "generó revuelo"]),
    (r"\bse hizo viral\b", ["explotó en redes", "recorrió todo el país", "se volvió tendencia"]),
    (r"\ben minutos\b", ["en cuestión de minutos", "al instante", "en pocos minutos"]),
    (r"\ben pleno centro\b", ["en el corazón", "en medio del centro", "a plena luz en el centro"]),
    (r"\bpara no pagar\b", ["para ahorrarse", "para evitar pagar", "con tal de no gastar en"]),
    (r"\bbicicleta\b", ["bici"]),
    (r"\bvecino\b", ["hombre", "peatón", "usuario"]),
    (r"\bprohibir\b", ["restringir", "limitar", "frenar"]),
    (r"\bmedida\b", ["propuesta", "iniciativa", "decisión"]),
    (r"\bpolémica\b", ["discusión", "controversia", "revuelo"]),
    (r"\bfuerte debate\b", ["intensa discusión", "cruce de opiniones", "debate encendido"]),
    (r"\bpersonas\b", ["usuarios", "vecinos", "ciudadanos"]),
    (r"\bchicos\b", ["menores", "más jóvenes", "pibes"]),
    (r"\bgente\b", ["audiencia", "comunidad", "mayoría"]),
    (r"\bsancionar\b", ["multar", "penalizar", "castigar"]),
    (r"\bproblema\b", ["conflicto", "situación", "tema"]),
    (r"\biniciativa\b", ["proyecto", "idea", "propuesta"]),
    (r"\bconsideran\b", ["sostienen", "afirman", "creen"]),
    (r"\bcreen\b", ["piensan", "opinan", "plantean"]),
    (r"\bsali[oó] con\b", ["apareció llevando", "decidió salir con", "se animó a llevar"]),
    (r"\bincidente\b", ["episodio", "hecho", "cruce"]),
    (r"\bmodificar\b", ["cambiar", "ajustar", "reformar"]),
    (r"\baument[oó]\b", ["subió", "pegó un salto", "trepó"]),
    (r"\bincre[ií]ble\b", ["llamativo", "insólito", "sorprendente"]),
]


def _strip_bait_and_extract(raw_text: str):
    text = (raw_text or "").strip()
    hashtags = re.findall(r"#[\wÁÉÍÓÚáéíóúÑñ]+", text)
    # Remove hashtags & explicit disclaimer lines to isolate core body
    clean_lines = []
    has_disclaimer = False
    for line in text.splitlines():
        l = line.strip()
        if not l:
            continue
        if re.search(r"(?i)(noticia\s+ficticia|s[aá]tira|fines\s+de\s+entretenimiento|humor[ií]stic)", l):
            has_disclaimer = True
            continue
        l_no_tags = re.sub(r"#[\wÁÉÍÓÚáéíóúÑñ]+", "", l).strip()
        if not l_no_tags:
            continue
        for pat in BAIT_PATTERNS:
            l_no_tags = re.sub(pat, "", l_no_tags).strip()
        l_no_tags = re.sub(r"\s{2,}", " ", l_no_tags).strip(" ,;-–—")
        if l_no_tags:
            clean_lines.append(l_no_tags)
    return clean_lines, hashtags, has_disclaimer


def _rewrite_with_gemini(
    api_key: str,
    reference: str,
    tone: str,
    headline: str,
    include_satire: bool,
    variation_seed: int,
) -> Optional[str]:
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    tone_desc = {
        "debate": "debate abierto y cercano para Facebook Argentina, 45 a 70 palabras, presentando dos posturas y cerrando con pregunta abierta",
        "humor": "humor argentino irónico y cercano (voseo natural), 35 a 60 palabras, picante pero apto para monetizar sin insultos",
        "reels": "descripción corta y directa para Facebook Reels, 20 a 40 palabras, gancho rápido + pregunta abierta",
        "noticias": "tono informativo-editorial ágil estilo redes, 45 a 70 palabras, claro y directo + pregunta abierta",
    }.get(tone, "cercano para Facebook Argentina, 45 a 70 palabras")

    satire_rule = (
        'Incluí al final en línea aparte: "⚠️ Contenido de humor y sátira con fines de entretenimiento."'
        if include_satire
        else "NO inventes avisos de noticia falsa salvo que el texto original ya sea sátira."
    )
    headline_ctx = f"\nTema / titular de la placa actual: {headline}" if headline.strip() else ""

    prompt = (
        f"Reescribí la siguiente descripción de Facebook para crear una versión NUEVA, original y natural "
        f"(variación #{variation_seed}) manteniendo la idea central pero cambiando redacción, estructura y enfoque.\n"
        f"Estilo pedido: {tone_desc}.\n"
        f"Reglas obligatorias:\n"
        f"- Español rioplatense/argentino natural (voseo: vos, opinás, creés).\n"
        f"- PROHIBIDO usar engagement bait ('etiqueta a...', 'comenta SÍ', 'comparte si...').\n"
        f"- Cerrá con una pregunta abierta genuina que invite a opinar.\n"
        f"- Incluí 4 a 5 hashtags relevantes al final.\n"
        f"- {satire_rule}\n"
        f"- Devolvé SOLO la descripción final lista para copiar y pegar, sin explicaciones ni comillas externas."
        f"{headline_ctx}\n\n"
        f"Descripción de referencia:\n{reference}"
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.9, "maxOutputTokens": 420},
    }).encode("utf-8")

    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=18) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        out = "".join(p.get("text", "") for p in parts).strip()
        return out or None
    except Exception:
        return None


def _rewrite_local(
    reference: str,
    tone: str,
    headline: str,
    include_satire: bool,
    variation_seed: int,
) -> str:
    rng = random.Random(variation_seed or random.randint(1, 999999))
    lines, hashtags, had_disclaimer = _strip_bait_and_extract(reference)

    # Extract core statement (prefer headline if reference is empty)
    core = ""
    if lines:
        first = re.sub(r"^[^\w¿¡A-Za-zÁÉÍÓÚáéíóúÑñ]+", "", lines[0]).strip()
        first = CLICKBAIT_LEADINS.sub("", first).strip()
        core = first if len(first) >= 18 else " ".join(lines[:2])
        core = CLICKBAIT_LEADINS.sub("", core).strip()
    if not core and headline.strip():
        core = headline.strip()
    if not core:
        core = "Un tema que ya está generando todo tipo de opiniones en redes sociales."

    # Clean trailing question from core so we don't duplicate questions
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", core) if s.strip()]
    non_q = [s for s in sentences if not s.endswith("?")]
    core_body = " ".join(non_q[:2]) if non_q else sentences[0]

    # Apply subtle synonym swaps for fresh wording on every click
    swapped = core_body
    shuffled_syns = SYNONYMS[:]
    rng.shuffle(shuffled_syns)
    applied = 0
    for pattern, choices in shuffled_syns:
        if applied >= 5:
            break
        if re.search(pattern, swapped, flags=re.IGNORECASE):
            rep = rng.choice(choices)
            swapped = re.sub(pattern, rep, swapped, count=1, flags=re.IGNORECASE)
            applied += 1

    # Ensure clean capitalization & punctuation
    if swapped:
        swapped = swapped[0].upper() + swapped[1:]
        if swapped[-1] not in ".!?":
            swapped += "."

    opener = rng.choice(OPENERS.get(tone, OPENERS["debate"]))
    closer = rng.choice(CLOSERS.get(tone, CLOSERS["debate"]))

    # Assemble according to tone
    blocks = []
    if tone == "reels":
        short_core = swapped if len(swapped) <= 135 else swapped[:132].rsplit(" ", 1)[0] + "…"
        blocks.append(f"{opener} {short_core}")
        blocks.append(closer)
    else:
        blocks.append(f"{opener} {swapped}")
        trans_pool = HUMOR_TRANSITIONS if tone == "humor" else TRANSITIONS
        blocks.append(rng.choice(trans_pool))
        blocks.append(closer)

    if include_satire or had_disclaimer:
        blocks.append("⚠️ Contenido de humor y sátira con fines de entretenimiento.")

    # Refresh hashtags
    base_tags = list(dict.fromkeys(hashtags))[:4]
    extras = ["#Argentina", "#Debate", "#Actualidad", "#Humor", "#Tendencia", "#RedesSociales"]
    rng.shuffle(extras)
    for tag in extras:
        if len(base_tags) >= 5:
            break
        if tag.lower() not in {t.lower() for t in base_tags}:
            base_tags.append(tag)
    blocks.append(" ".join(base_tags))

    return "\n\n".join(blocks)


def generate_similar_caption(
    reference: str,
    tone: str = "debate",
    headline: str = "",
    include_satire: bool = False,
    variation_seed: int = 0,
) -> dict:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        ai_text = _rewrite_with_gemini(api_key, reference, tone, headline, include_satire, variation_seed)
        if ai_text:
            return {"caption": ai_text, "engine": "gemini"}
    local_text = _rewrite_local(reference, tone, headline, include_satire, variation_seed)
    return {"caption": local_text, "engine": "local"}
