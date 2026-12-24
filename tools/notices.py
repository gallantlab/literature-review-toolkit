#!/usr/bin/env python3
"""Find retractions, expressions of concern and corrections among a table's papers.

A retracted paper resolves and matches its claim like any other, so an OK verify
verdict says nothing about it. verify.py runs this scan on every row it checks.
Run it alone to refresh a finished corpus, since a notice can appear at any time:

  python3 tools/notices.py --rows rows.json                          # stamp `notices` on each row
  python3 tools/notices.py --rows ../*/rows.json --no-stamp --out notices.json   # report only

Sources, always asked live and never read from .record_cache/:
  CrossRef   the notices on each DOI's record (`updated-by`, which includes the
             Retraction Watch data), whether the DOI is itself a retraction notice
             (`update-to`), and a title that says the paper was retracted
  PubMed     the retractions, expressions of concern and errata it links to the
             paper, by DOI or PMID; it knows many errata CrossRef was never sent
  arXiv      a comment or abstract that says the paper was withdrawn, for a row
             with no journal DOI

Each row gets `notices`: the ids it was scanned under, the date, the sources that
could answer (`checked`), and the notices found (`items`). Empty `checked` means no
source could say (a DataCite DOI, a book), which is not the same as clean. A lookup
that fails leaves the row unstamped and the run exits 1; run it again.

A retracted paper, or one under an expression of concern, is deleted, never kept with
a reason. references.py --audit fails on one in any table, old or new, and that cannot
be acknowledged. To delete them:

  python3 tools/notices.py --rows rows.json --drop

--drop scans, takes those rows out of rows.json, keeps each whole row in
dropped_notices.json, and marks the paper excluded in candidates.json so a later search
cannot bring it back. Then it lists the project files that still name a deleted ref:
rewrite the text that cites it and rebuild those files. A corrected paper stays: spreadsheet.py
links its erratum in a column of its own, and families_figure.py gives it a button beside
"Open paper". Finding a notice does not change the exit status.
"""
import argparse
import datetime
import os
import re
import sys
import time
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import common

PHASE = "3"   # pipeline phase, read by tools/gen_docs.py for the tool index

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
FIELDS = "DOI,title,updated-by,update-to"
CROSSREF_BATCH = 100    # CrossRef takes 4-5 s per batch, almost whatever its size
CROSSREF_PAUSE = 0.5
PUBMED_BATCH = 150
# most serious first; "cleared" records an expression of concern that was lifted
KINDS = ("retraction", "concern", "correction", "cleared")
DELETE = ("retraction", "concern")                # a paper with one of these is deleted
DROPPED = "dropped_notices.json"

# "RETRACTED: ...", "[Retracted] ...", "WITHDRAWN: ...", "Notice of Retraction: ...".
# The separator is required, so a title that merely opens with the word is left alone.
RETRACTED_TITLE = re.compile(
    r"^\W*(?:(?:retracted|withdrawn|removed)(?:\s+(?:article|paper|chapter))?\s*[:\]]"
    r"|(?:notice\s+of\s+)?(?:retraction|withdrawal)(?:\s+(?:note|notice))?(?:\s+to)?\s*:)", re.I)
RETRACTED_CAPS = re.compile(r"^\W*(?:RETRACTED|WITHDRAWN)\b(?=.*[a-z])")
LIFTS_CONCERN = re.compile(r"\b(?:removal|retraction|withdrawal)\s+of\s+(?:(?:an?|the)\s+)?"
                           r"(?:editorial\s+)?expression\s+of\s+concern\b", re.I)
RETRACTS = re.compile(r"retract|withdraw|remov", re.I)
ARXIV_WITHDRAWN = re.compile(
    r"\b(?:paper|article|submission|manuscript|preprint|work)\s+(?:has\s+been|is|was)\s+"
    r"(?:\w+\s+)?withdrawn\b|^\W*withdrawn\b", re.I)


def kind_of(update_type):
    """A CrossRef update type -> one of KINDS, or None for one that is no notice
    against the paper (`new_version`)."""
    t = str(update_type or "").lower()
    if any(w in t for w in ("retract", "withdraw", "removal")):
        return "retraction"
    if "concern" in t:
        return "concern"
    if any(w in t for w in ("correct", "errat", "corrig", "addend", "clarif")):
        return "correction"
    return None


def title_retracted(title):
    title = common.MARKUP.sub("", title or "").strip()
    return bool(RETRACTED_TITLE.match(title) or RETRACTED_CAPS.match(title))


def _full_title(msg):
    return " ".join(str(t) for k in ("title", "subtitle") for t in (msg.get(k) or []))


def only_lifts_concern(title):
    """True for a notice whose title lifts an expression of concern and retracts nothing."""
    rest, n = LIFTS_CONCERN.subn("", title or "")
    return n > 0 and not RETRACTS.search(rest)


def crossref_items(msg, notice_title=None):
    """The notices on one CrossRef record, most serious first, one per kind and notice.

    Retraction Watch can type a notice that only LIFTS an expression of concern as a
    retraction. So on a paper that also has a concern, `notice_title(doi)` is asked for
    that notice's own title. One that only lifts the concern is dropped, and
    the concern becomes "cleared". When the title cannot be read (None), the retraction stands."""
    ups = [u for u in msg.get("updated-by") or [] if isinstance(u, dict) and kind_of(u.get("type"))]
    concern = any(kind_of(u["type"]) == "concern" for u in ups)
    items, lifted = {}, False
    for u in ups:
        kind, doi = kind_of(u["type"]), str(u.get("DOI") or "").lower()
        if (kind == "retraction" and concern and u.get("source") == "retraction-watch" and doi
                and notice_title and only_lifts_concern(notice_title(doi))):
            lifted = True
            continue
        date = ((u.get("updated") or {}).get("date-time") or "")[:10]
        it = items.setdefault((kind, doi), {"kind": kind, "type": u["type"], "doi": doi, "at": date,
                                            "sources": []})
        src = str(u.get("source") or "crossref")
        if src not in it["sources"]:
            it["sources"].append(src)
    if lifted:
        items = {k: dict(it, kind="cleared") if k[0] == "concern" else it for k, it in items.items()}
    for u in msg.get("update-to") or []:
        if isinstance(u, dict) and kind_of(u.get("type")) == "retraction":
            doi = str(u.get("DOI") or "").lower()
            items.setdefault(("retraction", doi), {
                "kind": "retraction", "type": "is itself a retraction notice", "doi": doi, "at": "",
                "sources": ["crossref"]})
    if not any(k == "retraction" for k, _ in items) and title_retracted(_full_title(msg)):
        items["retraction", ""] = {"kind": "retraction", "type": "title says retracted", "doi": "",
                                   "at": "", "sources": ["title"]}
    return sorted(items.values(), key=lambda it: KINDS.index(it["kind"]))


def _crossref_one(doi):
    """One DOI's CrossRef message, or None when CrossRef does not hold it."""
    try:
        return common.http_json(common.CROSSREF_API + urllib.parse.quote(doi))["message"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def _notice_title(doi):
    try:
        return _full_title(_crossref_one(doi) or {}) or None
    except Exception:
        return None    # unreadable: the caller lets the retraction stand


def crossref_scan(dois, workers=common.WORKERS):
    """{doi: items, or None when CrossRef does not hold it}, and the set that failed."""
    found, failed = {}, set()
    # a comma separates filters, so a DOI containing one cannot go in a batch
    singles = [d for d in dois if "," in d]
    plain = [d for d in dois if "," not in d]

    def batch(ds):
        q = urllib.parse.quote(",".join("doi:" + d for d in ds), safe=":,/")
        url = f"{common.CROSSREF_API.rstrip('/')}?rows={len(ds)}&select={FIELDS}&filter={q}"
        try:
            got = common.http_json(url, timeout=60)["message"]["items"]
        except Exception as e:
            if common.is_transient(e):
                # CrossRef is struggling: never answer that with 100 single lookups
                print(f"  [crossref] a batch of {len(ds)} failed: {type(e).__name__}: {e}", file=sys.stderr)
                failed.update(ds)
                return {}
            if len(ds) == 1:
                return {}
            half = len(ds) // 2          # one malformed DOI refuses its whole batch
            return {**batch(ds[:half]), **batch(ds[half:])}
        done[0] += len(ds)
        if len(plain) > 1000:
            print(f"  [crossref] {done[0]}/{len(plain)}", file=sys.stderr, flush=True)
        return {str(m.get("DOI") or "").lower(): m for m in got}

    msgs, done = {}, [0]
    # one at a time: CrossRef allows a filter query a concurrency of 1 (its
    # x-concurrency-limit header), and three at once made it throttle every batch
    for i in range(0, len(plain), CROSSREF_BATCH):
        msgs.update(batch(plain[i:i + CROSSREF_BATCH]))
        time.sleep(CROSSREF_PAUSE if i + CROSSREF_BATCH < len(plain) else 0)

    def one(d):
        # absent from a batch: another registry's DOI, an alias, or a batch that failed
        try:
            return d, _crossref_one(d), False
        except Exception:
            return d, None, True

    rest = singles + [d for d in plain if d not in msgs and d not in failed]
    for d, msg, bad in common.pmap(one, rest, workers):
        if bad:
            failed.add(d)
        else:
            msgs[d] = msg
    for d in dois:
        if d not in failed:
            m = msgs.get(d)
            found[d] = None if m is None else crossref_items(m, _notice_title)
    return found, failed


PUBMED_FILTER = ('"retracted publication"[pt] OR hasretractionin OR hasexpressionofconcernin '
                 "OR haserratumin")


def pubmed_items(rec):
    """The notices on one PubMed summary record ("Retraction in", "Erratum in", ...)."""
    out = []
    for x in rec.get("references") or []:
        kind, how = kind_of(x.get("reftype")), str(x.get("reftype") or "")
        if not kind or not how.lower().endswith(" in"):     # "Erratum for": this record IS the notice
            continue
        src = str(x.get("refsource") or "")
        m = re.search(r"\b10\.\d+/\S+", src)
        year = re.search(r"\b(?:19|20)\d\d\b", src)
        out.append({"kind": kind, "type": how[:-3], "doi": m.group(0).rstrip(".;,").lower() if m else "",
                    "pmid": str(x.get("pmid") or ""), "at": year.group(0) if year else "",
                    "on": str(rec.get("uid") or ""), "sources": ["pubmed"]})
    if "Retracted Publication" in (rec.get("pubtype") or []) and not any(
            it["kind"] == "retraction" for it in out):
        out.append({"kind": "retraction", "type": "Retracted Publication", "doi": "", "at": "",
                    "sources": ["pubmed"]})
    return out


def pubmed_scan(ids, sleep=0.4):
    """{id: items} for every DOI or PMID in `ids` that PubMed links to a notice, and
    the set whose lookup failed. NCBI allows 3 requests a second."""
    found, failed = {}, set()
    for i in range(0, len(ids), PUBMED_BATCH):
        part = ids[i:i + PUBMED_BATCH]
        terms = " OR ".join(f"{x}[uid]" if x.isdigit() else '"%s"[doi]' % x.replace('"', "") for x in part)
        try:
            data = urllib.parse.urlencode({"db": "pubmed", "retmode": "json", "retmax": 2 * len(part),
                                           "term": f"({terms}) AND ({PUBMED_FILTER})"}).encode()
            res = common.http_json(f"{EUTILS}/esearch.fcgi", data=data, timeout=60)["esearchresult"]
            if "idlist" not in res:
                raise ValueError(res.get("ERROR") or "no idlist")
            time.sleep(sleep)
            if res["idlist"]:
                recs = common.http_json(f"{EUTILS}/esummary.fcgi?db=pubmed&retmode=json&id="
                                        + ",".join(res["idlist"]))["result"]
                time.sleep(sleep)
                for pmid in res["idlist"]:
                    doi = next((str(a.get("value") or "").lower() for a in recs[pmid].get("articleids") or []
                                if a.get("idtype") == "doi"), "")
                    for x in (pmid, doi):
                        if x in part:
                            found[x] = pubmed_items(recs[pmid])
        except Exception as e:
            print(f"  [pubmed] {type(e).__name__}: {e}", file=sys.stderr)
            failed.update(part)
    return found, failed


def merge_items(items, more):
    """CrossRef's (or arXiv's) items plus PubMed's. One notice both know is one item;
    PubMed often gives no DOI, and then a notice of the same kind is taken as the same."""
    out = [dict(it, sources=list(it["sources"])) for it in items]
    for p in more:
        if p["kind"] == "concern" and any(it["kind"] == "cleared" for it in out):
            continue                     # PubMed keeps the link after the concern is lifted
        same = next((it for it in out if it["kind"] == p["kind"]
                     and (not p["doi"] or not it["doi"] or it["doi"] == p["doi"])), None)
        if same is None:
            out.append(dict(p, sources=list(p["sources"])))
            continue
        same["doi"] = same["doi"] or p["doi"]
        if p.get("pmid"):
            same["pmid"] = p["pmid"]
        if "pubmed" not in same["sources"]:
            same["sources"].append("pubmed")
    return sorted(out, key=lambda it: KINDS.index(it["kind"]))


def arxiv_items(entry):
    text = [entry.get("comment") or "", entry.get("title") or "", (entry.get("summary") or "")[:300]]
    if title_retracted(text[1]) or any(ARXIV_WITHDRAWN.search(t) for t in text):
        return [{"kind": "retraction", "type": "withdrawn from arXiv", "doi": "", "at": "",
                 "sources": ["arxiv"]}]
    return []


def scan(rows, asof, workers=common.WORKERS):
    """One `notices` stamp per row, in order; None where a lookup could not complete."""
    ids = []
    for r in rows:
        doi, aid = common.ids_of(r)
        m = common.ARXIV_DOI.match(doi)
        if m:
            doi, aid = "", aid or common.norm_arxiv(m.group(1)).lower()
        pmid = re.sub(r"\D", "", str(r.get("pmid") or ""))
        ids.append((doi, aid, pmid))
    # three separate hosts, so they are asked at the same time
    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(crossref_scan, list(dict.fromkeys(d for d, _, _ in ids if d)), workers),
                pool.submit(pubmed_scan, list(dict.fromkeys(d or p for d, _, p in ids if d or p))),
                pool.submit(common.arxiv_batch, [a for d, a, _ in ids if a and not d], cached=False)]
        (cr, cr_bad), (pm, pm_bad), (ax, ax_bad) = (j.result() for j in jobs)
    ax_bad = {a.lower() for a in ax_bad}
    ax = {a.lower(): e for a, e in ax.items()}
    out = []
    for r, (doi, aid, pmid) in zip(rows, ids):
        if doi in cr_bad or (doi or pmid) in pm_bad or (aid and not doi and aid in ax_bad):
            out.append(None)
            continue
        items, checked = [], []
        if doi and cr.get(doi) is not None:
            checked.append("crossref")
            items += cr[doi]
        if not doi and aid and aid in ax:
            checked.append("arxiv")
            items += arxiv_items(ax[aid])
        hit = pm.get(doi or pmid)
        if hit or (pmid and not doi):
            checked.append("pubmed")
        items = merge_items(items, hit or [])
        row_doi, row_aid = common.ids_of(r)
        out.append({"doi": row_doi, "arxiv": row_aid, "at": asof, "checked": checked, "items": items})
    return out


def current(row):
    """The row's `notices` stamp when it was made for its current ids, else None."""
    st = row.get("notices")
    return st if isinstance(st, dict) and common.stamp_ids(st) == common.ids_of(row) else None


def link_of(item):
    """The notice's own page; else the paper's PubMed page, which displays a notice that
    PubMed can cite only by journal and page; else ""."""
    if item.get("doi"):
        return "https://doi.org/" + item["doi"]
    pmid = item.get("pmid") or item.get("on")
    return f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else ""


def errata(row):
    """[{label, url}] for the row's published corrections, for the spreadsheet and the
    timeline. A correction posted under the paper's own DOI has no page of its own."""
    own = common.ids_of(row)[0]
    its = [it for it in (current(row) or {}).get("items") or []
           if it["kind"] == "correction" and link_of(it) and it.get("doi") != own]
    return [{"label": it["type"].replace("_", " ").capitalize()
             + (f" ({it['at'][:4]})" if it.get("at") else ""), "url": link_of(it)} for it in its]


def describe(item):
    s = item["type"].replace("_", " ")
    if item.get("at"):
        s += f" {item['at']}"
    if link_of(item):
        s += f", {link_of(item)}"
    return f"{s} ({', '.join(item['sources'])})"


def stamp_and_report(rows, keyf, asof, workers=common.WORKERS, stamp=True, where="", stamps=None):
    """Scan `rows` (or take their `stamps` from an earlier scan()), stamp each, print
    what was found. Returns (hits, failed refs)."""
    hits, failed, unchecked = [], [], 0
    for r, st in zip(rows, scan(rows, asof, workers) if stamps is None else stamps):
        if st is None:
            failed.append(r.get(keyf))
            if stamp:
                r.pop("notices", None)
            continue
        if stamp:
            r["notices"] = st
        unchecked += not st["checked"]
        if any(it["kind"] != "cleared" for it in st["items"]):
            hits.append({"table": where, "ref": r.get(keyf), "doi": st["doi"], "arxiv": st["arxiv"],
                         "apa": r.get("apa") or r.get("search_title") or "", "items": st["items"]})
    n = {k: sum(1 for h in hits if any(it["kind"] == k for it in h["items"])) for k in KINDS}
    print(f"\n  notices: {len(rows)} row(s): {n['retraction']} retracted / {n['concern']} with an expression "
          f"of concern / {n['correction']} corrected; retraction not checked for {unchecked} (no source "
          f"covers them)" + (f"; {len(failed)} lookup(s) FAILED" if failed else ""), file=sys.stderr)
    for h in hits:
        for it in h["items"]:
            if it["kind"] in DELETE:
                print(f"    ✗ {where}{' ' if where else ''}{h['ref']}: {describe(it)}\n"
                      f"        {h['apa'][:110]}", file=sys.stderr)
    return hits, failed


def to_delete(row):
    """The retraction or expression-of-concern items on a row's current stamp."""
    return [it for it in (current(row) or {}).get("items") or [] if it["kind"] in DELETE]


def drop_rows(rows, keyf, ledger, asof):
    """(rows kept, rows dropped). Each dropped paper is marked excluded in `ledger`
    (candidates.json, or None when the project has none)."""
    kept = [r for r in rows if not to_delete(r)]
    dropped = [r for r in rows if to_delete(r)]
    for r in dropped:
        doi = common.ids_of(r)[0]
        if ledger is not None and doi:
            c = ledger.setdefault(doi, {"title": r.get("search_title") or "", "sources": {}})
            c.update(decision="exclude", at=asof,
                     reason="deleted: " + "; ".join(describe(it) for it in to_delete(r)))
    return kept, dropped


def still_named(folder, ref, surname):
    """Files in `folder` (not its subfolders) that name a deleted ref or its author."""
    pat = re.compile(r"(?<![\w-])" + re.escape(str(ref)) + r"(?![\w-])"
                     + (r"|\b" + re.escape(surname) + r"\b" if surname else ""))
    out = []
    for name in sorted(os.listdir(folder)):
        if name.endswith((".html", ".py", ".md", ".json")) and name not in (DROPPED, "candidates.json"):
            with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as fh:
                if pat.search(fh.read()):
                    out.append(name)
    return out


def drop(path, rows, loaded, keyf, asof):
    """Delete the flagged rows of one stamped table. Returns how many."""
    here = os.path.dirname(os.path.abspath(path))
    lpath, dpath = os.path.join(here, "candidates.json"), os.path.join(here, DROPPED)
    ledger = common.load_optional_json(lpath, None)
    if not isinstance(ledger, dict):
        ledger = None       # a pre-ledger project's candidates.json is a plain list; leave it alone
    kept, dropped = drop_rows(rows, keyf, ledger, asof)
    if dropped:
        # the record is written first, so a failure after it can lose nothing
        common.dump_json(common.load_optional_json(dpath, []) + dropped, dpath)
    common.save_rows(path, kept, loaded)
    if dropped and ledger is not None:
        common.dump_json(ledger, lpath)
    for r in dropped:
        names = still_named(here, r.get(keyf), common.lead_surname(r.get("apa") or "") or "")
        print(f"  deleted {r.get(keyf)} from {path} (kept in {DROPPED}): {(r.get('apa') or '')[:90]}\n"
              f"    still named in: {', '.join(names) or 'no other file'}", file=sys.stderr)
    return len(dropped)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", nargs="+", required=True, help="one or more rows.json tables")
    ap.add_argument("--key", default=None, help="row key field (default: ref, else label)")
    ap.add_argument("--only", help="comma-separated refs: scan just these rows")
    ap.add_argument("--no-stamp", action="store_true",
                    help="report only; do not write `notices` onto the rows")
    ap.add_argument("--drop", action="store_true",
                    help="delete every retracted paper and every paper under an expression of concern")
    ap.add_argument("--out", help="write every notice found, and the refs that failed, as JSON")
    ap.add_argument("--workers", type=int, default=common.WORKERS,
                    help=f"single CrossRef lookups at once (default {common.WORKERS})")
    ap.add_argument("--asof", default=datetime.date.today().isoformat(), help="date written into stamps")
    args = ap.parse_args()
    if args.drop and args.no_stamp:
        ap.error("--drop writes rows.json; it cannot be combined with --no-stamp")
    if os.environ.get("LITREVIEW_EMAIL"):
        common.set_user_agent(os.environ["LITREVIEW_EMAIL"])
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    tables = []
    for path in args.rows:
        rows = common.load_json(path)
        loaded = os.path.getmtime(path)          # refuse to clobber a concurrent writer
        keyf = common.key_field(rows, args.key)
        todo = [r for r in rows if only is None or r.get(keyf) in only]
        tables.append((path, rows, loaded, keyf, todo))
    # one scan for every table: a paper that several tables share is looked up once
    stamps = iter(scan([r for t in tables for r in t[4]], args.asof, args.workers))
    hits, failed = [], []
    for path, rows, loaded, keyf, todo in tables:
        where = path if len(args.rows) > 1 else ""
        h, f = stamp_and_report(todo, keyf, args.asof, stamp=not args.no_stamp, where=where,
                                stamps=[next(stamps) for _ in todo])
        hits += h
        failed += [{"table": where, "ref": k} for k in f]
        if args.drop:
            drop(path, rows, loaded, keyf, args.asof)
        elif not args.no_stamp:
            common.save_rows(path, rows, loaded)
    if args.out:
        common.dump_json({"at": args.asof, "tables": args.rows, "hits": hits, "failed": failed}, args.out)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
