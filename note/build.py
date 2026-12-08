#!/usr/bin/env python3
"""Build ASM (精算統計模型) lecture units to PDF.

Each unit goes through knit -> xelatex -> (bibtex if needed) -> xelatex until
cross-references converge (at most four XeLaTeX passes).

Usage:
    python build.py                       # build all 14 units + appendix notes
    python build.py 03 07 11              # build only unit03, unit07, unit11
    python build.py unit03 unit07         # full names also accepted
    python build.py --quiet               # suppress per-step progress
    python build.py --skip-pkg-check      # skip the R-package availability probe
    python build.py --pkg-check           # only run the probe, don't build
    python build.py --allow-missing        # development only: skip unwritten units
    python build.py --links-only [NN ...]  # only check the links of the built PDFs

Links to the prerequisites: after knitting, each citation of the prerequisites in a unit's .tex becomes
\asmxlink (asm_preamble.tex), a link that opens prereq.pdf at the cited item; the .Rnw, and with it the
notebook, keeps the plain citation. After the build, every such link of the PDF is followed to its file and
named destination.

Required CLI tools (must be on PATH):
    Rscript, xelatex, bibtex, pygmentize   (pygmentize is minted's backend)
Optional:
    pdfinfo                                (used only to report page counts)

The 17pt/16:9 units are readable both projected and printed, so there is a
single PDF per unit rather than a note/slide pair.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

UNITS  = [f"unit{i:02d}" for i in range(1, 15)]
# Appendix notes: same build, named rather than numbered. They are reference
# material several units cite, not teaching weeks, so they sit outside UNITS.
NOTES  = ["prereq"]
DOCS   = UNITS + NOTES
UNITS_WITH_BIB = set()          # populated as units acquire \cite calls
ROOT = Path(__file__).parent.resolve()
MAX_XELATEX_PASSES = 4

# R packages loaded by chunks that actually execute during the build.
# Missing any of these aborts the build.
R_PACKAGES_REQUIRED = [
    "AER", "boot", "broom", "car", "class", "cluster", "dplyr", "e1071",
    "FNN", "forecast",
    "gbm", "ggplot2", "glmnet", "ISLR2", "knitr", "leaps", "lmtest",
    "MASS", "nnet", "numDeriv", "pls", "pscl", "randomForest", "rpart", "rpart.plot",
    "quadprog", "sandwich", "statmod", "tree", "tseries", "tweedie", "xfun",
]

# Mentioned only in prose or in eval=FALSE chunks. Absence does NOT break the
# build; --pkg-check warns but does not abort.
#   rugarch : an alternative GARCH fitter to unit10's tseries::garch
#   VGAM    : ordinal & nominal alternatives  (unit07, FREES 11.5-11.6)
# tseries moved to REQUIRED: unit10 runs adf.test and garch in live chunks.
R_PACKAGES_OPTIONAL = [
    "corrplot", "GGally", "rugarch", "VGAM",
]


def normalize_unit(arg: str) -> str:
    """Accept '3', '03', 'unit3', 'unit03', or an appendix-note name."""
    s = arg.lower()
    if s in NOTES:
        return s
    if s.startswith("unit"):
        s = s[4:]
    try:
        return f"unit{int(s):02d}"
    except ValueError:
        raise SystemExit(f"ERROR: cannot parse document identifier: {arg!r}")


def run(cmd: list, cwd: Path) -> tuple:
    """Run cmd in cwd. Return (returncode, captured_stdout_stderr_text)."""
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, check=False
        )
    except FileNotFoundError as e:
        return 127, str(e)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def check_tool(name: str) -> None:
    if shutil.which(name) is None:
        sys.exit(f"ERROR: {name!r} not found on PATH.")


# Every probe result line is tagged with this. Loading a namespace can print
# to stderr no matter how quietly it is asked to (quantmod, for one, announces
# "Registered S3 method overwritten by 'quantmod'" on attach), and run() merges
# stderr into stdout. Without a sentinel those lines parse as package names and
# the probe reports nonsense like a missing package called
# "method            from".
_PROBE_TAG = "__ASM_MISSING__"


def _probe_packages(pkgs: list) -> list:
    """Return the subset of pkgs not installed (per requireNamespace)."""
    pkg_vec = ", ".join(f'"{p}"' for p in pkgs)
    rscript = (
        f"pkgs <- c({pkg_vec}); "
        "ok <- vapply(pkgs, function(p) suppressMessages(suppressWarnings("
        "requireNamespace(p, quietly = TRUE))), logical(1)); "
        f"for (p in pkgs[!ok]) cat('{_PROBE_TAG}', p, '\\n', sep='')"
    )
    rc, out = run(["Rscript", "-e", rscript], cwd=ROOT)
    if rc != 0:
        sys.exit(f"ERROR: R package probe failed (rc={rc}):\n{out}")
    return [line.strip()[len(_PROBE_TAG):]
            for line in out.splitlines() if line.strip().startswith(_PROBE_TAG)]


def check_r_packages() -> None:
    """Probe REQUIRED (abort if missing) then OPTIONAL (warn only)."""
    missing_req = _probe_packages(R_PACKAGES_REQUIRED)
    missing_opt = _probe_packages(R_PACKAGES_OPTIONAL)

    if missing_opt:
        print("WARNING: optional R package(s) not installed. The build still "
              "succeeds; the eval=FALSE chunks that use them simply cannot be "
              "run interactively by the student:", file=sys.stderr)
        for p in missing_opt:
            print(f"  - {p}", file=sys.stderr)
        quoted = ", ".join(f'"{p}"' for p in missing_opt)
        print(f"  Install (optional):\n    Rscript -e "
              f"'install.packages(c({quoted}))'\n", file=sys.stderr)

    if not missing_req:
        return
    print("ERROR: missing required R package(s):", file=sys.stderr)
    for p in missing_req:
        print(f"  - {p}", file=sys.stderr)
    quoted = ", ".join(f'"{p}"' for p in missing_req)
    print(
        f"\nInstall with:\n  Rscript -e 'install.packages(c({quoted}))'",
        file=sys.stderr,
    )
    sys.exit(1)


def get_pages(pdf: Path):
    """Return page count via pdfinfo if available, else None."""
    if shutil.which("pdfinfo") is None or not pdf.exists():
        return None
    rc, out = run(["pdfinfo", str(pdf)], cwd=pdf.parent)
    if rc != 0:
        return None
    for line in out.splitlines():
        if line.startswith("Pages:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def count_pattern(log: Path, pattern: str) -> int:
    if not log.exists():
        return 0
    pat = re.compile(pattern)
    n = 0
    with log.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if pat.search(line):
                n += 1
    return n


def latex_requests_rerun(log: Path) -> bool:
    """Whether the latest XeLaTeX log explicitly asks for another pass."""
    return count_pattern(
        log,
        r"(?i)(Rerun to get (?:cross-references|citations) (?:right|correct)|"
        r"(?:Label|Citation)\(s\) may have changed|"
        r"rerunfilecheck Warning: File .* has changed|"
        r"longtable Warning: Table widths have changed)",
    ) > 0


def show_log_tail(log: Path, n: int = 40) -> None:
    if not log.exists():
        return
    with log.open(encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    print(f"--- last {min(n, len(lines))} lines of {log.name} ---", file=sys.stderr)
    for line in lines[-n:]:
        print(line.rstrip(), file=sys.stderr)


# ---------------------------------------------------------- links to the prerequisites --
# The units cite the prerequisites in these forms, and each citation becomes a link to ./prereq.pdf#<label>
# (hyperref's option destlabel, set in prereq.Rnw, names the destinations of prereq.pdf after its labels):
#   - "prerequisites' <type> \emph{<title>}", with further titles in a list ("theorems \emph{A} and \emph{B}"),
#     "prerequisites' \emph{<title>}" and "<type> \emph{<title>} of the prerequisites": matched by title with
#     a labelled item or section of prereq.Rnw, case and a leading article ignored (a final type word may be
#     dropped: "\emph{Cochran theorem}" finds the theorem Cochran);
#   - "prerequisites' <name>" and "<name> of the prerequisites", for a name of PREREQ_NAMES;
#   - the others, listed by unit in PREREQ_SPOTS.
# The build reports a mention of the prerequisites that none of these covers, unless PREREQ_PROSE lists it
# (it cites nothing); a title that names no item; a type that is not the item's; and a section number that
# prereq.aux does not give the cited section.
PREREQ_SRC = ROOT / "prereq.Rnw"
PREREQ_AUX = ROOT / "prereq.aux"
PREREQ_PDF = "./prereq.pdf"
_ENVS  = "theorem|lemma|proposition|corollary|definition|remark|example|exercise"
_TITLE = r"((?:[^\[\]]|\$[^$]*\$|\{[^{}]*\})*)"
_TYPES = r"(?:theorem|lemma|proposition|corollary|definition|remark|example|section)"
_EMPH  = r"\\emph\{((?:[^{}]|\{[^{}]*\})*)\}"
_SP    = r"[\s~]+"
_PRQ   = r"[Pp]rerequisites'" + _SP
_OFPRQ = _SP + r"of" + _SP + r"the" + _SP + r"prerequisites(?![A-Za-z'])"
_HEAD  = re.compile(_PRQ + r"(" + _TYPES + r")s?" + _SP + _EMPH)
_MORE  = re.compile(r"((?:\([^()]*\))?\s*(?:,|,?\s+and)\s+)((?:" + _TYPES + r"s?" + _SP + r")?" + _EMPH + ")")
_BARE  = re.compile(_PRQ + _EMPH)
_POST  = re.compile(r"(?<![A-Za-z])(" + _TYPES + r")s?" + _SP + _EMPH + _OFPRQ)

# The item that each name cites.
PREREQ_NAMES = {
    "Cauchy--Schwarz inequality": "thm:CS",
    "Cauchy--Schwarz theorem": "thm:CS",
    "central limit theorem": "sec:P.24",
    "central limit theorem for autoregressive scores": "thm:ar-score-clt",
    "conditional variance decomposition": "prop:condvar",
    "construction of the past space": "def:past",
    "continuous mapping theorem": "thm:cmt",
    "convex programme": "sec:P.3b",
    "definition of Student's $t$": "def:chisq-t-F",
    "definition of the $F$ law": "def:chisq-t-F",
    "duality theory": "sec:P.3b",
    "Lyapunov corollary": "cor:lyapunov",
    "maximum likelihood theorem": "thm:mle",
    "mean value theorem": "cor:MVT",
    "moments of $\\chi^2$": "prop:chisq-moments",
    "properties of the trace": "prop:trace",
    "proposition on positive definite matrices": "prop:pd-eigen",
    "proposition on positive semi-definite matrices": "prop:pd-eigen",
    "proposition on the eigenvalues of positive semi-definite matrices": "prop:pd-eigen",
    "proposition on the operator norm": "prop:opnorm",
    "Pythagoras theorem": "thm:pythagoras",
    "rank--nullity theorem": "thm:rank-nullity",
    "Sherman--Morrison lemma": "lem:sherman",
    "singular value decomposition": "thm:svd",
    "Slutsky theorem": "thm:slutsky",
    "Slutsky's theorem": "thm:slutsky",
    "spectral theorem": "thm:spectral",
    "two rules of matrix differentiation": "lem:matrix-diff",
    "variance under a linear map": "prop:var-linear",
}

# Citations of other forms: (pattern, labels). A pattern with groups links each group to its label in
# turn; one without links the whole match.
PREREQ_SPOTS = {
    "unit01": [  # "the prerequisites' theorem": the theorem conditional expectation in L^2, just cited
        (r"[Pp]rerequisites'[\s~]+theorem(?![\s~]*\\emph)", ["thm:condexp"]),
    ],
    "unit04": [
        (r"their[\s~]+theorem[\s~]+\\emph\{closure[\s~]+under[\s~]+affine[\s~]+maps\}", ["thm:mvn-linear"]),
    ],
    "unit08": [
        (r"(continuous[\s~]+mapping[\s~]+theorem)[\s~]+and[\s~]+(Slutsky's[\s~]+theorem" + _OFPRQ + ")",
         ["thm:cmt", "thm:slutsky"]),
    ],
    "unit14": [
        (r"(Prerequisites[\s~]+§§4)[\s~]+and[\s~]+(5)", ["sec:P.3", "sec:P.3b"]),
        (r"theorems[\s~]+(\\emph\{weak[\s~]+duality\}),[\s~]+(\\emph\{Slater[\s~]+implies[\s~]+strong[\s~]+"
         r"duality\})[\s~]+and[\s~]+(\\emph\{Karush--Kuhn--Tucker\})", ["thm:weak-duality", "thm:slater", "thm:kkt"]),
        (r"[Pp]rerequisites'[\s~]+§5", ["sec:P.3b"]),
        (r"Prerequisites[\s~]+§15", ["sec:P.11"]),
        # "the converse half of the prerequisites' theorem": the Karush--Kuhn--Tucker theorem
        (r"[Pp]rerequisites'[\s~]+theorem(?![\s~]*\\emph)", ["thm:kkt"]),
    ],
}

# Mentions of the prerequisites that cite nothing.
PREREQ_PROSE = [
    r"beyond[\s~]+the[\s~]+prerequisites[\s~]+as[\s~]+they[\s~]+stand",
    r"which[\s~]+the[\s~]+prerequisites[\s~]+do[\s~]+not[\s~]+construct",
]


def _norm(title: str) -> str:
    t = " ".join(title.replace("~", " ").split()).lower()
    return re.sub(r"^(a|an|the)\s+", "", t)


def _words(name: str) -> str:
    return _SP.join(re.escape(w) for w in name.split())


_prereq_cache: dict = {}


def _prereq() -> tuple:
    """({normalised title: (environment, label)}, set of labels, {label: number}) of the prerequisites."""
    if not _prereq_cache:
        s = PREREQ_SRC.read_text(encoding="utf-8")
        titles = {}
        for m in re.finditer(r"\\begin\{(" + _ENVS + r")\}\[" + _TITLE + r"\]\s*\\label\{([^}]*)\}", s):
            titles.setdefault(_norm(m.group(2)), (m.group(1), m.group(3)))
        for m in re.finditer(r"\\section\{([^}]*)\}\s*\\label\{([^}]*)\}", s):
            titles.setdefault(_norm(m.group(1)), ("section", m.group(2)))
        labels = set(re.findall(r"\\label\{([^}]*)\}", s))
        aux = PREREQ_AUX.read_text(encoding="utf-8", errors="replace") if PREREQ_AUX.exists() else ""
        numbers = dict(re.findall(r"\\newlabel\{([^}]*)\}\{\{([^{}]*)\}", aux))
        _prereq_cache.update(titles=titles, labels=labels, numbers=numbers)
    return _prereq_cache["titles"], _prereq_cache["labels"], _prereq_cache["numbers"]


def link_prereq(unit: str, s: str) -> tuple:
    """Make the citations of the prerequisites in the text s links. Returns (text, links, problems)."""
    titles, labels, numbers = _prereq()
    start = s.find("\\begin{document}")
    problems, cands, dead = [], [], []

    def where(pos):
        return f"line {s.count(chr(10), 0, pos) + 1}"

    def in_comment(pos):
        return re.search(r"(?<!\\)%", s[s.rfind("\n", 0, pos) + 1:pos]) is not None

    def by_title(title, kind, a, b):
        hit = titles.get(_norm(title))
        if hit is None:
            hit = titles.get(re.sub(r"\s+(theorem|lemma|proposition|corollary|definition)$", "", _norm(title)))
        if hit is None:
            problems.append(f"{where(a)}: no item of the prerequisites is titled '{' '.join(title.split())}'")
            dead.append((a, b))
            return None
        if kind and kind != hit[0]:
            problems.append(f"{where(a)}: '{' '.join(title.split())}' is cited as a {kind}, "
                            f"but the prerequisites make it a {hit[0]}")
        return hit[1]

    for m in _HEAD.finditer(s):
        lab = by_title(m.group(2), m.group(1), m.start(), m.end())
        pieces, pos = ([(m.start(), m.end(), lab)] if lab else []), m.end()
        while (m2 := _MORE.match(s, pos)):
            kind = re.match(_TYPES, m2.group(2))
            lab = by_title(m2.group(3), kind.group(0) if kind else m.group(1), m2.start(2), m2.end(2))
            if lab:
                pieces.append((m2.start(2), m2.end(2), lab))
            pos = m2.end()
        cands.append((m.start(), pos, 1, pieces))
    for m in _BARE.finditer(s):
        lab = by_title(m.group(1), None, m.start(), m.end())
        if lab:
            cands.append((m.start(), m.end(), 2, [(m.start(), m.end(), lab)]))
    for m in _POST.finditer(s):
        lab = by_title(m.group(2), m.group(1), m.start(), m.end())
        if lab:
            cands.append((m.start(), m.end(), 3, [(m.start(), m.end(), lab)]))
    names = {_norm(n): lab for n, lab in PREREQ_NAMES.items()}
    alt = "|".join(_words(n) for n in sorted(PREREQ_NAMES, key=len, reverse=True))
    for rank, pat in ((4, _PRQ + r"(" + alt + r")(?![A-Za-z])"), (5, r"(?<![A-Za-z])(" + alt + r")" + _OFPRQ)):
        for m in re.finditer(pat, s):
            cands.append((m.start(), m.end(), rank, [(m.start(), m.end(), names[_norm(m.group(1))])]))
    for pat, labs in PREREQ_SPOTS.get(unit, []):
        if not re.search(pat, s):
            problems.append(f"PREREQ_SPOTS pattern matches nothing: {pat}")
        for m in re.finditer(pat, s):
            spans = [m.span(i) for i in range(1, m.re.groups + 1)] or [m.span()]
            cands.append((m.start(), m.end(), 0, [(a, b, lab) for (a, b), lab in zip(spans, labs)]))

    kept, end = [], -1
    for c in sorted(cands, key=lambda c: (c[0], c[2])):
        if c[0] >= end and c[0] > start and not in_comment(c[0]):
            kept.append(c)
            end = c[1]
    pieces = [p for c in kept for p in c[3]]
    for a, b, lab in pieces:
        if lab not in labels:
            problems.append(f"{where(a)}: the prerequisites have no label {lab}")
        n = re.search(r"(\d+)\s*$", s[a:b])
        if lab.startswith("sec:") and n and numbers.get(lab) != n.group(1):
            problems.append(f"{where(a)}: '{' '.join(s[a:b].split())}' cites {lab}, "
                            f"which prereq.pdf numbers §{numbers.get(lab, '?')}")
    covered = [(c[0], c[1]) for c in kept] + dead
    covered += [m.span() for p in PREREQ_PROSE for m in re.finditer(p, s)]
    for m in re.finditer(r"[Pp]rerequisites", s):
        if m.start() > start and not in_comment(m.start()) and not any(a <= m.start() < b for a, b in covered):
            problems.append(f"{where(m.start())}: mention of the prerequisites not linked: "
                            f"'{' '.join(s[max(0, m.start() - 50):m.end() + 50].split())}'")

    out, pos = [], 0
    for a, b, lab in pieces:
        out += [s[pos:a], "\\asmxlink{%s}{%s}{%s}" % (PREREQ_PDF, lab, s[a:b])]
        pos = b
    out.append(s[pos:])
    return "".join(out), len(pieces), problems


def _named_dests(pypdf, target: Path):
    """Named destinations of target; None if it does not exist; "unreadable" if another build is writing it."""
    import time
    if not target.exists():
        return None
    for attempt in range(3):
        try:
            return set(pypdf.PdfReader(str(target)).named_destinations)
        except Exception:
            time.sleep(5)
    return "unreadable"


def check_links(pdf: Path) -> list:
    """Follow every link of the PDF to another file: the file must exist and have the named destination."""
    try:
        import pypdf
    except ImportError:
        return ["pypdf is not installed: links not checked"]
    problems, dests = [], {}
    for page_no, page in enumerate(pypdf.PdfReader(str(pdf)).pages, 1):
        for annot in page.get("/Annots") or []:
            action = annot.get_object().get("/A")
            uri = action.get_object().get("/URI") if action else None
            if not uri or "://" in str(uri) or "#" not in str(uri):
                continue
            path, dest = str(uri).split("#", 1)
            target = (pdf.parent / path).resolve()
            if target not in dests:
                dests[target] = _named_dests(pypdf, target)
            if dests[target] is None:
                problems.append(f"p.{page_no}: {uri}: no such file")
            elif dests[target] == "unreadable":
                problems.append(f"p.{page_no}: {uri}: target unreadable (being rebuilt?); rerun --links-only")
            elif dest not in dests[target]:
                problems.append(f"p.{page_no}: {uri}: no such destination")
    return problems


def build_unit(unit: str, quiet: bool) -> dict:
    rnw = ROOT / f"{unit}.Rnw"
    tex = ROOT / f"{unit}.tex"
    pdf = ROOT / f"{unit}.pdf"
    log = ROOT / f"{unit}.log"
    has_bib = unit in UNITS_WITH_BIB

    if not rnw.exists():
        return {"unit": unit, "ok": False, "step": "missing"}

    if not quiet:
        print(f"=== {unit} ===")

    def step(label: str, cmd: list) -> int:
        if not quiet:
            print(f"  {label} ... ", end="", flush=True)
        rc, out = run(cmd, cwd=ROOT)
        if rc != 0:
            if not quiet:
                print("FAILED")
            else:
                print(f"{unit}: {label} FAILED", file=sys.stderr)
            if out.strip():
                print(out[-3000:], file=sys.stderr)
            return rc
        if not quiet:
            print("ok")
        return rc

    # 1. knit
    rc = step("knit", ["Rscript", "-e", f"knitr::knit('{rnw.name}', quiet=TRUE)"])
    if rc != 0:
        return {"unit": unit, "ok": False, "step": "knit"}

    # 2. links to the prerequisites, in the knitted .tex only
    nlinks, problems = 0, []
    if unit in UNITS:
        text, nlinks, problems = link_prereq(unit, tex.read_text(encoding="utf-8"))
        tex.write_text(text, encoding="utf-8")
        if not quiet:
            print(f"  links ... {nlinks}")
        for p in problems:
            print(f"{unit}.tex: {p}", file=sys.stderr)

    latex_cmd = ["xelatex", "-shell-escape", "-interaction=nonstopmode", tex.name]
    rc = step("xelatex (1)", latex_cmd)
    if rc != 0:
        return {"unit": unit, "ok": False, "step": "xelatex-1"}

    # A bibliography requires two successful XeLaTeX passes after BibTeX.
    if has_bib:
        rc = step("bibtex", ["bibtex", unit])
        if rc != 0:
            return {"unit": unit, "ok": False, "step": "bibtex"}

    minimum_passes = 3 if has_bib else 2
    pass_no = 1
    for pass_no in range(2, MAX_XELATEX_PASSES + 1):
        rc = step(f"xelatex ({pass_no})", latex_cmd)
        if rc != 0:
            return {"unit": unit, "ok": False, "step": f"xelatex-{pass_no}"}
        if pass_no >= minimum_passes and not latex_requests_rerun(log):
            break

    errors = count_pattern(log, r"^!|^Error:")
    undef  = count_pattern(log, r"Reference .* undefined|Citation .* undefined")
    overfull = count_pattern(log, r"Overfull \\[hv]box")
    underfull = count_pattern(log, r"Underfull \\[hv]box")
    rerun  = latex_requests_rerun(log)
    pages  = get_pages(pdf)
    ok     = pdf.exists() and errors == 0 and undef == 0 and overfull == 0 and not rerun
    badlinks = check_links(pdf) if pdf.exists() else []
    for b in badlinks:
        print(f"{unit}: link {b}", file=sys.stderr)

    if not ok and not quiet:
        show_log_tail(log)

    return {
        "unit": unit, "ok": ok, "errors": errors, "undef": undef,
        "overfull": overfull, "underfull": underfull,
        "rerun": rerun, "passes": pass_no, "pages": pages,
        "links": nlinks, "badlinks": len(badlinks) + len(problems),
    }


def main(argv: list) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n", 1)[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n", 1)[1],
    )
    parser.add_argument(
        "units", nargs="*",
        help="Documents to build (e.g. 03 07 unit11 asymp). Default: all.",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true",
        help="Suppress per-step progress; only print the summary table.",
    )
    parser.add_argument(
        "--skip-pkg-check", action="store_true",
        help="Skip the R-package availability probe.",
    )
    parser.add_argument(
        "--pkg-check", action="store_true",
        help="Run only the R-package probe and exit (no build).",
    )
    parser.add_argument(
        "--allow-missing", action="store_true",
        help="Development only: skip requested documents whose .Rnw is absent.",
    )
    parser.add_argument(
        "--links-only", action="store_true",
        help="Only follow the links to other files of the built PDFs (no build).",
    )
    args = parser.parse_args(argv)

    if args.links_only:
        names = [normalize_unit(u) for u in args.units] if args.units else list(UNITS)
        total = 0
        for u in names:
            pdf = ROOT / f"{u}.pdf"
            problems = check_links(pdf) if pdf.exists() else ["no PDF"]
            total += len(problems)
            for b in problems:
                print(f"{u}: link {b}")
        print(f"{len(names)} PDF(s) checked, {total} link problem(s).")
        return 1 if total else 0

    check_tool("Rscript")
    if not args.skip_pkg_check or args.pkg_check:
        check_r_packages()
    if args.pkg_check:
        print("All required R packages are available.")
        return 0
    for tool in ("xelatex", "bibtex", "pygmentize"):
        check_tool(tool)

    targets = [normalize_unit(u) for u in args.units] if args.units else list(DOCS)
    bad = [u for u in targets if u not in DOCS]
    if bad:
        sys.exit(f"ERROR: unknown document(s): {bad}. Valid: {DOCS}")

    present = [u for u in targets if (ROOT / f"{u}.Rnw").exists()]
    absent  = [u for u in targets if u not in present]
    if absent and not args.allow_missing:
        print(f"ERROR: missing source document(s): {', '.join(absent)}", file=sys.stderr)
        return 1
    if absent:
        print(f"(allow-missing: skipping {', '.join(absent)})", file=sys.stderr)
    if not present:
        print("ERROR: no source documents to build.", file=sys.stderr)
        return 1

    results = [build_unit(u, args.quiet) for u in present]

    print("\n" + "=" * 92)
    print(f"{'Unit':<8} {'Status':<8} {'Pages':<7} {'Passes':<7} "
          f"{'Errors':<8} {'Undef':<6} {'Over':<5} {'Under':<6} {'Rerun':<6} {'Links':<9}")
    print("-" * 92)
    for r in results:
        status = "[OK]" if r["ok"] else "[FAIL]"
        pages  = "?" if r.get("pages") is None else str(r["pages"])
        errs   = "?" if r.get("errors") is None else str(r["errors"])
        undef  = "?" if r.get("undef")  is None else str(r["undef"])
        over   = "?" if r.get("overfull")  is None else str(r["overfull"])
        under  = "?" if r.get("underfull") is None else str(r["underfull"])
        passes = "?" if r.get("passes") is None else str(r["passes"])
        rerun  = "?" if r.get("rerun")  is None else ("yes" if r["rerun"] else "no")
        links  = "?" if r.get("links") is None else (f"{r['links']}" + (f"/{r['badlinks']}!" if r["badlinks"] else ""))
        print(f"{r['unit']:<8} {status:<8} {pages:<7} {passes:<7} "
              f"{errs:<8} {undef:<6} {over:<5} {under:<6} {rerun:<6} {links:<9}")

    failed = [r for r in results if not r["ok"]]
    if failed:
        print(f"\n{len(failed)} of {len(results)} unit(s) failed.")
        return 1
    print(f"\nAll {len(results)} unit(s) built.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
