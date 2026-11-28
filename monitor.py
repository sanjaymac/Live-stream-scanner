"""Monitoring store and background sweep worker.

A daemon thread searches every keyword x platform pair on an interval and
merges the results into ``monitor_store.json``.  The Streamlit UI only reads
snapshots and flips a stream's status (open / piracy / nonpiracy); every
mutation bumps ``version`` so the page can rerun itself when data changed.

Records are never discarded: streams that stop appearing are flagged
``online = False`` but keep their URL, so "removed" streams stay reviewable
and every URL ever seen remains exportable.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path

from live_platforms import LIVE_PLATFORMS
from live_platforms.base import LiveFilters

STORE_PATH = Path(__file__).with_name("monitor_store.json")
SWEEP_LIMIT = 40
SOURCE_TIMEOUT = 90
STATUSES = ("open", "piracy", "nonpiracy")

_lock = threading.RLock()
_state: dict | None = None
_config: dict = {}
_worker: threading.Thread | None = None
_stop = threading.Event()


def _blank() -> dict:
    return {"streams": {}, "runs": 0, "last_run": 0, "last_duration": 0.0,
            "errors": {}, "new_keys": [],
            "cycle": {"started": 0, "phase": "idle", "sources": 0,
                      "done": 0, "found": 0, "new": 0},
            "version": 0}


def _load() -> dict:
    try:
        raw = json.loads(STORE_PATH.read_text("utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("streams"), dict):
            base = _blank()
            base.update(raw)
            return base
    except Exception:
        pass
    return _blank()


def _save() -> None:
    tmp = STORE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(_state, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, STORE_PATH)


def init() -> None:
    global _state
    with _lock:
        if _state is None:
            _state = _load()


def snapshot() -> dict:
    init()
    with _lock:
        return json.loads(json.dumps(_state))


def set_status(key: str, status: str) -> None:
    init()
    if status not in STATUSES:
        return
    with _lock:
        rec = _state["streams"].get(key)
        if not rec:
            return
        rec["status"] = status
        rec["status_ts"] = int(time.time())
        _state["version"] += 1
        _save()


def _merge(results: list[tuple[str, str, list, str | None]],
           started: float) -> None:
    now = int(time.time())
    with _lock:
        streams = _state["streams"]
        seen: set[str] = set()
        new_keys: list[str] = []
        errors: dict[str, str] = {}
        for keyword, platform, rows, err in results:
            if err:
                errors[f"{keyword} · {platform}"] = err
            for s in rows:
                key = f"{s.platform}:{s.id}"
                rec = streams.get(key)
                if key in seen:
                    if rec and keyword not in rec["keywords"]:
                        rec["keywords"].append(keyword)
                    continue
                seen.add(key)
                fresh = rec is None
                if fresh:
                    rec = {"key": key, "platform": s.platform, "id": s.id,
                           "url": s.url, "first_seen": now, "status": "open",
                           "seen_count": 0, "keywords": [], "online": True}
                    streams[key] = rec
                    new_keys.append(key)
                rec.update({
                    "url": s.url, "title": s.title, "author": s.author,
                    "category": s.category,
                    "language": (s.language or "").upper(),
                    "thumbnail": s.thumbnail, "embed_url": s.embed_url,
                    "viewers": int(s.viewers or 0),
                    "started_ts": int(s.started_ts or 0),
                    "last_seen": now, "online": True,
                })
                rec["seen_count"] = int(rec.get("seen_count", 0)) + 1
                if keyword not in rec["keywords"]:
                    rec["keywords"].append(keyword)

        for key, rec in streams.items():
            if rec.get("online") and key not in seen:
                rec["online"] = False
                rec["offline_ts"] = now

        new_keys.sort(key=lambda k: streams[k]["first_seen"], reverse=True)
        _state["runs"] += 1
        _state["last_run"] = now
        _state["last_duration"] = round(time.monotonic() - started, 1)
        _state["errors"] = errors
        _state["new_keys"] = new_keys
        _state["cycle"].update(phase="done", done=len(results),
                               new=len(new_keys))
        _state["version"] += 1
        _save()


def sweep(keywords: list[str], platforms: list[str]) -> None:
    """One full pass: search every pair concurrently, then merge."""
    init()
    pairs = [(kw, p) for kw in keywords for p in platforms]
    started = time.monotonic()
    with _lock:
        _state["cycle"] = {"started": int(time.time()), "phase": "searching",
                           "sources": len(pairs), "done": 0, "found": 0,
                           "new": 0}

    async def one(keyword: str, platform: str):
        try:
            rows = await asyncio.wait_for(
                LIVE_PLATFORMS[platform].search(keyword, SWEEP_LIMIT,
                                                filters=LiveFilters()),
                timeout=SOURCE_TIMEOUT)
            return keyword, platform, rows, None
        except Exception as exc:
            return keyword, platform, [], str(exc)[:160] or type(exc).__name__

    async def go():
        results = []
        tasks = [one(kw, p) for kw, p in pairs]
        for coro in asyncio.as_completed(tasks):
            result = await coro
            results.append(result)
            with _lock:
                _state["cycle"]["done"] += 1
                _state["cycle"]["found"] += len(result[2])
        return results

    try:
        results = asyncio.run(go())
    except Exception as exc:
        results = [(kw, p, [], str(exc)[:160]) for kw, p in pairs]
    _merge(results, started)


def _loop() -> None:
    next_run = time.monotonic()
    while not _stop.is_set():
        with _lock:
            cfg = dict(_config)
        keywords = cfg.get("keywords") or []
        platforms = cfg.get("platforms") or []
        if keywords and platforms and time.monotonic() >= next_run:
            try:
                sweep(keywords, platforms)
            except Exception:
                pass
            next_run = time.monotonic() + max(10, int(cfg.get("interval") or 30))
        _stop.wait(1.0)


def start(keywords: list[str], platforms: list[str], interval: int) -> None:
    global _worker
    init()
    with _lock:
        _config.update(keywords=list(keywords), platforms=list(platforms),
                       interval=max(10, int(interval)))
    _stop.clear()
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_loop, name="monitor-sweep",
                                   daemon=True)
        _worker.start()


def configure(keywords: list[str], platforms: list[str], interval: int) -> None:
    with _lock:
        _config.update(keywords=list(keywords), platforms=list(platforms),
                       interval=max(10, int(interval)))


def stop() -> None:
    _stop.set()


def running() -> bool:
    return bool(_worker and _worker.is_alive() and not _stop.is_set())