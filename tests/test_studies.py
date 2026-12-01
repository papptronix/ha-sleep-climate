"""The study library: PubMed parsing and filtering, tonight's picks, citations in the AI note, the weekly refresh."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
from unittest import mock
import time

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.core import HomeAssistant, SupportsResponse
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.sleep_climate.const import DOMAIN
from custom_components.sleep_climate.engine import program, studies
from custom_components.sleep_climate.studies import StudyLibrary, parse_gists, read_all

from .test_init import BED, START, fake_bed, mock_oura, switch_id


def article(pmid: str, title: str, abstract: str | list[tuple[str, str]], authors=("Smith",), year=2020,
            types=("Journal Article",)) -> str:
    if isinstance(abstract, str):
        body = f"<AbstractText>{abstract}</AbstractText>"
    else:
        body = "".join(f'<AbstractText Label="{lab}" NlmCategory="{lab}">{t}</AbstractText>' for lab, t in abstract)
    names = "".join(f"<Author><LastName>{a}</LastName></Author>" for a in authors)
    kinds = "".join(f"<PublicationType>{t}</PublicationType>" for t in types)
    return (f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article><Journal><JournalIssue><PubDate>"
            f"<Year>{year}</Year></PubDate></JournalIssue></Journal><ArticleTitle>{title}</ArticleTitle>"
            f"<Abstract>{body}</Abstract><AuthorList>{names}</AuthorList><PublicationTypeList>{kinds}"
            f"</PublicationTypeList></Article></MedlineCitation></PubmedArticle>")


def xml(*arts: str) -> str:
    return f"<?xml version='1.0'?><PubmedArticleSet>{''.join(arts)}</PubmedArticleSet>"


COOL = article("1001", "A cooler bed deepens sleep.", [
    ("BACKGROUND", "Heat load affects sleep."), ("METHODS", "Twenty adults slept in a cooled bed."),
    ("RESULTS", "Slow-wave sleep rose."),
    ("CONCLUSIONS", "Cooling the bed increased slow-wave sleep. It also calmed the heart.")],
    authors=("Herberger", "Penzel", "Fietze"), year=2024, types=("Journal Article", "Randomized Controlled Trial"))
RATS = article("1002", "Sleep temperature in rats.", "Rats slept warmer. Their sleep changed with ambient temperature.")
APNEA = article("1003", "Airflow during sleep apnea.", "Nasal airflow and temperature in obstructive sleep apnea.")
INERTIA = article("1004", "Waking from deep sleep.",
                  "Sleep inertia was worst after slow-wave sleep. Light sleep was best to wake from.",
                  authors=("Tonetti", "Natale"), year=2022, types=("Review",))
ONSET = article("1005", "Warm skin and sleep onset.", "Skin warming before bed shortened sleep onset latency in adults. "
                "Warmer feet predicted falling asleep sooner.", authors=("Lee",), year=2023,
                types=("Meta-Analysis", "Journal Article"))


# ---------- PubMed parsing and filtering ----------
def test_parse_articles() -> None:
    p = studies.parse_articles(xml(COOL, INERTIA, ONSET))
    assert p["1001"]["t"] == "Herberger et al. 2024" and p["1001"]["kind"] == "trial"
    assert p["1001"]["finding"] == "Cooling the bed increased slow-wave sleep. It also calmed the heart."
    assert p["1004"]["t"] == "Tonetti & Natale 2022" and p["1004"]["kind"] == "review"
    assert p["1005"]["t"] == "Lee 2023" and p["1005"]["kind"] == "meta-analysis"
    # No conclusions section: the last two sentences.
    assert p["1005"]["finding"].startswith("Skin warming before bed") and "sooner" in p["1005"]["finding"]


def test_relevant_and_update() -> None:
    fetched = studies.parse_articles(xml(COOL, RATS, APNEA, INERTIA, ONSET))
    assert studies.relevant(fetched["1001"], "early")
    assert not studies.relevant(fetched["1002"], "early")  # animals
    assert not studies.relevant(fetched["1003"], "air")  # sleep apnea
    assert studies.relevant(fetched["1004"], "wake") and not studies.relevant(fetched["1001"], "wake")
    papers: dict = {}
    rejected = studies.update_library(papers, fetched, {"early": ["1002", "1001"], "air": ["1003"], "wake": ["1004"],
                                                        "ease": ["1005", "1001"]})
    assert set(papers) == {"1001", "1004", "1005"} and rejected == ["1002", "1003"]
    assert papers["1001"]["topics"] == {"early": 0, "ease": 1}  # its place among the topic's kept papers
    assert "abstract" not in papers["1001"]


def test_shorten() -> None:
    long = "First sentence here. " + "Second one is much longer " * 20 + "end."
    assert studies.shorten(long, 60) == "First sentence here."
    assert studies.shorten("x" * 50 + " " + "y" * 400, 60).endswith("…")


# ---------- tonight ----------
TODAY = dt.date(2026, 11, 28)
LATE = {"why": "Last night you were awake late: late night 2° warmer.", "science": "REM sleep fills the late night.",
        "short": "Late night +2°", "topics": ["late"]}
EARLY = {"why": "Less deep sleep lately: deep-sleep hours 2° cooler, fan 5% higher.", "short": "Deep-sleep hours −2°",
         "topics": ["early", "air"]}


def test_pick_by_change() -> None:
    found, numbers = studies.pick(None, [LATE, EARLY], {}, TODAY)
    assert len(numbers) == 2 and all(1 <= len(n) <= 2 for n in numbers)
    ids = [s["id"] for s in found]
    assert len(ids) == len(set(ids)) <= studies.MAX_STUDIES
    for change, nums in zip([LATE, EARLY], numbers, strict=True):
        for n in nums:  # each study is from one of the change's topics
            assert set(studies.SEED[found[n - 1]["id"]]["topics"]) & set(change["topics"])
    assert all(s["u"] == f"https://pubmed.ncbi.nlm.nih.gov/{s['id']}/" and s["finding"] for s in found)


def test_pick_rotates_recently_cited() -> None:
    first, _ = studies.pick(None, [LATE], {}, TODAY)
    cited = {s["id"]: (TODAY - dt.timedelta(days=1)).isoformat() for s in first}
    again, _ = studies.pick(None, [LATE], cited, TODAY)
    assert again[0]["id"] not in cited  # another one first (the built-in late-night studies are only three)
    later, _ = studies.pick(None, [LATE], {k: "2026-01-01" for k in cited}, TODAY)  # long ago: back in
    assert [s["id"] for s in later] == [s["id"] for s in first]


def test_pick_prefers_library_paper_that_fits() -> None:
    lib = {"papers": {"1001": {"t": "Herberger et al. 2024", "year": 2024, "kind": "trial",
                               "title": "Enhanced conductive body heat loss during sleep increases slow-wave sleep.",
                               "finding": "Cooling the bed increased deep slow-wave sleep and lowered heart rate.",
                               "topics": {"early": 0}}}}
    found, numbers = studies.pick(lib, [EARLY], {}, TODAY)
    assert found[numbers[0][0] - 1]["id"] == "1001"


def test_pick_normal_night() -> None:
    found, numbers = studies.pick(None, [], {}, TODAY)
    assert numbers == [[1]] and found[0]["id"] == "22738673"  # the one general study built in


def test_cite() -> None:
    found = [studies.ref(pid, studies.SEED[pid]) for pid in ("6165549", "22738673", "18192289")]
    text, refs = studies.cite("Late night warmer, as cold breaks REM sleep [3]. Cooler early [1, 9] . Also [7].", found)
    assert text == "Late night warmer, as cold breaks REM sleep [1]. Cooler early [2]. Also."
    assert [r["id"] for r in refs] == [found[2]["id"], found[0]["id"]]
    assert studies.cite("No studies.", found) == ("No studies.", [])


def test_parse_gists() -> None:
    out = parse_gists("1001: A cooler bed raised slow-wave sleep.\nPubMed id 1004: -\n9999: other\nnoise", ["1001", "1004"])
    assert out == {"1001": "A cooler bed raised slow-wave sleep.", "1004": "-"}


# ---------- in Home Assistant ----------
@pytest.mark.pubmed
async def test_refresh_from_pubmed(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    for topic in studies.TOPICS:
        ids = {"early": ["1001", "1002"], "air": ["1003"], "wake": ["1004"]}.get(topic, [])
        recent = {"general": ["1005"], "early": ["1001"]}.get(topic, [])  # new research joins from the 2-year search
        aioclient_mock.get(studies.EUTILS + "esearch.fcgi", params=studies.search_params(topic),
                           json={"esearchresult": {"idlist": ids}})
        aioclient_mock.get(studies.EUTILS + "esearch.fcgi", params=studies.search_params(topic, recent=True),
                           json={"esearchresult": {"idlist": recent}})
    aioclient_mock.get(studies.EUTILS + "efetch.fcgi", params=studies.fetch_params(["1001", "1002", "1003", "1004", "1005"]),
                       text=xml(COOL, RATS, APNEA, INERTIA, ONSET))
    ai = async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY, response={
        "data": "1001: Cooling the bed raised slow-wave sleep and calmed the heart.\n1004: -"})
    lib = StudyLibrary(hass)
    await lib.async_load()
    assert lib.due(dt.datetime.now(dt.UTC))
    await lib.async_refresh("ai_task.writer")
    # 2 searches per topic + one fetch: the summaries use the abstracts just fetched.
    assert aioclient_mock.call_count == 2 * len(studies.TOPICS) + 1
    assert set(lib.data["papers"]) == {"1001", "1005"}  # 1004 judged off topic by the AI
    assert lib.data["papers"]["1005"]["topics"] == {"general": 0}
    assert "1002" in lib.data["rejected"] and "1004" in lib.data["rejected"]
    assert lib.data["papers"]["1001"]["gist"].startswith("Cooling the bed") and not lib.due(dt.datetime.now(dt.UTC))
    assert len(ai) == 1 and "PubMed id 1001" in ai[0].data["instructions"]
    assert lib.data["papers"]["1005"].get("gist_tries") == 1  # left out of the answer: tried again later
    found, _ = lib.pick("entry", [EARLY], dt.date.today())
    assert any(s["id"] == "1001" and s["finding"].startswith("Cooling the bed") for s in found)

    # Later refreshes (not due for PubMed): 1005's abstract is fetched again, at most GIST_TRIES times in all.
    aioclient_mock.get(studies.EUTILS + "efetch.fcgi", params=studies.fetch_params(["1005"]), text=xml(ONSET))
    calls = aioclient_mock.call_count
    for _ in range(5):
        await lib.async_refresh("ai_task.writer")
    assert lib.data["papers"]["1005"]["gist_tries"] == 3 and not lib.needs_gists()
    assert aioclient_mock.call_count == calls + 2 and len(ai) == 3
    found, _ = lib.pick("entry", [], dt.date.today())  # a normal night: general studies
    assert any(s["id"] == "1005" and s["finding"].startswith("Skin warming") for s in found)  # the abstract's own words


@pytest.mark.pubmed
async def test_refresh_pubmed_down(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(studies.EUTILS + "esearch.fcgi", status=503)
    lib = StudyLibrary(hass)
    await lib.async_refresh(None)
    assert lib.data["papers"] == {} and lib.data["fetched"] is None
    assert not lib.due(dt.datetime.now(dt.UTC))  # tried: again in 12 h
    found, _ = lib.pick("entry", [LATE], TODAY)  # the built-in studies still serve
    assert found


async def test_note_cites_tonights_studies(hass: HomeAssistant, setup_credentials, aioclient_mock,
                                           freezer: FrozenDateTimeFactory) -> None:
    from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

    await hass.config.async_set_time_zone("America/Los_Angeles")
    hass.config.units = US_CUSTOMARY_SYSTEM
    freezer.move_to(START.replace(tzinfo=dt.timezone(dt.timedelta(hours=-8))))
    mock_oura(aioclient_mock, START.date())
    fake_bed(hass)
    for svc in ("set_temperature", "set_fan_mode", "set_hvac_mode"):
        async_mock_service(hass, "climate", svc)
    ai = async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                            response={"data": "Tonight runs as normal, as a bed near thermoneutral sleeps best [1] [5]."})
    e = MockConfigEntry(
        domain=DOMAIN, title="Alex", unique_id="oura-user-1",
        data={"auth_implementation": DOMAIN, "token": {"access_token": "a", "refresh_token": "r",
                                                         "expires_at": time.time() + 10 ** 7, "type": "Bearer"}},
        options={"climate_entity": BED, "program": program.preset("warm_air", "°F"), "hvac_mode": "heat",
                 "mornings": {"weekday": {"type": "fixed", "time": "06:40"}, "weekend": {"type": "fixed", "time": "08:00"}},
                 "length": 480, "fan_min": 20, "fan_max": 50, "ai_task_entity": "ai_task.writer"})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "[1] Okamoto-Mizuno & Mizuno 2012, review:" in ai[0].data["instructions"]
    phase = hass.states.get("sensor.sleep_climate_alex_phase")
    assert phase.attributes["note"] == "Tonight runs as normal, as a bed near thermoneutral sleeps best [1]."
    assert [r["t"] for r in phase.attributes["note_refs"]] == ["Okamoto-Mizuno & Mizuno 2012"]
    lib: StudyLibrary = hass.data[DOMAIN]["studies"]
    assert lib.data["cited"][e.entry_id] == {"22738673": "2026-11-18"}


async def test_answer_read_to_the_end() -> None:
    """PubMed's answers arrive in pieces: the whole answer is read, not just the first piece (12-01: every refresh
    broke on cut-off JSON and the library stayed empty)."""
    from aiohttp.streams import StreamReader

    body = json.dumps({"esearchresult": {"idlist": [str(1000 + i) for i in range(30)]}}).encode()
    stream = StreamReader(mock.Mock(_reading_paused=False), limit=2**16)

    async def arrive() -> None:
        for k in range(0, len(body), 100):
            stream.feed_data(body[k:k + 100])
            await asyncio.sleep(0)
        stream.feed_eof()

    feeder = asyncio.ensure_future(arrive())
    got = await read_all(stream)
    await feeder
    assert json.loads(got)["esearchresult"]["idlist"][-1] == "1029"

    big = StreamReader(mock.Mock(_reading_paused=False), limit=2**16)
    big.feed_data(b"x" * 2000)
    big.feed_eof()
    with pytest.raises(ValueError):
        await read_all(big, limit=1000)
