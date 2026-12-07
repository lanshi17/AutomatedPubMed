"""Command line interface: python -m pubmed_dl <command>.

Thin formatting layer only; the pipeline itself lives in `pubmed_dl.api`.
"""
from __future__ import annotations

import argparse
import sys

from . import api


def cmd_run(args) -> int:
    extra = {"wall_wait_s": args.wall_wait} if args.wall_wait is not None else {}
    if args.browser_act is not None:
        extra["browser_act"] = args.browser_act or None
    res = api.download_csv(
        args.csv, args.out, prefix=args.prefix, only_pmcid=args.only_pmcid,
        shard=args.shard, limit=args.limit, retry_failed=args.retry_failed,
        attempt_walled=args.attempt_walled, oa_first=args.oa_first,
        interactive=args.interactive, display=args.display, port=args.port,
        log=print, **extra,
    )
    print("\n== batch result ==")
    for k, v in sorted(res.counts.items()):
        print(f"  {k:12s} {v}")
    return 0


def cmd_report(args) -> int:
    st = api.report(args.out, csv=args.csv)
    print("== overall ==")
    for k, v in sorted(st["counts"].items()):
        print(f"  {k:12s} {v}")
    print("\n== per DOI prefix ==")
    for pref, d in sorted(st["per_prefix"].items(), key=lambda kv: -sum(kv[1].values())):
        ok = d.get("ok", 0)
        total = sum(d.values())
        pct = 100.0 * ok / total if total else 0
        other = ", ".join(f"{k}:{v}" for k, v in d.items() if k != "ok")
        print(f"  {pref:12s} {ok:4d}/{total:<4d} ({pct:5.1f}%)  {other}")
    return 0


def cmd_login(args) -> int:
    """Open a visible browser on the user's desktop for manual sign-in/captcha."""
    cfg = api.make_config(args.out, display=":0", interactive=True)
    print("A Chrome window will open on your desktop.",
          "Complete any sign-in or 'I am human' check,",
          "then close the window when you are done.", sep="\n")
    b = api.start_browser(cfg)
    urls = args.urls or ["https://www.sciencedirect.com/"]
    for url in urls:
        b.goto(url, wait_ms=4000)
        print("opened:", url)
    print("\n请等到页面真正显示文章内容（不再出现“请稍候”/“Are you a robot?”）再回车。")
    input("Press Enter here when finished... ")
    status = {}
    for url in urls:
        try:
            ctx = b.context
            names = {c["name"] for c in ctx.cookies(url)} if ctx else set()
            status[url] = sorted(n for n in names if "clearance" in n or n in
                                 ("SD_REMOTEACCESS", "ANONRA_COOKIE", "KARGER_SessionId"))
        except Exception:
            status[url] = []
    b.close()
    print("session profile saved in", cfg.profile_dir)
    for url, names in status.items():
        passed = any("clearance" in n for n in names) or bool(names)
        print(f"  {'OK ' if passed else 'NO '} {url}  cookies={names}")
    return 0


def cmd_probe(args) -> int:
    """Probe a single DOI and print what the pipeline sees."""
    out = api.probe(args.doi, args.out, csv=args.csv, pmcid=args.pmcid or "",
                    title=args.title or "", display=args.display, port=args.port)
    print("status:", out["status"], "| source:", out["source"], "| detail:", out["detail"])
    if out["bytes"]:
        print("bytes:", out["bytes"], "magic:", out["magic"])
    return 0


def cmd_verify(args) -> int:
    """Re-check every recorded PDF: magic bytes, page count, title match."""
    res = api.verify(args.out, min_sim=args.min_sim, csv=args.csv)
    print(f"verified ok: {res['ok']}  suspect: {res['suspect']}  missing: {res['missing']}")
    for sim, doi, name in res["low"]:
        print(f"  sim={sim} {doi} {name}")
    return 0


def _dated(prefix: str) -> str:
    from datetime import datetime
    return f"data/{prefix}_{datetime.now().strftime('%Y%m%d')}.csv"


def cmd_search(args) -> int:
    """Query PubMed and write a web-export-format CSV (no downloads)."""
    from . import search as search_mod

    queries = search_mod.load_queries(files=args.query_file, root=args.query_root,
                                      terms=args.query)
    res = search_mod.search(queries, args.out, ymin=args.ymin, ymax=args.ymax,
                            limit=args.limit, log=print)
    print("\n== search ==")
    for name, n in res["per_query"].items():
        print(f"  {name:14s} {n}")
    print(f"  {'unique':14s} {res['unique']}")
    print(f"  {'written':14s} {res['written']}")
    if res["missing"]:
        print(f"  {'withdrawn':14s} {len(res['missing'])}")
    if args.corpus:
        new = search_mod.only_new(res["rows"], args.corpus)
        new_path = args.new_out or _dated("search_new")
        search_mod.write_csv(new_path, new)
        print(f"  {'not in corpus':14s} {len(new)} -> {new_path}")
    return 0


def cmd_pipeline(args) -> int:
    """Search -> CSV -> new-record delta -> detached download workers."""
    from . import pipeline as pipe_mod
    from . import search as search_mod

    out_csv = args.out_csv or _dated("pubmed_search")
    new_csv = args.new_csv or _dated("search_new")
    queries = search_mod.load_queries(files=args.query_file, root=args.query_root,
                                      terms=args.query)
    known = (search_mod.corpus_pmids(args.corpus)
             if args.only_new and args.corpus else None)
    res = search_mod.search(queries, out_csv, ymin=args.ymin, ymax=args.ymax,
                            limit=args.limit, known=known, log=print)
    new = pipe_mod.filter_new(res["rows"], args.corpus)
    els_csv = None
    queue = new
    if args.split_elsevier:
        queue, els = pipe_mod.split_elsevier(new)
        els_csv = args.elsevier_csv or _dated("search_new_elsevier")
        search_mod.write_csv(els_csv, els)
    search_mod.write_csv(new_csv, queue)
    if args.corpus_update:
        total = search_mod.merge_corpus(args.corpus_update, res["rows"])
        print(f"  corpus        {total:6d} -> {args.corpus_update}")

    print("\n== pipeline ==")
    print(f"  export        {res['written']:6d} -> {out_csv}")
    print(f"  new           {len(new):6d} (corpus {args.corpus})")
    if els_csv:
        print(f"  elsevier hold {len(els):6d} -> {els_csv}")
    print(f"  queue         {len(queue):6d} -> {new_csv}")
    if not queue:
        print("nothing new to download")
        return 0
    if args.no_launch:
        print("--no-launch: workers not started")
        return 0
    started = pipe_mod.launch(new_csv, args.out, shards=args.shards, port=args.port,
                              log_dir=args.log_dir, hard_timeout=args.hard_timeout,
                              dry_run=args.dry_run, log=print)
    print(f"  workers       {len(started)}")
    if els_csv:
        print("  Elsevier: run `python -m pubmed_dl login --urls "
              "https://www.sciencedirect.com/`, then")
        print(f"    python -m pubmed_dl run --csv {els_csv} --out {args.out} "
              f"--port 9380 --oa-first --retry-failed")
    return 0


def cmd_corpus_merge(args) -> int:
    """Append/updates rows from one or more CSVs into a rolling corpus file."""
    from . import search as search_mod

    n = search_mod.merge_files(args.into, *args.source)
    print(f"{n} rows -> {args.into}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="pubmed_dl")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="download PDFs for records in a PubMed CSV")
    r.add_argument("--csv", required=True)
    r.add_argument("--out", default="downloads")
    r.add_argument("--limit", type=int)
    r.add_argument("--prefix", help="comma separated DOI prefixes, e.g. 10.1002,10.1007")
    r.add_argument("--retry-failed", action="store_true")
    r.add_argument("--shard", help="i/n shard selector for parallel workers")
    r.add_argument("--oa-first", action="store_true",
                   help="try repositories/PMC before the publisher")
    r.add_argument("--only-pmcid", action="store_true",
                   help="only records that carry a PMCID")
    r.add_argument("--attempt-walled", action="store_true",
                   help="also try publishers known to wall this route")
    r.add_argument("--wall-wait", type=float, default=None,
                   help="seconds to wait for a JS challenge to clear (default 60)")
    r.add_argument("--browser-act", default=None,
                   help="browser-act browser name; empty string disables the backend")
    r.add_argument("--interactive", action="store_true", help="use display :0")
    r.add_argument("--display")
    r.add_argument("--port", type=int)
    r.set_defaults(func=cmd_run)

    rep = sub.add_parser("report", help="summarise the run")
    rep.add_argument("--out", default="downloads")
    rep.add_argument("--csv", help="also index PDFs on disk missing from state")
    rep.set_defaults(func=cmd_report)

    lg = sub.add_parser("login", help="open a visible browser to sign in / clear a captcha once")
    lg.add_argument("--out", default="downloads")
    lg.add_argument("--urls", nargs="*")
    lg.set_defaults(func=cmd_login)

    pr = sub.add_parser("probe", help="probe one DOI through the resolver")
    pr.add_argument("--doi", required=True)
    pr.add_argument("--csv")
    pr.add_argument("--pmcid")
    pr.add_argument("--title")
    pr.add_argument("--out", default="downloads")
    pr.add_argument("--display")
    pr.add_argument("--port", type=int)
    pr.set_defaults(func=cmd_probe)

    vf = sub.add_parser("verify", help="re-check downloaded PDFs")
    vf.add_argument("--out", default="downloads")
    vf.add_argument("--min-sim", type=float, default=0.35)
    vf.add_argument("--csv", help="reconcile disk files before verifying")
    vf.set_defaults(func=cmd_verify)

    sr = sub.add_parser("search", help="query PubMed and export a CSV (no downloads)")
    sr.add_argument("--out", required=True, help="CSV path to write")
    sr.add_argument("--query", action="append", help="PubMed query (repeatable)")
    sr.add_argument("--query-file", action="append", help="file with a query (repeatable)")
    sr.add_argument("--query-root", help="directory with query.txt/query_broad.txt/query_cases.txt")
    sr.add_argument("--ymin", type=int, default=1800)
    sr.add_argument("--ymax", type=int)
    sr.add_argument("--limit", type=int, help="first N PMIDs (smoke tests)")
    sr.add_argument("--corpus", help="existing corpus CSV: also write the PMID delta")
    sr.add_argument("--new-out", help="where to write the delta CSV")
    sr.set_defaults(func=cmd_search)

    pl = sub.add_parser("pipeline", help="search PubMed, export CSV, start downloads")
    pl.add_argument("--out", default="downloads", help="download/state directory")
    pl.add_argument("--out-csv", help="search export path (default data/pubmed_search_<date>.csv)")
    pl.add_argument("--new-csv", help="queue path (default data/search_new_<date>.csv)")
    pl.add_argument("--elsevier-csv", help="Elsevier hold path")
    pl.add_argument("--corpus", default="data/pubmed_search_plus_zip.csv",
                    help="existing corpus used for the new-record delta")
    pl.add_argument("--query", action="append")
    pl.add_argument("--query-file", action="append")
    pl.add_argument("--query-root")
    pl.add_argument("--ymin", type=int, default=1800)
    pl.add_argument("--ymax", type=int)
    pl.add_argument("--limit", type=int)
    pl.add_argument("--shards", type=int, default=8)
    pl.add_argument("--port", type=int, default=9330)
    pl.add_argument("--log-dir")
    pl.add_argument("--hard-timeout", type=int, default=5400,
                    help="seconds before a stuck worker is killed and restarted")
    pl.add_argument("--split-elsevier", action=argparse.BooleanOptionalAction,
                    default=True, help="hold 10.1016 records for a cleared SD session")
    pl.add_argument("--only-new", action="store_true",
                    help="skip records already in --corpus before fetching metadata")
    pl.add_argument("--corpus-update",
                    help="merge this run's export into a rolling corpus CSV")
    pl.add_argument("--no-launch", action="store_true")
    pl.add_argument("--dry-run", action="store_true", help="print worker commands only")
    pl.set_defaults(func=cmd_pipeline)

    cm = sub.add_parser("corpus-merge", help="upsert CSV rows into a corpus file")
    cm.add_argument("--into", required=True)
    cm.add_argument("--from", dest="source", action="append", required=True)
    cm.set_defaults(func=cmd_corpus_merge)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
