"""FastAPI app for RealityFork on port 8788.

Imports the data lane (realityfork.data.loader / detect) and tournament lane
(realityfork.tournament.run) lazily so the server starts even while those
lanes are still landing.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

load_dotenv()

DB_PATH = os.environ.get("REALITYFORK_DB") or (
    "data/injected.duckdb" if Path("data/injected.duckdb").exists() else "data/retail.duckdb"
)

app = FastAPI(title="RealityFork", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _jsonable(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return _jsonable(obj.to_dict())
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return _jsonable(dataclasses.asdict(obj))
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonable(v) for v in obj]
    return str(obj)


def _load_data_module():
    try:
        from realityfork.data import detect, loader
    except Exception as exc:  # data lane not landed yet
        raise HTTPException(status_code=503, detail=f"data lane unavailable: {exc}")
    return loader, detect


def _load_uploads_module():
    try:
        from realityfork.data import uploads
    except Exception as exc:  # data lane not landed yet
        raise HTTPException(status_code=503, detail=f"data lane unavailable: {exc}")
    return uploads


class _AnomalyCache:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.anomalies: list[Any] | None = None
        self.by_id: dict[str, Any] = {}

    async def get(self) -> list[Any]:
        if self.anomalies is None:
            async with self.lock:
                if self.anomalies is None:
                    loader, detect = _load_data_module()
                    anomalies = await asyncio.to_thread(_detect_sync, loader, detect)
                    self.by_id = {str(a["id"]): a["_raw"] for a in anomalies}
                    self.anomalies = [{k: v for k, v in a.items() if k != "_raw"} for a in anomalies]
        return self.anomalies


def _detect_sync(loader, detect) -> list[dict[str, Any]]:
    con = loader.load_retail(DB_PATH)
    try:
        raw = detect.detect_anomalies(con)
    finally:
        con.close()
    out = []
    for a in raw:
        d = _jsonable(a)
        d["_raw"] = a
        out.append(d)
    return out


def _detect_dataset_sync(dataset_id: str) -> list[dict[str, Any]]:
    uploads = _load_uploads_module()
    _loader, detect = _load_data_module()
    meta = uploads.load_dataset(dataset_id)
    dims = [d for d in meta.get("dimensions", []) if d in detect.ALLOWED_DIMS]
    con = uploads.open_dataset_readonly(dataset_id)
    try:
        raw = detect.detect_anomalies(con, metric="revenue", dims=dims or detect.DEFAULT_DIMS)
    finally:
        con.close()
    out = []
    for a in raw:
        d = _jsonable(a)
        d["_raw"] = a
        out.append(d)
    return out


class _DatasetAnomalyCache(_AnomalyCache):
    def __init__(self, dataset_id: str) -> None:
        super().__init__()
        self.dataset_id = dataset_id

    async def get(self) -> list[Any]:
        if self.anomalies is None:
            async with self.lock:
                if self.anomalies is None:
                    anomalies = await asyncio.to_thread(_detect_dataset_sync, self.dataset_id)
                    self.by_id = {str(a["id"]): a["_raw"] for a in anomalies}
                    self.anomalies = [{k: v for k, v in a.items() if k != "_raw"} for a in anomalies]
        return self.anomalies


_anomaly_cache = _AnomalyCache()
_dataset_caches: dict[str, _DatasetAnomalyCache] = {}


def _dataset_cache(dataset_id: str) -> _DatasetAnomalyCache:
    uploads = _load_uploads_module()
    try:
        uploads.dataset_paths(dataset_id)
    except uploads.DatasetError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    cache = _dataset_caches.get(dataset_id)
    if cache is None:
        cache = _DatasetAnomalyCache(dataset_id)
        _dataset_caches[dataset_id] = cache
    return cache


class _Tournament:
    def __init__(
        self,
        tid: str,
        anomaly_id: str,
        n: int,
        *,
        db_path: str = DB_PATH,
        dataset_id: str | None = None,
    ) -> None:
        self.id = tid
        self.anomaly_id = anomaly_id
        self.n = n
        self.db_path = db_path
        self.dataset_id = dataset_id
        self.status = "running"
        self.events: list[tuple[str, Any]] = []
        self.result: Any = None
        self.error: str | None = None
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.cond = asyncio.Condition()
        self.task: asyncio.Task | None = None

    async def push(self, kind: str, payload: Any) -> None:
        async with self.cond:
            self.events.append((kind, _jsonable(payload)))
            self.cond.notify_all()

    async def finish(self, status: str, result: Any = None, error: str | None = None) -> None:
        async with self.cond:
            self.result = _jsonable(result) if result is not None else None
            self.error = error
            self.finished_at = time.time()
            self.events.append((status, self.summary()))
            self.status = status
            self.cond.notify_all()

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "anomaly_id": self.anomaly_id,
            "n": self.n,
            "status": self.status,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_s": round((self.finished_at or time.time()) - self.started_at, 3),
        }


_tournaments: dict[str, _Tournament] = {}


async def _run_tournament(t: _Tournament, anomaly: Any) -> None:
    try:
        try:
            from realityfork.data import loader
            from realityfork.tournament.run import run_tournament
        except Exception as exc:
            raise RuntimeError(f"lane unavailable: {exc}")
        if t.dataset_id is None:
            con = await asyncio.to_thread(loader.load_retail, t.db_path)
        else:
            uploads = _load_uploads_module()
            con = await asyncio.to_thread(uploads.open_dataset_readonly, t.dataset_id)
        try:
            async def on_event(kind: str, payload: Any = None) -> None:
                await t.push(kind, payload)

            result = await run_tournament(con, anomaly, n=t.n, on_event=on_event)
        finally:
            try:
                con.close()
            except Exception:
                pass
        await t.finish("done", result=result)
    except Exception as exc:
        await t.finish("error", error=f"{type(exc).__name__}: {exc}")


class TournamentRequest(BaseModel):
    anomaly_id: str
    n: int = Field(default=40, ge=1, le=200)
    dataset_id: str | None = None


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "db": DB_PATH, "db_exists": Path(DB_PATH).exists()}


@app.post("/api/datasets")
async def upload_dataset(
    file: UploadFile = File(...), mapping: str = Form(...)
) -> dict[str, Any]:
    uploads = _load_uploads_module()
    try:
        mapping_obj = json.loads(mapping)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"mapping is not valid JSON: {exc}")
    if not isinstance(mapping_obj, dict):
        raise HTTPException(status_code=400, detail="mapping must be a JSON object")

    def _run() -> dict[str, Any]:
        tmp_csv = None
        try:
            tmp_csv, _size = uploads.save_upload(file.file)
            dataset_id = uploads.new_dataset_id()
            return uploads.create_dataset(tmp_csv, mapping_obj, dataset_id)
        except uploads.DatasetError:
            raise
        finally:
            if tmp_csv is not None:
                tmp_csv.unlink(missing_ok=True)

    try:
        return await asyncio.to_thread(_run)
    except uploads.DatasetError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    except Exception as exc:  # duckdb read_csv or unexpected parse failure
        raise HTTPException(status_code=400, detail=f"could not load CSV: {exc}")


@app.get("/api/anomalies")
async def anomalies(dataset_id: str | None = None) -> list[dict[str, Any]]:
    if dataset_id is None:
        return await _anomaly_cache.get()
    try:
        return await _dataset_cache(dataset_id).get()
    except HTTPException:
        raise
    except ValueError as exc:  # DatasetError from the dataset lane
        raise HTTPException(status_code=getattr(exc, "status", 400), detail=str(exc))


@app.post("/api/tournaments")
async def create_tournament(req: TournamentRequest) -> dict[str, Any]:
    dataset_id = req.dataset_id or None
    if dataset_id is None:
        cache = _anomaly_cache
    else:
        cache = _dataset_cache(dataset_id)
    await cache.get()
    anomaly = cache.by_id.get(req.anomaly_id)
    if anomaly is None:
        raise HTTPException(status_code=404, detail=f"unknown anomaly_id: {req.anomaly_id}")
    tid = uuid.uuid4().hex[:12]
    t = _Tournament(tid, req.anomaly_id, req.n, dataset_id=dataset_id)
    _tournaments[tid] = t
    t.task = asyncio.create_task(_run_tournament(t, anomaly))

    def _safety(task: asyncio.Task) -> None:
        if task.cancelled() or t.status != "running":
            return
        exc = task.exception()
        if exc is not None:
            asyncio.ensure_future(t.finish("error", error=f"{type(exc).__name__}: {exc}"))

    t.task.add_done_callback(_safety)
    return {"id": tid}


@app.get("/api/tournaments/{tid}")
async def get_tournament(tid: str) -> dict[str, Any]:
    t = _tournaments.get(tid)
    if t is None:
        raise HTTPException(status_code=404, detail=f"unknown tournament: {tid}")
    body = t.summary()
    body["events"] = [{"kind": k, "payload": p} for k, p in t.events]
    if t.result is not None:
        if isinstance(t.result, dict):
            body.update(t.result)
            body["result"] = t.result
        else:
            body["result"] = t.result
    return body


@app.get("/api/tournaments/{tid}/report.md")
async def tournament_report(tid: str) -> PlainTextResponse:
    t = _tournaments.get(tid)
    if t is None:
        raise HTTPException(status_code=404, detail=f"unknown tournament: {tid}")
    from realityfork.report import render_report

    result = t.result if isinstance(t.result, dict) else {}
    if result and "anomaly" not in result:
        result = {**result, "anomaly": {"id": t.anomaly_id}}
    md = render_report(list(t.events), result)
    return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")


@app.get("/api/tournaments/{tid}/stream")
async def stream_tournament(tid: str, request: Request) -> StreamingResponse:
    t = _tournaments.get(tid)
    if t is None:
        raise HTTPException(status_code=404, detail=f"unknown tournament: {tid}")

    async def gen():
        idx = 0
        while True:
            async with t.cond:
                while idx >= len(t.events) and t.status == "running":
                    await t.cond.wait()
                batch = t.events[idx:]
                idx = len(t.events)
                finished = t.status != "running"
            for kind, payload in batch:
                data = json.dumps(payload, default=str)
                yield f"event: {kind}\ndata: {data}\n\n"
            if finished and idx >= len(t.events):
                break
            if await request.is_disconnected():
                break

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
