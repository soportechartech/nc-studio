const $ = (id) => document.getElementById(id);
const canvas = $('studioCanvas');
const ctx = canvas.getContext('2d');
const srcVideo = $('sourceVideo');

// Offscreen full-HD canvas used ONLY for downloads, gallery saves, and FFmpeg overlays
const exportCanvas = document.createElement('canvas');
const exportCtx = exportCanvas.getContext('2d');
const PREVIEW_SCALE = 0.5; // 540x675 or 540x960 in preview = 4x faster on mobile & netbooks!

const state = {
  section: 'images',        // 'images' | 'videos' | 'gallery'
  videoAspect: '9:16',      // '9:16' (1080x1920) | '4:5' (1080x1350)
  bg1: null,
  bg2: null,
  videoFile: null,
  videoLoaded: false,
  videoDuration: 0,
  customLogo: null,
  overlays: [],             // { id, name, img, x, y, size, shape, borderColor, borderW, zoom, panX, panY, rot }
  selectedId: null,
  pendingOverlayShape: 'circle',
  dragging: null,
  touchDragMode: false,
  galleryItems: [],
  galleryFilter: 'all',
  rafId: null,
  drawPending: false,
  copySeed: 1,
};

let nextLayerId = 1;

// Embedded geometric NC logos
const svgNC = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 152" width="320" height="152">
  <g transform="translate(34, 16) skewX(-14)"><path d="M 0 0 H 36 L 94 74 V 0 H 128 V 120 H 92 L 34 46 V 120 H 0 Z" fill="#0A98FF"/></g>
  <g transform="translate(178, 16) skewX(-14)"><path d="M 118 28 C 104 10, 86 0, 62 0 C 26 0, 0 25, 0 60 C 0 95, 26 120, 62 120 C 86 120, 105 110, 119 91 L 93 72 C 85 83, 75 89, 62 89 C 44 89, 34 77, 34 60 C 34 43, 44 31, 62 31 C 75 31, 85 37, 92 47 Z" fill="#FF3D36"/></g>
</svg>`;
const svgDotNC = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 520 220" width="520" height="220">
  <circle cx="114" cy="112" r="58" fill="#FF3D36"/>
  <g transform="translate(216, 52) skewX(-14)"><path d="M 0 0 H 36 L 94 74 V 0 H 128 V 120 H 92 L 34 46 V 120 H 0 Z" fill="#0A98FF"/></g>
  <g transform="translate(362, 52) skewX(-14)"><path d="M 118 28 C 104 10, 86 0, 62 0 C 26 0, 0 25, 0 60 C 0 95, 26 120, 62 120 C 86 120, 105 110, 119 91 L 93 72 C 85 83, 75 89, 62 89 C 44 89, 34 77, 34 60 C 34 43, 44 31, 62 31 C 75 31, 85 37, 92 47 Z" fill="#FF3D36"/></g>
</svg>`;

const imgNC = new Image();
imgNC.onload = () => scheduleDraw();
imgNC.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svgNC);

const imgDotNC = new Image();
imgDotNC.onload = () => scheduleDraw();
imgDotNC.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svgDotNC);

function toast(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove('show'), 2400);
}

// Works reliably on both HTTPS and local/Tailscale HTTP!
async function copyTextSafe(text) {
  if (!text) return false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {}
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

function getLogicalDims() {
  if (state.section === 'videos' && state.videoAspect === '9:16') {
    return { W: 1080, H: 1920 };
  }
  return { W: 1080, H: 1350 };
}

function scheduleDraw() {
  if (state.drawPending) return;
  state.drawPending = true;
  requestAnimationFrame(() => {
    state.drawPending = false;
    drawPreview();
  });
}

// ---------------- AUTH FLOW ----------------
async function checkAuth() {
  try {
    const res = await fetch('/api/auth/me');
    const data = await res.json();
    if (data.authenticated) {
      $('userLabel').textContent = data.username || 'admin';
      $('loginScreen').classList.add('hidden');
      $('appShell').classList.remove('hidden');
      refreshGallery();
      scheduleDraw();
    } else {
      $('loginScreen').classList.remove('hidden');
      $('appShell').classList.add('hidden');
    }
  } catch {
    $('loginScreen').classList.remove('hidden');
  }
}

$('loginForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('loginErr').classList.add('hidden');
  $('btnLoginSubmit').disabled = true;
  try {
    const res = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username: $('loginUser').value.trim(),
        password: $('loginPass').value,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      $('loginErr').textContent = err.detail || 'Credenciales incorrectas';
      $('loginErr').classList.remove('hidden');
    } else {
      $('loginPass').value = '';
      await checkAuth();
    }
  } finally {
    $('btnLoginSubmit').disabled = false;
  }
});

$('btnLogout').onclick = async () => {
  await fetch('/api/auth/logout', { method: 'POST' });
  srcVideo.pause();
  await checkAuth();
};

// ---------------- SECTION NAVIGATION (INSTANT, NON-BLOCKING) ----------------
function switchSection(sec) {
  if (state.section === sec && sec !== 'gallery') return;
  state.section = sec;
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.toggle('active', b.dataset.section === sec));

  if (sec === 'gallery') {
    srcVideo.pause();
    $('secEditor').classList.add('hidden');
    $('secGallery').classList.remove('hidden');
    refreshGallery();
    return;
  }

  $('secGallery').classList.add('hidden');
  $('secEditor').classList.remove('hidden');
  const isVid = sec === 'videos';

  $('tabMediaLabel').textContent = isVid ? '🎬 Video' : '📸 Fotos';
  $('videoAspectBox').classList.toggle('hidden', !isVid);
  $('videoMediaBox').classList.toggle('hidden', !isVid);
  $('videoTransport').classList.toggle('hidden', !isVid);
  $('videoActionBar').classList.toggle('hidden', !isVid);
  $('imageMediaBox').classList.toggle('hidden', isVid);
  $('imageActionBar').classList.toggle('hidden', isVid);

  if (!isVid) {
    srcVideo.pause();
    $('renderResultBox').classList.add('hidden');
  } else if (state.videoAspect === '9:16' && Number($('splitRatio').value) < 52) {
    $('splitRatio').value = 55;
  }

  // Auto-suggest shorter tone when switching to Videos
  if (isVid && $('copyTone').value === 'debate' && !$('finalCopyInput').value.trim()) {
    $('copyTone').value = 'reels';
  }

  syncRangeLabels();
  scheduleDraw();
}

document.querySelectorAll('.nav-btn').forEach(btn => {
  btn.onclick = () => switchSection(btn.dataset.section);
});

document.querySelectorAll('.subtab-btn').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('.subtab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.subpane').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    $(btn.dataset.subtab).classList.add('active');
  };
});

document.querySelectorAll('.aspect-btn').forEach(btn => {
  btn.onclick = () => {
    state.videoAspect = btn.dataset.aspect;
    document.querySelectorAll('.aspect-btn').forEach(b => b.classList.toggle('active', b.dataset.aspect === state.videoAspect));
    $('splitRatio').value = state.videoAspect === '9:16' ? 55 : 50;
    syncRangeLabels();
    scheduleDraw();
  };
});

// ---------------- DRAWING ENGINE (DUAL-RES: FAST 50% PREVIEW / 100% HD EXPORT) ----------------
function drawCoverMedia(c, media, mediaW, mediaH, x, y, w, h, zoomPct, panXPct, panYPct, filterStr) {
  const mRatio = mediaW / mediaH;
  const bRatio = w / h;
  let drawW, drawH;
  if (mRatio > bRatio) {
    drawH = h * (zoomPct / 100);
    drawW = drawH * mRatio;
  } else {
    drawW = w * (zoomPct / 100);
    drawH = drawW / mRatio;
  }
  const availX = Math.max(0, (drawW - w) / 2);
  const availY = Math.max(0, (drawH - h) / 2);
  const ox = x + (w - drawW) / 2 + (panXPct / 100) * availX;
  const oy = y + (h - drawH) / 2 + (panYPct / 100) * availY;
  c.save();
  c.beginPath();
  c.rect(x, y, w, h);
  c.clip();
  if (filterStr && filterStr !== 'none') c.filter = filterStr;
  c.drawImage(media, ox, oy, drawW, drawH);
  if (filterStr && filterStr !== 'none') c.filter = 'none';
  c.restore();
}

function wrapSingleColorLines(c, text, maxWidth, fontStr) {
  c.font = fontStr;
  const paragraphs = text.split('\n');
  const allLines = [];
  for (const para of paragraphs) {
    const words = para.trim().split(/\s+/).filter(Boolean);
    if (!words.length) { allLines.push(''); continue; }
    let line = words[0];
    for (let i = 1; i < words.length; i++) {
      const test = line + ' ' + words[i];
      if (c.measureText(test).width > maxWidth) {
        allLines.push(line);
        line = words[i];
      } else {
        line = test;
      }
    }
    allLines.push(line);
  }
  return allLines;
}

function drawInlineDualText(c, leadText, bodyText, x, y, maxWidth, fontSize, align, leadColor, allCaps) {
  const lh = Math.round(fontSize * 1.28);
  const wLead = allCaps ? '900' : '700';
  const wBody = allCaps ? '900' : '600';
  const lt = allCaps ? leadText.toUpperCase() : leadText;
  const bt = allCaps ? bodyText.toUpperCase() : bodyText;

  const tokens = [];
  lt.trim().split(/\s+/).filter(Boolean).forEach(w => tokens.push({ word: w, isLead: true }));
  bt.trim().split(/\s+/).filter(Boolean).forEach(w => tokens.push({ word: w, isLead: false }));

  let lines = [], cur = [], curW = 0;
  for (const tok of tokens) {
    c.font = `${tok.isLead ? wLead : wBody} ${fontSize}px "Open Sans", "Segoe UI", Roboto, Arial, sans-serif`;
    const sp = cur.length ? c.measureText(' ').width : 0;
    const ww = c.measureText(tok.word).width;
    if (cur.length && curW + sp + ww > maxWidth) {
      lines.push({ items: cur, width: curW });
      cur = [tok]; curW = ww;
    } else {
      cur.push(tok); curW += sp + ww;
    }
  }
  if (cur.length) lines.push({ items: cur, width: curW });

  let cy = y;
  for (const ln of lines) {
    let cx = align === 'center' ? x + (maxWidth - ln.width) / 2 : x;
    ln.items.forEach((tok, idx) => {
      c.font = `${tok.isLead ? wLead : wBody} ${fontSize}px "Open Sans", "Segoe UI", Roboto, Arial, sans-serif`;
      if (idx > 0) cx += c.measureText(' ').width;
      c.fillStyle = tok.isLead ? leadColor : '#FFFFFF';
      c.fillText(tok.word, cx, cy);
      cx += c.measureText(tok.word).width;
    });
    cy += lh;
  }
  return cy;
}

function getTopZoneHeight() {
  const { H } = getLogicalDims();
  const splitPct = Number($('splitRatio').value);
  return Math.round((H * (splitPct / 100)) / 2) * 2;
}

function renderToCanvas(targetCanvas, c, opts = {}) {
  const forExport = !!opts.forExport;
  const transparentTop = !!opts.transparentTop;
  const scale = forExport ? 1.0 : PREVIEW_SCALE;

  const { W, H } = getLogicalDims();
  const targetW = Math.round(W * scale);
  const targetH = Math.round(H * scale);
  if (targetCanvas.width !== targetW || targetCanvas.height !== targetH) {
    targetCanvas.width = targetW;
    targetCanvas.height = targetH;
  }

  const TOP_H = getTopZoneHeight();
  const PANEL_Y = TOP_H;
  const PANEL_H = H - TOP_H;
  const panelColor = $('panelColor').value;
  const accentColor = $('accentColor').value;
  const isReels916 = state.section === 'videos' && state.videoAspect === '9:16';

  c.save();
  c.setTransform(scale, 0, 0, scale, 0, 0);
  c.clearRect(0, 0, W, H);

  // 1. TOP ZONE (Photo or Video)
  if (!transparentTop) {
    if (state.section === 'videos') {
      if (state.videoLoaded && srcVideo.videoWidth > 0) {
        drawCoverMedia(
          c, srcVideo, srcVideo.videoWidth, srcVideo.videoHeight,
          0, 0, W, TOP_H,
          Number($('vidZoom').value), Number($('vidPanX').value), Number($('vidPanY').value), 'none'
        );
      } else {
        const grad = c.createLinearGradient(0, 0, W, TOP_H);
        grad.addColorStop(0, '#1B2D5F'); grad.addColorStop(1, '#08122B');
        c.fillStyle = grad; c.fillRect(0, 0, W, TOP_H);
        c.fillStyle = 'rgba(255,255,255,0.4)';
        c.font = '800 34px "Segoe UI", Roboto, sans-serif';
        c.textAlign = 'center';
        c.fillText('🎬 Cargá un video (MP4 / MOV)', W / 2, TOP_H / 2 - 12);
        c.font = '500 22px "Segoe UI", Roboto, sans-serif';
        c.fillStyle = 'rgba(148,163,184,0.8)';
        c.fillText('Vista previa rápida en vivo dentro de tu plantilla', W / 2, TOP_H / 2 + 30);
        c.textAlign = 'left';
      }
    } else {
      // ONLY apply CSS filter when user actually modified it (huge mobile speedup!)
      const bVal = Number($('imgBright').value);
      const cVal = Number($('imgContrast').value);
      const sVal = Number($('imgSat').value);
      const imgFilter = (bVal === 100 && cVal === 100 && sVal === 100)
        ? 'none'
        : `brightness(${bVal}%) contrast(${cVal}%) saturate(${sVal}%)`;

      if ($('bgMode').value === 'split') {
        const half = W / 2;
        if (state.bg1) {
          drawCoverMedia(c, state.bg1, state.bg1.width, state.bg1.height, 0, 0, half, TOP_H, Number($('bg1Zoom').value), Number($('bg1X').value), Number($('bg1Y').value), imgFilter);
        } else {
          c.fillStyle = '#12224A'; c.fillRect(0, 0, half, TOP_H);
          c.fillStyle = 'rgba(255,255,255,0.34)'; c.font = '700 28px Roboto, sans-serif'; c.textAlign = 'center';
          c.fillText('Foto Izquierda', half / 2, TOP_H / 2); c.textAlign = 'left';
        }
        if (state.bg2) {
          drawCoverMedia(c, state.bg2, state.bg2.width, state.bg2.height, half, 0, half, TOP_H, Number($('bg2Zoom').value), Number($('bg2X').value), Number($('bg2Y').value), imgFilter);
        } else {
          c.fillStyle = '#0B1736'; c.fillRect(half, 0, half, TOP_H);
          c.fillStyle = 'rgba(255,255,255,0.34)'; c.font = '700 28px Roboto, sans-serif'; c.textAlign = 'center';
          c.fillText('Foto Derecha', half + half / 2, TOP_H / 2); c.textAlign = 'left';
        }
        c.fillStyle = '#FFFFFF';
        c.fillRect(half - 3, 0, 6, TOP_H);
      } else {
        if (state.bg1) {
          drawCoverMedia(c, state.bg1, state.bg1.width, state.bg1.height, 0, 0, W, TOP_H, Number($('bg1Zoom').value), Number($('bg1X').value), Number($('bg1Y').value), imgFilter);
        } else {
          const grad = c.createLinearGradient(0, 0, W, TOP_H);
          grad.addColorStop(0, '#162C5E'); grad.addColorStop(1, '#09142F');
          c.fillStyle = grad; c.fillRect(0, 0, W, TOP_H);
          c.fillStyle = 'rgba(255,255,255,0.34)';
          c.font = '700 32px "Segoe UI", Roboto, sans-serif';
          c.textAlign = 'center';
          c.fillText('📷 Cargá o pegá (Ctrl+V) tu foto principal', W / 2, TOP_H / 2 - 10);
          c.font = '500 22px "Segoe UI", Roboto, sans-serif';
          c.fillStyle = 'rgba(148,163,184,0.75)';
          c.fillText('Luego sumá círculos o PNGs encima en “Fotos”', W / 2, TOP_H / 2 + 32);
          c.textAlign = 'left';
        }
      }
    }
  }

  // 2. BOTTOM OPAQUE PANEL
  c.fillStyle = panelColor;
  c.fillRect(0, PANEL_Y, W, PANEL_H);

  // 3. GIANT TRANSLUCENT WATERMARK BEHIND TEXT
  if ($('bgWatermark').checked) {
    const wmImg = ($('logoStyle').value === 'custom' && state.customLogo) ? state.customLogo : imgNC;
    if (wmImg && wmImg.complete) {
      c.save();
      c.globalAlpha = Number($('wmOpacity').value) / 100;
      const wmW = 490;
      const wmH = wmW * (wmImg.height / wmImg.width);
      const bottomMargin = isReels916 ? 250 : 96;
      c.drawImage(wmImg, W - wmW - 22, PANEL_Y + PANEL_H - wmH - bottomMargin, wmW, wmH);
      c.restore();
    }
  }

  // 4. L-BORDER (TN) & 45-DEG CORNER TRIANGLE
  if ($('showLBorder').checked) {
    c.fillStyle = accentColor;
    c.fillRect(0, PANEL_Y, 9, PANEL_H);
    c.fillRect(0, H - 9, W, 9);
  }
  if ($('showTriangle').checked) {
    c.beginPath();
    c.moveTo(0, PANEL_Y);
    c.lineTo(54, PANEL_Y);
    c.lineTo(0, PANEL_Y + 54);
    c.closePath();
    c.fillStyle = accentColor;
    c.fill();
  }

  // 5. HEADLINE TEXT
  const layout = $('textLayout').value;
  const align = $('textAlign').value;
  const allCaps = $('allCaps').checked;
  const kickerRaw = $('kickerInput').value;
  const bodyRaw = $('bodyInput').value;
  const kickerCol = $('kickerColor').value;
  const kickerSz = Number($('kickerSize').value);
  const bodySz = Number($('bodySize').value);
  const offsetY = Number($('textOffsetY').value);
  const padX = isReels916 ? 82 : 72;
  const maxW = W - padX * 2 - (isReels916 ? 40 : 0);
  const reelsBottomSafe = isReels916 ? 235 : 0;

  c.textBaseline = 'alphabetic';
  let textBottomY = PANEL_Y + 260;

  if (layout === 'inline') {
    const startY = PANEL_Y + 114 + offsetY;
    textBottomY = drawInlineDualText(c, kickerRaw, bodyRaw, padX, startY, maxW, bodySz, align, kickerCol, allCaps);
  } else {
    const kickerText = allCaps ? kickerRaw.toUpperCase() : kickerRaw;
    const bodyText = allCaps ? bodyRaw.toUpperCase() : bodyRaw;
    const kFont = `${allCaps ? '900' : '600'} ${kickerSz}px "Open Sans", "Segoe UI", Roboto, Arial, sans-serif`;
    const bFont = `${allCaps ? '900' : '500'} ${bodySz}px "Open Sans", "Segoe UI", Roboto, Arial, sans-serif`;

    const kLines = kickerText.trim() ? wrapSingleColorLines(c, kickerText, maxW, kFont) : [];
    const bLines = bodyText.trim() ? wrapSingleColorLines(c, bodyText, maxW, bFont) : [];

    const kLH = Math.round(kickerSz * 1.2);
    const bLH = Math.round(bodySz * 1.25);
    const gap = kLines.length && bLines.length ? 34 : 0;
    const totalH = kLines.length * kLH + gap + bLines.length * bLH;
    const dividerReserve = ($('showDivider').checked ? 88 : 34) + reelsBottomSafe;
    const availH = Math.max(200, PANEL_H - dividerReserve);

    let curY = PANEL_Y + Math.max(76, (availH - totalH) / 2 + kickerSz * 0.78) + offsetY;
    c.textAlign = align === 'center' ? 'center' : 'left';
    const textX = align === 'center' ? W / 2 : padX;

    c.font = kFont;
    c.fillStyle = kickerCol;
    for (const ln of kLines) {
      c.fillText(ln, textX, curY);
      curY += kLH;
    }
    if (kLines.length && bLines.length) curY += gap;

    c.font = bFont;
    c.fillStyle = '#FFFFFF';
    for (const ln of bLines) {
      c.fillText(ln, textX, curY);
      curY += bLH;
    }
    c.textAlign = 'left';
    textBottomY = curY;
  }

  // 6. SUBTLE DUAL-TONE HORIZONTAL DIVIDER
  if ($('showDivider').checked) {
    const minBottom = isReels916 ? H - 255 : H - 96;
    const lineY = Math.min(Math.max(textBottomY + 42, minBottom - 36), minBottom);
    c.fillStyle = '#3F76BD';
    c.fillRect(58, lineY, 378, 3);
    c.fillStyle = '#1D2D53';
    c.fillRect(58 + 378, lineY, 175, 3);
  }

  // 7. FLOATING BRAND LOGO OVER TOP ZONE
  const logoStyle = $('logoStyle').value;
  let activeLogo = null;
  if (logoStyle === 'nc') activeLogo = imgNC;
  else if (logoStyle === 'dot_nc') activeLogo = imgDotNC;
  else if (logoStyle === 'custom') activeLogo = state.customLogo;

  if (activeLogo && activeLogo.complete) {
    const lw = Number($('logoScale').value);
    const lh = lw * (activeLogo.height / activeLogo.width);
    const pos = $('logoPos').value;
    const topSafe = isReels916 ? 88 : 28;
    let lx = 36, ly = topSafe;
    if (pos === 'tr') { lx = W - lw - 36; ly = topSafe; }
    else if (pos === 'bl') { lx = 36; ly = TOP_H - lh - 26; }
    c.save();
    if (forExport) {
      c.shadowColor = 'rgba(0,0,0,0.5)';
      c.shadowBlur = 14;
      c.shadowOffsetY = 4;
    }
    c.drawImage(activeLogo, lx, ly, lw, lh);
    c.restore();
  }

  // 8. OPTIONAL SUBTLE SATIRE PILL
  if ($('showSatirePill').checked) {
    const bw = 204, bh = 40;
    const bx = $('logoPos').value === 'tr' ? 36 : W - bw - 34;
    const by = isReels916 ? 94 : 32;
    c.save();
    c.fillStyle = 'rgba(3, 10, 28, 0.82)';
    c.strokeStyle = '#38BDF8';
    c.lineWidth = 2.5;
    c.beginPath();
    c.roundRect(bx, by, bw, bh, 20);
    c.fill();
    c.stroke();
    c.fillStyle = '#7DD3FC';
    c.font = '800 18px Roboto, Arial, sans-serif';
    c.textAlign = 'center';
    c.fillText('HUMOR · SÁTIRA', bx + bw / 2, by + 26);
    c.textAlign = 'left';
    c.restore();
  }

  // 9. DRAGGABLE OVERLAY LAYERS
  for (const ov of state.overlays) {
    if (!ov.img) continue;
    c.save();
    c.translate(ov.x, ov.y);
    c.rotate((ov.rot * Math.PI) / 180);

    if (ov.shape === 'circle') {
      const r = ov.size / 2;
      if (forExport) {
        c.save();
        c.shadowColor = 'rgba(0,0,0,0.6)';
        c.shadowBlur = 24;
        c.shadowOffsetY = 6;
        c.beginPath();
        c.arc(0, 0, r + ov.borderW, 0, Math.PI * 2);
        c.fillStyle = ov.borderW > 0 ? ov.borderColor : 'rgba(0,0,0,0.01)';
        c.fill();
        c.restore();
      } else if (ov.borderW > 0) {
        c.beginPath();
        c.arc(0, 0, r + ov.borderW, 0, Math.PI * 2);
        c.fillStyle = ov.borderColor;
        c.fill();
      }

      c.save();
      c.beginPath();
      c.arc(0, 0, r, 0, Math.PI * 2);
      c.clip();
      drawCoverMedia(c, ov.img, ov.img.width, ov.img.height, -r, -r, ov.size, ov.size, ov.zoom, ov.panX, ov.panY, 'none');
      c.restore();

      if (ov.borderW > 0) {
        c.beginPath();
        c.arc(0, 0, r + ov.borderW / 2, 0, Math.PI * 2);
        c.strokeStyle = ov.borderColor;
        c.lineWidth = ov.borderW;
        c.stroke();
      }
    } else if (ov.shape === 'rounded') {
      const w = ov.size;
      const h = ov.size * (ov.img.height / ov.img.width);
      if (ov.borderW > 0) {
        c.save();
        if (forExport) { c.shadowColor = 'rgba(0,0,0,0.58)'; c.shadowBlur = 22; c.shadowOffsetY = 6; }
        c.beginPath();
        c.roundRect(-w/2 - ov.borderW, -h/2 - ov.borderW, w + ov.borderW*2, h + ov.borderW*2, 24);
        c.fillStyle = ov.borderColor;
        c.fill();
        c.restore();
      }
      c.save();
      c.beginPath();
      c.roundRect(-w/2, -h/2, w, h, 20);
      c.clip();
      drawCoverMedia(c, ov.img, ov.img.width, ov.img.height, -w/2, -h/2, w, h, ov.zoom, ov.panX, ov.panY, 'none');
      c.restore();
    } else {
      const w = ov.size;
      const h = ov.size * (ov.img.height / ov.img.width);
      c.save();
      if (forExport) { c.shadowColor = 'rgba(0,0,0,0.45)'; c.shadowBlur = 16; }
      c.drawImage(ov.img, -w/2, -h/2, w, h);
      c.restore();
    }

    if (!forExport && ov.id === state.selectedId) {
      const bw = ov.size + ov.borderW * 2 + 12;
      const bh = (ov.shape === 'circle' ? ov.size : ov.size * (ov.img.height / ov.img.width)) + ov.borderW * 2 + 12;
      c.strokeStyle = '#38BDF8';
      c.lineWidth = 4;
      c.setLineDash([12, 8]);
      c.strokeRect(-bw/2, -bh/2, bw, bh);
      c.setLineDash([]);
    }
    c.restore();
  }

  // 10. REELS UI SAFE-ZONE GUIDE (Preview only, NEVER exported)
  if (!forExport && isReels916 && $('showReelsGuide').checked) {
    c.save();
    c.fillStyle = 'rgba(255, 46, 77, 0.14)';
    c.fillRect(0, H - 220, W, 220);
    c.fillRect(W - 115, H - 680, 115, 460);
    c.strokeStyle = 'rgba(255, 61, 54, 0.75)';
    c.lineWidth = 3;
    c.setLineDash([10, 8]);
    c.beginPath();
    c.moveTo(0, H - 220); c.lineTo(W, H - 220);
    c.stroke();
    c.setLineDash([]);
    c.fillStyle = 'rgba(255, 255, 255, 0.75)';
    c.font = '700 22px Roboto, sans-serif';
    c.fillText('Zona UI de Facebook Reels (no se exporta)', 28, H - 178);
    c.restore();
  }

  c.restore();
}

function drawPreview() {
  renderToCanvas(canvas, ctx, { forExport: false, transparentTop: false });
}

function renderExportCanvas(transparentTop = false) {
  renderToCanvas(exportCanvas, exportCtx, { forExport: true, transparentTop });
  return exportCanvas;
}

// ---------------- OVERLAY LAYER CRUD ----------------
function addOverlay(img, name, shape = 'circle') {
  const { W } = getLogicalDims();
  const TOP_H = getTopZoneHeight();
  const idx = state.overlays.length;
  const spots = [
    { x: W - 185, y: 185 },
    { x: 175, y: TOP_H - 165 },
    { x: W - 185, y: TOP_H - 165 },
  ];
  const pos = spots[idx % spots.length];
  const ov = {
    id: nextLayerId++,
    name: name || `Capa ${nextLayerId - 1}`,
    img,
    x: pos.x,
    y: pos.y,
    size: shape === 'circle' ? 280 : 320,
    shape,
    borderColor: '#FFFFFF',
    borderW: shape === 'free' ? 0 : 7,
    zoom: 105,
    panX: 0,
    panY: 0,
    rot: 0,
  };
  state.overlays.push(ov);
  selectLayer(ov.id);
  renderLayerList();
  scheduleDraw();
  toast('Capa agregada');
}

function getSelectedLayer() {
  return state.overlays.find(o => o.id === state.selectedId) || null;
}

function selectLayer(id) {
  state.selectedId = id;
  const ov = getSelectedLayer();
  if (!ov) {
    $('overlayEditor').classList.add('hidden');
  } else {
    $('overlayEditor').classList.remove('hidden');
    $('selLayerTitle').textContent = `Editando: ${ov.name}`;
    $('ovShape').value = ov.shape;
    $('ovBorderColor').value = ov.borderColor;
    $('ovBorderW').value = ov.borderW;
    $('ovSize').value = ov.size;
    $('ovSizeVal').textContent = ov.size;
    $('ovZoom').value = ov.zoom;
    $('ovZoomVal').textContent = ov.zoom + '%';
    $('ovPanX').value = ov.panX;
    $('ovPanY').value = ov.panY;
    $('ovRot').value = ov.rot;
    $('ovRotVal').textContent = ov.rot + '°';
  }
  renderLayerList();
  scheduleDraw();
}

function renderLayerList() {
  const list = $('layerList');
  if (!state.overlays.length) {
    list.innerHTML = `<div style="font-size:11.5px; color:#64748B; text-align:center; padding:5px 0;">Sin capas encima todavía. Tocá <strong>+ Círculo</strong> o pegá con <strong>Ctrl+V</strong>.</div>`;
    return;
  }
  list.innerHTML = '';
  [...state.overlays].reverse().forEach(ov => {
    const item = document.createElement('div');
    item.className = 'layer-item' + (ov.id === state.selectedId ? ' selected' : '');
    const lbl = ov.shape === 'circle' ? 'Círculo' : ov.shape === 'rounded' ? 'Cuadrado' : 'PNG Libre';
    item.innerHTML = `
      <img class="layer-thumb ${ov.shape === 'circle' ? '' : 'sq'}" src="${ov.img.src}">
      <div class="layer-meta"><strong>${ov.name}</strong><span>${lbl} · ${ov.size}px</span></div>
      <span style="font-size:11px; color:#7DD3FC;">Editar</span>
    `;
    item.onclick = () => selectLayer(ov.id);
    list.appendChild(item);
  });
}

// ---------------- COPY / DESCRIPTION REWRITER ----------------
function updateCopyWordCount() {
  const txt = $('finalCopyInput').value.trim();
  const words = txt ? txt.split(/\s+/).length : 0;
  $('copyWordCount').textContent = `${words} ${words === 1 ? 'palabra' : 'palabras'}`;
}

async function runGenerateCopy(nextVariant = false) {
  const ref = $('refCopyInput').value.trim();
  const useHeadline = $('copyUseHeadline').checked;
  const headline = `${$('kickerInput').value.trim()} ${$('bodyInput').value.trim()}`.trim();

  if (!ref && !useHeadline) {
    toast('Pegá una descripción de referencia (o marcá “Usar titular de mi placa”)');
    return;
  }
  if (nextVariant) state.copySeed += 1;
  else state.copySeed = Math.floor(Math.random() * 100000);

  const btn = $('btnGenerateCopy');
  const prevTxt = btn.textContent;
  btn.disabled = true;
  btn.textContent = '⏳ Creando descripción similar…';
  try {
    const res = await fetch('/api/rewrite-caption', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        reference: ref,
        tone: $('copyTone').value,
        headline: useHeadline ? headline : '',
        include_satire: $('copyAddSatire').checked,
        seed: state.copySeed,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'No se pudo generar la descripción');
    $('finalCopyInput').value = data.caption || '';
    $('copyEngineBadge').textContent = data.engine === 'gemini' ? '✨ IA Gemini' : '⚡ Motor Local';
    updateCopyWordCount();
    toast('✅ Descripción similar lista');
  } catch (err) {
    toast('❌ ' + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = prevTxt;
  }
}

$('btnGenerateCopy').onclick = () => runGenerateCopy(false);
$('btnRegenerateCopy').onclick = () => runGenerateCopy(true);
$('finalCopyInput').addEventListener('input', updateCopyWordCount);

$('btnPasteRefCopy').onclick = async () => {
  try {
    if (navigator.clipboard && navigator.clipboard.readText) {
      const txt = await navigator.clipboard.readText();
      if (txt) {
        $('refCopyInput').value = txt;
        toast('Descripción pegada');
        return;
      }
    }
  } catch {}
  $('refCopyInput').focus();
  toast('Mantené presionado en el cuadro y tocá Pegar');
};

$('btnClearRefCopy').onclick = () => {
  $('refCopyInput').value = '';
  $('refCopyInput').focus();
};

$('btnCopyFinal').onclick = async () => {
  const txt = $('finalCopyInput').value.trim();
  if (!txt) return toast('Primero generá o escribí una descripción');
  const ok = await copyTextSafe(txt);
  toast(ok ? '📋 Descripción copiada al portapapeles' : 'Seleccioná el texto para copiar');
};

// ---------------- VIDEO PLAYBACK & PREVIEW LOOP ----------------
function loadVideoFile(file) {
  state.videoFile = file;
  state.videoLoaded = false;
  $('renderResultBox').classList.add('hidden');
  const url = URL.createObjectURL(file);
  srcVideo.src = url;
  srcVideo.load();
  srcVideo.onloadedmetadata = () => {
    state.videoLoaded = true;
    state.videoDuration = srcVideo.duration || 0;
    $('vidDurationBadge').textContent = `${state.videoDuration.toFixed(1)} s · ${srcVideo.videoWidth}×${srcVideo.videoHeight}`;
    $('vidStart').value = 0;
    $('vidEnd').value = Math.min(state.videoDuration, 15).toFixed(1);
    $('vidScrub').max = state.videoDuration || 10;
    $('vidScrub').value = 0;
    srcVideo.currentTime = 0.05;
    toast('Video cargado');
  };
  srcVideo.onseeked = () => scheduleDraw();
}

function videoLoop() {
  if (srcVideo.paused || srcVideo.ended || state.section !== 'videos') {
    cancelAnimationFrame(state.rafId);
    state.rafId = null;
    $('btnPlayPause').textContent = '▶ Reproducir';
    return;
  }
  const start = Math.max(0, Number($('vidStart').value) || 0);
  const end = Number($('vidEnd').value) || state.videoDuration;
  if (end > start && srcVideo.currentTime >= end) {
    srcVideo.currentTime = start;
  }
  $('vidScrub').value = srcVideo.currentTime;
  $('vidTimeText').textContent = `${srcVideo.currentTime.toFixed(1)}s / ${state.videoDuration.toFixed(1)}s`;
  drawPreview();
  state.rafId = requestAnimationFrame(videoLoop);
}

$('btnPlayPause').onclick = () => {
  if (!state.videoLoaded) return toast('Primero cargá un video');
  if (srcVideo.paused) {
    const start = Math.max(0, Number($('vidStart').value) || 0);
    const end = Number($('vidEnd').value) || state.videoDuration;
    if (srcVideo.currentTime < start || srcVideo.currentTime >= end) {
      srcVideo.currentTime = start;
    }
    srcVideo.muted = $('vidMute').checked;
    srcVideo.volume = Math.min(1, Number($('vidVolume').value) / 100);
    srcVideo.play();
    $('btnPlayPause').textContent = '⏸ Pausar';
    videoLoop();
  } else {
    srcVideo.pause();
    $('btnPlayPause').textContent = '▶ Reproducir';
  }
};

$('vidScrub').addEventListener('input', () => {
  if (!state.videoLoaded) return;
  srcVideo.currentTime = Number($('vidScrub').value);
  $('vidTimeText').textContent = `${srcVideo.currentTime.toFixed(1)}s / ${state.videoDuration.toFixed(1)}s`;
  scheduleDraw();
});

document.querySelectorAll('[data-trim]').forEach(btn => {
  btn.onclick = () => {
    if (!state.videoLoaded) return toast('Cargá un video primero');
    const val = btn.dataset.trim;
    const start = Math.max(0, Number($('vidStart').value) || 0);
    if (val === 'all') {
      $('vidStart').value = 0;
      $('vidEnd').value = state.videoDuration.toFixed(1);
    } else {
      $('vidEnd').value = Math.min(state.videoDuration, start + Number(val)).toFixed(1);
    }
    toast(`Recorte: ${$('vidStart').value}s → ${$('vidEnd').value}s`);
  };
});

// ---------------- POINTER DRAG (MOBILE-FRIENDLY SCROLL FIRST!) ----------------
$('btnTouchDragMode').onclick = () => {
  state.touchDragMode = !state.touchDragMode;
  canvas.classList.toggle('touch-drag-mode', state.touchDragMode);
  $('btnTouchDragMode').classList.toggle('btn-active-toggle', state.touchDragMode);
  $('btnTouchDragMode').textContent = state.touchDragMode ? '✋ Mover: ON' : '✋ Mover: OFF';
  toast(state.touchDragMode ? 'Modo Mover activado (arrastrá capas/fondo)' : 'Scroll libre activado en celular');
};

function getLogicalCoords(e) {
  const { W, H } = getLogicalDims();
  const rect = canvas.getBoundingClientRect();
  return { x: (e.clientX - rect.left) * (W / rect.width), y: (e.clientY - rect.top) * (H / rect.height) };
}

function hitTestOverlay(px, py) {
  for (let i = state.overlays.length - 1; i >= 0; i--) {
    const ov = state.overlays[i];
    const r = ov.size / 2 + ov.borderW + 12;
    if (ov.shape === 'circle') {
      if (Math.hypot(px - ov.x, py - ov.y) <= r) return ov;
    } else {
      const hh = (ov.size * (ov.img.height / ov.img.width)) / 2 + ov.borderW + 12;
      if (Math.abs(px - ov.x) <= r && Math.abs(py - ov.y) <= hh) return ov;
    }
  }
  return null;
}

canvas.addEventListener('pointerdown', (e) => {
  const isTouch = e.pointerType === 'touch';
  // On mobile touch, allow normal vertical page scrolling unless "✋ Mover: ON" is active!
  if (isTouch && !state.touchDragMode) {
    const pt = getLogicalCoords(e);
    const hit = hitTestOverlay(pt.x, pt.y);
    if (hit) selectLayer(hit.id);
    return;
  }

  const pt = getLogicalCoords(e);
  const hit = hitTestOverlay(pt.x, pt.y);
  if (hit) {
    selectLayer(hit.id);
    state.dragging = { type: 'overlay', id: hit.id, startX: pt.x, startY: pt.y, origX: hit.x, origY: hit.y };
    canvas.setPointerCapture(e.pointerId);
  } else {
    if (state.selectedId !== null) selectLayer(null);
    if (pt.y <= getTopZoneHeight()) {
      if (state.section === 'videos' && state.videoLoaded) {
        state.dragging = { type: 'vid', startX: pt.x, startY: pt.y, origX: Number($('vidPanX').value), origY: Number($('vidPanY').value) };
        canvas.setPointerCapture(e.pointerId);
      } else if (state.section === 'images' && state.bg1) {
        state.dragging = { type: 'bg1', startX: pt.x, startY: pt.y, origX: Number($('bg1X').value), origY: Number($('bg1Y').value) };
        canvas.setPointerCapture(e.pointerId);
      }
    }
  }
});

canvas.addEventListener('pointermove', (e) => {
  if (!state.dragging) return;
  const pt = getLogicalCoords(e);
  const dx = pt.x - state.dragging.startX;
  const dy = pt.y - state.dragging.startY;
  if (state.dragging.type === 'overlay') {
    const ov = state.overlays.find(o => o.id === state.dragging.id);
    if (ov) { ov.x = Math.round(state.dragging.origX + dx); ov.y = Math.round(state.dragging.origY + dy); scheduleDraw(); }
  } else if (state.dragging.type === 'bg1') {
    $('bg1X').value = Math.max(-100, Math.min(100, Math.round(state.dragging.origX + dx * 0.3)));
    $('bg1Y').value = Math.max(-100, Math.min(100, Math.round(state.dragging.origY + dy * 0.3)));
    scheduleDraw();
  } else if (state.dragging.type === 'vid') {
    $('vidPanX').value = Math.max(-100, Math.min(100, Math.round(state.dragging.origX + dx * 0.3)));
    $('vidPanY').value = Math.max(-100, Math.min(100, Math.round(state.dragging.origY + dy * 0.3)));
    scheduleDraw();
  }
});
canvas.addEventListener('pointerup', () => { state.dragging = null; });
canvas.addEventListener('pointercancel', () => { state.dragging = null; });

// ---------------- EXPORTS (FULL-HD 1080x1350 / 1080x1920) ----------------
$('btnDownloadImg').onclick = () => {
  const hd = renderExportCanvas(false);
  const a = document.createElement('a');
  a.download = `placa_nc_${Date.now().toString().slice(-5)}.png`;
  a.href = hd.toDataURL('image/png');
  a.click();
  toast('PNG 1080 × 1350 descargado');
};

$('btnSaveImgGallery').onclick = async () => {
  $('btnSaveImgGallery').disabled = true;
  try {
    const hd = renderExportCanvas(false);
    const blob = await new Promise(res => hd.toBlob(res, 'image/png'));
    const fd = new FormData();
    fd.append('image', blob, 'placa.png');
    fd.append('title', $('kickerInput').value || $('bodyInput').value.slice(0, 40) || 'Placa NC');
    fd.append('caption', $('finalCopyInput').value.trim());
    fd.append('aspect', '4:5');
    const res = await fetch('/api/save-image', { method: 'POST', body: fd });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Error al guardar');
    await refreshGallery();
    toast('✅ Imagen y descripción guardadas en Galería');
  } catch (err) {
    toast('❌ ' + err.message);
  } finally {
    $('btnSaveImgGallery').disabled = false;
  }
};

$('btnRenderVideo').onclick = async () => {
  if (!state.videoFile) return toast('Primero seleccioná un video (MP4/MOV)');
  srcVideo.pause();
  const btn = $('btnRenderVideo');
  btn.disabled = true;
  btn.textContent = '⏳ Renderizando MP4 con FFmpeg…';
  $('renderResultBox').classList.add('hidden');

  try {
    const hdOverlay = renderExportCanvas(true);
    const overlayBlob = await new Promise(res => hdOverlay.toBlob(res, 'image/png'));
    const { W, H } = getLogicalDims();

    const fd = new FormData();
    fd.append('video', state.videoFile);
    fd.append('overlay', overlayBlob, 'overlay.png');
    fd.append('title', $('kickerInput').value || $('bodyInput').value.slice(0, 40) || 'Video NC');
    fd.append('caption', $('finalCopyInput').value.trim());
    fd.append('aspect', state.videoAspect);
    fd.append('width', String(W));
    fd.append('height', String(H));
    fd.append('video_h', String(getTopZoneHeight()));
    fd.append('start_sec', String(Number($('vidStart').value) || 0));
    fd.append('end_sec', String(Number($('vidEnd').value) || state.videoDuration || 0));
    fd.append('zoom', String($('vidZoom').value));
    fd.append('pan_x', String($('vidPanX').value));
    fd.append('pan_y', String($('vidPanY').value));
    fd.append('volume', String($('vidVolume').value));
    fd.append('mute', $('vidMute').checked ? 'true' : 'false');

    const res = await fetch('/api/render-video', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'Error al renderizar video');

    const it = data.item;
    const mb = (it.size_bytes / (1024 * 1024)).toFixed(2);
    $('renderResultMeta').textContent = `${it.aspect} · ${it.duration}s · ${mb} MB · Renderizado en ${it.render_seconds}s`;
    $('renderDownloadLink').href = `/api/files/${encodeURIComponent(it.filename)}?download=1`;
    $('renderDownloadLink').download = it.filename;
    $('renderResultBox').classList.remove('hidden');
    await refreshGallery();
    toast(`✅ Video listo en ${it.render_seconds}s`);
  } catch (err) {
    toast('❌ ' + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '🎬 Renderizar Video MP4 en el Servidor';
  }
};

$('btnGoGalleryAfterRender').onclick = () => switchSection('gallery');

// ---------------- GALLERY ----------------
function fmtBytes(b) {
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(0)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

async function refreshGallery() {
  try {
    const res = await fetch('/api/gallery');
    if (!res.ok) return;
    const data = await res.json();
    state.galleryItems = data.items || [];
    $('galleryBadge').textContent = String(state.galleryItems.length);
    $('galleryStats').textContent = `${state.galleryItems.length} archivos guardados · Espacio usado: ${fmtBytes(data.total_bytes || 0)}`;
    if (state.section === 'gallery') renderGallery();
  } catch {}
}

function renderGallery() {
  const grid = $('galleryGrid');
  const filtered = state.galleryItems.filter(it => state.galleryFilter === 'all' || it.type === state.galleryFilter);
  if (!filtered.length) {
    grid.innerHTML = `<div style="grid-column:1/-1; text-align:center; padding:40px 16px; color:#64748B; background:#0B1530; border:1px dashed #1C3163; border-radius:12px;">Todavía no hay archivos en esta vista. Guardá una imagen o renderizá tu primer video MP4.</div>`;
    return;
  }
  grid.innerHTML = '';
  for (const it of filtered) {
    const card = document.createElement('div');
    card.className = 'gal-card';
    const fileUrl = `/api/files/${encodeURIComponent(it.filename)}`;
    const dlUrl = `${fileUrl}?download=1`;
    const thumbUrl = it.thumb ? `/api/files/${encodeURIComponent(it.thumb)}` : fileUrl;
    const badgeCls = it.type === 'video' ? 'vid' : 'img';
    const badgeTxt = it.type === 'video' ? `MP4 ${it.aspect} · ${it.duration || ''}s` : `PNG ${it.aspect}`;
    const dt = new Date(it.created_at).toLocaleString('es-AR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
    const hasCap = !!(it.caption && it.caption.trim());

    card.innerHTML = `
      <div class="gal-thumb-wrap">
        <img src="${thumbUrl}" loading="lazy" alt="${it.title}">
        <span class="gal-badge ${badgeCls}">${badgeTxt}</span>
      </div>
      <div class="gal-body">
        <div class="gal-title" title="${it.title}">${it.title}</div>
        <div class="gal-meta">${fmtBytes(it.size_bytes)} · ${dt}</div>
        ${hasCap ? `<div class="gal-caption-preview"><span>${it.caption.replace(/\s+/g, ' ').replace(/</g, '&lt;')}</span></div>` : ''}
        <div class="gal-actions">
          <a class="btn btn-primary btn-sm" style="flex:1;" href="${dlUrl}" download="${it.filename}">⬇ Bajar</a>
          ${hasCap ? `<button class="btn btn-green btn-sm btn-copy-gal" type="button" title="Copiar descripción">📋 Copy</button>` : ''}
          <button class="btn btn-danger btn-sm btn-del-gal" type="button">🗑</button>
        </div>
      </div>
    `;
    card.querySelector('.gal-thumb-wrap').onclick = () => openPreviewModal(it, fileUrl, dlUrl);
    const copyBtn = card.querySelector('.btn-copy-gal');
    if (copyBtn) {
      copyBtn.onclick = async () => {
        const ok = await copyTextSafe(it.caption);
        toast(ok ? '📋 Descripción copiada' : 'No se pudo copiar');
      };
    }
    card.querySelector('.btn-del-gal').onclick = async () => {
      if (!confirm('¿Eliminar este archivo del servidor?')) return;
      await fetch(`/api/gallery/${encodeURIComponent(it.id)}`, { method: 'DELETE' });
      await refreshGallery();
      toast('Archivo eliminado');
    };
    grid.appendChild(card);
  }
}

function openPreviewModal(it, fileUrl, dlUrl) {
  $('modalTitle').textContent = it.title;
  $('modalDownload').href = dlUrl;
  $('modalDownload').download = it.filename;
  const mediaHtml = it.type === 'video'
    ? `<video class="modal-media" src="${fileUrl}" controls autoplay playsinline></video>`
    : `<img class="modal-media" src="${fileUrl}" alt="${it.title}">`;
  const capHtml = it.caption
    ? `<div style="margin-top:8px; background:#060E22; border:1px solid #1C3163; border-radius:8px; padding:8px 10px; font-size:12px; white-space:pre-wrap; max-height:140px; overflow-y:auto;">${it.caption.replace(/</g, '&lt;')}</div>`
    : '';
  $('modalBody').innerHTML = mediaHtml + capHtml;
  $('previewModal').classList.remove('hidden');
}

$('btnCloseModal').onclick = () => {
  $('modalBody').innerHTML = '';
  $('previewModal').classList.add('hidden');
};
$('previewModal').onclick = (e) => { if (e.target === $('previewModal')) $('btnCloseModal').click(); };

document.querySelectorAll('.gal-filter').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('.gal-filter').forEach(b => b.classList.remove('btn-primary'));
    btn.classList.add('btn-primary');
    state.galleryFilter = btn.dataset.filter;
    renderGallery();
  };
});
$('btnRefreshGallery').onclick = () => refreshGallery();

// ---------------- PRESETS & INPUT WIRING ----------------
function applyPreset(name) {
  document.querySelectorAll('.preset-btn').forEach(b => b.classList.toggle('active', b.dataset.preset === name));
  const isReels916 = state.section === 'videos' && state.videoAspect === '9:16';
  if (name === 'jn') {
    $('splitRatio').value = isReels916 ? 55 : 48;
    $('textLayout').value = 'stacked';
    $('textAlign').value = 'center';
    $('allCaps').checked = false;
    $('kickerColor').value = '#1E88FF';
    $('kickerSize').value = 56;
    $('bodySize').value = 52;
    $('textOffsetY').value = 0;
    $('panelColor').value = '#030A1C';
    $('accentColor').value = '#148BFF';
    $('showTriangle').checked = true;
    $('showLBorder').checked = false;
    $('showDivider').checked = true;
    $('bgWatermark').checked = true;
    $('wmOpacity').value = 22;
    $('logoStyle').value = 'nc';
    $('logoPos').value = 'tl';
    $('logoScale').value = 180;
  } else if (name === 'tn') {
    $('splitRatio').value = isReels916 ? 57 : 58;
    $('textLayout').value = 'inline';
    $('textAlign').value = 'left';
    $('allCaps').checked = false;
    $('kickerColor').value = '#3D7EFF';
    $('kickerSize').value = 47;
    $('bodySize').value = 47;
    $('textOffsetY').value = 0;
    $('panelColor').value = '#05112E';
    $('accentColor').value = '#148BFF';
    $('showTriangle').checked = true;
    $('showLBorder').checked = true;
    $('showDivider').checked = true;
    $('bgWatermark').checked = false;
    $('logoStyle').value = 'nc';
    $('logoPos').value = 'tl';
    $('logoScale').value = 115;
  } else if (name === 'debate') {
    $('splitRatio').value = isReels916 ? 55 : 54;
    $('textLayout').value = 'stacked';
    $('textAlign').value = 'center';
    $('allCaps').checked = true;
    $('kickerColor').value = '#FF2E4D';
    $('kickerSize').value = 52;
    $('bodySize').value = 52;
    $('textOffsetY').value = 0;
    $('panelColor').value = '#040812';
    $('accentColor').value = '#FF2E4D';
    $('showTriangle').checked = false;
    $('showLBorder').checked = false;
    $('showDivider').checked = false;
    $('bgWatermark').checked = true;
    $('wmOpacity').value = 15;
    $('logoStyle').value = 'dot_nc';
    $('logoPos').value = 'tl';
    $('logoScale').value = 170;
  }
  syncRangeLabels();
  scheduleDraw();
}

function syncRangeLabels() {
  $('bg1ZoomVal').textContent = $('bg1Zoom').value + '%';
  $('bg2ZoomVal').textContent = $('bg2Zoom').value + '%';
  $('imgBrightVal').textContent = $('imgBright').value + '%';
  $('imgContrastVal').textContent = $('imgContrast').value + '%';
  $('imgSatVal').textContent = $('imgSat').value + '%';
  $('vidZoomVal').textContent = $('vidZoom').value + '%';
  $('vidVolumeVal').textContent = $('vidVolume').value + '%';
  $('kickerSizeVal').textContent = $('kickerSize').value + 'px';
  $('bodySizeVal').textContent = $('bodySize').value + 'px';
  $('textOffsetYVal').textContent = $('textOffsetY').value + 'px';
  $('logoScaleVal').textContent = $('logoScale').value + 'px';
  $('wmOpacityVal').textContent = $('wmOpacity').value + '%';
  $('splitRatioVal').textContent = $('splitRatio').value + '%';
}

function loadImgFile(file, cb) {
  const r = new FileReader();
  r.onload = (ev) => {
    const img = new Image();
    img.onload = () => cb(img, file.name);
    img.src = ev.target.result;
  };
  r.readAsDataURL(file);
}

$('dropBase1').onclick = () => $('inputBase1').click();
$('dropBase1').ondragover = (e) => { e.preventDefault(); $('dropBase1').classList.add('drag'); };
$('dropBase1').ondragleave = () => $('dropBase1').classList.remove('drag');
$('dropBase1').ondrop = (e) => {
  e.preventDefault(); $('dropBase1').classList.remove('drag');
  if (e.dataTransfer.files[0]) loadImgFile(e.dataTransfer.files[0], (img) => { state.bg1 = img; scheduleDraw(); toast('Foto principal cargada'); });
};
$('inputBase1').onchange = (e) => { if (e.target.files[0]) loadImgFile(e.target.files[0], (img) => { state.bg1 = img; scheduleDraw(); }); };
$('btnPickSplitL').onclick = () => $('inputBase1').click();
$('btnPickSplitR').onclick = () => $('inputBase2').click();
$('inputBase2').onchange = (e) => { if (e.target.files[0]) loadImgFile(e.target.files[0], (img) => { state.bg2 = img; scheduleDraw(); }); };
$('bgMode').onchange = () => {
  $('bgSplitControls').classList.toggle('hidden', $('bgMode').value !== 'split');
  scheduleDraw();
};

$('dropVideo').onclick = () => $('inputVideo').click();
$('dropVideo').ondragover = (e) => { e.preventDefault(); $('dropVideo').classList.add('drag'); };
$('dropVideo').ondragleave = () => $('dropVideo').classList.remove('drag');
$('dropVideo').ondrop = (e) => {
  e.preventDefault(); $('dropVideo').classList.remove('drag');
  if (e.dataTransfer.files[0]) loadVideoFile(e.dataTransfer.files[0]);
};
$('inputVideo').onchange = (e) => { if (e.target.files[0]) loadVideoFile(e.target.files[0]); };

window.addEventListener('paste', (e) => {
  // Ignore paste when user is typing inside an input/textarea (e.g. pasting a description!)
  const tag = (document.activeElement?.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || state.section === 'gallery') return;
  const items = e.clipboardData?.items || [];
  for (const it of items) {
    if (it.type.startsWith('image/')) {
      const file = it.getAsFile();
      loadImgFile(file, (img) => {
        if (state.section === 'images' && !state.bg1) {
          state.bg1 = img; scheduleDraw(); toast('Foto principal pegada');
        } else {
          addOverlay(img, 'Pegada (Ctrl+V)', 'circle');
        }
      });
      break;
    }
  }
});

$('btnAddCircle').onclick = () => { state.pendingOverlayShape = 'circle'; $('inputOverlay').click(); };
$('btnAddFree').onclick = () => { state.pendingOverlayShape = 'free'; $('inputOverlay').click(); };
$('inputOverlay').onchange = (e) => {
  if (e.target.files[0]) {
    loadImgFile(e.target.files[0], (img, fname) => {
      addOverlay(img, fname.replace(/\.[^.]+$/, '').slice(0, 18), state.pendingOverlayShape);
      e.target.value = '';
    });
  }
};

['ovShape','ovBorderColor','ovBorderW','ovSize','ovZoom','ovPanX','ovPanY','ovRot'].forEach(id => {
  $(id).addEventListener('input', () => {
    const ov = getSelectedLayer();
    if (!ov) return;
    ov.shape = $('ovShape').value;
    ov.borderColor = $('ovBorderColor').value;
    ov.borderW = Number($('ovBorderW').value);
    ov.size = Number($('ovSize').value);
    ov.zoom = Number($('ovZoom').value);
    ov.panX = Number($('ovPanX').value);
    ov.panY = Number($('ovPanY').value);
    ov.rot = Number($('ovRot').value);
    $('ovSizeVal').textContent = ov.size;
    $('ovZoomVal').textContent = ov.zoom + '%';
    $('ovRotVal').textContent = ov.rot + '°';
    renderLayerList();
    scheduleDraw();
  });
});

document.querySelectorAll('[data-pos]').forEach(btn => {
  btn.onclick = () => {
    const ov = getSelectedLayer();
    if (!ov) return;
    const { W } = getLogicalDims();
    const TOP_H = getTopZoneHeight();
    const pad = ov.size / 2 + 34;
    if (btn.dataset.pos === 'tr') { ov.x = W - pad; ov.y = pad + (state.section === 'videos' && state.videoAspect === '9:16' ? 60 : 0); }
    if (btn.dataset.pos === 'bl') { ov.x = pad; ov.y = TOP_H - pad + 18; }
    if (btn.dataset.pos === 'br') { ov.x = W - pad; ov.y = TOP_H - pad + 18; }
    scheduleDraw();
  };
});

$('btnLayerUp').onclick = () => {
  const i = state.overlays.findIndex(o => o.id === state.selectedId);
  if (i >= 0 && i < state.overlays.length - 1) {
    [state.overlays[i], state.overlays[i + 1]] = [state.overlays[i + 1], state.overlays[i]];
    renderLayerList(); scheduleDraw();
  }
};
$('btnLayerDown').onclick = () => {
  const i = state.overlays.findIndex(o => o.id === state.selectedId);
  if (i > 0) {
    [state.overlays[i], state.overlays[i - 1]] = [state.overlays[i - 1], state.overlays[i]];
    renderLayerList(); scheduleDraw();
  }
};
$('btnLayerDel').onclick = () => {
  state.overlays = state.overlays.filter(o => o.id !== state.selectedId);
  selectLayer(null);
  toast('Capa eliminada');
};
$('btnDeselect').onclick = () => selectLayer(null);

document.querySelectorAll('.preset-btn').forEach(b => { b.onclick = () => applyPreset(b.dataset.preset); });
document.querySelectorAll('[data-kcol]').forEach(b => { b.onclick = () => { $('kickerColor').value = b.dataset.kcol; scheduleDraw(); }; });

$('logoStyle').onchange = () => {
  $('customLogoWrap').classList.toggle('hidden', $('logoStyle').value !== 'custom');
  scheduleDraw();
};
$('btnPickCustomLogo').onclick = () => $('inputCustomLogo').click();
$('inputCustomLogo').onchange = (e) => {
  if (e.target.files[0]) loadImgFile(e.target.files[0], (img) => { state.customLogo = img; scheduleDraw(); toast('Logo cargado'); });
};

[
  'bg1Zoom','bg1X','bg1Y','bg2Zoom','bg2X','bg2Y','imgBright','imgContrast','imgSat',
  'vidZoom','vidPanX','vidPanY','vidVolume','vidMute','showReelsGuide',
  'textLayout','kickerInput','bodyInput','textAlign','kickerColor',
  'kickerSize','bodySize','textOffsetY','allCaps',
  'logoPos','logoScale','bgWatermark','wmOpacity',
  'splitRatio','showTriangle','showLBorder','showDivider','showSatirePill',
  'panelColor','accentColor'
].forEach(id => {
  $(id).addEventListener('input', () => {
    syncRangeLabels();
    if (id === 'vidMute') srcVideo.muted = $('vidMute').checked;
    if (id === 'vidVolume') srcVideo.volume = Math.min(1, Number($('vidVolume').value) / 100);
    scheduleDraw();
  });
  $(id).addEventListener('change', () => { syncRangeLabels(); scheduleDraw(); });
});

// Boot
applyPreset('jn');
renderLayerList();
updateCopyWordCount();
checkAuth();
