#!/usr/bin/env python3
"""Canon: rebuild each verified row's reference as APA-7 from its DOI or arXiv id, and audit the table.

A reference's text must never be trusted from a search agent's memory (topic
mode) or from OpenAlex's light metadata (lab mode). So each `apa` is rebuilt
through ONE formatter from the authoritative record: CrossRef for a DOI, the
arXiv API for an arXiv id. When CrossRef has no such DOI, DataCite is tried,
because Zenodo, figshare, OSF and Dryad register software, data-set and some
preprint deposits there. When a row has both a journal DOI and an arXiv id, the
journal DOI wins, because a published paper is cited by its version of record.

Canon rebuilds only a row whose verify stamp is OK (or overridden with a reason)
for its current ids, so it never prints a wrong paper in a correct format. It
names every row it did not rebuild: not verified, a DOI no registry has, a source
with no usable record (the old apa is kept), or a fetch that failed twice.

Pipeline position:
  topic mode:  merge_lanes.py -> verify.py --rows -> references.py
  lab  mode:   lab_corpus.py -> verify.py --rows -> references.py

INPUT: a JSON list of rows. Each row needs a key (default "ref", else "label")
and a DOI (a `doi` field or a `https://doi.org/...` link) and/or an `arxiv` id.
An optional `venue` is used only as a last-resort fallback (lab mode passes the
OpenAlex venue). A row with neither id keeps its `apa` and is listed for a check
by hand (handcheck.py).

  python3 tools/references.py --rows rows.json --email you@inst.edu   # canon, in place
  python3 tools/references.py --rows rows.json --audit                # report only
  python3 tools/references.py --rows rows.json --list-acks            # unacknowledged warnings
  python3 tools/references.py --rows rows.json --repair               # offline string repair
  python3 tools/references.py --rows rows.json --adopt-published      # rows flagged published-version

Canon rewrites each rebuilt row's `apa` (and its `link` to the DOI URL), stamps
`canonical_at`, and prints the audit. --audit prints the audit and writes
nothing, and exits 1 on any defect. On a gated table (see the reference gates
below), the audit also applies the reference gates: the verify stamp, the hand
check, the summary check, the candidate ledger, and an acknowledgment in
audit_acks.json for every warning. spreadsheet.py runs this same audit. Canon
needs --email or LITREVIEW_EMAIL; --audit, --list-acks and --repair make no
network request and do not.

OUTPUT. Each rebuilt `apa` is APA-7 from CrossRef, DataCite or the arXiv API, with:
  - the full author list (more than 20 authors: the first 19, an ellipsis, the last);
  - correct initials and name particles (de Heer), and fixed casing
    (ANDERSON -> Anderson);
  - HTML unescaped, and all-caps titles sentence-cased;
  - a real venue, including the preprint servers CrossRef leaves blank (bioRxiv,
    PsyArXiv, arXiv, or arXiv's journal_ref when present).
A DataCite-registered software, data-set or preprint DOI that CrossRef does not
hold (Zenodo, figshare, OSF, Dryad) is written as
    Authors (Year). Title (Version v) [Data set|Computer software|Preprint]. Publisher.
The bracket and version are left out when DataCite has none. A creator with no
given name is split when that is safe: "Jagroop Singh Doad" or "Doad J S" gives
"Doad, J. S.", and "Kim J-H" gives "Kim, J.-H.". A `familyName` is the surname
when `name` contains it as a whole word. A name is never split on trailing
initials, into a one-letter surname, or from a 3-4 letter capitalized word
("Collins AGE", "Hao CHEN"). A creator kept whole is flagged
datacite-unsplit-author:<name>. A record that is not software or a data set, or
whose publisher is "Unpublished", is flagged datacite-deposit. Both are stored as
the row's `canon_warnings`, and each must be acknowledged in the audit.

--audit fails on formatting defects:
  - a missing author or year, or `et al.` in the author list;
  - an HTML entity or markup tag, `?.` or `!.`, or a U+2010/U+2011 hyphen;
  - a malformed initial (`L. (.`, `J. -.`);
  - punctuation glued to the next word, or a `?` where a quote or dash belongs
    (text inside a URL is ignored, so an OpenReview `forum?id=` link passes);
  - U+FFFD mojibake;
  - a truncated or empty venue;
  - an uppercase title (three or more all-caps words in a row, one of them a word of
    6+ letters with no hyphen, or five in a row; acronym runs such as
    "DSM-III-R (SCID): II" pass);
  - a hand fix that is no longer in the row (hand-fix-lost, below).
A DOI-less book or report is not a formatting defect. It is listed for a check by
hand, which a gated table requires (handcheck.py).

--audit warns on the cases that need a human verdict:
  - near-duplicate titles, usually a preprint and its published version with
    different DOIs. Keep the version of record, and re-check any in-text citation
    whose year changes;
  - multi-word surnames, which may be real (Lambon Ralph) or given names CrossRef
    folded into the surname (Thomas Yeo). A leading initial in the surname
    (A. Moffat) is unambiguous and repaired automatically;
  - one-letter surnames (S, D. J.), almost always an initial split off as the
    surname. Acknowledge a real one (O) as single-letter-surname:<name>;
  - a footnote digit glued to the title;
  - a deposit-year conflict, where the DOI encodes a different year (back-file
    digitization re-dates old papers);
  - a cached `year` field that disagrees with `apa`.
On a legacy table, warnings are only reported. On a gated table, each warning
must be acknowledged, or the audit fails. --list-acks lists the warnings still
open, and --ack REF:WARNING_ID --reason TEXT records one in audit_acks.json
({ref: {warning_id: reason}}), refusing a warning that is not open now.

Reference gates. A table is gated once any row carries a verify stamp, or was
built or canonicalized on or after the gates date (common.GATES_SINCE). On a
gated table the audit also fails:
  - a row with a DOI or arXiv id that is not verified OK for its current ids;
  - a DOI-less row with no valid hand check, or whose `apa` changed since it;
  - a row with no summary (no-summary);
  - a summary with no summary check for its current text and ids, one judged
    unsupported, or one checked against an abstract judged not the paper's
    (abstract-wrong);
  - a `link` that is not the row's DOI;
  - a pending candidate in candidates.json, or an included candidate that is not
    in the table.
It also adds warnings to acknowledge:
  - no candidate ledger;
  - an xref or forward run that is missing or did not finish, or that read fewer
    papers than the table now has (not counting the candidates the passes added);
  - a row verified only against its own canonical `apa`;
  - a verified row that canon could not rebuild;
  - each canon warning;
  - a summary with no abstract to check it against.

Hand fixes. Some registry records are wrong in ways canon cannot fix (a split
compound surname, two authors packed into one, a missing subtitle or year).
Mojibake is flagged, not fixed, because the original character is lost. Because
canon re-fetches on every run, it would undo a fix typed into `apa`. So such a
fix lives in hand_fixes.json beside --rows (--hand-fixes), with "old" the damaged
text, "new" the final text and "why" its source: {ref: [{"old", "new", "why"}]}
(common.load_hand_fixes). Write "new" in its final form, sentence case included.
Canon, --repair and `sentence_case.py --apply` re-apply every fix after they
write. Canon and --repair exit 1 on a fix that no longer matches its row. The
audit fails a row whose fix is gone (hand-fix-lost).

--repair fixes pure string damage (markup, Unicode hyphens, `?.` and `!.`)
without re-fetching, so earlier hand edits survive. Use it on an old corpus
instead of a full re-run. Canon stamps each rebuilt row with `canonical_at`,
which common.write_rows checks before overwriting. --repair adds that stamp only
on a legacy table: on a gated table the stamp means "rebuilt from a verified
source", which a string repair is not.

arXiv ids are fetched in batches of 50 (one request per 50 rows, 3 s apart, as
arXiv asks), never one per row. A row whose fetch fails gets a second try at the
end of the run, after --retry-wait. `--only A-01,B-02` rebuilds just those rows
and leaves every other row as it is (the targeted re-canon).

Exit 1 when the audit fails, any row was not rebuilt (not verified, a DOI no
registry has, or a failed fetch), or a hand fix is stale, so a bad reference
cannot ship.
"""
import argparse
import datetime
import difflib
import os
import re
import sys
import time
import urllib.error

import candidates
import common
import notices
from common import ARXIV_DOI, build_apa, clean_venue, doi_of, person, split_name

PHASE = "3f"   # pipeline phase, read by tools/gen_docs.py for the tool index


# ---- authoritative sources ------------------------------------------------
# Both readers live in common (crossref_record / arxiv_entries) and are shared
# with verify.py and xref.py; this file only turns a record into an APA string.
def crossref_apa(r):
    """APA string for one crossref_record(): a chapter names its book, not its
    series; a whole book names its publisher."""
    if r.get("whole_book") and r.get("publisher") and not r.get("journal"):
        return common.build_book_apa(r["people"], r["year"], r["title"], r["publisher"])
    if r.get("book"):
        return common.build_chapter_apa(r["people"], r["year"], r["title"], r["book"],
                                        r["pages"], r.get("publisher"))
    return build_apa(r["people"], r["year"], r["title"], r["journal"],
                     r["volume"], r["issue"], r["pages"])


def crossref(doi, fallback_venue=""):
    """{apa, venue, source} from CrossRef, or None with no usable authors. A
    preprint whose server records a published version also gets the warning
    `published-version`: the row should cite that DOI (move it, then verify and
    canon it again)."""
    r = common.crossref_work(doi, fallback_venue)
    if not r or not r["people"]:
        return None
    venue = r["book"] or r["journal"]
    if not venue and r.get("whole_book"):
        venue = common.clean_publisher(r["publisher"])
    out = {"apa": crossref_apa(r), "venue": venue, "source": "crossref"}
    if r.get("published_as"):
        out["warn"] = ["published-version"]
        out["warn_text"] = {"published-version": (
            f"a preprint published as {r['published_as']}: move the row with --adopt-published, then "
            "run verify.py and references.py with --only on it")}
    return out


def datacite(doi, fallback_venue=""):
    """APA for a DataCite-registered deposit (Zenodo/figshare/OSF/Dryad software,
    data set or preprint) -- the same contract as crossref(): None on a record
    with no usable authors, else {apa, venue, source}, plus `warn` (warning ids)
    and `warn_text` ({id: text}) when the apa needs a human look: a creator name
    DataCite gave no given name for and that could not be split safely
    (`datacite-unsplit-author:<name>`: a group, or a person printed given-name-
    first?), and `datacite-deposit` for anything but software or a data set (or
    a deposit whose publisher is "Unpublished"): a repository copy of a paper,
    which should cite the version of record's DOI when one exists. canon_rows
    stores these on the row as `canon_warnings`, and the audit makes each an
    acknowledgeable warning."""
    r = common.datacite_work(doi, fallback_venue)
    if not r or not r["people"]:
        return None
    apa = common.build_datacite_apa(r["people"], r["year"], r["title"], r["version"],
                                    r["resource_type"], r["publisher"])
    out = {"apa": apa, "venue": r["journal"], "source": "datacite"}
    notes = {}
    for name in r.get("unsplit") or []:
        notes[f"datacite-unsplit-author:{name}"] = (
            f"DataCite gives creator '{name}' no given name and it could not be split: confirm it "
            "is a group, not a person printed given-name-first (fix the apa by hand if it is)")
    kind, pub = r.get("resource_type") or "", (r.get("publisher") or "").strip()
    if kind not in ("Software", "Dataset") or pub.lower() == "unpublished":
        notes["datacite-deposit"] = (f"a repository copy (DataCite {kind or 'unknown type'}, "
                                     f"{pub or 'no publisher'}); cite the version of record's DOI "
                                     "if one exists")
    if notes:
        out["warn"], out["warn_text"] = list(notes), notes
    return out


def _crossref_or_datacite(doi, fallback_venue=""):
    """A journal DOI's canonical record: CrossRef first, then DataCite on a
    clean CrossRef 404 (Zenodo/figshare/OSF/Dryad software and data-set DOIs are
    registered with DataCite, not CrossRef). A non-404 CrossRef failure, or a
    404 from DataCite too, propagates -- canonical()'s own except clauses cover
    both: a 404 from BOTH registries is still "DOI does not exist"."""
    try:
        return crossref(doi, fallback_venue)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        return datacite(doi, fallback_venue)


def arxiv(aid, fallback_venue="", entries=None):
    """APA from the arXiv record; `entries` is a common.arxiv_batch() prefetch
    (else this one id is fetched on its own)."""
    na = common.norm_arxiv(aid)
    e = (entries if entries is not None else common.arxiv_fetch([aid])).get(na)
    if not e:
        return None
    people = [person(*split_name(name)) for name in e["authors"]]
    # a published paper often records its venue in arXiv's journal_ref
    journal = e["journal_ref"] or clean_venue(fallback_venue) or "arXiv"
    apa = build_apa(people, e["year"], e["title"], journal)
    return {"apa": apa, "venue": journal, "source": "arxiv"}


def route(row):
    """(journal_doi, arxiv_id) the row is canonicalized from; at most one is set.

    A real (non-arXiv) DOI is the version of record: prefer CrossRef over the
    arXiv preprint even when the row carries both, so a published paper is cited
    by its journal version rather than its preprint. arXiv is used only when
    there is no journal DOI (preprint-only rows) or the DOI is itself an arXiv DOI."""
    doi = doi_of(row)
    aid = (row.get("arxiv") or "").strip()
    am = ARXIV_DOI.match(doi or "")
    if am:
        aid = aid or am.group(1)
    journal_doi = doi if (doi and not am) else ""
    return journal_doi, ("" if journal_doi else aid)


def canonical(row, arxiv_cache=None):
    """Return {apa, link, source, ...} rebuilt from the authoritative source, or
    None if there is no DOI/arxiv to rebuild from (or the source has no usable
    record). `arxiv_cache` is an (entries, errored) common.arxiv_batch() result;
    an id in `errored` is reported as a fetch error, never as a miss."""
    doi = doi_of(row)
    journal_doi, aid = route(row)
    fv = row.get("venue", "")
    try:
        if journal_doi:
            r = _crossref_or_datacite(journal_doi, fv)
        elif aid:
            if arxiv_cache is not None:
                entries, errored = arxiv_cache
                if common.norm_arxiv(aid) in errored:
                    return {"error": "arXiv batch could not complete (rate-limit/network)",
                            "source": "error"}
                r = arxiv(aid, fv, entries)
            else:
                r = arxiv(aid, fv)
        elif doi:
            r = _crossref_or_datacite(doi, fv)
        else:
            return None
    except urllib.error.HTTPError as e:
        if e.code == 404 and (journal_doi or not aid):
            # CrossRef has no such DOI: not a fetch to retry, a reference to fix
            return {"error": "DOI does not exist (404)", "source": "missing"}
        return {"error": f"{type(e).__name__}: {e}", "source": "error"}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}", "source": "error"}
    if r and doi:
        r["link"] = f"https://doi.org/{doi}"
    return r


def stamp_canonical(row, asof):
    """Mark a row as canonical (rebuilt or repaired on `asof`). common.write_rows
    reads this stamp to refuse an upstream emitter's overwrite of the live table."""
    row["canonical_at"] = asof


# ---- quality gate ---------------------------------------------------------
def doi_year(doi):
    """A 4-digit year embedded in a DOI suffix, else None.

    Publishers that digitized a back catalog often deposit the DIGITIZATION
    year as the issued date while leaving the true year in the DOI string
    (Wiley's `10.1111/j.1439-0310.1943.tb00655.x` is a 1943 paper deposited as
    2010). Only years in a plausible publishing range are returned."""
    # Deliberately NARROW: only the Wiley legacy back-file shape `.<year>.tb<n>`,
    # which is where this error class actually comes from. A looser scan matches
    # page numbers (`science.167.3926.1745`), article ids (`nrn1606`, `nmeth.1694`)
    # and ISSN fragments (`s1874-6055`) and is pure noise.
    m = re.search(r"\.(1[89]\d\d|20[0-4]\d)\.tb\d", str(doi or ""), re.I)
    return int(m.group(1)) if m else None


def deposit_year_conflict(doi, apa):
    """Warn when the DOI's embedded year disagrees with the reference's year.

    Returns a message or None. Three real cases in one corpus: Seyfarth 1991
    deposited as 2008, Lorenz 1943 and Schleidt 1962 both deposited as 2010."""
    dy = doi_year(doi)
    ay = common.year_of(apa)
    if dy and ay and abs(dy - ay) > 1:
        return (f"deposit-year: DOI encodes {dy} but the reference says {ay} — "
                "likely a publisher back-file/digitization date; verify by hand")
    return None


def cached_year_conflict(row):
    """Pre-canon emitters often cache a `year` field next to the apa. Canon
    rewrites the apa but nothing re-checked the cache, and a page that prefers
    the cache (`r.get("year") or year_of(apa)`) then trusts a stale copy —
    five corpora had already diverged when this warning was added. Reported as
    a warning, not a defect: only a human can say which value is right."""
    cached = row.get("year")
    apa_year = common.year_of(row.get("apa", ""))
    if cached in (None, "") or apa_year is None:
        return None
    try:
        cached_int = int(str(cached).strip())
    except ValueError:
        return f"cached year {cached!r} is not a year (apa says {apa_year})"
    if cached_int != apa_year:
        return (f"cached year {cached_int} != apa year {apa_year} — "
                "fix whichever is wrong, or delete the stale cache field")
    return None


def audit(apa, has_source):
    """Return (defects, notes). `defects` are real formatting errors that must
    fail the build; `notes` are non-fatal (a well-formed book/report with no DOI
    can't be auto-rebuilt, but is still a valid reference)."""
    defects, notes = [], []
    if not has_source:
        notes.append("no DOI/arxiv — manual ref (verify by hand)")
    # One grammar for the whole toolkit (common.parse_apa): it accepts APA-7's
    # 2025a/2025b year suffix, so same-author/same-year works can be expressed.
    parts = common.parse_apa(apa)
    if not parts:
        defects.append("no-year")
    if apa.startswith("Anon.") or (parts and not parts["authors"]):
        defects.append("no-authors")
    # "et al." is a defect in an AUTHOR LIST and an ordinary word in a TITLE:
    # Nature titles its Matters Arising replies "<Author> et al. reply". So look
    # only at the author segment, falling back to the whole string when the APA
    # grammar cannot parse the reference (no author segment to narrow to, and a
    # malformed reference is exactly where an abbreviated list hides).
    if " et al" in (parts["authors"] if parts else apa):
        defects.append("et-al (should list all authors)")
    if "&amp;" in apa or "&#x" in apa or "&lt;" in apa or "&gt;" in apa:
        defects.append("html-entity")
    if common.MARKUP.search(apa):
        # CrossRef deposits JATS markup inside titles (<scp>SMALL CAPS</scp>, <i>);
        # the entity check above cannot see a literal tag.
        defects.append("markup-tag (JATS/HTML left in the reference)")
    if re.search(r"[?!]\.", apa):
        defects.append("double-terminal-punctuation (a title ending in ? or ! takes no period)")
    if parts:
        t = parts["title"]
        # a comma inside a spaceless parenthesized/bracketed term is notation, not
        # stripped markup ("Factor(U,T)", "[0,1]", "f(x,y)"). So is a separator
        # inside a spaceless token that carries an interior capital or digit: mouse
        # strain nomenclature writes a mixed background as "FVB;B6", and stripped
        # markup never produces that shape, because the word it glued is prose.
        bare = re.sub(r"[(\[][^\s()\[\]]*[)\]]", "", t)
        bare = re.sub(r"\b[A-Za-z]+[A-Z0-9][A-Za-z0-9]*[,;][A-Za-z0-9]+[A-Z0-9][A-Za-z0-9]*\b", "", bare)
        if re.search(r"[,;](?=[A-Za-z])", bare):
            # a comma or semicolon with no space after it: CrossRef's JATS markup
            # was stripped without a separator ("marine mollusc,Tritonia")
            defects.append("missing-space (punctuation glued to the next word)")
        elif re.search(r"[a-z](" + "|".join(sorted(common.GENERA)) + r")\b", t):
            # same bug where the tag wrapped a genus ("cockroachPeriplaneta")
            defects.append("missing-space (a genus is glued to the preceding word)")
    no_url = re.sub(r"https?://\S+", "", apa)
    # A '?' GLUED to a letter is unambiguously a smart quote or dash the source
    # could not encode (Wehner 1987 came back as "?Matched filters? ?neural
    # models"). Nothing correctly typeset looks like that, so it stays a defect.
    # A URL's query string is not prose: a hand-checked ICLR reference ending
    # "openreview.net/forum?id=HkEI22jeg" failed here (2026-10-07).
    if re.search(r"\?[A-Za-z]", no_url):
        defects.append("mangled-punct (a '?' glued to a letter — a quote or dash the source lost)")
    elif re.search(r"\s\?\s", no_url):
        # A '?' with a space on BOTH sides is genuinely ambiguous, and no rule on
        # the APA string can resolve it: French typography spaces the mark before
        # a question ("... et apres ? Medecine/Sciences") and a mojibaked em dash
        # between two clauses ("Matched filters ? Neural models") parse the same
        # way, terminal and all. A 2026-11-05 exception tried to tell them apart
        # by shape and silently excused the mojibake it was meant to catch. So
        # this is a warning instead: a human reads the published title and records
        # the answer with --ack, which a re-canon cannot undo. A real question mark
        # is followed by a space or a bracket, so "What is (was?) the pattern?" is
        # fine and never reaches here.
        notes.append("spaced-question-mark: a ' ? ' is either French typography (correct) "
                     "or a mojibaked quote/dash (wrong) — check the published title")
    if "‐" in apa or "‑" in apa:
        defects.append("unicode-hyphen (U+2010/U+2011 in a name — normalize to ASCII '-')")
    if re.search(r"\(\.|\[\.", apa):
        # a used name in parentheses initialized literally: 'L. (Renzo)' -> 'L. (.'
        defects.append("malformed-initial (a bracket was initialized as a name)")
    if re.search(r"\b[A-Z]\. -\.", apa):
        # a hyphenated given name deposited with its second part missing:
        # CrossRef's "Jean-" for Jean-Baptiste Poline initializes to 'J. -.'
        defects.append("malformed-initial (hyphenated given name missing its second part)")
    if "�" in apa:
        # U+FFFD replacement char = mojibake the source (often CrossRef) stored with
        # broken encoding; the original glyph is unrecoverable, so flag for a hand fix.
        defects.append("replacement-char (U+FFFD mojibake — fix by hand)")
    if re.search(r"\.\s+[A-Z]\.\s*$", apa):
        defects.append("single-letter venue (truncated)")
    # A footnote marker digit glued to the last title word ("psychological
    # science1", "BOLD fMRI1"): CrossRef keeps the superscript as plain text. Only
    # a lowercase letter followed by a single digit at the END of the title is
    # flagged, so area names (V1, S1, M1) and "area 3b" pass. A warning, because a
    # real title can end that way ("...of H1").
    _p = common.parse_apa(apa)
    if _p and re.search(r"[a-z][1-9]$", _p["title"]):
        notes.append("glued-footnote (a footnote digit stuck to the last title word — check the source)")
    # Catch an uppercase TITLE (norm_title misses titles that are only MOSTLY
    # caps). Scan the title sentence ONLY — author initials ("R. B. H.") and
    # venue acronyms ("PLOS ONE") legitimately have caps and must be excluded.
    # A run of acronyms is not a shouted title: "DSM-III-R (SCID): II" and
    # "DSM-5 (K-SADS-PL-C DSM-5)" are real titles. A run counts only when it holds
    # a word (6+ letters, no hyphen) that is no acronym, or is 5+ tokens long.
    title = parts["title"] if parts else ""
    run = mx = 0
    worded = False
    for t in re.findall(r"[A-Za-z][A-Za-z'/-]*", title):   # no '.', so initials aren't tokens
        if t.isupper() and len(t) >= 2:
            run += 1
            worded = worded or (len(t) >= 6 and "-" not in t)
        else:
            run, worded = 0, False
        if run >= 3 and (worded or run >= 5):
            mx = max(mx, run)
    if mx >= 3:
        defects.append(f"uppercase-title run ({mx} consecutive caps words)")
    for fam in common.suspect_surnames(apa):
        # Cannot be decided automatically: 'Lambon Ralph' is a real compound surname,
        # 'Thomas Yeo' is CrossRef folding given names into the family field. Both
        # need a human verdict, and re-running the formatter reintroduces the error.
        notes.append(f"multi-word surname '{fam}' — confirm it is not a mis-split given name")
    for fam in common.single_letter_surnames(apa):
        # 'S, D. J.' is almost always a family-first name ('Doad J S') split on its
        # last token; a real one-letter surname exists, so a human acknowledges it.
        notes.append(f"single-letter surname '{fam}' — confirm it is not an initial split off as a surname")
    # a DOI-backed ref should name a venue: real text after the title sentence
    # (parse_apa already knows the title ends at ". ", "? " or "! "), and a
    # deposit's "(Version …) [Descriptor]" before the venue is not a venue.
    venue_part = parts["rest"][len(parts["descriptor"]):].strip(" .") if parts else ""
    if has_source and not venue_part:
        defects.append("empty venue")
    return defects, notes


def repair(apa):
    """Deterministic, offline repair of the defect classes that are pure string
    damage. Returns (fixed_apa, [what changed]).

    This exists to retrofit the gate onto an OLD corpus. Re-running the full
    canon would fix these too, but canon re-fetches from CrossRef and so wipes
    every post-canon hand fix the corpus depends on — the reviewed sentence
    casing, the mojibake repairs, the corrected compound surnames. Those are the
    fixes the PLAYBOOK says must come LAST, and a blanket re-canon undoes all of
    them. This touches only the damage, and never the network.
    """
    out, changed = apa, []
    if common.MARKUP.search(out):
        out = common.MARKUP.sub("", out)
        changed.append("stripped markup tag")
    if "‐" in out or "‑" in out:
        out = out.translate(common.UNI_HYPHEN)
        changed.append("normalized Unicode hyphen")
    if re.search(r"[?!]\.", out):
        out = re.sub(r"([?!])\.(\s|$)", r"\1\2", out)
        changed.append("removed period after ? or !")
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out, changed


def duplicate_scan(rows, keyf, threshold=0.88):
    """Corpus-level near-duplicate check -> [(keyA, keyB, ratio, why)].

    The per-row audit cannot see this: the same paper can enter a review TWICE as
    two legitimate-looking rows — typically an arXiv preprint found by one search
    agent and the published version found by another (different DOIs, so the
    one-row-per-DOI rule does not catch it, and each row canonicalizes perfectly).
    Compare normalized title sentences and report close pairs as WARNINGS, not
    defects: distinct papers do share near-identical titles (a 2014 toolbox paper
    and its 2026 successor; successive years of the same challenge), so this needs
    a human verdict — keep the version of record, drop the preprint.
    """
    def title_of(apa):
        p = common.parse_apa(apa)
        return re.sub(r"[^a-z0-9 ]", "", p["title"].lower()).strip() if p else ""

    items = [(r.get(keyf, "?"), title_of(r.get("apa", "")), (r.get("link") or "").lower())
             for r in rows]
    pairs = []
    sm = difflib.SequenceMatcher()          # same defaults as before (autojunk on)
    for i, (ka, ta, la) in enumerate(items):
        for kb, tb, lb in items[i + 1:]:
            if la and la == lb:
                pairs.append((ka, kb, 1.0, "same DOI"))
                continue
            if not ta or not tb:
                continue
            if abs(len(ta) - len(tb)) > 0.35 * max(len(ta), len(tb)):
                continue                                      # cheap length prefilter
            # real_quick_ratio() and quick_ratio() are upper bounds on ratio(), so
            # a pair that fails either can never pass: same pairs, ~8x faster.
            sm.set_seqs(ta, tb)
            if sm.real_quick_ratio() < threshold or sm.quick_ratio() < threshold:
                continue
            ratio = sm.ratio()
            if ratio >= threshold:
                preprint_pair = ("10.48550" in la) != ("10.48550" in lb)
                why = "preprint vs published?" if preprint_pair else "near-identical title"
                pairs.append((ka, kb, ratio, why))
    return pairs


# ---------------------------------------------------------------------------
# The audit's vocabulary, in one place.
#
# PLAYBOOK.md and docs/checks.md generate their tables from these two dicts, so a
# defect or warning cannot ship undocumented. tools/tests/test_formatting.py reads
# the ids this module actually emits out of its own source and fails when either
# dict disagrees, which is what makes this a registry rather than a second copy of
# the prose. A defect fails the audit; a warning needs a human verdict recorded
# with --ack.
DEFECTS = {
    # formatting: anything here means the reference string itself is wrong
    "no-year": "no parsable year",
    "no-authors": "no author list",
    "et-al": "an abbreviated author list; APA-7 wants every author",
    "html-entity": "an unescaped HTML entity (&amp;, &lt;, &#x…)",
    "markup-tag": "JATS or HTML markup left in the reference",
    "double-terminal-punctuation": "a title ending in ? or ! that also took a period",
    "missing-space": "punctuation or a genus glued to the next word, from stripped markup",
    "mangled-punct": "a '?' glued to a letter: a quote or dash the source could not encode",
    "unicode-hyphen": "U+2010 or U+2011 in a name; normalize to ASCII '-'",
    "malformed-initial": "a bracket, or a hyphenated given name missing its second part",
    "replacement-char": "U+FFFD mojibake, unrecoverable at the source",
    "uppercase-title run": "consecutive all-caps words: shouting, not an acronym",
    "single-letter venue": "a venue truncated to one character",
    "empty venue": "no venue at all",
    "hand-fix-lost": "a recorded hand fix is no longer in the apa; a re-canon undid it",
    # on every table, and never acknowledged: notices.py --drop deletes the paper
    "retracted": "the paper was retracted or withdrawn; delete it (`notices.py --drop`)",
    "expression-of-concern": "the paper is under an expression of concern; delete it (`notices.py --drop`)",
    # the reference gates, on a gated table only
    "unverified": "no OK verify stamp for the row's current DOI or arXiv id",
    "link-doi-mismatch": "the link resolves to a different DOI than the row's",
    "hand-check-missing": "a DOI-less row with no recorded hand check, or one whose apa changed",
    "summary-unchecked": "the summary was never checked, or checked for other ids",
    "summary-flagged": "a checking agent found the abstract does not support the summary",
    "abstract-wrong": "the abstract on file is not this paper's",
    "no-summary": "an empty summary on a gated table",
}

# id -> (what it flags, what verdict the human has to reach)
WARNINGS = {
    "possible-duplicate": (
        "near-identical titles, often a preprint and its journal version",
        "two distinct papers, or keep the version of record and drop the other"),
    "multi-word-surname": (
        "`Lambon Ralph` (real) and `Thomas Yeo` (CrossRef folding a given name into the family) "
        "look alike",
        "fix the split in hand_fixes.json, or acknowledge a real compound surname"),
    "single-letter-surname": (
        "`S, D. J.`: almost always an initial split off as the surname",
        "fix it in hand_fixes.json, or acknowledge a real one (`O`)"),
    "deposit-year": (
        "the DOI encodes another year; publisher back-file digitization re-dates old papers",
        "which year is right"),
    "cached-year": (
        "a cached `year` field disagrees with the `apa`",
        "fix whichever is wrong, or delete the stale cache"),
    "glued-footnote": (
        "a footnote digit stuck to the last title word (`psychological science1`)",
        "check the source"),
    "spaced-question-mark": (
        "a ' ? ' that is either French typography or a mojibaked quote or dash; no rule on the "
        "string can tell them apart",
        "read the published title and record which it is"),
    "datacite-unsplit-author": (
        "a DataCite creator with no given name that could not be split safely "
        "(`The pandas development team`, `Hao CHEN`)",
        "a group (acknowledge), or a person (fix the apa)"),
    "datacite-deposit": (
        "a DataCite record that is not software or a data set: a repository copy of a paper",
        "cite the version of record's DOI if one exists"),
    "published-version": (
        "a preprint whose server records its published version (CrossRef `is-preprint-of`)",
        "`references.py --adopt-published` moves it, then verify and canon it with `--only`"),
    "kept-existing-apa": (
        "verified, but canon could not rebuild it; keyed to the apa, so an edit lapses it",
        "confirm the apa by hand"),
    "identity-not-reestablished": (
        "a canonical row verified only against its own apa (Phase 3d)",
        "confirm the DOI is the intended paper"),
    "canon-warning": (
        "canon flagged the row when it rebuilt it",
        "read what canon said and fix or acknowledge it"),
    "notices-unscanned": (
        "rows never scanned for retractions, or scanned under other ids",
        "run notices.py --rows rows.json"),
    "no-abstract": (
        "a summary with no abstract to check it against (Phase 5c)",
        "acknowledge, or add a landing-page abstract"),
    "no-candidate-ledger": (
        "a gated table with no candidates.json at all (Phase 6)",
        "run the passes, or acknowledge that this review never ran them"),
    "no-xref-run": ("the ledger records no backward cross-citation run",
                    "run xref.py and `candidates.py --add`, or acknowledge why there is none"),
    "no-forward-run": ("the ledger records no forward-citation run",
                       "run forward.py and `candidates.py --add`, or acknowledge why there is none"),
    "incomplete-xref-run": ("the last xref run did not finish; some fetches failed",
                            "re-run it, or acknowledge why the review proceeds without full coverage"),
    "incomplete-forward-run": ("the last forward run did not finish; some pulls failed",
                               "re-run it, or acknowledge why the review proceeds without full coverage"),
    "partial-xref-run": ("the last xref run read fewer papers than the table now holds",
                         "re-run it and `--add` again, or acknowledge why the new rows need no pass"),
    "partial-forward-run": ("the last forward run read fewer papers than the table now holds",
                            "re-run it and `--add` again, or acknowledge why the new rows need no pass"),
}


def warning_id(note):
    """Stable id for an audit warning, so an acknowledgment survives reruns.

    deposit-year and cached-year encode the two years in conflict, so
    acknowledging one mismatch never silently covers a later, different
    mismatch on the same row. glued-footnote has no year (or any other value)
    in its note text to key on; this returns the bare category for it, and
    audit_rows refines it further from the row's own title."""
    m = re.match(r"multi-word surname '(.+?)'", note)
    if m:
        return f"multi-word-surname:{m.group(1)}"
    m = re.match(r"single-letter surname '(.+?)'", note)
    if m:
        return f"single-letter-surname:{m.group(1)}"
    m = re.match(r"deposit-year: DOI encodes (\d+) but the reference says (\d+)", note)
    if m:
        return f"deposit-year:{m.group(1)}/{m.group(2)}"
    m = re.match(r"cached year '(.+?)' is not a year \(apa says (\d+)\)", note)
    if m:
        return f"cached-year:{m.group(1)}/{m.group(2)}"
    m = re.match(r"cached year (\S+) != apa year (\d+)", note)
    if m:
        return f"cached-year:{m.group(1)}/{m.group(2)}"
    if note.startswith("glued-footnote"):
        return "glued-footnote"
    if note.startswith("spaced-question-mark"):
        # the note carries a long explanation; the id is the bare category, so
        # audit_acks.json stays readable and the ack survives a reworded note
        return "spaced-question-mark"
    return note


def row_gate_defects(r, warn):
    """Defects the reference gates add for one row of a GATED table; `warn(wid,
    text)` records a warning that must be acknowledged."""
    d = []
    m = re.match(r"(?i)https?://(dx\.)?doi\.org/(.+)$", (r.get("link") or "").strip())
    if m and r.get("doi") and m.group(2).lower() != common.ids_of(r)[0]:
        d.append(f"link-doi-mismatch (link {r['link']} is not the row's DOI {r['doi']})")
    if doi_of(r) or r.get("arxiv"):
        if not common.verified_ok(r):
            st = r.get("verified")
            why = ("never verified" if not isinstance(st, dict)
                   else "verified under a different DOI/arXiv id" if common.stamp_ids(st) != common.ids_of(r)
                   else f"verdict {st.get('verdict')} not resolved")
            d.append(f"unverified ({why})")
        elif (r.get("verified") or {}).get("claim_basis") == "canonical-apa":
            warn("identity-not-reestablished", "verified only against its own canonical apa (the row "
                 "has no search claim), which canon built from this same DOI; confirm by hand that the "
                 "DOI is the intended paper")
        if common.verified_ok(r) and not r.get("canonical_at"):
            # keyed to the apa text, so an acknowledgment lapses when the apa is edited
            warn(f"kept-existing-apa:{common.apa_sha(r.get('apa'))[:8]}",
                 "verified but not rebuilt by canon (the source had no usable record); "
                 "confirm the apa by hand")
    else:
        hv = r.get("hand_verified")
        if not (isinstance(hv, dict) and hv.get("verdict") in ("confirmed", "corrected")
                and str(hv.get("source_checked") or "").strip()):
            d.append("hand-check-missing (a DOI-less row needs handcheck.py --ingest)")
        elif hv.get("apa_sha") != common.apa_sha(r.get("apa")):
            d.append("hand-check-missing (apa changed since the hand check; re-check it and "
                     "handcheck.py --ingest)")
    for cw in r.get("canon_warnings") or []:
        # canon_rows stored these when the source record needed a human look
        if isinstance(cw, dict) and cw.get("id"):
            warn(str(cw["id"]), str(cw.get("text") or cw["id"]))
        else:
            warn(f"canon-warning:{cw}", f"canon flagged this row: {cw}")
    s = (r.get("summary") or "").strip()
    if s:
        sc = r.get("summary_check")
        if not isinstance(sc, dict) or sc.get("summary_sha") != common.summary_sha(s):
            d.append("summary-unchecked (run summary_audit.py)")
        elif common.stamp_ids(sc) != common.ids_of(r):
            d.append("summary-unchecked (checked for a different DOI/arXiv id; run summary_audit.py)")
        elif sc.get("verdict") == "unsupported":
            d.append(f"summary-flagged: {sc.get('note') or 'claims something its abstract does not'}")
        elif sc.get("verdict") == "wrong-abstract":
            d.append(f"abstract-wrong ({sc.get('note') or 'the abstract on file is not this paper'}): "
                     "add the real one as a landing-page entry, rewrite the summary, re-check")
        elif sc.get("verdict") == "no-abstract":
            warn("no-abstract", "the summary has no abstract to be checked against")
        elif sc.get("verdict") != "supported":
            d.append(f"summary-unchecked (unknown verdict {sc.get('verdict')!r})")
    else:
        # an empty summary skipped the summary check entirely, so rows exported from the
        # candidate ledger (which carry none) passed the gate without one
        d.append("no-summary (write one from the abstract, then run summary_audit.py)")
    return d


def record_acks(acks, unacked, pairs, reason):
    """Add `reason` for each "REF:WARNING_ID" in `pairs` to `acks`. Refuses (all or
    nothing) a pair that is not an unacknowledged warning right now, so an ack
    cannot be written for a warning that does not exist or was mistyped."""
    live = {(k, wid) for k, ws in unacked.items() for wid, _ in ws}
    bad, todo = [], []
    for p in pairs:
        ref, _, wid = p.partition(":")
        if (ref, wid) not in live:
            bad.append(p)
        todo.append((ref, wid))
    if bad:
        raise ValueError("not an unacknowledged warning now (see --list-acks): " + ", ".join(bad))
    for ref, wid in todo:
        acks.setdefault(ref, {})[wid] = reason.strip()
    return acks


def load_acks(path):
    """audit_acks.json -> {ref: {warning_id: reason}} ({} when absent)."""
    acks = common.load_optional_json(path, {})
    if not isinstance(acks, dict) or not all(isinstance(v, dict) for v in acks.values()):
        raise ValueError(f"{path} must map ref -> {{warning_id: reason}}")
    for ref, ws in acks.items():
        for wid, reason in ws.items():
            if not isinstance(reason, str):
                raise ValueError(f"{path}: {ref} [{wid}] must be a string reason, not {reason!r}")
    return acks


# Callers pass this when candidates.json does not exist. None (the default) means
# "do not check the ledger", which keeps unit calls of audit_rows simple.
LEDGER_MISSING = object()


def audit_rows(rows, keyf, acks=None, ledger=None, hand_fixes=None):
    """The whole audit, for references.py --audit and spreadsheet.py alike.
    `hand_fixes` (common.load_hand_fixes) makes a row whose recorded hand fix is
    no longer in its apa a defect, so a re-canon cannot silently undo one."""
    gated = common.is_gated(rows)
    acks = acks or {}
    hand_fixes = hand_fixes or {}
    defects, warnings, manual = {}, {}, {}
    unscanned = []       # rows with a DOI/arXiv id and no current retraction scan

    def warn(k, wid, text):
        warnings.setdefault(k, []).append((wid, text))

    for r in rows:
        k = r.get(keyf, "?")
        d, n = audit(r.get("apa", ""), bool(doi_of(r) or r.get("arxiv")))
        d = list(d)
        extra = [x for x in (deposit_year_conflict(doi_of(r), r.get("apa", "")), cached_year_conflict(r))
                 if x]
        for note in list(n) + extra:
            if note.startswith("no DOI"):
                manual[k] = note
            else:
                wid = warning_id(note)
                if wid == "glued-footnote":
                    # warning_id has no title to key on; the row does. Two different
                    # rows glued-footnoted on different words must not share one ack.
                    title = (common.parse_apa(r.get("apa", "")) or {}).get("title", "")
                    last_word = title.split()[-1] if title.split() else ""
                    wid = f"glued-footnote:{last_word}"
                warn(k, wid, note)
        st = notices.current(r)
        for it in (st or {}).get("items") or []:
            if it["kind"] == "retraction":
                d.append(f"retracted ({notices.describe(it)}); delete it: notices.py --drop")
            elif it["kind"] == "concern":
                d.append(f"expression-of-concern ({notices.describe(it)}); delete it: notices.py --drop")
        if st is None and (doi_of(r) or common.arxiv_id_of(r)):
            unscanned.append(k)
        if gated:
            d += row_gate_defects(r, lambda wid, text, k=k: warn(k, wid, text))
        for f in common.lost_hand_fixes(r, hand_fixes.get(k, [])):
            d.append(f"hand-fix-lost (hand_fixes.json: {f['new'][:60]!r}; run references.py to re-apply, "
                     "or update the fix)")
        if d:
            defects[k] = d
    dups = duplicate_scan(rows, keyf)
    for ka, kb, ratio, why in dups:
        warn(ka, f"possible-duplicate:{kb}", f"possible duplicate of {kb} ({ratio:.2f}, {why})")
    if gated and unscanned:
        warn("*", "notices-unscanned", f"{len(unscanned)} row(s) never scanned for retractions under their "
             f"current ids ({', '.join(map(str, unscanned[:5]))}{', ...' if len(unscanned) > 5 else ''}): "
             "run notices.py --rows rows.json")
    corpus = []
    if gated and ledger is LEDGER_MISSING:
        warn("*", "no-candidate-ledger", "no candidates.json: xref/forward candidates were never "
             "recorded; run candidates.py, or acknowledge why this review has none")
    elif gated and ledger is not None:
        try:
            candidates.validate_ledger(ledger)
        except ValueError as e:
            # A hand-edited or truncated candidates.json must fail the audit as a
            # named corpus defect, not crash inside candidate_defects()/entries().
            corpus.append(str(e))
        else:
            corpus += candidates.candidate_defects(ledger, candidates.corpus_dois(rows))
            runs = ledger.get("_runs") if isinstance(ledger.get("_runs"), dict) else {}
            # Rows the passes themselves brought in (included candidates) cannot have been
            # read by the run that proposed them; counting them made every build that
            # appended candidates warn partial-*-run.
            from_passes = {d for d, c in candidates.entries(ledger) if c.get("decision") == "include"}
            n_sourced = sum(1 for r in rows if (doi_of(r) or common.arxiv_id_of(r))
                            and not (candidates.corpus_dois([r]) & from_passes))
            for src, what in (("xref", "backward cross-citation (xref.py)"),
                              ("forward", "forward citation (forward.py)")):
                if src not in runs:
                    warn("*", f"no-{src}-run", f"the candidate ledger records no {what} run: run it and "
                         f"candidates.py --add ... --source {src}, or acknowledge why this review has none")
                elif not (runs[src] or {}).get("complete"):
                    warn("*", f"incomplete-{src}-run", f"the last {what} run did not complete (some "
                         "fetches failed): re-run it, or acknowledge why this review proceeds without "
                         "full coverage")
                n_run = (runs.get(src) or {}).get("n_papers")
                if src in runs and isinstance(n_run, int) and n_run < n_sourced:
                    warn("*", f"partial-{src}-run", f"the last {what} run read {n_run} paper(s) but the "
                         f"table has {n_sourced} with a DOI/arXiv id, not counting the candidates the passes "
                         "added (rows added since?): re-run it and "
                         f"candidates.py --add, or acknowledge why the new rows need no {src} pass")
    unacked = {}
    for k, ws in warnings.items():
        for wid, text in ws:
            if not str((acks.get(k) or {}).get(wid) or "").strip():
                unacked.setdefault(k, []).append((wid, text))
    live = {(k, wid) for k, ws in warnings.items() for wid, _ in ws}
    stale = [(k, wid) for k, m in acks.items() for wid in m if (k, wid) not in live]
    failed = bool(defects or corpus or (gated and unacked))
    return {"gated": gated, "defects": defects, "corpus": corpus, "warnings": warnings,
            "unacked": unacked, "stale_acks": stale, "manual": manual, "dups": dups, "failed": failed}


def print_report(report, n_rows):
    """Human-readable audit, in the order a reader acts on it."""
    nw = sum(len(v) for v in report["warnings"].values())
    nu = sum(len(v) for v in report["unacked"].values())
    print(f"{n_rows} refs | {len(report['defects'])} defects | {len(report['manual'])} manual (no-DOI) | "
          f"{nw} warnings ({nu} unacknowledged) | {len(report['dups'])} possible duplicates")
    if not report["gated"]:
        print("  note: this corpus predates the reference gates, so they are not enforced here.")
        print("  Rerunning a search on it switches them on for the whole table; see PLAYBOOK "
              "'Upgrading an old corpus'.")
    for k, n in report["manual"].items():
        print(f"  · {k}: {n}")
    unacked_set = {(k2, w) for k2, v in report["unacked"].items() for w, _ in v}
    for k, ws in report["warnings"].items():
        for wid, text in ws:
            mark = "⚠" if (k, wid) in unacked_set else "✓"
            print(f"  {mark} {k} [{wid}]: {text}")
    for k, wid in report["stale_acks"]:
        print(f"  · stale acknowledgment {k} [{wid}]: no such warning any more; delete it")
    for c in report["corpus"]:
        print(f"  ✗ corpus: {c}")
    for k, d in report["defects"].items():
        print(f"  ✗ {k}: {'; '.join(d)}")


def adopt_published(rows, keyf):
    """Move every row flagged `published-version` to its published DOI, keeping
    the preprint's as `preprint_doi` (verify then allows the later year of the
    published version). Returns [(key, old doi, new doi)]."""
    moved = []
    for r in rows:
        for w in r.get("canon_warnings") or []:
            if w.get("id") != "published-version":
                continue
            m = re.search(r"published as (10\.\S+?):", w.get("text") or "")
            if m and common.doi_of(r, lower=True) != m.group(1).lower():
                old = common.doi_of(r) or ""
                r["preprint_doi"], r["doi"], r["link"] = old, m.group(1), f"https://doi.org/{m.group(1)}"
                moved.append((r.get(keyf, "?"), old, m.group(1)))
    return moved


def canon_rows(rows, keyf, asof, sleep=0.25, retry_wait=60.0, only=None,
               workers=common.WORKERS):
    """Rebuild every sourced row (or just the keys in `only`) in place.

    arXiv-routed rows are prefetched in batches first, so they cost no request
    and no pause of their own; the rest are fetched `workers` at a time. A row
    that fetch-fails gets one more try, serially, after `retry_wait`. Returns
    {"rebuilt": n, "failed": [keys still failing],
    "missing": [keys whose DOI CrossRef does not have (404; not retried)],
    "kept": [keys whose source had no usable record, so the old apa stayed],
    "unverified": [keys not verified for their current DOI/arxiv id, so left
    un-rebuilt]}."""
    targets = [r for r in rows if (doi_of(r) or r.get("arxiv"))
               and (only is None or r.get(keyf) in only)]
    # The gate: a row is rebuilt only from ids verify.py confirmed. A MISMATCH
    # nobody resolved, or a DOI edited after verification, stays un-rebuilt, and
    # the audit then fails it — canon never prints a wrong paper beautifully.
    unverified = [r.get(keyf, "?") for r in targets if not common.verified_ok(r)]
    targets = [r for r in targets if common.verified_ok(r)]
    rebuilt, failed, kept, missing = 0, [], [], []

    def one_pass(batch, chunk, workers):
        nonlocal rebuilt
        aids = [route(r)[1] for r in batch if route(r)[1]]
        cache = common.arxiv_batch(aids, chunk=chunk) if aids else ({}, set())

        def fetch(r):
            before = common.request_count()
            res = canonical(r, cache)
            if common.request_count() != before:
                time.sleep(sleep)      # courtesy pause only after a row that hit the network
            return res
        bad = []
        # Fetch `workers` rows at a time; apply the results here, in row order.
        for r, res in zip(batch, common.pmap(fetch, batch, workers)):
            k = r.get(keyf, "?")
            if res and res.get("apa"):
                r["apa"] = res["apa"]
                if res.get("link"):
                    r["link"] = res["link"]
                texts = res.get("warn_text") or {}
                if res.get("warn"):
                    r["canon_warnings"] = [{"id": w, "text": texts.get(w, w)} for w in res["warn"]]
                else:
                    r.pop("canon_warnings", None)   # a rebuild with nothing to flag clears old flags
                stamp_canonical(r, asof)
                rebuilt += 1
            elif res and res.get("source") == "missing":
                missing.append(k)
            elif res and res.get("error"):
                print(f"  [fetch-fail] {k}: {res['error']}", file=sys.stderr)
                bad.append(r)
            else:
                kept.append(k)
        return bad

    bad = one_pass(targets, 50, workers)
    if bad:
        print(f"  [retry] {len(bad)} fetch-fail row(s); cooling down {retry_wait:.0f}s, "
              "then one more try…", file=sys.stderr)
        time.sleep(retry_wait)
        bad = one_pass(bad, 25, 1)
    failed = [r.get(keyf, "?") for r in bad]
    return {"rebuilt": rebuilt, "failed": failed, "missing": missing, "kept": kept, "unverified": unverified}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rows", required=True)
    ap.add_argument("--out", help="write rebuilt rows here (default: in place unless --audit)")
    ap.add_argument("--key", default=None, help="row key field (default: ref, else label)")
    ap.add_argument("--audit", action="store_true", help="report only; exit 1 if any ref is imperfect")
    ap.add_argument("--repair", action="store_true",
                    help="offline: fix markup / Unicode-hyphen / '?.' damage in place "
                         "WITHOUT re-fetching, so post-canon hand fixes survive. Use to "
                         "retrofit the gate onto an existing corpus.")
    ap.add_argument("--adopt-published", action="store_true",
                    help="offline: move every row canon flagged published-version to its published "
                         "DOI (keeping the old one as preprint_doi); then verify and canon them")
    ap.add_argument("--email", default=os.environ.get("LITREVIEW_EMAIL"))
    ap.add_argument("--sleep", type=float, default=0.25,
                    help="pause after each row that made a request (default 0.25 s)")
    ap.add_argument("--retry-wait", type=float, default=60.0,
                    help="cool-down before fetch-fail rows get their second try (default 60 s)")
    ap.add_argument("--workers", type=int, default=common.WORKERS,
                    help=f"rows fetched at once (default {common.WORKERS}; 1 = one at a time)")
    ap.add_argument("--only", help="comma-separated keys: rebuild just these rows, leave the rest "
                    "untouched (targeted re-canon)")
    ap.add_argument("--asof", default=datetime.date.today().isoformat(),
                    help="date written to each rebuilt/repaired row's canonical_at (default: today)")
    ap.add_argument("--acks", help="acknowledged warnings (default: audit_acks.json beside --rows)")
    ap.add_argument("--ack", action="append", default=[], metavar="REF:WARNING_ID",
                    help="acknowledge a warning --list-acks shows, with --reason (repeatable; offline)")
    ap.add_argument("--reason", help="with --ack: why the warning needs no fix")
    ap.add_argument("--list-acks", action="store_true",
                    help="list every unacknowledged warning as REF<TAB>WARNING_ID<TAB>TEXT and exit")
    ap.add_argument("--candidates", help="candidate ledger (default: candidates.json beside --rows)")
    ap.add_argument("--hand-fixes", help="post-canon hand fixes (default: hand_fixes.json beside --rows)")
    args = ap.parse_args()
    if args.repair and args.audit:
        ap.error("--repair writes; --audit reports. Run --repair, then --audit to confirm.")
    if args.repair and args.list_acks:
        ap.error("--repair writes; --list-acks reports. Run --repair, then --list-acks to confirm.")
    if args.adopt_published and (args.repair or args.audit or args.list_acks):
        ap.error("--adopt-published runs on its own")
    if args.ack and not (args.reason or "").strip():
        ap.error("--ack needs --reason")
    if args.ack:
        args.list_acks = True            # --ack runs the audit offline, records, then lists what is left
    offline = args.audit or args.list_acks or args.repair or args.adopt_published   # no network request
    if not args.email and not offline:
        ap.error("--email or LITREVIEW_EMAIL required (CrossRef/arXiv polite pool)")
    if args.email:
        common.set_user_agent(args.email)
    common.enable_record_cache(args.rows)                         # the records verify fetched

    rows = common.load_json(args.rows)
    loaded = os.path.getmtime(args.rows)         # the write-back refuses a file changed since
    keyf = common.key_field(rows, args.key)
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    if only is not None:
        missing = only - {r.get(keyf) for r in rows}
        if missing:
            ap.error(f"--only names keys not in {args.rows}: {', '.join(sorted(missing))}")
    if args.adopt_published:
        moved = adopt_published(rows, keyf)
        common.save_rows(args.rows, rows, loaded)
        if moved:
            keys = ",".join(k for k, _, _ in moved)
            for k, old, new in moved:
                print(f"  {k}: {old} -> {new}")
            print(f"moved {len(moved)} row(s) to the published version; now run\n"
                  f"  verify.py --rows {args.rows} --only {keys}\n"
                  f"  references.py --rows {args.rows} --only {keys}")
        else:
            print("no row carries a published-version warning")
        return 0
    repaired, rebuilt = {}, 0
    result = {"rebuilt": 0, "failed": [], "missing": [], "kept": [], "unverified": []}
    if not args.repair and not args.audit and not args.list_acks:
        result = canon_rows(rows, keyf, args.asof, sleep=args.sleep,
                            retry_wait=args.retry_wait, only=only, workers=args.workers)
        rebuilt = result["rebuilt"]
    if args.repair:
        # On a legacy table the stamp guards it against an emitter overwrite. On a
        # gated one canonical_at means "rebuilt from a verified source", which an
        # offline string repair is not, so it must not be forged.
        stamp = not common.is_gated(rows)
        for r in rows:
            fixed, what = repair(r.get("apa", ""))
            if what:
                r["apa"] = fixed
                repaired[r.get(keyf, "?")] = what
            if stamp:
                r.setdefault("canonical_at", args.asof)   # keep an existing date: repair is not canon
    here = os.path.dirname(os.path.abspath(args.rows))
    hand_fixes = common.load_hand_fixes(args.hand_fixes or os.path.join(here, common.HAND_FIXES))
    fix_applied, fix_stale = [], []
    if not args.audit and not args.list_acks:
        # canon re-fetches, so every recorded hand fix goes back on after it
        fix_applied, fix_stale = common.apply_hand_fixes(rows, hand_fixes, keyf)
        out = args.out or args.rows
        same = os.path.abspath(out) == os.path.abspath(args.rows)
        common.save_rows(out, rows, loaded if same else None)
        if fix_applied:
            print(f"re-applied {len(fix_applied)} hand fix(es) from {common.HAND_FIXES}: "
                  f"{', '.join(sorted(set(fix_applied)))}")
        for ref, new in fix_stale:
            print(f"  ✗ {ref}: hand fix no longer matches the row (neither its damaged nor its final text "
                  f"is there): {new[:70]!r} — re-check it and update {common.HAND_FIXES}")

    acks_path = args.acks or os.path.join(os.path.dirname(os.path.abspath(args.rows)), "audit_acks.json")
    ledger_path = (args.candidates
                   or os.path.join(os.path.dirname(os.path.abspath(args.rows)), "candidates.json"))
    ledger = common.load_optional_json(ledger_path, LEDGER_MISSING)
    report = audit_rows(rows, keyf, load_acks(acks_path), ledger=ledger, hand_fixes=hand_fixes)
    if args.ack:
        try:
            acks = record_acks(load_acks(acks_path), report["unacked"], args.ack, args.reason)
        except ValueError as e:
            sys.exit(f"✗ {e}")
        common.dump_json(acks, acks_path)
        print(f"acknowledged {len(args.ack)} warning(s) in {acks_path}")
        report = audit_rows(rows, keyf, acks, ledger=ledger, hand_fixes=hand_fixes)
    if args.list_acks:
        for k, ws in report["unacked"].items():
            for wid, text in ws:
                print(f"{k}\t{wid}\t{text}")
        sys.exit(1 if report["unacked"] else 0)
    if rebuilt or args.repair:
        print(f"rebuilt {rebuilt}" + (f" | repaired {len(repaired)}" if args.repair else ""))
    for k, what in repaired.items():
        print(f"  ✎ {k}: {'; '.join(what)}")
    for k in result["kept"]:
        print(f"  ⚠ {k}: the source returned no usable record (no authors, or an id "
              "missing from the feed) — kept the existing apa; confirm it by hand")
    for k in result["failed"]:
        print(f"  ✗ {k}: fetch failed twice — NOT rebuilt, its apa is not canonical; "
              f"re-run with --only {k}")
    for k in result["missing"]:
        print(f"  ✗ {k}: DOI does not exist (404 from CrossRef and DataCite) — NOT rebuilt; "
              "fix or drop the DOI, then re-verify")
    for k in result["unverified"]:
        print(f"  ✗ {k}: not verified for its current DOI/arXiv id — NOT rebuilt. Run "
              "verify.py --rows first, or clear a false alarm with verify.py --override")
    print_report(report, len(rows))
    if report["failed"] or result["failed"] or result["missing"] or result["unverified"] or fix_stale:
        sys.exit(1)
    print("✓ all references pass the audit")


if __name__ == "__main__":
    main()
