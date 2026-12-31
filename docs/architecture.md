# Arquitectura — sunocleanser

**Idioma:** [Español](architecture.md) · [English](architecture.en.md)

## Módulos

| Módulo | Responsabilidad |
|--------|-----------------|
| `src/audio/io.py` | Lectura/escritura WAV (24-bit PCM), picos |
| `src/audio/stft.py` | STFT/iSTFT con longitud alineada al original |
| `src/suno/params.py` | `ProcessingParams`, validación, `PARAM_SPECS` (rangos compartidos por CLI e interfaz web), preajustes |
| `src/suno/noise_profile.py` | Frames quietos y perfil de ruido enlazado |
| `src/suno/gain_mask.py` | Curva de intensidad por banda, techo ajustable, protección de agudos, suavizado, mezcla |
| `src/suno/pipeline.py` | Orquestación, verificación fase, eliminación por banda, informe JSON, callback de progreso |
| `src/settings.py` | Ajustes de usuario persistentes (`~/.sunocleanser/settings.json`) |
| `src/cli.py` | Interfaz de línea de comandos; opciones generadas desde `PARAM_SPECS` |
| `src/web/app.py` | API HTTP, contraseña opcional, sirve la página |
| `src/web/jobs.py` | Subidas, cola y resultados; ejecuta `process_suno_wav()` en un proceso hijo |
| `src/web/config.py` | Ajustes del servidor desde variables `SUNOCLEANSER_*` |
| `src/web/i18n.py` | Textos de la interfaz en español e inglés |
| `src/web/static/` | La página: HTML, CSS y JavaScript sin compilación |

## Dependencias

- Python 3.9+
- NumPy, SciPy (`signal.stft` / `istft`)
- soundfile + libsndfile (Conda: `environment.yml`)
- Starlette, Uvicorn

## Entorno

```powershell
cd D:\progs\sunocleanser
conda env create -f environment.yml
conda activate sunocleanser
python -m src.cli path\to\song.wav
```

## Interfaz web

- `docker compose up -d --build`, o `python -m src.web` en tu entorno

Los controles se generan desde `PARAM_SPECS`: un parámetro nuevo necesita su entrada en la especificación y los textos `p.<nombre>` / `tip.<nombre>` en `i18n.py` (un test lo comprueba).

Cada archivo de origen es un trabajo. Los trabajos esperan en una cola y cada uno corre en su propio proceso, que informa de las etapas mediante el callback `progress` del pipeline. Así se devuelve la memoria al terminar, se puede cancelar y, si falta memoria, falla el trabajo y no el servidor. La página consulta `/api/jobs`, de modo que ninguna petición queda abierta durante el procesamiento. Los resultados se guardan en `jobs/<id>/` dentro de la carpeta de datos. Un trabajo interrumpido por un reinicio se marca como fallido y no se reintenta.

Toda petición que modifica algo necesita la cabecera `X-SunoCleanser`, que impide que otras webs actúen a través del navegador del usuario.
