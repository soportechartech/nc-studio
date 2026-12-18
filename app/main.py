import asyncio
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from PIL import Image

from app.auto_drafts import (
    BROLL_DIR,
    CATEGORY_FEEDS,
    create_manual_draft,
    is_due_for_auto_run,
    list_broll_clips,
    load_config as load_auto_config,
    load_drafts,
    run_auto_fetch,
    safe_fetch_bytes,
    save_config as save_auto_config,
    save_drafts,
)
from app.captions import generate_similar_caption

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

STATIC_DIR = Path(__file__).resolve().parent / "static"
DATA_DIR = BASE_DIR / "data"
EXPORTS_DIR = DATA_DIR / "exports"
TMP_DIR = DATA_DIR / "tmp"
META_FILE = DATA_DIR / "gallery.json"

EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
TMP_DIR.mkdir(parents=True, exist_ok=True)

NC_USER = os.getenv("NC_USER", "admin")
NC_PASS = os.getenv("NC_PASS", "notichamuyo2026")
NC_SECRET = os.getenv("NC_SECRET", "") or secrets.token_hex(32)
NC_FFMPEG_PRESET = os.getenv("NC_FFMPEG_PRESET", "veryfast")
NC_FFMPEG_CRF = os.getenv("NC_FFMPEG_CRF", "23")
NC_FFMPEG_THREADS = os.getenv("NC_FFMPEG_THREADS", "2")
NC_MAX_VIDEO_MB = int(os.getenv("NC_MAX_VIDEO_MB", "250"))

SESSION_COOKIE = "nc_studio_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 days
serializer = URLSafeTimedSerializer(NC_SECRET, salt="nc-studio-auth-v1")

# Limit concurrent FFmpeg renders so a low-RAM Debian 13 netbook stays responsive
render_semaphore = asyncio.Semaphore(1)
auto_fetch_lock = asyncio.Lock()


async def _auto_draft_scheduler():
    await asyncio.sleep(15)
    while True:
        try:
            cfg = load_auto_config()
            if is_due_for_auto_run(cfg) and not auto_fetch_lock.locked():
                async with auto_fetch_lock:
                    await asyncio.to_thread(run_auto_fetch)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_auto_draft_scheduler())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="NC Studio", docs_url=None, redoc_url=None, lifespan=lifespan)


# ---------------- AUTH HELPERS ----------------
def create_session_token(username: str) -> str:
    return serializer.dumps({"u": username, "iat": int(time.time())})


def verify_session_token(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    try:
        data = serializer.loads(token, max_age=SESSION_MAX_AGE)
        return data.get("u")
    except (BadSignature, SignatureExpired):
        return None


def require_auth(request: Request) -> str:
    user = verify_session_token(request.cookies.get(SESSION_COOKIE))
    if not user:
        raise HTTPException(status_code=401, detail="Sesión requerida")
    return user


# ---------------- GALLERY METADATA ----------------
def load_gallery() -> list:
    if not META_FILE.exists():
        return []
    try:
        items = json.loads(META_FILE.read_text(encoding="utf-8"))
        # Filter out items whose files no longer exist on disk
        valid = [it for it in items if (EXPORTS_DIR / it["filename"]).exists()]
        if len(valid) != len(items):
            save_gallery(valid)
        return valid
    except Exception:
        return []


def save_gallery(items: list) -> None:
    tmp = META_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(META_FILE)


def sanitize_slug(text: str, fallback: str = "placa") -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "").strip().lower()).strip("_")
    return (slug[:36] or fallback)


def probe_video_info(path: Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration:stream=codec_type,width,height",
        "-of", "json", str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"No se pudo leer el video con ffprobe: {res.stderr.strip()}")
    info = json.loads(res.stdout or "{}")
    streams = info.get("streams", [])
    has_video = any(s.get("codec_type") == "video" for s in streams)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    duration = float(info.get("format", {}).get("duration") or 0.0)
    if not has_video:
        raise RuntimeError("El archivo subido no contiene una pista de video válida.")
    return {"has_audio": has_audio, "duration": duration}


# ---------------- AUTH ENDPOINTS ----------------
@app.get("/api/auth/me")
async def auth_me(request: Request):
    user = verify_session_token(request.cookies.get(SESSION_COOKIE))
    return {"authenticated": bool(user), "username": user}


@app.post("/api/auth/login")
async def auth_login(request: Request, response: Response):
    body = await request.json()
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    ok_u = hmac.compare_digest(username, NC_USER)
    ok_p = hmac.compare_digest(password, NC_PASS)
    if not (ok_u and ok_p):
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos")
    token = create_session_token(username)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    return {"ok": True, "username": username}


@app.post("/api/auth/logout")
async def auth_logout(response: Response):
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


# ---------------- SYSTEM STATUS ----------------
@app.get("/api/health")
async def health():
    ffmpeg_ok = shutil.which("ffmpeg") is not None
    return {"ok": True, "ffmpeg": ffmpeg_ok}


# ---------------- CAPTION REWRITER ----------------
@app.post("/api/rewrite-caption")
async def rewrite_caption(request: Request, _user: str = Depends(require_auth)):
    body = await request.json()
    reference = str(body.get("reference", "")).strip()
    tone = str(body.get("tone", "debate")).strip().lower()
    headline = str(body.get("headline", "")).strip()
    include_satire = bool(body.get("include_satire", False))
    seed = int(body.get("seed", 0) or 0)
    if not reference and not headline:
        raise HTTPException(status_code=400, detail="Pegá una descripción de referencia o escribí un titular.")
    result = await asyncio.to_thread(
        generate_similar_caption,
        reference, tone, headline, include_satire, seed,
    )
    return {"ok": True, **result}


# ---------------- IMAGE SAVE TO GALLERY ----------------
@app.post("/api/save-image")
async def save_image(
    image: UploadFile = File(...),
    title: str = Form("Placa NC"),
    aspect: str = Form("4:5"),
    caption: str = Form(""),
    _user: str = Depends(require_auth),
):
    raw = await image.read()
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Imagen demasiado grande (máx. 25 MB)")

    item_id = uuid.uuid4().hex[:10]
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    slug = sanitize_slug(title, "placa_nc")
    filename = f"{ts}_{slug}_{item_id}.png"
    thumb_name = f"thumb_{item_id}.jpg"
    out_path = EXPORTS_DIR / filename
    thumb_path = EXPORTS_DIR / thumb_name

    out_path.write_bytes(raw)
    try:
        with Image.open(out_path) as im:
            w, h = im.size
            im_rgb = im.convert("RGB")
            im_rgb.thumbnail((420, 640), Image.Resampling.LANCZOS)
            im_rgb.save(thumb_path, "JPEG", quality=82, optimize=True)
    except Exception as e:
        out_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Archivo PNG inválido: {e}")

    entry = {
        "id": item_id,
        "type": "image",
        "title": (title or "Placa NC").strip()[:80],
        "caption": (caption or "").strip()[:2200],
        "aspect": aspect,
        "width": w,
        "height": h,
        "filename": filename,
        "thumb": thumb_name,
        "size_bytes": out_path.stat().st_size,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    items = load_gallery()
    items.insert(0, entry)
    save_gallery(items)
    return {"ok": True, "item": entry}


# ---------------- VIDEO RENDER WITH FFMPEG ----------------
def _run_ffmpeg_render(
    video_in: Path,
    overlay_in: Path,
    video_out: Path,
    thumb_out: Path,
    width: int,
    height: int,
    video_h: int,
    start_sec: float,
    end_sec: float,
    zoom: float,
    pan_x: float,
    pan_y: float,
    volume: float,
    mute: bool,
) -> dict:
    info = probe_video_info(video_in)
    src_dur = info["duration"]
    has_audio = info["has_audio"]

    # Clamp dimensions to valid even integers
    width = max(360, min(1080, (width // 2) * 2))
    height = max(480, min(1920, (height // 2) * 2))
    video_h = max(200, min(height, (video_h // 2) * 2))

    start_sec = max(0.0, start_sec)
    if end_sec <= start_sec or (src_dur > 0 and end_sec > src_dur):
        end_sec = src_dur if src_dur > start_sec else start_sec + 10.0
    clip_dur = max(0.5, end_sec - start_sec)

    z = max(1.0, min(2.6, zoom / 100.0))
    px = max(-1.0, min(1.0, pan_x / 100.0))
    py = max(-1.0, min(1.0, pan_y / 100.0))
    vol = max(0.0, min(2.5, volume / 100.0))

    # Build exact cover-scale + pan-crop + pad + overlay PNG filtergraph
    # Using ceil(.../2)*2 guarantees scaled dimensions are always >= crop target
    vf_video = (
        f"[0:v]fps=30,"
        f"scale=w='ceil(iw*max({width}/iw,{video_h}/ih)*{z:.4f}/2)*2':"
        f"h='ceil(ih*max({width}/iw,{video_h}/ih)*{z:.4f}/2)*2':flags=lanczos,"
        f"crop=w={width}:h={video_h}:"
        f"x='max(0,min(iw-{width},(iw-{width})/2-(iw-{width})/2*{px:.4f}))':"
        f"y='max(0,min(ih-{video_h},(ih-{video_h})/2-(ih-{video_h})/2*{py:.4f}))',"
        f"setsar=1,pad={width}:{height}:0:0:color=black[bg];"
        f"[1:v]scale={width}:{height}[ov];"
        f"[bg][ov]overlay=0:0:format=auto,format=yuv420p[vout]"
    )

    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start_sec:.3f}",
        "-t", f"{clip_dur:.3f}",
        "-i", str(video_in),
        "-i", str(overlay_in),
        "-filter_complex", vf_video,
        "-map", "[vout]",
    ]

    if has_audio and not mute and vol > 0.001:
        cmd += ["-map", "0:a:0", "-af", f"volume={vol:.3f}", "-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-an"]

    cmd += [
        "-c:v", "libx264",
        "-preset", NC_FFMPEG_PRESET,
        "-crf", str(NC_FFMPEG_CRF),
        "-threads", str(NC_FFMPEG_THREADS),
        "-movflags", "+faststart",
        str(video_out),
    ]

    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    elapsed = round(time.time() - t0, 2)
    if proc.returncode != 0:
        raise RuntimeError(f"Error de FFmpeg: {proc.stderr.strip()[:500]}")

    # Generate thumbnail JPG at 0.2s
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", "0.2", "-i", str(video_out),
            "-vframes", "1", "-vf", "scale=420:-2",
            str(thumb_out),
        ],
        capture_output=True,
        check=False,
    )
    return {"duration": round(clip_dur, 2), "render_seconds": elapsed}


@app.post("/api/render-video")
async def render_video(
    video: UploadFile = File(...),
    overlay: UploadFile = File(...),
    title: str = Form("Video NC"),
    caption: str = Form(""),
    aspect: str = Form("9:16"),
    width: int = Form(1080),
    height: int = Form(1920),
    video_h: int = Form(1076),
    start_sec: float = Form(0.0),
    end_sec: float = Form(0.0),
    zoom: float = Form(100.0),
    pan_x: float = Form(0.0),
    pan_y: float = Form(0.0),
    volume: float = Form(100.0),
    mute: bool = Form(False),
    _user: str = Depends(require_auth),
):
    if shutil.which("ffmpeg") is None:
        raise HTTPException(status_code=500, detail="FFmpeg no está instalado en el servidor.")

    job_id = uuid.uuid4().hex[:10]
    ext = Path(video.filename or "clip.mp4").suffix.lower()
    if ext not in {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi"}:
        ext = ".mp4"

    tmp_video = TMP_DIR / f"in_{job_id}{ext}"
    tmp_overlay = TMP_DIR / f"ov_{job_id}.png"

    # Stream uploaded video to disk cleanly without blowing up netbook RAM
    max_bytes = NC_MAX_VIDEO_MB * 1024 * 1024
    written = 0
    try:
        with tmp_video.open("wb") as f:
            while True:
                chunk = await video.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(status_code=413, detail=f"Video excede el límite de {NC_MAX_VIDEO_MB} MB")
                f.write(chunk)
        tmp_overlay.write_bytes(await overlay.read())

        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        slug = sanitize_slug(title, "video_nc")
        out_name = f"{ts}_{slug}_{job_id}.mp4"
        thumb_name = f"thumb_{job_id}.jpg"
        out_path = EXPORTS_DIR / out_name
        thumb_path = EXPORTS_DIR / thumb_name

        async with render_semaphore:
            stats = await asyncio.to_thread(
                _run_ffmpeg_render,
                tmp_video, tmp_overlay, out_path, thumb_path,
                width, height, video_h, start_sec, end_sec,
                zoom, pan_x, pan_y, volume, mute,
            )

        entry = {
            "id": job_id,
            "type": "video",
            "title": (title or "Video NC").strip()[:80],
            "caption": (caption or "").strip()[:2200],
            "aspect": aspect,
            "width": width,
            "height": height,
            "duration": stats["duration"],
            "render_seconds": stats["render_seconds"],
            "filename": out_name,
            "thumb": thumb_name if thumb_path.exists() else "",
            "size_bytes": out_path.stat().st_size,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        items = load_gallery()
        items.insert(0, entry)
        save_gallery(items)
        return {"ok": True, "item": entry}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        tmp_video.unlink(missing_ok=True)
        tmp_overlay.unlink(missing_ok=True)


# ---------------- GALLERY ENDPOINTS ----------------
@app.get("/api/gallery")
async def get_gallery(_user: str = Depends(require_auth)):
    items = load_gallery()
    total_bytes = sum(it.get("size_bytes", 0) for it in items)
    return {"items": items, "total_bytes": total_bytes}


@app.get("/api/files/{filename}")
async def serve_export(filename: str, download: int = 0, _user: str = Depends(require_auth)):
    safe_name = Path(filename).name
    target = EXPORTS_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Archivo no encontrado")
    headers = {}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'
    return FileResponse(target, headers=headers)


@app.delete("/api/gallery/{item_id}")
async def delete_gallery_item(item_id: str, _user: str = Depends(require_auth)):
    items = load_gallery()
    found = None
    kept = []
    for it in items:
        if it["id"] == item_id:
            found = it
        else:
            kept.append(it)
    if not found:
        raise HTTPException(status_code=404, detail="Elemento no encontrado")
    (EXPORTS_DIR / found["filename"]).unlink(missing_ok=True)
    if found.get("thumb"):
        (EXPORTS_DIR / found["thumb"]).unlink(missing_ok=True)
    save_gallery(kept)
    return {"ok": True}


# ---------------- AUTO DRAFTS ENDPOINTS ----------------
@app.get("/api/auto/config")
async def get_auto_config(_user: str = Depends(require_auth)):
    catalog = [{"id": k, "label": v["label"]} for k, v in CATEGORY_FEEDS.items()]
    return {"config": load_auto_config(), "categories_catalog": catalog}


@app.post("/api/auto/config")
async def update_auto_config(request: Request, _user: str = Depends(require_auth)):
    body = await request.json()
    saved = save_auto_config(body if isinstance(body, dict) else {})
    return {"ok": True, "config": saved}


@app.get("/api/auto/drafts")
async def get_auto_drafts(_user: str = Depends(require_auth)):
    drafts = load_drafts()
    pending = sum(1 for d in drafts if d.get("status") == "pending")
    return {"items": drafts, "pending_count": pending, "config": load_auto_config()}


@app.post("/api/auto/run")
async def trigger_auto_run(request: Request, _user: str = Depends(require_auth)):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if isinstance(body, dict) and body:
        save_auto_config(body)
    async with auto_fetch_lock:
        result = await asyncio.to_thread(run_auto_fetch)
    return {"ok": True, **result, "config": load_auto_config()}


@app.post("/api/auto/manual-draft")
async def add_manual_draft(request: Request, _user: str = Depends(require_auth)):
    body = await request.json()
    text = str(body.get("text", "")).strip()
    if len(text) < 8:
        raise HTTPException(status_code=400, detail="Escribí o pegá al menos una idea o titular breve.")
    cfg = load_auto_config()
    tone = str(body.get("tone") or cfg.get("tone") or "humor")
    preset = str(body.get("preset") or cfg.get("preset") or "jn")
    draft_type = str(body.get("draft_type") or ("video" if cfg.get("draft_format") == "video" else "image"))
    video_aspect = str(body.get("video_aspect") or cfg.get("video_aspect") or "9:16")
    is_satire = bool(body.get("is_satire", cfg.get("content_mode", "satire") != "news"))
    image_url = str(body.get("image_url") or "").strip()
    draft = await asyncio.to_thread(
        create_manual_draft,
        text, tone, preset, image_url, "Idea propia", draft_type, video_aspect, is_satire,
    )
    return {"ok": True, "draft": draft}


@app.patch("/api/auto/drafts/{draft_id}")
async def update_auto_draft(draft_id: str, request: Request, _user: str = Depends(require_auth)):
    body = await request.json()
    drafts = load_drafts()
    target = None
    for d in drafts:
        if d.get("id") == draft_id:
            for field in ("status", "kicker", "headline", "caption", "preset", "tone", "draft_type", "video_aspect", "broll_clip"):
                if field in body and body[field] is not None:
                    d[field] = str(body[field]).strip()
            if "is_satire" in body and body["is_satire"] is not None:
                d["is_satire"] = bool(body["is_satire"])
            target = d
            break
    if not target:
        raise HTTPException(status_code=404, detail="Borrador no encontrado")
    save_drafts(drafts)
    return {"ok": True, "draft": target}


@app.delete("/api/auto/drafts/{draft_id}")
async def delete_auto_draft(draft_id: str, _user: str = Depends(require_auth)):
    drafts = load_drafts()
    kept = [d for d in drafts if d.get("id") != draft_id]
    if len(kept) == len(drafts):
        raise HTTPException(status_code=404, detail="Borrador no encontrado")
    save_drafts(kept)
    return {"ok": True}


@app.post("/api/auto/drafts/clear")
async def clear_auto_drafts(request: Request, _user: str = Depends(require_auth)):
    try:
        body = await request.json()
    except Exception:
        body = {}
    mode = str(body.get("mode", "approved_or_discarded"))
    drafts = load_drafts()
    if mode == "all":
        kept = []
    else:
        kept = [d for d in drafts if d.get("status") == "pending"]
    save_drafts(kept)
    return {"ok": True, "remaining": len(kept)}


# ---------------- B-ROLL BANK & 1-TAP DRAFT VIDEO RENDER ----------------
@app.get("/api/broll")
async def get_broll_list(_user: str = Depends(require_auth)):
    return {"clips": list_broll_clips()}


@app.post("/api/broll")
async def upload_broll_clip(
    clip: UploadFile = File(...),
    _user: str = Depends(require_auth),
):
    ext = Path(clip.filename or "clip.mp4").suffix.lower()
    if ext not in {".mp4", ".mov", ".webm", ".mkv", ".m4v"}:
        raise HTTPException(status_code=400, detail="Formato de video no soportado (usá MP4, MOV o WebM).")
    stem = sanitize_slug(Path(clip.filename or "clip").stem, "clip")
    fname = f"{stem}_{uuid.uuid4().hex[:6]}{ext}"
    out_path = BROLL_DIR / fname
    max_bytes = min(NC_MAX_VIDEO_MB, 120) * 1024 * 1024
    written = 0
    try:
        with out_path.open("wb") as f:
            while True:
                chunk = await clip.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(status_code=413, detail="El clip B-Roll supera el límite de 120 MB.")
                f.write(chunk)
        # Validate it has a real video stream
        info = await asyncio.to_thread(probe_video_info, out_path)
        return {"ok": True, "filename": fname, "size_bytes": written, "duration": round(info["duration"], 2)}
    except HTTPException:
        out_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        out_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Clip inválido: {exc}")


@app.get("/api/broll/{filename}")
async def serve_broll_clip(filename: str, _user: str = Depends(require_auth)):
    safe_name = Path(filename).name
    target = BROLL_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Clip no encontrado")
    return FileResponse(target)


@app.delete("/api/broll/{filename}")
async def delete_broll_clip(filename: str, _user: str = Depends(require_auth)):
    safe_name = Path(filename).name
    target = BROLL_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Clip no encontrado")
    target.unlink(missing_ok=True)
    return {"ok": True}


def _run_ffmpeg_animated_reel(
    overlay_in: Path,
    bg_image_in: Optional[Path],
    video_out: Path,
    thumb_out: Path,
    width: int,
    height: int,
    video_h: int,
    duration_sec: float,
) -> dict:
    dur = max(4.0, min(15.0, float(duration_sec or 7.0)))
    fps = 24
    t0 = time.monotonic()

    if bg_image_in and bg_image_in.exists():
        # Smooth, netbook-friendly pan across the scaled photo inside the top video zone
        overscan_w = int(width * 1.14)
        overscan_h = int(video_h * 1.14)
        fc = (
            f"[0:v]scale={overscan_w}:{overscan_h}:force_original_aspect_ratio=increase,"
            f"crop={width}:{video_h}:x='(iw-ow)*t/{dur:.2f}':y='(ih-oh)/2',fps={fps}[top];"
            f"color=c=black:s={width}x{height}:r={fps}:d={dur:.2f}[base];"
            f"[base][top]overlay=0:0:shortest=1[comp];"
            f"[comp][1:v]overlay=0:0:format=auto,format=yuv420p[vout]"
        )
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-t", f"{dur:.2f}", "-i", str(bg_image_in),
            "-loop", "1", "-t", f"{dur:.2f}", "-i", str(overlay_in),
            "-f", "lavfi", "-t", f"{dur:.2f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-filter_complex", fc,
            "-map", "[vout]", "-map", "2:a",
            "-c:v", "libx264", "-preset", NC_FFMPEG_PRESET, "-crf", NC_FFMPEG_CRF,
            "-threads", NC_FFMPEG_THREADS, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k",
            "-movflags", "+faststart", "-shortest",
            str(video_out),
        ]
    else:
        # Animated dark broadcast studio background + moving progress accent bar
        bar_y = max(0, video_h - 10)
        fc = (
            f"color=c=#0A1940:s={width}x{height}:r={fps}:d={dur:.2f},"
            f"drawbox=x=0:y={bar_y}:w='trunc(iw*t/{dur:.2f})':h=10:color=#148BFF@0.95:t=fill[bg];"
            f"[bg][0:v]overlay=0:0:format=auto,format=yuv420p[vout]"
        )
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-t", f"{dur:.2f}", "-i", str(overlay_in),
            "-f", "lavfi", "-t", f"{dur:.2f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-filter_complex", fc,
            "-map", "[vout]", "-map", "1:a",
            "-c:v", "libx264", "-preset", NC_FFMPEG_PRESET, "-crf", NC_FFMPEG_CRF,
            "-threads", NC_FFMPEG_THREADS, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k",
            "-movflags", "+faststart", "-shortest",
            str(video_out),
        ]

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg falló al renderizar el borrador de video: {res.stderr.strip()[:400]}")

    elapsed = round(time.monotonic() - t0, 2)
    thumb_cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{min(1.5, dur / 2):.2f}", "-i", str(video_out),
        "-vframes", "1", "-vf", "scale=420:-2", "-q:v", "4",
        str(thumb_out),
    ]
    subprocess.run(thumb_cmd, capture_output=True)
    return {"duration": round(dur, 2), "render_seconds": elapsed}


@app.post("/api/render-draft-video")
async def render_draft_video(
    overlay: UploadFile = File(...),
    bg_image: Optional[UploadFile] = File(None),
    broll_clip: str = Form(""),
    title: str = Form("Video NC"),
    caption: str = Form(""),
    aspect: str = Form("9:16"),
    width: int = Form(1080),
    height: int = Form(1920),
    video_h: int = Form(1056),
    duration_sec: float = Form(7.0),
    _user: str = Depends(require_auth),
):
    if shutil.which("ffmpeg") is None:
        raise HTTPException(status_code=500, detail="FFmpeg no está instalado en el servidor.")

    job_id = uuid.uuid4().hex[:10]
    tmp_overlay = TMP_DIR / f"dov_{job_id}.png"
    tmp_bg = TMP_DIR / f"dbg_{job_id}.jpg"
    has_bg = False

    try:
        tmp_overlay.write_bytes(await overlay.read())
        if bg_image is not None:
            raw_bg = await bg_image.read()
            if raw_bg:
                tmp_bg.write_bytes(raw_bg)
                has_bg = True

        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        slug = sanitize_slug(title, "video_nc")
        out_name = f"{ts}_{slug}_{job_id}.mp4"
        thumb_name = f"thumb_{job_id}.jpg"
        out_path = EXPORTS_DIR / out_name
        thumb_path = EXPORTS_DIR / thumb_name

        broll_path = None
        if broll_clip.strip():
            cand = BROLL_DIR / Path(broll_clip.strip()).name
            if cand.exists() and cand.is_file():
                broll_path = cand

        async with render_semaphore:
            if broll_path is not None:
                info = await asyncio.to_thread(probe_video_info, broll_path)
                end_s = min(info["duration"], max(4.0, min(15.0, float(duration_sec or 8.0))))
                stats = await asyncio.to_thread(
                    _run_ffmpeg_render,
                    broll_path, tmp_overlay, out_path, thumb_path,
                    width, height, video_h, 0.0, end_s,
                    100.0, 0.0, 0.0, 100.0, False,
                )
            else:
                stats = await asyncio.to_thread(
                    _run_ffmpeg_animated_reel,
                    tmp_overlay, tmp_bg if has_bg else None, out_path, thumb_path,
                    width, height, video_h, duration_sec,
                )

        entry = {
            "id": job_id,
            "type": "video",
            "title": (title or "Video NC").strip()[:80],
            "caption": (caption or "").strip()[:2200],
            "aspect": aspect,
            "width": width,
            "height": height,
            "duration": stats["duration"],
            "render_seconds": stats["render_seconds"],
            "filename": out_name,
            "thumb": thumb_name if thumb_path.exists() else "",
            "size_bytes": out_path.stat().st_size,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        items = load_gallery()
        items.insert(0, entry)
        save_gallery(items)
        return {"ok": True, "item": entry}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        tmp_overlay.unlink(missing_ok=True)
        tmp_bg.unlink(missing_ok=True)


@app.get("/api/proxy-image")
async def proxy_image(url: str, _user: str = Depends(require_auth)):
    try:
        raw, ctype = await asyncio.to_thread(safe_fetch_bytes, url, 8, 8 * 1024 * 1024)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"No se pudo cargar la imagen: {exc}")
    if not ctype.startswith("image/"):
        raise HTTPException(status_code=400, detail="La URL remota no devolvió una imagen válida.")
    return Response(
        content=raw,
        media_type=ctype,
        headers={"Cache-Control": "private, max-age=1800"},
    )


# ---------------- FRONTEND ROUTES ----------------
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")
