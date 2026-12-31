"""
Uploads, the processing queue, and stored results.

Layout under the data directory:
  uploads/<id>/<original name>   source audio, removed a day after its last use
  jobs/<id>/job.json             state of one job (one source file)
  jobs/<id>/files/               the two WAVs and the JSON report

Each job runs in its own process. A long or high-resolution file can need several
GB, so this returns the memory afterwards, allows cancelling, and means that running
out of memory fails that job rather than the server.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import queue
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.suno.params import ProcessingParams

ID_RE = re.compile(r"[0-9a-f]{32}")
ACTIVE = ("queued", "running")
OUTPUTS = {"clean": "phase_cancelled_clean", "noise": "removed_noise"}
REPORT_NAME = "report.json"
CLEANUP_INTERVAL_S = 600


def _run_job(conn: Any, source: str, out_dir: str, title: str, params: Dict[str, Any]) -> None:
    """Child process entry point."""
    try:
        # Prefer this process over the server if the kernel has to free memory.
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass
    path = Path(source)
    try:
        from src.suno.pipeline import process_suno_wav

        process_suno_wav(
            input_path=path,
            out_dir=Path(out_dir),
            title=title,
            params=ProcessingParams.from_dict(params),
            report_path=Path(out_dir) / REPORT_NAME,
            progress=lambda stage: conn.send(("stage", stage)),
        )
        conn.send(("done", ""))
    except MemoryError:
        conn.send(("failed", "out_of_memory"))
    except Exception as exc:
        conn.send(("error", (str(exc) or type(exc).__name__).replace(str(path), path.name)))


class JobStore:
    def __init__(self, data_dir: Path, workers: int = 1, retention_days: int = 0, upload_ttl_hours: int = 24) -> None:
        self.uploads_dir = data_dir / "uploads"
        self.jobs_dir = data_dir / "jobs"
        self.workers = workers
        self.retention_s = retention_days * 86400
        self.upload_ttl_s = upload_ttl_hours * 3600
        self._lock = threading.RLock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._procs: Dict[str, Any] = {}
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []
        self._mp = multiprocessing.get_context("spawn")

    # --- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._load()
        self.cleanup()
        for target in [self._worker] * self.workers + [self._janitor]:
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        for _ in range(self.workers):
            self._queue.put(None)
        with self._lock:
            for proc in self._procs.values():
                proc.terminate()
        for thread in self._threads:
            thread.join(timeout=5)

    def _load(self) -> None:
        for path in self.jobs_dir.glob("*/job.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if job["id"] != path.parent.name:
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                continue
            self._jobs[job["id"]] = job
            # Not re-queued: if the job took the server down, it would do so again.
            if job["status"] in ACTIVE:
                self._finish(job, "failed", error_code="interrupted")

    # --- uploads ---------------------------------------------------------
    def new_upload(self, name: str) -> tuple[str, Path]:
        upload_id = uuid.uuid4().hex
        folder = self.uploads_dir / upload_id
        folder.mkdir()
        return upload_id, folder / name

    def upload_path(self, upload_id: str) -> Optional[Path]:
        if not ID_RE.fullmatch(upload_id):
            return None
        try:
            return next(p for p in (self.uploads_dir / upload_id).iterdir() if p.is_file())
        except (OSError, StopIteration):
            return None

    def _uploads_in_use(self) -> set[str]:
        return {j["upload_id"] for j in self._jobs.values() if j["status"] in ACTIVE}

    def delete_upload(self, upload_id: str) -> None:
        """Drop an upload; one that a job still needs is left for the cleanup."""
        with self._lock:
            if ID_RE.fullmatch(upload_id) and upload_id not in self._uploads_in_use():
                shutil.rmtree(self.uploads_dir / upload_id, ignore_errors=True)

    # --- jobs ------------------------------------------------------------
    def create(self, upload_id: str, title: str, preset: str, modified: bool, params: ProcessingParams) -> Dict[str, Any]:
        with self._lock:
            source = self.upload_path(upload_id)
            if source is None:
                raise KeyError(upload_id)
            os.utime(source.parent)
            job = {
                "id": uuid.uuid4().hex,
                "created": time.time(),
                "upload_id": upload_id,
                "input": source.name,
                "title": title,
                "preset": preset,
                "modified": modified,
                "params": params.to_dict(),
                "status": "queued",
                "stage": None,
                "error": None,
                "error_code": None,
                "band_removal_db": None,
                "clip_warning": False,
                "files": {},
            }
            (self.jobs_dir / job["id"] / "files").mkdir(parents=True)
            self._jobs[job["id"]] = job
            self._save(job)
            self._queue.put(job["id"])
            return dict(job)

    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(j) for j in sorted(self._jobs.values(), key=lambda j: j["created"], reverse=True)]

    def file_path(self, job_id: str, kind: str) -> Optional[Path]:
        with self._lock:
            name = self._jobs.get(job_id, {}).get("files", {}).get(kind)
        if name is None:
            return None
        path = self.jobs_dir / job_id / "files" / (REPORT_NAME if kind == "report" else name)
        return path if path.is_file() else None

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job["status"] not in ACTIVE:
                return False
            proc = self._procs.get(job_id)
            self._finish(job, "cancelled")
            if proc is not None:
                proc.terminate()
            return True

    def delete(self, job_id: str) -> bool:
        with self._lock:
            if job_id not in self._jobs:
                return False
            self.cancel(job_id)
            del self._jobs[job_id]
            shutil.rmtree(self.jobs_dir / job_id, ignore_errors=True)
            return True

    def _save(self, job: Dict[str, Any]) -> None:
        path = self.jobs_dir / job["id"] / "job.json"
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(job), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:  # keep serving from memory if the disk is full
            print(f"Could not save job {job['id']}: {exc}", flush=True)

    def _finish(self, job: Dict[str, Any], status: str, error: Optional[str] = None, error_code: Optional[str] = None) -> None:
        job.update(status=status, stage=None, error=error, error_code=error_code)
        folder = self.jobs_dir / job["id"] / "files"
        report = None
        if status != "cancelled":
            # The report is written last, so its presence means both WAVs are complete.
            # That includes a failed phase check, where they are kept for inspection.
            try:
                report = json.loads((folder / REPORT_NAME).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        if report:
            job["files"] = {kind: report["outputs"][key] for kind, key in OUTPUTS.items()}
            job["files"]["report"] = f"{job['title']}.report.json"
            job["band_removal_db"] = report["band_removal_db"]
            job["clip_warning"] = report["clip_warning"]
        else:
            shutil.rmtree(folder, ignore_errors=True)
        self._save(job)

    # --- background threads ----------------------------------------------
    def _worker(self) -> None:
        while not self._stop.is_set():
            job_id = self._queue.get()
            if job_id is None:
                return
            try:
                self._process(job_id)
            except Exception as exc:
                with self._lock:
                    job = self._jobs.get(job_id)
                    if job is not None and job["status"] in ACTIVE:
                        self._finish(job, "failed", error=str(exc))

    def _process(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job["status"] != "queued" or self._stop.is_set():
                return
            source = self.upload_path(job["upload_id"])
            if source is None:
                self._finish(job, "failed", error_code="upload_missing")
                return
            receiver, sender = self._mp.Pipe(duplex=False)
            out_dir = self.jobs_dir / job_id / "files"
            proc = self._mp.Process(
                target=_run_job, args=(sender, str(source), str(out_dir), job["title"], job["params"]), daemon=True
            )
            proc.start()
            sender.close()
            self._procs[job_id] = proc
            job["status"] = "running"
            self._save(job)

        outcome = ("failed", "crashed")
        try:
            while True:
                kind, value = receiver.recv()
                if kind == "stage":
                    with self._lock:
                        if job["status"] == "running":
                            job["stage"] = value
                else:
                    outcome = (kind, value)
        except EOFError:
            pass
        finally:
            receiver.close()
            proc.join()
        if outcome == ("failed", "crashed") and proc.exitcode == -9:
            outcome = ("failed", "out_of_memory")

        with self._lock:
            del self._procs[job_id]
            if job["status"] != "running":  # cancelled or deleted meanwhile
                shutil.rmtree(out_dir, ignore_errors=True)
                return
            if self._stop.is_set() and outcome[0] == "failed":
                outcome = ("failed", "interrupted")
            kind, value = outcome
            if kind == "done":
                self._finish(job, "done")
            elif kind == "error":
                self._finish(job, "failed", error=value)
            else:
                self._finish(job, "failed", error_code=value)

    def _janitor(self) -> None:
        while not self._stop.wait(CLEANUP_INTERVAL_S):
            self.cleanup()

    def cleanup(self) -> None:
        now = time.time()
        with self._lock:
            in_use = self._uploads_in_use()
            for folder in self.uploads_dir.iterdir():
                try:
                    expired = now - folder.stat().st_mtime > self.upload_ttl_s
                except OSError:
                    continue
                if expired and folder.name not in in_use:
                    shutil.rmtree(folder, ignore_errors=True)
            if self.retention_s:
                for job in list(self._jobs.values()):
                    if job["status"] not in ACTIVE and now - job["created"] > self.retention_s:
                        self.delete(job["id"])
