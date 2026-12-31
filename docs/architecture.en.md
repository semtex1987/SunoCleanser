# Architecture — sunocleanser

**Language:** [Español](architecture.md) · [English](architecture.en.md)

## Modules

| Module | Responsibility |
|--------|----------------|
| `src/audio/io.py` | WAV read/write (24-bit PCM), peaks |
| `src/audio/stft.py` | STFT/iSTFT with length aligned to the original |
| `src/suno/params.py` | `ProcessingParams`, validation, `PARAM_SPECS` (ranges shared by CLI and web interface), presets |
| `src/suno/noise_profile.py` | Quiet frames and linked noise profile |
| `src/suno/gain_mask.py` | Band strength curve, adjustable ceiling, top-end protection, smoothing, mix |
| `src/suno/pipeline.py` | Orchestration, phase check, per-band removal, JSON report, progress callback |
| `src/settings.py` | Persisted user settings (`~/.sunocleanser/settings.json`) |
| `src/cli.py` | Command-line interface; flags generated from `PARAM_SPECS` |
| `src/web/app.py` | HTTP API, optional password, serves the page |
| `src/web/jobs.py` | Uploads, queue, stored results; runs `process_suno_wav()` in a child process |
| `src/web/config.py` | Server settings from `SUNOCLEANSER_*` variables |
| `src/web/i18n.py` | Interface strings, English and Spanish |
| `src/web/static/` | The page: plain HTML, CSS and JavaScript, no build step |

## Dependencies

- Python 3.9+
- NumPy, SciPy (`signal.stft` / `istft`)
- soundfile + libsndfile (Conda: `environment.yml`)
- Starlette, Uvicorn

## Environment

```powershell
cd D:\progs\sunocleanser
conda env create -f environment.yml
conda activate sunocleanser
python -m src.cli path\to\song.wav
```

## Web interface

- `docker compose up -d --build`, or `python -m src.web` in your environment

Controls are built from `PARAM_SPECS`, so a new parameter needs a spec entry plus `p.<name>` / `tip.<name>` strings in `i18n.py` (a test enforces this).

Each source file is one job. Jobs wait in a queue and each runs in its own process, which reports stages through the pipeline's `progress` callback. That returns the memory afterwards, allows cancelling, and means that running out of memory fails the job and not the server. The page polls `/api/jobs`, so no request stays open during processing. Results are stored under `jobs/<id>/` in the data folder. A job interrupted by a restart is marked as failed and not retried.

Every request that changes something needs the `X-SunoCleanser` header, which stops other websites from acting through the user's browser.
