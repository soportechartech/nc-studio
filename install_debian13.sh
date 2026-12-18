#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_USER="${SUDO_USER:-$USER}"
SERVICE_NAME="nc-studio"

echo "=================================================="
echo "  Instalador Automático de NC Studio (Debian 13)"
echo "=================================================="
echo "Carpeta del proyecto: $APP_DIR"
echo "Usuario del servicio: $APP_USER"
echo ""

echo "[1/5] Instalando paquetes del sistema (Python 3, venv, FFmpeg, curl)..."
sudo apt-get update -qq
sudo apt-get install -y ffmpeg python3 python3-venv python3-pip curl

echo "[2/5] Creando entorno virtual Python (.venv) e instalando dependencias..."
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip -q
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

echo "[3/5] Configurando credenciales (.env)..."
if [ ! -f "$APP_DIR/.env" ]; then
  read -r -p "Usuario del panel [admin]: " INPUT_USER
  NC_USER="${INPUT_USER:-admin}"

  read -r -s -p "Contraseña del panel [notichamuyo2026]: " INPUT_PASS
  echo ""
  NC_PASS="${INPUT_PASS:-notichamuyo2026}"

  read -r -p "Puerto del panel [8085]: " INPUT_PORT
  NC_PORT="${INPUT_PORT:-8085}"

  NC_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  CPU_CORES="$(nproc 2>/dev/null || echo 2)"
  FF_THREADS=$(( CPU_CORES > 2 ? 2 : CPU_CORES ))

  cat > "$APP_DIR/.env" <<EOF
NC_USER=$NC_USER
NC_PASS=$NC_PASS
NC_SECRET=$NC_SECRET
NC_HOST=0.0.0.0
NC_PORT=$NC_PORT
NC_FFMPEG_PRESET=veryfast
NC_FFMPEG_CRF=23
NC_FFMPEG_THREADS=$FF_THREADS
NC_MAX_VIDEO_MB=250
EOF
  chmod 600 "$APP_DIR/.env"
  echo "Archivo .env creado con clave secreta segura."
else
  echo "Ya existe $APP_DIR/.env — se conserva tu configuración actual."
  NC_PORT="$(grep -E '^NC_PORT=' "$APP_DIR/.env" | cut -d= -f2 || echo 8085)"
fi

echo "[4/5] Creando servicio systemd ($SERVICE_NAME.service) para arranque automático..."
sudo tee "/etc/systemd/system/${SERVICE_NAME}.service" >/dev/null <<EOF
[Unit]
Description=NC Studio - Panel Web de Imagenes y Videos (FastAPI + FFmpeg)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$APP_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/uvicorn app.main:app --host \${NC_HOST} --port \${NC_PORT} --workers 1
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now "${SERVICE_NAME}.service"

echo "[5/5] Verificando servicio..."
sleep 2
sudo systemctl --no-pager status "${SERVICE_NAME}.service" | head -n 12

LOCAL_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo ""
echo "=================================================="
echo "  ✅ NC Studio instalado y corriendo en segundo plano"
echo "=================================================="
echo "  Acceso en esta netbook: http://localhost:${NC_PORT}"
if [ -n "$LOCAL_IP" ]; then
  echo "  Acceso Wi-Fi de casa:   http://${LOCAL_IP}:${NC_PORT}"
fi
echo ""
echo "  ¿Querés entrar desde tu celular fuera de casa?"
echo "  Instalá Tailscale en esta netbook:"
echo "    curl -fsSL https://tailscale.com/install.sh | sh"
echo "    sudo tailscale up"
echo "    tailscale ip -4"
echo "  Y en tu celular instalá la app Tailscale con la misma cuenta."
echo "=================================================="
