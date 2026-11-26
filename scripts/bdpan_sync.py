#!/usr/bin/env python3
"""Dedupe-aware continuous upload of the prenatal-US PDF corpus to Baidu Netdisk.

Design
------
* Candidates come from ``downloads/index.csv`` (authoritative) plus new files on
  disk; **one file per SHA256** is uploaded, so byte-identical copies never
  reach the remote folder.
* A JSONL manifest (``downloads/.bdpan_uploaded.jsonl``) records every success,
  so restarts and the continuous loop never re-upload the same content.
* Uploads go to ``pubmed_corpus/pdf/<name>`` (relative to /apps/bdpan).
* ``--once`` runs a single scan; the default loops with a sleep between scans
  and picks up PDFs produced by an ongoing downloader run.
"""
from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

REMOTE_DIR = "pubmed_corpus/pdf"
AGENT = "omp"
LOCK = threading.Lock()
STOP = threading.Event()


def log(msg: str) -> None:
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def session_id(path: Path) -> str:
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = f"{int(time.time())}-{''.join(random.choices('abcdef0123456789', k=6))}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return value


def load_manifest(path: Path) -> dict[str, dict]:
    done: dict[str, dict] = {}
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("name"):
            done[row["name"]] = row
    return done


def append_manifest(path: Path, row: dict) -> None:
    with LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_index(index_csv: Path) -> list[dict]:
    if not index_csv.exists():
        return []
    with index_csv.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def scan(src: Path, index_csv: Path) -> dict[str, dict]:
    """sha256 -> canonical file record (one per unique content)."""
    canonical: dict[str, dict] = {}
    by_name: set[str] = set()

    def consider(path: Path, sha: str | None = None, pmid: str = "", doi: str = "") -> None:
        try:
            st = path.stat()
            size = st.st_size
        except OSError:
            return
        if size == 0:
            return
        # A download in progress must not be hashed or uploaded half-written.
        if time.time() - st.st_mtime < 60:
            return
        sha = sha or sha256_of(path)
        by_name.add(path.name)
        if sha in canonical:
            return
        canonical[sha] = {"path": str(path), "name": path.name, "sha256": sha,
                          "bytes": size, "pmid": pmid, "doi": doi}

    for row in load_index(index_csv):
        name = os.path.basename((row.get("File") or "").strip())
        sha = (row.get("SHA256") or "").strip().lower()
        if not name or not sha:
            continue
        path = src / name
        if path.exists():
            consider(path, sha=sha, pmid=(row.get("PMID") or "").strip(),
                     doi=(row.get("DOI") or "").strip())

    for path in sorted(src.glob("*.pdf")):
        if path.name not in by_name:
            consider(path)
    return canonical


def seed_from_index(index_csv: Path, manifest: Path) -> int:
    """Mark the archived corpus as covered so only post-archive files upload."""
    done = load_manifest(manifest)
    done_sha = {r.get("sha256") for r in done.values() if r.get("sha256")}
    added = 0
    for row in load_index(index_csv):
        name = os.path.basename((row.get("File") or "").strip())
        sha = (row.get("SHA256") or "").strip().lower()
        if not name or not sha or name in done or sha in done_sha:
            continue
        append_manifest(manifest, {"name": name, "sha256": sha,
                                   "bytes": int(row.get("Bytes") or 0),
                                   "ts": int(time.time()), "skipped": "archive"})
        done_sha.add(sha)
        added += 1
    return added


def bdpan(args: list[str], sid: str, session_input: str, timeout: float = 900) -> dict:
    cmd = ["bdpan", *args, "--json", "--agentname", AGENT,
           "--session-input", session_input, "--session-id", sid]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:300])
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(proc.stdout.strip()[:300])


def remote_names(remote_dir: str, sid: str, session_input: str) -> set[str]:
    try:
        payload = bdpan(["ls", remote_dir], sid, session_input, timeout=600)
        items = payload.get("data") if isinstance(payload, dict) else payload
        if isinstance(items, dict):
            items = items.get("list") or items.get("files") or []
        return {it.get("server_filename") for it in items or [] if isinstance(it, dict)}
    except Exception as exc:
        log(f"remote listing failed ({exc}); relying on the manifest")
        return set()


def upload_one(rec: dict, manifest: Path, remote_dir: str, sid: str,
               session_input: str, retries: int = 2) -> bool:
    name = rec["name"]
    remote = f"{remote_dir}/{name}"
    try:
        with open(rec["path"], "rb") as fh:
            if fh.read(4) != b"%PDF":
                log(f"skip {name}: not a PDF")
                return False
    except OSError as exc:
        log(f"skip {name}: {exc}")
        return False
    for attempt in range(1, retries + 1):
        try:
            payload = bdpan(["upload", rec["path"], remote], sid, session_input)
            data = payload.get("data") or {}
            if payload.get("code") not in (0, None):
                raise RuntimeError(str(payload.get("error") or payload)[:200])
            row = {**rec, "fsid": data.get("fsid", ""),
                   "saved_path": data.get("saved_path", ""),
                   "ts": int(time.time())}
            append_manifest(manifest, row)
            log(f"ok {name} ({rec['bytes']} B)")
            return True
        except Exception as exc:
            if attempt == retries:
                log(f"fail {name}: {exc}")
            else:
                time.sleep(3 * attempt)
    return False


def sync_once(args, sid: str, check_remote: bool) -> int:
    src = Path(args.src)
    canonical = scan(src, Path(args.index))
    manifest = Path(args.manifest)
    done = load_manifest(manifest)
    done_sha = {r.get("sha256") for r in done.values() if r.get("sha256")}
    remote = remote_names(args.remote, sid, args.session_input) if check_remote else set()

    pending = [rec for sha, rec in canonical.items()
               if sha not in done_sha and rec["name"] not in done
               and rec["name"] not in remote]
    pending.sort(key=lambda r: r["bytes"])

    log(f"candidates={len(canonical)} done={len(done)} remote={len(remote)} "
        f"pending={len(pending)}")
    if args.limit:
        pending = pending[: args.limit]
    if not pending:
        return 0

    ok = 0
    chunk = max(1, args.workers * 4)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for start in range(0, len(pending), chunk):
            if STOP.is_set():
                break
            batch = pending[start:start + chunk]
            futures = [pool.submit(upload_one, rec, manifest, args.remote, sid,
                                   args.session_input) for rec in batch]
            for fut in as_completed(futures):
                if fut.result():
                    ok += 1
            done_count = min(start + chunk, len(pending))
            log(f"progress {done_count}/{len(pending)} (ok={ok})")
    return ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="downloads/pdf")
    ap.add_argument("--index", default="downloads/index.csv")
    ap.add_argument("--remote", default=REMOTE_DIR)
    ap.add_argument("--manifest", default="downloads/.bdpan_uploaded.jsonl")
    ap.add_argument("--session-file", default="downloads/.bdpan_session")
    ap.add_argument("--session-input", default="要去重下载")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--sleep", type=int, default=600)
    ap.add_argument("--no-remote-check", action="store_true")
    ap.add_argument("--seed-index", action="store_true",
                    help="mark downloads/index.csv rows as already covered")
    args = ap.parse_args(argv)

    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())

    lock_path = Path(args.manifest + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fh = lock_path.open("w")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another sync process holds the lock; exiting")
        return 0

    if args.seed_index:
        n = seed_from_index(Path(args.index), Path(args.manifest))
        log(f"seeded {n} archive rows into the manifest")
        return 0

    sid = session_id(Path(args.session_file))
    log(f"session={sid} remote={args.remote} workers={args.workers}")
    if args.once:
        n = sync_once(args, sid, check_remote=not args.no_remote_check)
        log(f"done: {n} uploaded")
        return 0
    first = True
    while not STOP.is_set():
        try:
            sync_once(args, sid, check_remote=first and not args.no_remote_check)
            first = False
        except Exception as exc:
            log(f"round failed: {exc}")
        STOP.wait(args.sleep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
