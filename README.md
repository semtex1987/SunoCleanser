# sunocleanser

**Idioma:** [Español](README.md) · [English](README.en.md)

Limpia exportaciones WAV de Suno con denoise espectral adaptativo, cancelación de fase de verificación y dos archivos de salida en 24-bit.

Usa una líea de proceso posteada en Reddit por u/Cookienomster45, a quien su dios guarda silla fija en el banquete de los héroes.

**Interfaz web** (español/inglés, en Docker) y **CLI** para scripts o automatización. El DSP vive en `process_suno_wav()`; la interfaz no duplica lógica.

## Inicio rápido (Docker)

```bash
git clone https://github.com/semtex1987/SunoCleanser.git
cd SunoCleanser
docker compose up -d --build
```

Abre <http://localhost:8080>, o `http://<dirección del servidor>:8080` desde otro dispositivo.

**Memoria:** una pista estéreo de 4 minutos a 48 kHz necesita unos 3,5 GB mientras se procesa, y cada proceso adicional necesita otro tanto. Las pistas más largas, una FFT mayor o un salto menor necesitan más. Si falta memoria, ese archivo falla con un mensaje y el servidor sigue funcionando.

### Configuración

Define estas variables en un archivo `.env` junto a `compose.yaml` y ejecuta de nuevo `docker compose up -d`:

| Variable | Por defecto | Para qué sirve |
|----------|-------------|----------------|
| `SUNOCLEANSER_PORT` | `8080` | Puerto que se abre en el navegador |
| `SUNOCLEANSER_PASSWORD` | ninguna | Pide esta contraseña (con cualquier usuario) |
| `SUNOCLEANSER_MAX_UPLOAD_MB` | `500` | Tamaño máximo por archivo |
| `SUNOCLEANSER_WORKERS` | `1` | Archivos que se procesan a la vez |
| `SUNOCLEANSER_RETENTION_DAYS` | `0` | Borra los resultados tras estos días; `0` los conserva hasta que los elimines |

**Acceso:** por defecto no hay inicio de sesión, y cualquiera que llegue al puerto puede usar la app y escuchar los resultados. Define `SUNOCLEANSER_PASSWORD` si no confías en toda la red. Antes de exponerla a internet, ponla además detrás de un proxy inverso con HTTPS, porque si no la contraseña viaja sin cifrar. El proxy debe permitir subidas de hasta `SUNOCLEANSER_MAX_UPLOAD_MB`.

**Datos:** los resultados, los preajustes propios y los ajustes están en el volumen `data` y se conservan al reiniciar o actualizar. Para usar una carpeta del host, cambia `data:/data` por `./data:/data` y da permiso de escritura al usuario 1000 (`sudo chown 1000:1000 data`).

## Uso

1. **English / Español** (arriba a la derecha) cambia el idioma de la interfaz.
2. **Elegir archivos** o suéltalos en la página (WAV, FLAC, AIFF, OGG, MP3). Edita el nombre con el que se guarda cada uno.
3. Opcional: marca **Añadir preajuste al nombre** para comparar ajustes lado a lado.
4. Elige un **preajuste** y mueve los deslizadores (**?** explica cada uno). **Mostrar ajustes avanzados** muestra el resto.
5. **Procesar**. Puedes cerrar la página mientras tanto; el servidor sigue trabajando.
6. Escucha la pista limpia y el ruido eliminado, y descárgalos uno a uno o todos juntos en un .zip. El medidor muestra cuánta energía se eliminó en cada banda de frecuencia, para ver de un vistazo si se están recortando los agudos.

Los archivos siguen en la lista tras procesarlos, así que puedes cambiar los ajustes y repetir sin volver a subirlos. Las subidas se borran del servidor un día después de su último uso.

### Ajustes y preajustes

| Preajuste | Carácter |
|-----------|----------|
| Original (v1) | El algoritmo original, idéntico bit a bit a la v1 |
| Suave | Mismo enfoque, más ligero; los agudos no pierden más que los medios |
| Transparente | Muy ligero; por encima de 15 kHz no se toca |
| Fuerte | Más agresivo con el siseo en generaciones muy “efervescentes” |

Al mover cualquier deslizador el preajuste se marca **(modificado)**. **Guardar como…** guarda tus ajustes como preajuste propio (★), **Restablecer** vuelve al preajuste elegido y **Eliminar** borra un preajuste propio. El idioma, los últimos ajustes y los preajustes propios se recuerdan en el servidor y los comparten todos los que lo usan.

**¿Agudos apagados?** Por orden: baja **Intensidad en agudos**, baja **Reducción máxima** o activa **Proteger agudos por encima de** (p. ej. 15–16 kHz). **Intensidad del efecto** lo suaviza todo a la vez. Ver [docs/suno-denoise.md](docs/suno-denoise.md#afinado) para el detalle de cada control.

## Archivos que genera

| Archivo | Qué es |
|---------|--------|
| `{título} - Phase Cancelled Clean.wav` | Versión limpia (usar en el mix) |
| `{título} - Removed Noise.wav` | Solo lo restado (diagnóstico) |
| `{título}.report.json` | Parámetros, eliminación por banda, picos, verificación de fase |

Los informes JSON usan **nombres de archivo**, no rutas absolutas de tu PC.

## CLI

Instala antes Python 3.9+ y las dependencias (ver [Sin Docker](#sin-docker)).

```powershell
python -m src.cli "C:\ruta\cancion.wav" --out-dir out --title "Mi tema"
```

Sin `--out-dir`, los WAV se escriben junto al archivo de entrada; el informe sigue la misma regla que en la ayuda (`python -m src.cli -h`).

Cada ajuste tiene su opción, aplicada sobre `--preset` (por defecto `original`). Los preajustes propios guardados en la interfaz web también funcionan aquí si ambos usan el mismo archivo de ajustes (`SUNOCLEANSER_SETTINGS`, por defecto `~/.sunocleanser/settings.json`):

```bash
python -m src.cli cancion.wav --preset gentle --top-protect-hz 16000
python -m src.cli *.wav --out-dir out --high-band-strength 0.5 --max-attenuation-db 4
python -m src.cli --list-presets
```

## Sin Docker

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m src.web
```

O con conda: `conda env create -f environment.yml`, `conda activate sunocleanser`, `python -m src.web`. Así solo escucha en este equipo (`SUNOCLEANSER_HOST=0.0.0.0` lo abre a la red) y guarda los resultados en `out/web/` (se cambia con `SUNOCLEANSER_DATA`).

## Tests

```bash
pip install pytest httpx
python -m pytest tests/ -q
```

## Documentación

- [docs/suno-denoise.md](docs/suno-denoise.md) — método DSP
- [docs/architecture.md](docs/architecture.md) — módulos y servidor web

(English: [README.en.md](README.en.md), [suno-denoise.en.md](docs/suno-denoise.en.md), [architecture.en.md](docs/architecture.en.md))
