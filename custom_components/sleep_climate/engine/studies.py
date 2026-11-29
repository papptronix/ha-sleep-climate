"""The studies behind tonight's changes: a small library of PubMed papers on bed temperature and sleep, and the few
that fit tonight.

Pure Python (no Home Assistant imports). The library is filled once a week (studies.py on the Home Assistant side
does the requests): two PubMed searches per topic below (most relevant ever, most relevant of the last two years),
then one fetch of the abstracts of papers not seen before. Each paper keeps its
first author and year, its type (review, trial, ...), title, and its conclusion (the abstract's own words, shortened).
Each night `pick` chooses up to two papers per change tonight (six in all) from that change's topics: most relevant to
its reasons first, stronger evidence and newer papers ahead, papers cited in the last weeks held back. The AI that
writes the night's note gets their conclusions and cites them by number; `cite` keeps only real citations.

Nothing about the sleeper goes to PubMed: the searches are the fixed terms below.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any
from xml.etree import ElementTree

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
TOOL = "ha-sleep-climate"
PER_TOPIC = 30  # papers kept per topic, by PubMed's relevance ranking
PER_TOPIC_RECENT = 10  # and the most relevant of the last RECENT_DAYS (new research joins the library)
RECENT_DAYS = 730
REFRESH_DAYS = 7
CITED_DAYS = 30  # a paper cited within this many days ranks lower (rest of the library gets its turn)
PER_CHANGE = 2
MAX_STUDIES = 6
FINDING_CHARS = 320
# Tonight's ranking: how well a study's title and finding fit the change's reasons counts most; then its place in the
# topic's PubMed search, its kind of evidence and its age; a study cited in the last CITED_DAYS days counts less.
W_FIT, W_RANK, W_NEW, W_CITED = 3.0, 0.3, 0.15, 0.6
MIN_FIT = 0.06
EVIDENCE = {"meta-analysis": 0.2, "systematic review": 0.2, "trial": 0.15, "review": 0.1, "study": 0}

# Studies with both sleep and the thermal environment in the title, about people, with an abstract.
_CORE = ('sleep*[ti] AND (temperature*[ti] OR thermal[ti] OR thermoregulat*[ti] OR heat*[ti] OR warm*[ti] OR cool*[ti] '
         'OR cold[ti] OR skin[ti] OR bath*[ti] OR bedding[ti] OR mattress*[ti] OR "air velocity"[ti] OR climate[ti] '
         'OR microclimate[ti] OR humid*[ti] OR hot[ti])')
_FILTERS = (' AND hasabstract AND english[la] NOT (animals[mh] NOT humans[mh]) '
            'NOT (apnea[tiab] OR apnoea[tiab] OR "common cold"[ti] OR infant*[ti] OR neonat*[ti])')
_SINGLE = {
    "general": "",
    "ease": '("sleep onset"[tiab] OR "sleep latency"[tiab] OR "falling asleep"[tiab])',
    "early": '("slow wave sleep"[tiab] OR "slow-wave sleep"[tiab] OR "deep sleep"[tiab] OR "stage N3"[tiab])',
    "late": '("REM sleep"[tiab] OR "rapid eye movement"[tiab] OR "wake after sleep onset"[tiab] OR awakening*[tiab])',
    "warm_skin": '("skin temperature"[tiab] OR "body temperature"[tiab]) AND (heat*[tiab] OR cooling[tiab] OR hot[tiab])',
    "cool_skin": ('(cold[tiab] OR "foot warming"[tiab] OR "bed warming"[tiab] OR heated[tiab] '
                  'OR "electric blanket"[tiab] OR socks[tiab])'),
    "strain": '("heart rate variability"[tiab] OR "heart rate"[tiab] OR autonomic[tiab])',
    "room": '(bedroom*[tiab] OR "room temperature"[tiab] OR "ambient temperature"[tiab] OR indoor[tiab])',
    "air": ('(airflow[tiab] OR fan[tiab] OR fans[tiab] OR "air velocity"[tiab] OR "cooling mattress"[tiab] '
            'OR "cooling pad"[tiab] OR ventilat*[tiab])'),
    "timing": ('("slow wave sleep"[tiab] OR "slow-wave sleep"[tiab] OR "deep sleep"[tiab]) AND (cycle*[tiab] '
               'OR "first half"[tiab] OR "time course"[tiab] OR distribution[tiab])'),
}
TOPICS: dict[str, str] = {k: _CORE + (f" AND {v}" if v else "") + _FILTERS for k, v in _SINGLE.items()}
# Waking up isn't a thermal question: grogginess (sleep inertia) and the sleep stage you wake from.
TOPICS["wake"] = ('"sleep inertia"[tiab] AND ("sleep stage"[tiab] OR "slow wave"[tiab] OR "slow-wave"[tiab] '
                  'OR awakening*[tiab] OR "light sleep"[tiab])' + _FILTERS)

# What a topic is about, in words: for the night's matching (added to the change's own reasons).
TOPIC_WORDS = {
    "general": "bed thermal environment sleep quality warm cool",
    "ease": "sleep onset latency falling asleep skin warming distal vasodilation",
    "early": "deep slow wave sleep cool heat load core temperature",
    "late": "REM sleep awakenings wake late night thermoregulation cold",
    "warm_skin": "raised skin body temperature heat loss cooling",
    "cool_skin": "cold low skin temperature warming heated bed",
    "strain": "heart rate variability autonomic heat",
    "room": "bedroom room ambient temperature",
    "air": "airflow fan air velocity cooling skin",
    "timing": "slow wave sleep first cycles time course night",
    "wake": "sleep inertia awakening grogginess sleep stage light sleep",
}

# Always in the library (also before the first PubMed refresh, or without internet access): the studies the
# rules were built on, with their findings in short.
SEED: dict[str, dict[str, Any]] = {
    "10485703": {"t": "Kräuchi et al. 1999", "year": 1999, "kind": "study",
                 "title": "Warm feet promote the rapid onset of sleep.",
                 "finding": "Of the body measures taken, how much the skin of the hands and feet warmed (distal "
                            "vasodilation) best predicted how fast people fell asleep.",
                 "topics": {"ease": 10, "warm_skin": 20}},
    "15677527": {"t": "Raymann et al. 2005", "year": 2005, "kind": "trial", "title": "Cutaneous warming promotes sleep onset.",
                 "finding": "Warming the skin of the trunk by under 1 °C, within the comfortable range, made people fall "
                            "asleep about a quarter faster.", "topics": {"ease": 10}},
    "18192289": {"t": "Raymann et al. 2008", "year": 2008, "kind": "trial",
                 "title": "Skin deep: enhanced sleep depth by cutaneous temperature manipulation.",
                 "finding": "Raising skin temperature by 0.4 °C through the night, core unchanged, cut night-time "
                            "wakefulness and deepened sleep, most in older people, and nearly ended early-morning awakenings.",
                 "topics": {"late": 10, "early": 15, "cool_skin": 10}},
    "31102877": {"t": "Haghayegh et al. 2019", "year": 2019, "kind": "meta-analysis",
                 "title": "Before-bedtime passive body heating by warm shower or bath to improve sleep: A systematic "
                          "review and meta-analysis.",
                 "finding": "A 40-42.5 °C shower or bath 1-2 h before bed, even for 10 min, shortened the time to fall "
                            "asleep and improved sleep efficiency and sleep quality.", "topics": {"ease": 10}},
    "6165549": {"t": "Haskell et al. 1981", "year": 1981, "kind": "study",
                "title": "The effects of high and low ambient temperatures on human sleep stages.",
                "finding": "Sleep was best at a thermoneutral temperature; rooms warmer or cooler disrupted sleep "
                           "stages, and cold disrupted sleep more than heat.",
                "topics": {"late": 10, "early": 10, "room": 15}},
    "22738673": {"t": "Okamoto-Mizuno & Mizuno 2012", "year": 2012, "kind": "review",
                 "title": "Effects of thermal environment on sleep and circadian rhythm.",
                 "finding": "With bedding, heat raises wakefulness and cuts slow-wave and REM sleep, humid heat most; "
                            "cold mostly leaves sleep stages alone but stirs the heart's autonomic response.",
                 "topics": {"early": 10, "late": 10, "room": 10, "strain": 15, "general": 10}},
    "17899214": {"t": "Tsuzuki et al. 2008", "year": 2008, "kind": "study",
                 "title": "Effects of airflow on body temperatures and sleep stages in a warm humid climate.",
                 "finding": "In a warm, humid bedroom, air moving over sleepers cut their time awake compared with still "
                            "air, by lowering body and skin temperature.", "topics": {"air": 10, "warm_skin": 10}},
    "12531174": {"t": "Tassi & Muzet 2000", "year": 2000, "kind": "review", "title": "Sleep inertia.",
                 "finding": "Woken from slow-wave sleep, people are groggier than from light sleep, with REM in between; "
                            "without sleep loss the grogginess rarely lasts over 30 min.", "topics": {"wake": 10}},
    "31692489": {"t": "Hilditch & McHill 2019", "year": 2019, "kind": "review", "title": "Sleep inertia: current insights.",
                 "finding": "The grogginess after waking slows thinking until it wears off, and is worse after short "
                            "sleep and at an unfavourable time of day.", "topics": {"wake": 10}},
}

_EXCLUDE = re.compile(
    r"\b(apnoea|apnea|hypopnoea|hypopnea|mice|mouse|rats?|rodents?|drosophila|zebrafish|birds?|hamsters?|monkeys?|"
    r"shrews?|piglets?|lambs?|infants?|neonat\w*|preterm|common cold|cancer|tumou?rs?|psoriasis|eczema|atopic)\b", re.I)
_THERMAL = re.compile(r"\b(temperatures?|thermal|thermo\w*|heat\w*|warm\w*|cool\w*|cold|hot|bath\w*|bedding|"
                      r"mattress\w*|quilts?|blankets?|airflow|humid\w*)\b", re.I)
_SLEEP = re.compile(r"\bsleep", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")
_WORD = re.compile(r"[a-z][a-z0-9-]{2,}")
_STOP = set("""the and for with that this from were was are has have had but not all any can its into than then
there their these those also more most less our out over per such very via who why how what when which while within
without between during after before about across among both each few may might much must only other same some still
study studies results result conclusion conclusions conclude concluded findings found showed shows show suggest suggests
suggested effect effects associated association participants subjects patients group groups compared compare using used
data analysis significant significantly increase increased decrease decreased higher lower your you tonight last night
usually lately min""".split())


# ---------- PubMed ----------
def search_params(topic: str, recent: bool = False) -> dict[str, str]:
    """A topic's search: its most relevant papers of all time, or (recent) of the last two years."""
    params = {"db": "pubmed", "term": TOPICS[topic], "retmax": str(PER_TOPIC), "sort": "relevance", "retmode": "json",
              "tool": TOOL}
    if recent:
        params.update(retmax=str(PER_TOPIC_RECENT), datetype="pdat", reldate=str(RECENT_DAYS))
    return params


def fetch_params(ids: list[str]) -> dict[str, str]:
    return {"db": "pubmed", "id": ",".join(ids), "retmode": "xml", "rettype": "abstract", "tool": TOOL}


def _text(el: ElementTree.Element | None) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _label(authors: list[ElementTree.Element], year: int | None) -> str:
    names = [_text(a.find("LastName")) or _text(a.find("CollectiveName")) for a in authors]
    names = [n for n in names if n]
    who = names[0] if len(names) == 1 else f"{names[0]} & {names[1]}" if len(names) == 2 else \
        f"{names[0]} et al." if names else "Anonymous"
    return f"{who} {year}" if year else who


def _kind(types: list[str]) -> str:
    for name, kind in (("Meta-Analysis", "meta-analysis"), ("Systematic Review", "systematic review"),
                       ("Randomized Controlled Trial", "trial"), ("Clinical Trial", "trial"), ("Review", "review")):
        if any(t.startswith(name) for t in types):
            return kind
    return "study"


def shorten(text: str, limit: int = FINDING_CHARS) -> str:
    """Whole sentences up to `limit` characters (the first one cut with an ellipsis if it's longer)."""
    out = ""
    for s in _SENTENCE.split(text.strip()):
        if len(out) + len(s) + 1 > limit:
            break
        out = f"{out} {s}".strip()
    return out or text[: limit - 1].rsplit(" ", 1)[0] + "…"


def finding_of(sections: list[tuple[str, str]]) -> str:
    """The abstract's conclusion: its CONCLUSION(S) section, else its last two sentences."""
    for label, text in sections:
        if "CONCLU" in label.upper() and text:
            return shorten(text)
    sentences = _SENTENCE.split(" ".join(t for _, t in sections).strip())
    return shorten(" ".join(sentences[-2:])) if sentences and sentences[0] else ""


def parse_articles(xml_text: str) -> dict[str, dict[str, Any]]:
    """A PubMed efetch (XML) -> {pmid: paper}."""
    out: dict[str, dict[str, Any]] = {}
    root = ElementTree.fromstring(xml_text)
    for art in root.iter("PubmedArticle"):
        pmid = _text(art.find("MedlineCitation/PMID"))
        a = art.find("MedlineCitation/Article")
        if not pmid or a is None:
            continue
        sections = [(el.get("NlmCategory") or el.get("Label") or "", _text(el)) for el in a.findall("Abstract/AbstractText")]
        year_txt = _text(a.find("Journal/JournalIssue/PubDate/Year")) or _text(a.find("Journal/JournalIssue/PubDate/MedlineDate"))
        m = re.match(r"\d{4}", year_txt) or re.match(r"\d{4}", _text(a.find("ArticleDate/Year")))
        year = int(m.group(0)) if m else None
        out[pmid] = {
            "t": _label(a.findall("AuthorList/Author"), year), "year": year,
            "kind": _kind([_text(t) for t in a.findall("PublicationTypeList/PublicationType")]),
            "title": _text(a.find("ArticleTitle")), "finding": finding_of(sections),
            "abstract": " ".join(t for _, t in sections),
        }
    return out


def relevant(paper: dict[str, Any], topic: str) -> bool:
    """Is it about people sleeping (and, but for waking up, about temperature)? PubMed's search is broad."""
    text = f"{paper.get('title', '')} {paper.get('abstract', '')}"
    if not paper.get("finding") or not _SLEEP.search(text) or _EXCLUDE.search(text):
        return False
    return "inertia" in text.lower() if topic == "wake" else bool(_THERMAL.search(text))


def update_library(papers: dict[str, dict[str, Any]], fetched: dict[str, dict[str, Any]],
                   ranked: dict[str, list[str]]) -> list[str]:
    """Add this week's search results to the library (in place) and return the new papers set aside.

    papers: the library {pmid: paper}; fetched: the papers new this week (parse_articles); ranked: each topic's
    search result in PubMed's order. A paper's place in a topic is its place among the topic's kept papers."""
    for topic, ids in ranked.items():
        rank = 0
        for pid in ids:
            if pid not in papers:
                if pid not in fetched or not relevant(fetched[pid], topic):
                    continue
                papers[pid] = {k: fetched[pid][k] for k in ("t", "year", "kind", "title", "finding")} | {"topics": {}}
            papers[pid]["topics"][topic] = rank
            rank += 1
    return sorted(pid for pid in fetched if pid not in papers)


# ---------- tonight ----------
def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP]


def all_papers(library: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The library's papers and the built-in ones (a built-in paper keeps its own finding and topics: PubMed ranks
    a well-cited paper high in topics it isn't about)."""
    papers = {pid: p for pid, p in ((library or {}).get("papers") or {}).items() if pid not in SEED}
    papers.update(SEED)
    return papers


def topics_of(change: dict[str, Any]) -> list[str]:
    return list(change.get("topics") or ["general"])


def pick(library: dict[str, Any] | None, changes: list[dict[str, Any]], cited: dict[str, str], today: dt.date,
         per_change: int = PER_CHANGE, limit: int = MAX_STUDIES) -> tuple[list[dict[str, Any]], list[list[int]]]:
    """Tonight's studies, and for each change the numbers (1-based) of its studies.

    With no changes (a normal night) the studies are general ones on the bed's climate and sleep (two at most).
    cited: {pmid: "YYYY-MM-DD"} when each was last cited for this sleeper."""
    papers = all_papers(library)
    docs = {pid: _tokens(f"{p['title']} {p['finding']}") for pid, p in papers.items()}
    df: dict[str, int] = {}
    for toks in docs.values():
        for w in set(toks):
            df[w] = df.get(w, 0) + 1
    n_docs = len(docs)

    def vec(toks: list[str]) -> dict[str, float]:
        v: dict[str, float] = {}
        for w in toks:
            v[w] = v.get(w, 0) + math.log((n_docs + 1) / (df.get(w, 0) + 1)) + 1
        norm = math.sqrt(sum(x * x for x in v.values())) or 1
        return {w: x / norm for w, x in v.items()}

    vecs = {pid: vec(t) for pid, t in docs.items()}
    asked = changes or [{"topics": ["general"], "why": "", "science": ""}]
    studies: list[str] = []
    numbers: list[list[int]] = []
    for c in asked:
        topics = topics_of(c)
        # The change's reasons (its science twice: that's what a study can back) and its topics' words.
        q = vec(_tokens(" ".join([c.get("why") or "", c.get("science") or "", c.get("science") or "",
                                  c.get("short") or ""] + [TOPIC_WORDS.get(t, "") for t in topics])))
        scored = []
        for pid, p in papers.items():
            ranks = [p["topics"][t] for t in topics if t in p["topics"]]
            if not ranks:
                continue
            fit = sum(q.get(w, 0) * x for w, x in vecs[pid].items())
            if fit < MIN_FIT and pid not in SEED:
                continue  # in the topic's search, but not about this
            s = W_FIT * fit + W_RANK * (1 - min(min(ranks), PER_TOPIC) / PER_TOPIC)
            s += EVIDENCE.get(p.get("kind"), 0)
            if p.get("year"):
                s += W_NEW * max(0.0, 1 - (today.year - p["year"]) / 25)
            if pid in cited:
                days = (today - dt.date.fromisoformat(cited[pid])).days
                if 0 <= days < CITED_DAYS:
                    s -= W_CITED * (1 - days / CITED_DAYS)
            scored.append((s, pid))
        mine: list[int] = []
        want = per_change if changes else 2
        for _, pid in sorted(scored, key=lambda x: (-x[0], x[1])):
            if len(mine) >= want:
                break
            if pid not in studies and len(studies) >= limit:
                continue
            if pid not in studies:
                studies.append(pid)
            if studies.index(pid) + 1 not in mine:
                mine.append(studies.index(pid) + 1)
        numbers.append(mine)
    return [ref(pid, papers[pid]) for pid in studies], numbers


def ref(pid: str, p: dict[str, Any]) -> dict[str, Any]:
    return {"id": pid, "t": p["t"], "u": f"https://pubmed.ncbi.nlm.nih.gov/{pid}/", "kind": p.get("kind") or "study",
            "year": p.get("year"), "title": p["title"], "finding": p["finding"]}


def prompt_lines(studies: list[dict[str, Any]]) -> str:
    return "\n".join(f"[{i}] {s['t']}, {s['kind']}: {s['finding']}" for i, s in enumerate(studies, 1))


_CITE = re.compile(r"\s*\[(\d+(?:\s*[,;–-]\s*\d+)*)\]")


def cite(text: str, studies: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """The note with its citations renumbered 1, 2, ... in order of appearance (numbers that aren't one of tonight's
    studies dropped), and the studies cited, in that order."""
    order: list[int] = []

    def sub(m: re.Match[str]) -> str:
        nums = [int(x) for x in re.findall(r"\d+", m.group(1))]
        keep = []
        for n in nums:
            if 1 <= n <= len(studies):
                if n not in order:
                    order.append(n)
                keep.append(order.index(n) + 1)
        return f" [{', '.join(str(k) for k in sorted(set(keep)))}]" if keep else ""

    out = _CITE.sub(sub, text)
    out = re.sub(r"\s+([.,;:!?])", r"\1", out).strip()
    return out, [{k: studies[n - 1][k] for k in ("id", "t", "u", "kind", "year")} for n in order]
