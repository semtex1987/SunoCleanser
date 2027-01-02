# sunocleanser

**Language:** [Español](README.md) · [English](README.en.md)

Cleans Suno WAV exports with adaptive spectral denoise, phase-cancel verification, and two 24-bit output files.

Uses a process as posted in Reddit by u/Cookienomster45. May your god keep you in any kind of eternal feast of heroes.

**Web interface** (English/Spanish, runs in Docker) and **CLI** for scripts or automation. DSP lives in `process_suno_wav()`; the UI does not duplicate processing logic.

## Quick start (Docker)

```bash
git clone https://github.com/semtex1987/SunoCleanser.git
cd SunoCleanser
docker compose up -d --build
```

Open <http://localhost:8080>, or `http://<server address>:8080` from another device.

**Memory:** a 4-minute stereo track at 48 kHz needs about 3.5 GB while it is being processed, and each extra worker needs the same again. Longer tracks, a larger FFT size or a smaller hop size need more. If memory runs out, that file fails with a message and the server keeps running.

### Configuration

Set these in a `.env` file next to `compose.yaml`, then run `docker compose up -d` again:

| Variable | Default | Purpose |
|----------|---------|---------|
| `SUNOCLEANSER_PORT` | `8080` | Port to open in the browser |
| `SUNOCLEANSER_PASSWORD` | none | Ask for this password (any user name) |
| `SUNOCLEANSER_MAX_UPLOAD_MB` | `500` | Largest file accepted |
| `SUNOCLEANSER_WORKERS` | `1` | Files processed at the same time |
| `SUNOCLEANSER_RETENTION_DAYS` | `0` | Delete results after this many days; `0` keeps them until you delete them |

**Access:** by default there is no login, and anyone who can reach the port can use the app and hear the results. Set `SUNOCLEANSER_PASSWORD` if you don't trust everyone on the network. Before exposing it to the internet, also put it behind a reverse proxy with HTTPS, because the password is otherwise sent unencrypted. The proxy must allow uploads as large as `SUNOCLEANSER_MAX_UPLOAD_MB`.

**Data:** results, custom presets and settings live in the `data` volume and survive restarts and upgrades. To use a folder on the host instead, replace `data:/data` with `./data:/data` and make that folder writable by user 1000 (`sudo chown 1000:1000 data`).

## Using it

1. **English / Español** (top right) switches the interface language.
2. **Choose files** or drop them on the page (WAV, FLAC, AIFF, OGG, MP3). Edit the name under which each one is saved.
3. Optionally tick **Add preset to file names** to compare different settings side by side.
4. Pick a **preset** and adjust the sliders (**?** explains each one). **Show advanced settings** reveals the rest.
5. **Process**. You can close the page meanwhile; the server keeps working.
6. Listen to the clean track and the removed noise, and download them one by one or all together as a .zip. The meter shows how much energy was removed in each frequency band, so you can see at a glance whether the top end is being cut.

Files stay in the list after processing, so you can change the settings and process them again without uploading. Uploads are deleted from the server a day after their last use.

### Settings and presets

| Preset | Character |
|--------|-----------|
| Original (v1) | The original algorithm, bit-identical to v1 |
| Gentle | Same approach, lighter; highs lose no more than mids |
| Transparent | Very light; the top end above 15 kHz is left alone |
| Strong | Harder on hiss for very fizzy generations |

Changing any slider marks the preset **(modified)**. **Save as…** stores your settings as a custom preset (★), **Reset** returns to the selected preset, **Delete** removes a custom preset. Language, last settings and custom presets are remembered on the server and shared by everyone who uses it.

**Top end sounding dull?** In order: lower **High band strength**, lower **Max reduction**, or turn on **Protect top end above** (e.g. 15–16 kHz). **Effect amount** backs everything off at once. See [docs/suno-denoise.en.md](docs/suno-denoise.en.md#tuning) for what each control does.

## Generated files

| File | Purpose |
|------|---------|
| `{title} - Phase Cancelled Clean.wav` | Clean version (use in your mix) |
| `{title} - Removed Noise.wav` | Subtracted content only (diagnostics) |
| `{title}.report.json` | Parameters, per-band removal, peaks, phase verification |

JSON reports use **file names only**, not absolute paths on your machine.

## CLI

Install Python 3.9+ and the dependencies first (see [Without Docker](#without-docker)).

```powershell
python -m src.cli "C:\path\to\song.wav" --out-dir out --title "My track"
```

Without `--out-dir`, WAVs are written next to the input file; see `python -m src.cli -h` for report placement.

Every setting has a flag, applied on top of `--preset` (default `original`). Custom presets saved in the web interface work here too, if both use the same settings file (`SUNOCLEANSER_SETTINGS`, by default `~/.sunocleanser/settings.json`):

```bash
python -m src.cli song.wav --preset gentle --top-protect-hz 16000
python -m src.cli *.wav --out-dir out --high-band-strength 0.5 --max-attenuation-db 4
python -m src.cli --list-presets
```

## Without Docker

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m src.web
```

Or with conda: `conda env create -f environment.yml`, `conda activate sunocleanser`, `python -m src.web`. This listens on this computer only (`SUNOCLEANSER_HOST=0.0.0.0` opens it to the network) and stores results in `out/web/` (change it with `SUNOCLEANSER_DATA`).

## Tests

```bash
pip install pytest httpx
python -m pytest tests/ -q
```

## Documentation

- [docs/suno-denoise.en.md](docs/suno-denoise.en.md) — DSP method
- [docs/architecture.en.md](docs/architecture.en.md) — modules and web server
