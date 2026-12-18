# NC Studio — Panel Privado de Imágenes y Videos (Debian 13)

Panel web liviano para crear **placas 4:5 (`1080×1350`)** y **videos MP4 (`9:16` Reels y `4:5` Feed)** con el formato estilo **TN / Jorge y Nacho / Impacto**, pensado para correr en una **netbook con Debian 13** y acceder desde tu celular o cualquier PC mediante **Tailscale**.

---

## Qué incluye
1. **🖼️ Sección Imágenes (`1080×1350`):**
   - Presets en 1 clic: **Estilo JN**, **Estilo TN** y **Impacto**.
   - Fondo de **1 foto** o **2 fotos (Antes / Después)** + ajustes de brillo, contraste y saturación.
   - **Múltiples imágenes encima arrastrables** (círculos *inset*, cuadrados redondeados o PNG libres) + pegado rápido con `Ctrl + V`.
   - Descarga inmediata en PNG o guardado en la **Galería** del servidor.
2. **🎬 Sección Videos (`9:16` Reels `1080×1920` y `4:5` Feed `1080×1350`):**
   - Vista previa en vivo del video dentro de tu plantilla (con **Guía UI de Facebook Reels** para no tapar textos).
   - Recorte rápido de **inicio / fin** (`10 s`, `15 s` o completo), **zoom + encuadre X/Y**, control de **volumen / silenciar** y **capas encima** (círculos/PNGs).
   - Renderizado liviano y rápido en el servidor con **FFmpeg** (`libx264 + AAC + faststart`), optimizado para netbooks de pocos recursos.
3. **📂 Galería:**
   - Historial con miniaturas, vista previa y botón **Descargar** para bajar los PNG/MP4 directo al celular, más botón **Borrar** para liberar espacio.
4. **🔒 Login privado:**
   - Protegido con usuario, contraseña y sesión firmada en `.env`.

---

## Instalación en tu netbook con Debian 13 (3 pasos)

1. Copiá la carpeta `nc-studio` a tu netbook (por ejemplo en `/home/tu_usuario/nc-studio`).
2. Abrí la terminal dentro de esa carpeta y ejecutá:
   ```bash
   chmod +x install_debian13.sh run_dev.sh
   ./install_debian13.sh
   ```
3. El instalador instala `ffmpeg` + Python, te pide **usuario, contraseña y puerto** (por defecto `8085`), crea el archivo `.env` y deja el panel corriendo automáticamente con `systemd` (se inicia solo cada vez que prendés la netbook).

---

## Entrar desde tu celular o PC desde cualquier lugar (Tailscale)

Tailscale crea una red privada cifrada gratis entre tu netbook y tu celular **sin abrir puertos en el router**.

1. **En la netbook (Debian 13):**
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```
   Abrí el enlace que muestra la terminal e iniciá sesión (con Google, GitHub o Microsoft).
2. **Averiguá la IP privada Tailscale de tu netbook:**
   ```bash
   tailscale ip -4
   ```
   Te va a dar una IP estilo `100.x.y.z`.
3. **En tu celular (Android / iPhone) o en otra PC:**
   - Instalá la app **Tailscale** e iniciá sesión con la **misma cuenta**.
   - Activá el interruptor de Tailscale.
   - Abrí Chrome/Safari y entrá a:
     ```
     http://100.x.y.z:8085
     ```
   - Iniciá sesión con tu usuario y contraseña de NC Studio. Podés agregar el enlace a la pantalla de inicio del celular como si fuera una app.

---

## Comandos útiles en Debian 13

- **Ver estado del panel:** `sudo systemctl status nc-studio`
- **Reiniciar (si cambiás `.env`):** `sudo systemctl restart nc-studio`
- **Ver logs en vivo:** `journalctl -u nc-studio -f`
- **Acelerar aún más los videos en una netbook muy viejita:** editá `.env` y cambiá `NC_FFMPEG_PRESET=ultrafast`, luego reiniciá el servicio.
- **Evitar que la netbook se suspenda al cerrar la tapa** (si la usás como mini-servidor): en `/etc/systemd/logind.conf` configurá `HandleLidSwitch=ignore` y corré `sudo systemctl restart systemd-logind`.
