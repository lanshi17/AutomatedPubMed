"""Automation glue: search -> CSV -> detached download shards.

`pubmed_dl search` is the pure "query to export CSV" step; this module turns
the CSV into running download workers so the whole chain can be started with
one command (see `pubmed_dl pipeline`).
"""
from __future__ import annotations

import csv
import os
import shlex
import subprocess
import sys
from pathlib import Path

__all__ = ["launch", "split_elsevier", "filter_new"]


def split_elsevier(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(non-Elsevier, Elsevier) by DOI prefix 10.1016."""
    els, rest = [], []
    for row in rows:
        (els if (row.get("DOI") or "").lower().startswith("10.1016/") else rest).append(row)
    return rest, els


def filter_new(rows: list[dict], corpus_csv: str | Path | None) -> list[dict]:
    if not corpus_csv or not Path(corpus_csv).is_file():
        return list(rows)
    known = {r["PMID"].strip()
             for r in csv.DictReader(open(corpus_csv, encoding="utf-8-sig"))
             if r.get("PMID")}
    return [r for r in rows if r["PMID"].strip() not in known]


def _loop_script(csv_path: Path, out: Path, shard: int, shards: int, port: int,
                 log_path: Path, hard_timeout: int, tries: int,
                 oa_first: bool, retry_failed: bool) -> str:
    flags = "".join((" --oa-first" if oa_first else "",
                     " --retry-failed" if retry_failed else ""))
    run = (f"{shlex.quote(sys.executable)} -u -m pubmed_dl run "
           f"--csv {shlex.quote(str(csv_path))} --out {shlex.quote(str(out))} "
           f"--shard {shard}/{shards} --port {port}{flags}")
    log = shlex.quote(str(log_path))
    body = [f"for a in $(seq 1 {tries}); do",
            f"  timeout {hard_timeout} {run} >> {log} 2>&1",
            f"  rc=$?; echo \"== try $a exit=$rc $(date)\" >> {log}",
            "  [ $rc -eq 0 ] && break",
            "  sleep 10",
            "done"]
    return "\n".join(body)


def launch(csv_path: str | Path, out: str | Path = "downloads", *,
           shards: int = 8, port: int = 9330, log_dir: str | Path | None = None,
           hard_timeout: int = 5400, tries: int = 8,
           profile_base: str | Path | None = None,
           oa_first: bool = True, retry_failed: bool = True,
           dry_run: bool = False, log=print) -> list[dict]:
    """Start one detached supervisor per shard; each restarts its worker on
    crash/timeout until the batch exits cleanly."""
    csv_path = Path(csv_path).expanduser().resolve()
    out = Path(out).expanduser().resolve()
    log_dir = Path(log_dir or (out / "logs")).expanduser().resolve()
    log_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.setdefault("PUBMED_DL_PROFILE_BASE",
                   str(Path(profile_base or "~/.cache/pubmed_dl_chrome").expanduser()))

    started: list[dict] = []
    for shard in range(shards):
        log_path = log_dir / f"search_s{shard}.log"
        script = _loop_script(csv_path, out, shard, shards, port + shard, log_path,
                              hard_timeout, tries, oa_first, retry_failed)
        info = {"shard": shard, "port": port + shard, "log": str(log_path),
                "cmd": script.replace("\n", " ; ")}
        if dry_run:
            log(f"[dry-run] {info['cmd']}")
        else:
            subprocess.Popen(["sh", "-c", script], env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            log(f"started shard {shard}/{shards} port {port + shard} -> {log_path}")
        started.append(info)
    return started
