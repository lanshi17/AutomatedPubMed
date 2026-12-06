"""PubMed search -> CSV export in the format `pubmed_dl run` consumes.

The downloader is driven by a PubMed "Save CSV" export; this module produces
that file straight from E-utilities so a search can feed the pipeline without
a manual export:

    python -m pubmed_dl search --query-file query.txt --out data/pubmed_search.csv

Design notes:
  * Records are fetched as PubMed XML so accented titles/authors survive
    (MEDLINE text is ASCII-folded).
  * ESearch caps ``retstart`` at 10k, so large result sets are split by date.
  * The CSV columns and formatting match the web export byte-for-byte
    (title without the trailing period, authors with a final period or
    ", et al." when MEDLINE marks the list incomplete, zero-padded create
    date, citation built from TA/PubDate/Volume/Issue/Pages).
"""
from __future__ import annotations

import csv
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

__all__ = [
    "COLS",
    "DEFAULT_QUERY_ROOT",
    "fetch_rows",
    "corpus_pmids",
    "load_queries",
    "merge_corpus",
    "merge_files",
    "only_new",
    "search",
    "write_csv",
]

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
COLS = ["PMID", "Title", "Authors", "Citation", "First Author", "Journal/Book",
        "Publication Year", "Create Date", "PMCID", "NIHMS ID", "DOI"]
DEFAULT_QUERY_ROOT = Path("zip_src/fetal_us_genetic_20261026")
QUERY_NAMES = ("query", "query_broad", "query_cases")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_UA = "pubmed_dl/2.0 (mailto:yangzs@csu.edu.cn)"
_PAGE = 5000          # ESearch returns at most 10_000 per retstart
_SPLIT_AT = 9000      # split a term before it hits that ceiling
_FETCH_BATCH = 1500   # EFetch id list per request


def _params(**kw) -> dict:
    p = dict(kw, tool="pubmed_dl", email=os.environ.get(
        "PUBMED_DL_EMAIL", "yangzs@csu.edu.cn"))
    key = os.environ.get("NCBI_API_KEY") or os.environ.get("PUBMED_DL_API_KEY")
    if key:
        p["api_key"] = key
    return p


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_PROXY = urllib.request.build_opener()
# None = untried, True = usable, False = give up on direct for this process.
_direct_state: dict[str, bool | None] = {"ok": None}


def _force_proxy() -> bool:
    return os.environ.get("PUBMED_DL_NCBI_PROXY", "").lower() in ("1", "true", "yes")


def _request(endpoint: str, params: dict, *, post: bool = False,
             timeout: int = 180, tries: int = 6) -> str:
    url = f"{EUTILS}/{endpoint}"
    data = urllib.parse.urlencode(params).encode() if post else None
    if not post:
        url += "?" + urllib.parse.urlencode(params)
    last: Exception | None = None
    tried = 0

    def attempt(opener, cap: float) -> str | None:
        nonlocal last, tried
        tried += 1
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": _UA})
            with opener.open(req, timeout=cap) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - transient network/5xx/429
            last = exc
            return None

    # Direct egress is much faster when the campus route to NCBI is healthy but
    # can be blackholed for minutes; probe it briefly, then stay on the proxy.
    if not _force_proxy() and _direct_state["ok"] is not False:
        got = attempt(_DIRECT, min(timeout, 10.0))
        if got is not None:
            _direct_state["ok"] = True
            return got
        _direct_state["ok"] = False

    for n in range(max(1, tries)):
        got = attempt(_PROXY, timeout)
        if got is not None:
            return got
        time.sleep(min(8, 2 + 2 * n))
    raise RuntimeError(f"{endpoint} failed after {tried} tries: {last}")


def esearch_count(term: str) -> int:
    txt = _request("esearch.fcgi", _params(db="pubmed", term=term, retmax=0,
                                          retmode="json"))
    m = re.search(r'"count":"(\d+)"', txt)
    if not m:
        raise RuntimeError(f"esearch returned no count for: {term[:80]}")
    return int(m.group(1))


def _esearch_page(term: str, start: int, size: int) -> list[str]:
    txt = _request("esearch.fcgi", _params(db="pubmed", term=term, retstart=start,
                                          retmax=size, retmode="json"))
    try:
        chunk = txt.split('"idlist":[')[1].split(']')[0]
    except IndexError:
        return []
    return re.findall(r'"(\d{1,9})"', chunk)


def _ids_flat(term: str, total: int) -> list[str]:
    if total > 10_000:
        raise RuntimeError(f"result set of {total} hits cannot be paged without a date split")
    out: list[str] = []
    for start in range(0, total, _PAGE):
        out += _esearch_page(term, start, min(_PAGE, total - start))
        time.sleep(0.35)
    return out


def _fmt_month(index: int) -> str:
    """1-based month index -> 'YYYY/MM'."""
    year, month = divmod(index, 12)
    if month == 0:
        return f"{year - 1}/12"
    return f"{year}/{month:02d}"


def _ids_for(term: str, lo: str, hi: str, depth: int = 0) -> list[str]:
    """Split a result set by publication date until it fits one page window."""
    ranged = f'({term}) AND ("{lo}"[dp] : "{hi}"[dp])'
    total = esearch_count(ranged)
    if total == 0:
        return []
    if total <= _SPLIT_AT:
        return _ids_flat(ranged, total)
    if depth >= 12:
        raise RuntimeError(f"result set {lo}-{hi} still exceeds {_SPLIT_AT} hits")
    if lo == hi:
        if len(lo) == 4:  # one dense year: split into two half-years
            return (_ids_for(term, f"{lo}/01", f"{lo}/06", depth + 1)
                    + _ids_for(term, f"{lo}/07", f"{lo}/12", depth + 1))
        return _ids_flat(ranged, total)  # one month cannot be split further
    if len(lo) == 4:  # year granularity
        mid = (int(lo) + int(hi)) // 2
        return (_ids_for(term, lo, str(mid), depth + 1)
                + _ids_for(term, str(mid + 1), hi, depth + 1))
    # month granularity ("YYYY/MM")
    a = int(lo[:4]) * 12 + int(lo[5:7])
    b = int(hi[:4]) * 12 + int(hi[5:7])
    if b - a <= 0:
        return _ids_flat(ranged, total)
    mid = (a + b) // 2
    return (_ids_for(term, lo, _fmt_month(mid), depth + 1)
            + _ids_for(term, _fmt_month(mid + 1), hi, depth + 1))


def query_ids(term: str, *, ymin: int = 1800, ymax: int | None = None) -> list[str]:
    """All PMIDs matching one PubMed query (handles the 10k paging cap)."""
    ymax = ymax or datetime.now(timezone.utc).year
    return _ids_for(term.strip(), str(ymin), str(ymax))


# -- XML -> export row ------------------------------------------------------
def _text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return " ".join("".join(node.itertext()).split())


def _pubdate(issue: ET.Element | None) -> str:
    if issue is None:
        return ""
    pd = issue.find("PubDate")
    if pd is None:
        return ""
    med = _text(pd.find("MedlineDate"))
    if med:
        return re.sub(r"\s+", " ", med).strip()
    year = _text(pd.find("Year"))
    month = _text(pd.find("Month")) or _text(pd.find("Season"))
    day = _text(pd.find("Day"))
    if month.isdigit():
        month = MONTHS[int(month) - 1] if 1 <= int(month) <= 12 else month
    if day.isdigit():
        day = str(int(day))
    return " ".join(p for p in (year, month, day) if p)


def _authors(article: ET.Element) -> tuple[list[tuple[str, bool]], bool]:
    out: list[tuple[str, bool]] = []
    for author in article.findall("AuthorList/Author"):
        collective = _text(author.find("CollectiveName"))
        if collective:
            out.append((collective, True))
            continue
        last = _text(author.find("LastName"))
        initials = _text(author.find("Initials")) or _text(author.find("ForeName"))
        suffix = _text(author.find("Suffix")).rstrip(".")
        name = f"{last} {initials}".strip()
        if suffix:
            name += f" {suffix}"
        if name:
            out.append((name, False))
    alist = article.find("AuthorList")
    incomplete = alist is not None and (alist.get("CompleteYN") or "Y").upper() == "N"
    return out, incomplete


def _citation(journal: str, date: str, volume: str, issue: str, pages: str) -> str:
    cit = f"{journal}." if journal else ""
    if date:
        cit += (" " if cit else "") + date
    if volume or issue or pages:
        cit += ";"
        if volume:
            cit += volume
        if issue:
            cit += f"({issue})"
        if pages:
            cit += f":{pages}"
    if cit and not cit.endswith("."):
        cit += "."
    return cit


def _epub_date(article: ET.Element) -> str:
    """Electronic publication date as PubMed renders it in the citation."""
    node = article.find("ArticleDate")
    if node is None:
        return ""
    year = _text(node.find("Year"))
    month = _text(node.find("Month"))
    day = _text(node.find("Day"))
    if month.isdigit():
        month = MONTHS[int(month) - 1] if 1 <= int(month) <= 12 else month
    if day.isdigit():
        day = str(int(day))
    return " ".join(p for p in (year, month, day) if p)


def _make_row(*, pmid: str, title: str, author_items: list[tuple[str, bool]],
              incomplete: bool, journal: str, date: str, volume: str = "",
              number: str = "", pages: str = "", ids: dict[str, str] | None = None,
              doi_alt: str = "", entrez: str = "") -> dict:
    if title.endswith("."):
        title = title[:-1]
    authors = [name for name, _ in author_items]
    rendered = ""
    for i, (name, collective) in enumerate(author_items):
        if i == 0:
            rendered = name
        else:
            rendered += ("; " if collective else ", ") + name
    ids = ids or {}
    doi = ids.get("doi", "") or doi_alt
    pmcid = ids.get("pmc", "")
    if pmcid and not pmcid.upper().startswith("PMC"):
        pmcid = "PMC" + pmcid
    mid = ids.get("mid", "")
    if mid and not mid.upper().startswith("NIHMS"):
        mid = "NIHMS" + mid
    y, m, d = (entrez.split("/") + ["", "", ""])[:3]
    if y and m.isdigit() and d.isdigit():
        entrez = f"{y}/{int(m):02d}/{int(d):02d}"
    citation = _citation(journal, date, volume, number, pages)
    year = re.sub(r"\D", "", date)[:4] or re.sub(r"\D", "", entrez)[:4]
    return {
        "PMID": pmid,
        "Title": title,
        "Authors": (rendered + (", et al." if incomplete else "."))
                   if author_items else "",
        "Citation": (citation + (f" doi: {doi}." if doi else "")),
        "First Author": authors[0] if authors else "",
        "Journal/Book": journal,
        "Publication Year": year,
        "Create Date": entrez,
        "PMCID": pmcid,
        "NIHMS ID": mid,
        "DOI": doi,
    }


def _ids_of(node: ET.Element, path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for aid in node.findall(path):
        out[(aid.get("IdType") or "").lower()] = _text(aid)
    return out


def _entrez_of(node: ET.Element, path: str) -> str:
    for pubdate in node.findall(path):
        if (pubdate.get("PubStatus") or "").lower() == "entrez":
            return "/".join(_text(pubdate.find(k)) for k in ("Year", "Month", "Day"))
    return ""


def parse_xml(payload: bytes | str) -> list[dict]:
    """PubMed XML (rettype=abstract) -> export rows.

    Handles both journal articles (PubmedArticle) and book chapters
    (PubmedBookArticle, e.g. StatPearls), which share the export schema.
    """
    root = ET.fromstring(payload)
    rows: list[dict] = []

    for pa in root.findall("PubmedArticle"):
        mc = pa.find("MedlineCitation")
        article = mc.find("Article") if mc is not None else None
        if mc is None or article is None:
            continue
        pmid = _text(mc.find("PMID"))
        if not pmid:
            continue
        issue_el = article.find("Journal/JournalIssue")
        epub = _epub_date(article)
        row = _make_row(
            pmid=pmid,
            title=_text(article.find("ArticleTitle")) or _text(article.find("Book/BookTitle")),
            author_items=_authors(article)[0],
            incomplete=_authors(article)[1],
            journal=(_text(mc.find("MedlineJournalInfo/MedlineTA"))
                     or _text(article.find("Journal/Title"))),
            date=_pubdate(issue_el),
            volume=_text(issue_el.find("Volume")) if issue_el is not None else "",
            number=_text(issue_el.find("Issue")) if issue_el is not None else "",
            pages=_text(article.find("Pagination/MedlinePgn")),
            ids=_ids_of(pa, "PubmedData/ArticleIdList/ArticleId"),
            doi_alt=next((_text(el) for el in article.findall("ELocationID")
                          if (el.get("EIdType") or "").lower() == "doi"), ""),
            entrez=_entrez_of(pa, "PubmedData/History/PubMedPubDate"),
        )
        if epub:
            row["Citation"] += f" Epub {epub}."
        rows.append(row)

    for pb in root.findall("PubmedBookArticle"):
        bd = pb.find("BookDocument")
        if bd is None:
            continue
        pmid = _text(bd.find("PMID"))
        if not pmid:
            continue
        book = bd.find("Book")
        author_items, incomplete = _authors(bd)
        rows.append(_make_row(
            pmid=pmid,
            title=_text(bd.find("ArticleTitle")),
            author_items=author_items,
            incomplete=incomplete,
            journal=_text(book.find("BookTitle")) if book is not None else "",
            date=_pubdate(book),
            pages=_text(bd.find("Pagination/MedlinePgn")),
            ids=_ids_of(bd, "ArticleIdList/ArticleId"),
            doi_alt=next((_text(el) for el in bd.findall("ELocationID")
                          if (el.get("EIdType") or "").lower() == "doi"), ""),
            entrez=_entrez_of(pb, "PubmedBookData/History/PubMedPubDate"),
        ))
    return rows


def fetch_rows(pmids: list[str], *, batch: int = _FETCH_BATCH, log=None) -> list[dict]:
    rows: list[dict] = []
    for start in range(0, len(pmids), batch):
        chunk = pmids[start:start + batch]
        payload = _request("efetch.fcgi", _params(db="pubmed", id=",".join(chunk),
                                                 retmode="xml", rettype="abstract"),
                           post=True, timeout=300)
        got = parse_xml(payload)
        rows += got
        if log:
            log(f"  efetch {start + len(chunk)}/{len(pmids)} -> {len(got)} records")
        time.sleep(0.5)
    return rows


def write_csv(path: str | Path, rows: list[dict]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in COLS})
    return path


def load_queries(*, files: list[str | Path] | None = None,
                 root: str | Path | None = None,
                 terms: list[str] | None = None) -> list[tuple[str, str]]:
    """Collect (name, term) pairs from explicit terms/files or a query root."""
    queries: list[tuple[str, str]] = [(f"term{i + 1}", t.strip())
                                      for i, t in enumerate(terms or []) if t.strip()]
    for f in files or []:
        path = Path(f).expanduser()
        if not path.is_file():
            raise FileNotFoundError(path)
        queries.append((path.stem, path.read_text(encoding="utf-8").strip()))
    if not queries:
        root = Path(root or DEFAULT_QUERY_ROOT).expanduser()
        for name in QUERY_NAMES:
            path = root / f"{name}.txt"
            if path.is_file():
                queries.append((name, path.read_text(encoding="utf-8").strip()))
        if not queries:
            raise FileNotFoundError(
                f"no query files under {root}; pass --query/--query-file")
    return [(n, t) for n, t in queries if t]


def merge_corpus(corpus_csv: str | Path, rows: list[dict]) -> int:
    """Upsert rows into a corpus CSV (by PMID) and rewrite it sorted."""
    path = Path(corpus_csv)
    known: dict[str, dict] = {}
    if path.is_file():
        for row in csv.DictReader(path.open(encoding="utf-8-sig")):
            pmid = (row.get("PMID") or "").strip()
            if pmid:
                known[pmid] = row
    for row in rows:
        pmid = (row.get("PMID") or "").strip()
        if pmid:
            known[pmid] = row
    ordered = [known[k] for k in sorted(known, key=int)]
    write_csv(path, ordered)
    return len(ordered)


def merge_files(into: str | Path, *sources: str | Path) -> int:
    """Upsert every row of `sources` into the CSV `into` (by PMID)."""
    rows: list[dict] = []
    for src in sources:
        path = Path(src)
        if path.is_file():
            rows.extend(csv.DictReader(path.open(encoding="utf-8-sig")))
    return merge_corpus(into, rows)


def only_new(rows: list[dict], corpus_csv: str | Path) -> list[dict]:
    """Rows whose PMID is absent from an existing corpus CSV."""
    known = {r["PMID"].strip()
             for r in csv.DictReader(open(corpus_csv, encoding="utf-8-sig"))
             if r.get("PMID")}
    return [r for r in rows if r["PMID"].strip() not in known]


def corpus_pmids(corpus_csv: str | Path) -> set[str]:
    path = Path(corpus_csv)
    if not path.is_file():
        return set()
    return {r["PMID"].strip()
            for r in csv.DictReader(path.open(encoding="utf-8-sig"))
            if r.get("PMID")}


def search(queries: list[tuple[str, str]], out: str | Path, *,
           ymin: int = 1800, ymax: int | None = None,
           limit: int | None = None, known: set[str] | None = None,
           log=None) -> dict:
    """Run one or more PubMed queries and write a web-export-format CSV."""
    log = log or (lambda *_: None)
    all_ids: list[str] = []
    per_query: dict[str, int] = {}
    for name, term in queries:
        found = query_ids(term, ymin=ymin, ymax=ymax)
        per_query[name] = len(found)
        all_ids += found
        log(f"{name}: {len(found)}")
    unique = list(dict.fromkeys(all_ids))
    unique.sort(key=int)
    skipped = 0
    if known:
        before = len(unique)
        unique = [p for p in unique if p not in known]
        skipped = before - len(unique)
    if limit:
        unique = unique[:limit]
    log(f"union: {len(all_ids)} -> unique {len(unique)}"
        + (f" (skipped {skipped} already in corpus)" if skipped else ""))

    rows = fetch_rows(unique, log=log)
    rows.sort(key=lambda r: int(r["PMID"]))
    seen = {r["PMID"] for r in rows}
    missing = [p for p in unique if p not in seen]
    path = write_csv(out, rows)
    log(f"wrote {path}: {len(rows)} rows"
        + (f" ({len(missing)} PMIDs no longer in PubMed)" if missing else ""))
    return {"per_query": per_query, "union": len(all_ids), "unique": len(unique),
            "skipped": skipped, "written": len(rows), "missing": missing,
            "path": str(path), "rows": rows}
