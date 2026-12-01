"""The library of studies behind the night's changes (engine/studies.py), kept up to date from PubMed.

Once a week, in the background: two PubMed searches per topic (its most relevant papers, and the most relevant of the
last two years), then the abstracts of the papers not seen before in one or two requests (the first time ~210, ~3.6 MB;
later weeks only new papers). Measured against PubMed 11-28: first fill 20 requests, 3.6 MB, ~18 s; a week later
19 requests, ~0.2 MB. Requests go 0.4 s apart (NCBI allows 3 a second), far under the 100-request jobs NCBI asks to
keep to off-peak hours. Papers about animals, sleep apnea and the like are dropped.
With an AI Task entity set (the AI note option), each new paper's abstract is boiled down once to one sentence on what
it found, which every night's note then uses; without one, the abstract's own conclusion is used. The library and when
each paper was last cited (per sleeper) are saved in .storage/sleep_climate.studies (~100 KB).

The requests carry only the fixed search terms and the tool name (no data about the sleeper).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .engine import studies

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
RETRY = dt.timedelta(hours=12)  # after a failed refresh
RETRY_EMPTY = dt.timedelta(hours=1)  # after a failed refresh while the library has never been filled
PAUSE_S = 0.4  # between PubMed requests
FETCH_CHUNK = 200
GIST_BATCH = 8
GIST_TIMEOUT_S = 90
MAX_GIST_CALLS = 40  # per refresh (the first fills ~180 papers in ~23 calls)
GIST_TRIES = 3  # a paper the AI hasn't summed up after this many tries keeps the abstract's own conclusion
MAX_BODY = 20_000_000  # bytes, per PubMed answer (the biggest, ~200 abstracts, is ~3.5 MB)

GIST_PROMPT = """Below are abstracts of sleep studies, each headed by its PubMed id. For each one, write a single plain \
sentence (30 words at most) stating what the study found about how temperature, heat, cold, airflow, bedding or \
waking from a sleep stage affects people's sleep, as a fact from the abstract only (no numbers it doesn't give, no \
hedging words like "this study"). If a study isn't about that, write "-" for it.

Answer with one line per study, in this form and nothing else:
<PubMed id>: <sentence or ->

{abstracts}"""


class StudyLibrary:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.studies")
        self.data: dict[str, Any] = {"fetched": None, "tried": None, "papers": {}, "rejected": [], "cited": {}}
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        self.data.update(await self._store.async_load() or {})

    def due(self, now: dt.datetime) -> bool:
        """A PubMed refresh is due: never done or a week old, and not within 12 h of the last try."""
        tried = dt_util.parse_datetime(self.data["tried"]) if self.data.get("tried") else None
        if tried and now - tried < (RETRY if self.data.get("fetched") else RETRY_EMPTY):
            return False
        fetched = dt_util.parse_datetime(self.data["fetched"]) if self.data.get("fetched") else None
        return fetched is None or now - fetched >= dt.timedelta(days=studies.REFRESH_DAYS)

    def _gist_todo(self) -> list[str]:
        return sorted(pid for pid, p in self.data["papers"].items()
                      if not p.get("gist") and p.get("gist_tries", 0) < GIST_TRIES)

    def needs_gists(self) -> bool:
        return bool(self._gist_todo())

    # ---------- tonight ----------
    def pick(self, entry_id: str, changes: list[dict[str, Any]], today: dt.date, **kw: Any):
        library = {"papers": {pid: dict(p, finding=p.get("gist") or p["finding"])
                              for pid, p in self.data["papers"].items()}}
        return studies.pick(library, changes, self.data["cited"].get(entry_id) or {}, today, **kw)

    async def async_cited(self, entry_id: str, ids: list[str], today: dt.date) -> None:
        if not ids:
            return
        mine = self.data["cited"].setdefault(entry_id, {})
        mine.update({pid: today.isoformat() for pid in ids})
        old = (today - dt.timedelta(days=90)).isoformat()
        self.data["cited"][entry_id] = {k: v for k, v in mine.items() if v >= old}
        await self._store.async_save(self.data)

    # ---------- refresh ----------
    async def async_refresh(self, ai_entity: str | None = None) -> None:
        """Bring the library up to date (when due), then write the missing one-sentence findings (with an AI)."""
        async with self._lock:
            now = dt_util.utcnow()
            fetched: dict[str, dict[str, Any]] = {}
            if self.due(now):
                self.data["tried"] = now.isoformat()
                try:
                    fetched = await self._fetch()
                    self.data["fetched"] = now.isoformat()
                except Exception:  # noqa: BLE001 - PubMed down or changed: the library stays as it was
                    _LOGGER.warning("Couldn't update the studies from PubMed; trying again later", exc_info=True)
                await self._store.async_save(self.data)
            if ai_entity and self.needs_gists() and self.hass.services.has_service("ai_task", "generate_data"):
                await self._gists(ai_entity, fetched)  # the abstracts just fetched: not downloaded twice
                await self._store.async_save(self.data)

    async def _get(self, path: str, params: dict[str, str]) -> bytes:
        session = async_get_clientsession(self.hass)
        async with asyncio.timeout(60):
            resp = await session.get(studies.EUTILS + path, params=params)
            resp.raise_for_status()
            body = await read_all(resp.content)
        await asyncio.sleep(PAUSE_S)
        return body

    async def _search(self, topic: str, recent: bool) -> list[str]:
        import json

        body = await self._get("esearch.fcgi", studies.search_params(topic, recent))
        return json.loads(body)["esearchresult"]["idlist"]

    async def _fetch(self) -> dict[str, dict[str, Any]]:
        """This week's searches; the new papers' abstracts are returned (for their one-sentence findings)."""
        ranked: dict[str, list[str]] = {}
        for topic in studies.TOPICS:
            ids = await self._search(topic, False)
            ranked[topic] = ids + [pid for pid in await self._search(topic, True) if pid not in ids]
        papers = self.data["papers"]
        known = set(papers) | set(self.data["rejected"])
        new = sorted({pid for ids in ranked.values() for pid in ids} - known)
        fetched: dict[str, dict[str, Any]] = {}
        for k in range(0, len(new), FETCH_CHUNK):
            xml = await self._get("efetch.fcgi", studies.fetch_params(new[k:k + FETCH_CHUNK]))
            fetched.update(await self.hass.async_add_executor_job(studies.parse_articles, xml.decode("utf-8", "replace")))
        studies.update_library(papers, fetched, ranked)
        rejected = [pid for pid in new if pid not in papers]  # also any PubMed didn't send back: not asked for again
        self.data["rejected"] = sorted(set(self.data["rejected"]) | set(rejected))[-2000:]
        _LOGGER.debug("Studies: %d new, %d set aside; library %d", len(new), len(rejected), len(papers))
        return fetched

    async def _gists(self, ai_entity: str, have: dict[str, dict[str, Any]]) -> None:
        """One sentence per paper on what it found, written once by the AI from the abstract (`have`: abstracts
        already fetched; the others, from an earlier week, are fetched again)."""
        todo = self._gist_todo()
        calls = 0
        for k in range(0, len(todo), FETCH_CHUNK):
            chunk = todo[k:k + FETCH_CHUNK]
            abstracts = {pid: have[pid] for pid in chunk if pid in have}
            missing = [pid for pid in chunk if pid not in abstracts]
            if missing:
                try:
                    xml = await self._get("efetch.fcgi", studies.fetch_params(missing))
                    abstracts.update(await self.hass.async_add_executor_job(
                        studies.parse_articles, xml.decode("utf-8", "replace")))
                except Exception:  # noqa: BLE001
                    _LOGGER.warning("Couldn't fetch abstracts for the study summaries", exc_info=True)
                    return
            for b in range(0, len(chunk), GIST_BATCH):
                if calls >= MAX_GIST_CALLS:
                    return
                batch = []
                for pid in chunk[b:b + GIST_BATCH]:
                    if abstracts.get(pid, {}).get("abstract"):
                        batch.append(pid)
                    else:  # no abstract came back: counts as a try
                        self.data["papers"][pid]["gist_tries"] = self.data["papers"][pid].get("gist_tries", 0) + 1
                if not batch:
                    continue
                text = "\n\n".join(f"PubMed id {pid}: {abstracts[pid]['title']}\n{abstracts[pid]['abstract'][:1500]}"
                                   for pid in batch)
                calls += 1
                try:
                    async with asyncio.timeout(GIST_TIMEOUT_S):
                        resp = await self.hass.services.async_call(
                            "ai_task", "generate_data",
                            {"task_name": "Sleep Climate study summaries", "entity_id": ai_entity,
                             "instructions": GIST_PROMPT.format(abstracts=text)},
                            blocking=True, return_response=True)
                except Exception:  # noqa: BLE001 - next refresh tries again
                    _LOGGER.warning("The AI couldn't summarise the studies", exc_info=True)
                    return
                data = (resp or {}).get("data") if isinstance(resp, dict) else None
                gists = parse_gists(data if isinstance(data, str) else "", batch)
                for pid in batch:
                    gist = gists.get(pid)
                    if gist == "-":  # not about temperature and sleep after all
                        self.data["papers"].pop(pid, None)
                        self.data["rejected"].append(pid)
                    elif gist:
                        self.data["papers"][pid]["gist"] = gist
                    else:  # left out of the answer: tried again next time, a few times at most
                        self.data["papers"][pid]["gist_tries"] = self.data["papers"][pid].get("gist_tries", 0) + 1


async def read_all(stream: Any, limit: int = MAX_BODY) -> bytes:
    """A whole answer, up to `limit` bytes. (A stream's read(n) returns only what has arrived so far: PubMed's
    answers came in pieces, so every refresh broke on cut-off JSON and the library stayed empty, until 0.4.4.)"""
    body = bytearray()
    async for chunk in stream.iter_chunked(1 << 16):
        body += chunk
        if len(body) > limit:
            raise ValueError(f"PubMed's answer is over {limit} bytes")
    return bytes(body)


_GIST_LINE = re.compile(r"^\W*(?:PubMed id\s*)?(\d{4,9})\W*[:\-–]\s*(.+)$", re.I)


def parse_gists(text: str, asked: list[str]) -> dict[str, str]:
    """The AI's answer -> {pmid: sentence or "-"} for the papers that were asked about."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _GIST_LINE.match(line.strip())
        if m and m.group(1) in asked:
            s = " ".join(m.group(2).split()).strip().strip('"')
            out[m.group(1)] = "-" if s in ("-", "–", "—") else studies.shorten(s, 260)
    return out
