"""HTTP API and static page."""

from __future__ import annotations

import base64
import binascii
import hmac
import io
import json
import shutil
import threading
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Tuple

import soundfile as sf
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from src.settings import SUPPORTED_LANGUAGES, load_settings, save_settings
from src.suno.params import BUILTIN_PRESETS, PARAM_SPECS, ProcessingParams, preset_params
from src.web.config import Config
from src.web.i18n import STRINGS, translate
from src.web.jobs import JobStore
from src.web.naming import safe_filename, safe_upload_name

STATIC_DIR = Path(__file__).parent / "static"
PERCENT_PARAMS = ("mix", "quiet_fraction")
TOP_PROTECT_RANGE = (4000.0, 22000.0)
TOP_PROTECT_DEFAULT = 16000.0
MAX_JSON_BYTES = 1_000_000
MAX_PRESET_NAME = 60


class GuardMiddleware:
    """
    Optional password (HTTP Basic), and a custom header on every change.

    Another website open in the same browser cannot send that header without a CORS
    preflight, which this server never grants, so it cannot act on the user's behalf.
    """

    def __init__(self, app: Any, password: str = "") -> None:
        self.app = app
        self.password = password.encode("utf-8")

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["path"] == "/healthz":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        response: Optional[Response] = None
        if self.password and not self._authorized(headers.get(b"authorization", b"")):
            response = PlainTextResponse(
                "Password required", 401, {"WWW-Authenticate": 'Basic realm="SunoCleanser", charset="UTF-8"'}
            )
        elif scope["method"] not in ("GET", "HEAD") and b"x-sunocleanser" not in headers:
            response = JSONResponse({"error": "Missing X-SunoCleanser header"}, 403)
        await (response or self.app)(scope, receive, send)

    def _authorized(self, header: bytes) -> bool:
        scheme, _, encoded = header.partition(b" ")
        if scheme.lower() != b"basic":
            return False
        try:
            _user, _, password = base64.b64decode(encoded, validate=True).partition(b":")
        except (binascii.Error, ValueError):
            return False
        return hmac.compare_digest(password, self.password)


class _ZipBuffer(io.RawIOBase):
    """Write-only sink that hands back what zipfile wrote since the last read."""

    def __init__(self) -> None:
        self.parts: List[bytes] = []

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        self.parts.append(bytes(data))
        return len(data)

    def drain(self) -> bytes:
        data = b"".join(self.parts)
        self.parts.clear()
        return data


def stream_zip(entries: List[Tuple[Path, str]]) -> Iterator[bytes]:
    """Zip files on the fly, uncompressed (24-bit audio barely compresses)."""
    sink = _ZipBuffer()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED) as archive:
        for path, name in entries:
            try:
                source = path.open("rb")
            except OSError:  # deleted since the list was made
                continue
            with source, archive.open(zipfile.ZipInfo.from_file(path, name), "w", force_zip64=True) as target:
                while chunk := source.read(1 << 20):
                    target.write(chunk)
                    yield sink.drain()
    yield sink.drain()


def unique_names(names: List[str]) -> List[str]:
    """Number repeated names so that none overwrites another when unpacked."""
    seen: set[str] = set()
    result = []
    for name in names:
        candidate, count = name, 2
        while candidate.lower() in seen:
            candidate, count = f"{name} ({count})", count + 1
        seen.add(candidate.lower())
        result.append(candidate)
    return result


async def read_json(request: Request) -> Dict[str, Any]:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_JSON_BYTES:
            raise HTTPException(413, "Request too large")
    try:
        data = json.loads(body)
    except ValueError:
        raise HTTPException(400, "Invalid JSON") from None
    if not isinstance(data, dict):
        raise HTTPException(400, "Expected a JSON object")
    return data


def parse_params(data: Any) -> ProcessingParams:
    if not isinstance(data, dict):
        raise HTTPException(400, "params must be an object")
    try:
        return ProcessingParams.from_dict(data).validate()
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(400, str(exc)) from None


def describe_specs() -> List[Dict[str, Any]]:
    specs = []
    for spec in PARAM_SPECS:
        if not spec.gui:
            continue
        top = spec.name == "top_protect_hz"
        specs.append(
            {
                "name": spec.name,
                "min": TOP_PROTECT_RANGE[0] if top else spec.minimum,
                "max": TOP_PROTECT_RANGE[1] if top else spec.maximum,
                "step": spec.step,
                "choices": spec.choices,
                "unit": spec.unit,
                "advanced": spec.advanced,
                "percent": spec.name in PERCENT_PARAMS,
                "default_on": TOP_PROTECT_DEFAULT if top else None,  # has an on/off switch
            }
        )
    return specs


class Api:
    def __init__(self, config: Config, store: JobStore) -> None:
        self.config = config
        self.store = store
        self.settings_lock = threading.Lock()

    # --- page state ------------------------------------------------------
    def _presets(self, custom: Dict[str, Any]) -> List[Dict[str, Any]]:
        names = [(n, True) for n in BUILTIN_PRESETS] + [(n, False) for n in sorted(custom)]
        presets = []
        for name, builtin in names:
            try:
                params = preset_params(name, custom).to_dict()
            except (ValueError, TypeError, AttributeError, OverflowError):
                continue  # hand-edited settings file
            presets.append({"name": name, "builtin": builtin, "params": params})
        return presets

    def bootstrap(self, _request: Request) -> Response:
        settings = load_settings()
        presets = self._presets(settings["custom_presets"])
        by_name = {p["name"]: p["params"] for p in presets}
        if settings["preset"] not in by_name:
            settings.update(preset="original", params={})
        base = ProcessingParams.from_dict(by_name[settings["preset"]])
        try:
            params = ProcessingParams.from_dict(settings["params"], base=base).to_dict()
        except (ValueError, TypeError, OverflowError):
            params = base.to_dict()
        return JSONResponse(
            {
                "strings": STRINGS,
                "specs": describe_specs(),
                "presets": presets,
                "language": settings["language"],
                "preset": settings["preset"],
                "params": params,
                "show_advanced": settings["show_advanced"],
                "max_upload_mb": self.config.max_upload_mb,
            }
        )

    def _update_settings(self, changes: Dict[str, Any]) -> None:
        settings = load_settings()
        settings.update(changes)
        if not save_settings(settings):
            raise HTTPException(507, "Could not save settings: the data folder is full or not writable")

    async def put_settings(self, request: Request) -> Response:
        data = await read_json(request)
        changes: Dict[str, Any] = {}
        if "language" in data:
            if data["language"] not in SUPPORTED_LANGUAGES:
                raise HTTPException(400, "Unsupported language")
            changes["language"] = data["language"]
        if "preset" in data:
            changes["preset"] = str(data["preset"])
        if "params" in data:
            try:
                # Not validated as a whole: two sliders may conflict until both are moved.
                changes["params"] = ProcessingParams.from_dict(data["params"]).to_dict()
                json.dumps(changes["params"], allow_nan=False)
            except (ValueError, TypeError, AttributeError, OverflowError):
                raise HTTPException(400, "Invalid params") from None
        if "show_advanced" in data:
            changes["show_advanced"] = bool(data["show_advanced"])
        with self.settings_lock:
            self._update_settings(changes)
        return Response(status_code=204)

    async def save_preset(self, request: Request) -> Response:
        data = await read_json(request)
        name = str(data.get("name") or "").strip()
        if not name or len(name) > MAX_PRESET_NAME or not name.isprintable():
            raise HTTPException(400, f"Preset names need 1 to {MAX_PRESET_NAME} characters")
        reserved = set(BUILTIN_PRESETS) | {t["preset." + b] for t in STRINGS.values() for b in BUILTIN_PRESETS}
        if name in reserved:
            raise HTTPException(409, translate(load_settings()["language"], "preset_builtin_name"))
        params = parse_params(data.get("params"))
        with self.settings_lock:
            custom = load_settings()["custom_presets"]
            custom[name] = params.to_dict()
            self._update_settings({"custom_presets": custom, "preset": name, "params": params.to_dict()})
        return JSONResponse({"presets": self._presets(custom)})

    def delete_preset(self, request: Request) -> Response:
        with self.settings_lock:
            custom = load_settings()["custom_presets"]
            custom.pop(request.query_params.get("name", ""), None)
            self._update_settings({"custom_presets": custom})
        return JSONResponse({"presets": self._presets(custom)})

    # --- uploads ---------------------------------------------------------
    async def upload(self, request: Request) -> Response:
        limit = self.config.max_upload_mb * 1024 * 1024
        too_big = HTTPException(413, f"File is larger than {self.config.max_upload_mb} MB")
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > limit:
            raise too_big
        name = safe_upload_name(request.query_params.get("name", ""))
        done = False
        path: Optional[Path] = None
        try:
            upload_id, path = self.store.new_upload(name)
            size = 0
            with path.open("wb") as target:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise too_big
                    target.write(chunk)
            try:
                info = await run_in_threadpool(sf.info, str(path))
                if info.frames <= 0:
                    raise ValueError("no audio")
            except (RuntimeError, ValueError, TypeError):
                raise HTTPException(415, "Not a readable audio file") from None
            done = True
            return JSONResponse({"id": upload_id, "name": name, "seconds": info.frames / info.samplerate}, 201)
        except ClientDisconnect:
            return Response(status_code=400)
        except OSError as exc:
            raise HTTPException(507, f"Could not store the file: {exc.strerror}") from None
        finally:
            if not done and path is not None:
                shutil.rmtree(path.parent, ignore_errors=True)

    def delete_upload(self, request: Request) -> Response:
        self.store.delete_upload(request.path_params["id"])
        return Response(status_code=204)

    # --- jobs ------------------------------------------------------------
    def list_jobs(self, _request: Request) -> Response:
        hidden = ("params", "upload_id")
        return JSONResponse([{k: v for k, v in job.items() if k not in hidden} for job in self.store.list()])

    async def create_jobs(self, request: Request) -> Response:
        data = await read_json(request)
        items = data.get("items")
        if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
            raise HTTPException(400, "items must be a non-empty list")
        params = parse_params(data.get("params"))
        settings = load_settings()
        preset = str(data.get("preset") or "original")
        try:
            modified = params != preset_params(preset, settings["custom_presets"])
        except (KeyError, ValueError, TypeError, AttributeError):
            raise HTTPException(400, f"Unknown preset: {preset}") from None
        tag = ""
        if data.get("tag"):
            lang = settings["language"]
            label = translate(lang, "preset." + preset) if preset in BUILTIN_PRESETS else preset
            tag = f" [{label}{' ' + translate(lang, 'modified') if modified else ''}]"

        # Check every upload first, so a missing one does not start half a batch.
        jobs = []
        for item in items:
            upload_id = str(item.get("upload_id"))
            source = self.store.upload_path(upload_id)
            if source is None:
                return JSONResponse({"error_code": "upload_missing", "upload_id": upload_id}, 404)
            title = str(item.get("title") or "").strip() or source.stem
            jobs.append((upload_id, safe_filename(title + tag)))
        try:
            created = [self.store.create(uid, title, preset, modified, params)["id"] for uid, title in jobs]
        except KeyError as exc:
            return JSONResponse({"error_code": "upload_missing", "upload_id": exc.args[0]}, 404)
        except OSError as exc:
            raise HTTPException(507, f"Could not store the job: {exc.strerror}") from None
        return JSONResponse({"ids": created}, 201)

    def cancel_job(self, request: Request) -> Response:
        self.store.cancel(request.path_params["id"])
        return Response(status_code=204)

    def delete_job(self, request: Request) -> Response:
        self.store.delete(request.path_params["id"])
        return Response(status_code=204)

    def job_file(self, request: Request) -> Response:
        job_id, kind = request.path_params["id"], request.path_params["kind"]
        path = self.store.file_path(job_id, kind)
        if path is None:
            raise HTTPException(404, "File not found")
        name = path.name
        if kind == "report":
            name = next((j["files"]["report"] for j in self.store.list() if j["id"] == job_id), name)
        disposition = "attachment" if "download" in request.query_params else "inline"
        return FileResponse(
            path,
            media_type="application/json" if kind == "report" else "audio/wav",
            filename=name,
            content_disposition_type=disposition,
        )

    def download_all(self, _request: Request) -> Response:
        jobs = [j for j in self.store.list() if j["files"]]
        entries: List[Tuple[Path, str]] = []
        # One folder per result, so repeated titles stay apart.
        for job, folder in zip(jobs, unique_names([j["title"] for j in jobs])):
            for kind, name in job["files"].items():
                path = self.store.file_path(job["id"], kind)
                if path is not None:
                    entries.append((path, f"{folder}/{name}"))
        if not entries:
            raise HTTPException(404, "No results to download")
        return StreamingResponse(
            stream_zip(entries),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="sunocleanser-results.zip"'},
        )


def http_error(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, HTTPException)
    return JSONResponse({"error": exc.detail}, exc.status_code, headers=exc.headers)


def create_app(config: Config) -> Starlette:
    store = JobStore(config.data_dir, config.workers, config.retention_days, config.upload_ttl_hours)
    api = Api(config, store)

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        store.start()
        try:
            yield
        finally:
            await run_in_threadpool(store.stop)

    routes = [
        Route("/", lambda _r: FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})),
        Route("/healthz", lambda _r: PlainTextResponse("ok")),
        Route("/api/bootstrap", api.bootstrap),
        Route("/api/settings", api.put_settings, methods=["PUT"]),
        Route("/api/presets", api.save_preset, methods=["POST"]),
        Route("/api/presets", api.delete_preset, methods=["DELETE"]),
        Route("/api/uploads", api.upload, methods=["POST"]),
        Route("/api/uploads/{id}", api.delete_upload, methods=["DELETE"]),
        Route("/api/jobs", api.list_jobs),
        Route("/api/jobs", api.create_jobs, methods=["POST"]),
        Route("/api/jobs/{id}/cancel", api.cancel_job, methods=["POST"]),
        Route("/api/jobs/{id}", api.delete_job, methods=["DELETE"]),
        Route("/api/jobs/{id}/files/{kind}", api.job_file),
        Route("/api/download", api.download_all),
        Mount("/static", StaticFiles(directory=STATIC_DIR)),
    ]
    app = Starlette(
        routes=routes,
        middleware=[Middleware(GuardMiddleware, password=config.password)],
        exception_handlers={HTTPException: http_error},
        lifespan=lifespan,
    )
    app.state.store = store
    return app
