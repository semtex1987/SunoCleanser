from __future__ import annotations

import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pytest
import soundfile as sf
from starlette.testclient import TestClient

from src.suno.params import ProcessingParams, preset_params
from src.suno.pipeline import process_suno_wav
from src.web.app import create_app, unique_names
from src.web.config import Config
from src.web.jobs import JobStore
from src.web.naming import safe_filename, safe_upload_name

HEADERS = {"X-SunoCleanser": "1"}


def _wav_bytes(seconds: float = 1.0) -> bytes:
    rng = np.random.default_rng(1)
    audio = 0.05 * rng.standard_normal((int(44100 * seconds), 2))
    buffer = io.BytesIO()
    sf.write(buffer, audio, 44100, format="WAV", subtype="PCM_24")
    return buffer.getvalue()


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SUNOCLEANSER_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("LC_ALL", "C")
    with TestClient(create_app(Config(data_dir=tmp_path / "data", max_upload_mb=5)), headers=HEADERS) as c:
        yield c


def _upload(client: TestClient, name: str = "song.wav", data: bytes | None = None) -> str:
    response = client.post("/api/uploads", params={"name": name}, content=data or _wav_bytes())
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _submit(client: TestClient, *items: dict[str, str], **extra: Any) -> list[str]:
    body = {"items": list(items), "params": preset_params("original").to_dict(), "preset": "original", **extra}
    response = client.post("/api/jobs", json=body)
    assert response.status_code == 201, response.text
    return response.json()["ids"]


def _wait(client: TestClient, job_id: str) -> dict[str, Any]:
    deadline = time.time() + 60
    while time.time() < deadline:
        job = next(j for j in client.get("/api/jobs").json() if j["id"] == job_id)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_web_result_is_identical_to_the_pipeline(client: TestClient, tmp_path: Path) -> None:
    source = tmp_path / "song.wav"
    source.write_bytes(_wav_bytes())
    expected = process_suno_wav(source, tmp_path / "direct", "My song", ProcessingParams())

    (job_id,) = _submit(client, {"upload_id": _upload(client), "title": "My song"})
    job = _wait(client, job_id)

    assert job["status"] == "done", job
    assert job["band_removal_db"] == expected.report["band_removal_db"]
    for kind, path in (("clean", expected.clean_path), ("noise", expected.noise_path)):
        response = client.get(f"/api/jobs/{job_id}/files/{kind}?download")
        assert response.content == path.read_bytes()
        assert path.name in response.headers["content-disposition"].replace("%20", " ")
    assert client.get(f"/api/jobs/{job_id}/files/report").json()["input"] == "song.wav"


def test_batch_reuses_uploads_and_zips_repeated_titles(client: TestClient) -> None:
    upload = _upload(client)
    item = {"upload_id": upload, "title": "Same"}
    for job_id in _submit(client, item, item, preset="gentle", tag=True):
        # The params sent are Original's, so the Gentle preset counts as modified.
        assert _wait(client, job_id)["title"] == "Same [Gentle (modified)]"
    names = zipfile.ZipFile(io.BytesIO(client.get("/api/download").content)).namelist()
    assert len(names) == len(set(names)) == 6


def test_bad_audio_and_oversized_uploads_leave_nothing_behind(client: TestClient, tmp_path: Path) -> None:
    assert client.post("/api/uploads?name=x.wav", content=b"not audio").status_code == 415
    assert client.post("/api/uploads?name=x.wav", content=b"").status_code == 415
    assert client.post("/api/uploads?name=x.wav", content=bytes(6 * 1024 * 1024)).status_code == 413
    chunks = (bytes(1024 * 1024) for _ in range(6))  # no Content-Length
    assert client.post("/api/uploads?name=x.wav", content=chunks).status_code == 413
    assert list((tmp_path / "data" / "uploads").iterdir()) == []


def test_hostile_names_stay_inside_the_data_folder(client: TestClient, tmp_path: Path) -> None:
    upload = _upload(client, "../../evil.wav")
    (job_id,) = _submit(client, {"upload_id": upload, "title": "../../../evil"})
    assert _wait(client, job_id)["status"] == "done"
    outside = [p for p in tmp_path.rglob("*evil*") if tmp_path / "data" not in p.parents]
    assert outside == []


def test_invalid_requests_are_rejected(client: TestClient) -> None:
    upload = _upload(client)
    good = preset_params("original").to_dict()

    def status(**changes: Any) -> int:
        body = {"items": [{"upload_id": upload}], "params": good, "preset": "original", **changes}
        return client.post("/api/jobs", content=json.dumps(body)).status_code

    assert status(params={**good, "mix": 9}) == 400
    assert status(params={**good, "mix": float("nan")}) == 400
    assert status(params={**good, "n_fft": float("inf")}) == 400
    assert status(params=[]) == 400
    assert status(items=[]) == 400
    assert status(preset="nope") == 400
    assert status(items=[{"upload_id": "../../etc"}]) == 404
    assert client.post("/api/jobs", content=b"{").status_code == 400
    assert client.get("/api/jobs").json() == []


def test_failed_phase_check_keeps_files_for_inspection(tmp_path: Path) -> None:
    store = JobStore(tmp_path, workers=0)
    store.start()
    upload_id, path = store.new_upload("a.wav")
    path.write_bytes(_wav_bytes())
    job = store.create(upload_id, "a", "original", False, ProcessingParams())
    files = store.jobs_dir / job["id"] / "files"
    process_suno_wav(path, files, "a", report_path=files / "report.json")
    # The pipeline raises after writing its outputs, which reaches the store like this.
    store._finish(store._jobs[job["id"]], "failed", error="Phase-cancel verification failed")
    store.stop()
    assert store.list()[0]["status"] == "failed"
    assert all(store.file_path(job["id"], kind) for kind in ("clean", "noise", "report"))


def test_cancel_and_delete(client: TestClient, tmp_path: Path) -> None:
    upload = _upload(client, data=_wav_bytes(15))
    first, second = _submit(client, {"upload_id": upload}, {"upload_id": upload})
    client.delete(f"/api/uploads/{upload}")  # still needed, so kept
    for job_id in (second, first):
        client.post(f"/api/jobs/{job_id}/cancel")
        assert _wait(client, job_id)["status"] == "cancelled"
    client.delete(f"/api/jobs/{first}")
    assert [j["id"] for j in client.get("/api/jobs").json()] == [second]
    assert not (tmp_path / "data" / "jobs" / first).exists()
    # The worker survives a cancelled job.
    (third,) = _submit(client, {"upload_id": _upload(client)})
    assert _wait(client, third)["status"] == "done"


def test_presets_and_settings_persist(client: TestClient) -> None:
    params = {**preset_params("gentle").to_dict(), "mix": 0.4}
    assert client.post("/api/presets", json={"name": "Suave", "params": params}).status_code == 409
    assert client.post("/api/presets", json={"name": " ", "params": params}).status_code == 400
    assert client.post("/api/presets", json={"name": "a/b", "params": params}).status_code == 200
    client.put("/api/settings", json={"language": "es", "show_advanced": True})
    state = client.get("/api/bootstrap").json()
    assert (state["language"], state["preset"], state["params"]["mix"]) == ("es", "a/b", 0.4)
    client.delete("/api/presets", params={"name": "a/b"})
    state = client.get("/api/bootstrap").json()
    assert state["preset"] == "original" and state["params"] == ProcessingParams().to_dict()


def test_changes_need_the_custom_header(client: TestClient) -> None:
    del client.headers["X-SunoCleanser"]
    assert client.post("/api/uploads?name=x.wav", content=_wav_bytes()).status_code == 403


def test_password(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUNOCLEANSER_SETTINGS", str(tmp_path / "settings.json"))
    with TestClient(create_app(Config(data_dir=tmp_path, password="sécret"))) as c:
        assert c.get("/healthz").status_code == 200
        for path in ("/", "/api/jobs", "/static/app.js"):
            assert c.get(path).status_code == 401
        assert c.get("/", auth=("me", "wrong")).status_code == 401
        assert c.get("/", auth=("me", "sécret".encode())).status_code == 200


def test_restart_keeps_results_and_fails_unfinished_jobs(tmp_path: Path) -> None:
    store = JobStore(tmp_path, workers=0)
    store.start()
    upload_id, path = store.new_upload("a.wav")
    path.write_bytes(_wav_bytes())
    job = store.create(upload_id, "a", "original", False, ProcessingParams())
    store.stop()

    again = JobStore(tmp_path, workers=0)
    again.start()
    again.stop()
    (loaded,) = again.list()
    assert loaded["id"] == job["id"]
    assert (loaded["status"], loaded["error_code"]) == ("failed", "interrupted")


def test_cleanup_expires_uploads_and_old_results(tmp_path: Path) -> None:
    store = JobStore(tmp_path, workers=0, retention_days=1)
    store.start()
    old, path = store.new_upload("a.wav")
    path.write_bytes(b"x")
    busy, path = store.new_upload("b.wav")
    path.write_bytes(b"x")
    active = store.create(busy, "active", "original", False, ProcessingParams())
    finished = store.create(busy, "finished", "original", False, ProcessingParams())
    store.cancel(finished["id"])
    for job in store._jobs.values():
        job["created"] -= 2 * 86400
    for upload in (old, busy):
        os.utime(store.uploads_dir / upload, (0, 0))
    store.cleanup()
    store.stop()
    assert [p.name for p in store.uploads_dir.iterdir()] == [busy]
    assert [j["id"] for j in store.list()] == [active["id"]]


def test_names() -> None:
    assert safe_filename("..") == "untitled"
    assert safe_filename("a/b\\c\n") == "a_b_c_"
    assert len(safe_filename("ñ" * 300).encode()) <= 200
    assert safe_upload_name("C:\\music\\" + "x" * 300 + ".flac").endswith("x.flac")
    assert unique_names(["a", "A", "a"]) == ["a", "A (2)", "a (3)"]
