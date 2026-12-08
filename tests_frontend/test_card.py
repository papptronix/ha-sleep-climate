"""The dashboard side (sleep-climate-card.js) in a real browser engine, against a stand-in Home Assistant page.

Run on its own (not with the Home Assistant tests, whose plugin runs an event loop):
  pip install -r requirements_frontend.txt && python -m playwright install chromium
  PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -c tests_frontend/pytest.ini tests_frontend
(BROWSER=webkit uses Safari's engine.)
"""
from __future__ import annotations

import datetime as dt
import os
import pathlib

import importlib.util

import pytest
from playwright.sync_api import sync_playwright

# The engine's program.py alone (importing it through the package would need Home Assistant).
_spec = importlib.util.spec_from_file_location(
    "sc_program", pathlib.Path(__file__).parents[1] / "custom_components/sleep_climate/engine/program.py")
program = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(program)

PAGE = (pathlib.Path(__file__).parent / "page.html").resolve().as_uri()
SW = "switch.sleep_climate_alex_night_program"
TZ = dt.timezone(dt.timedelta(hours=-8))
NOW = dt.datetime(2026, 11, 28, 1, 0, tzinfo=TZ)
NOTE = "Your late night runs 2° warmer, since you woke at 3:10 AM."
BED = {"state": "heat", "attributes": {"hvac_modes": ["off", "cool", "heat", "dry"], "preset_modes": ["Turbo"],
                                       "fan_modes": [f"{p}%" for p in range(5, 101, 5)], "fan_mode": "35%",
                                       "temperature": 82, "current_temperature": 81, "min_temp": 66, "max_temp": 109},
       "last_updated": "a"}


def card_data(**run_extra) -> dict:
    start, end = dt.datetime(2026, 11, 27, 22, 30, tzinfo=TZ), dt.datetime(2026, 11, 28, 6, 45, tzinfo=TZ)
    normal = program.preset("warm_air", "°F")
    tonight = [dict(s, normal_temp=s["temp"], normal_fan=s["fan"]) for s in normal]
    tonight[3].update(temp=82, fan=30)
    run = {"started": start.isoformat(), "end": end.isoformat(), "kind": "weekday", "summary": "late night +2°",
           "plan_used": True, "schedule": program.schedule(tonight, start, end),
           "normal_schedule": program.schedule(normal, start, end), "started_by": "u1", "note": None,
           "note_pending": False,
           "changes": [{"short": "Late night +2°: restless late last night",
                        "refs": [{"t": "Haskell 1981", "u": "https://pubmed.ncbi.nlm.nih.gov/6165549/"}]}]}
    run.update(run_extra)
    return {"entry_id": "x", "title": "Alex", "climate_entity": "climate.bed", "running": True, "index": 2, "run": run,
            "entities": {"night_program": SW, "plan": "sensor.p", "phase": "sensor.ph", "ends": "sensor.e"},
            "unit": "°F", "presets": ["Turbo"], "has_fan": True, "device_kind": "bedjet", "popup": True,
            "popup_users": []}


def states(on=True) -> dict:
    return {SW: {"state": "on" if on else "off", "last_changed": NOW.isoformat(), "last_updated": "1"},
            "climate.bed": BED}


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = getattr(p, os.environ.get("BROWSER", "chromium")).launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    ctx = browser.new_context(viewport={"width": 430, "height": 900}, timezone_id="America/Los_Angeles")
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.clock.install(time=NOW)
    pg.goto(PAGE)
    yield pg
    assert pg.errors == []
    ctx.close()


def setup(page, **opts):
    opts.setdefault("data", card_data())
    opts.setdefault("states", states())
    page.evaluate("(o) => __setup(o)", opts)


SHEET = "document.querySelector('.sleep-climate-pop')"


def in_sheet(page, js):
    card = f"{SHEET}.shadowRoot.querySelector('sleep-climate-card').shadowRoot"
    return page.evaluate(f"(() => {{ const s = {card}; return {js}; }})()")


def test_card_renders(page):
    setup(page, card=True)
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    text = page.evaluate("__card.shadowRoot.querySelector('.words').innerText")
    assert "Late night +2°" in text and "Haskell 1981" in text
    assert page.evaluate("__card.shadowRoot.querySelectorAll('svg path.tonight').length") == 1
    assert page.evaluate("__card.shadowRoot.querySelector('.status').textContent").startswith("Deep-sleep hours stage · until ")


def test_popup_fills_in_the_note(page):
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()  # "Writing…" shows only right after a start
    setup(page, data=card_data(note_pending=True, started=just_now), noteLater=NOTE)
    page.clock.run_for(1500)
    words = f"{SHEET}.shadowRoot.querySelector('.words').innerText"
    assert page.evaluate(words) == "Writing tonight's summary…"
    page.clock.run_for(4500)
    assert NOTE in page.evaluate(words)
    assert "Tonight's steps" in page.evaluate(f"{SHEET}.shadowRoot.querySelector('details').innerText")
    page.evaluate(f"{SHEET}.shadowRoot.querySelector('.ok').click()")
    page.clock.run_for(3000)
    assert not page.evaluate(f"!!{SHEET}")  # once per start


def test_note_cites_studies(page):
    refs = [{"id": "17899214", "t": "Tsuzuki et al. 2008", "u": "https://pubmed.ncbi.nlm.nih.gov/17899214/"},
            {"id": "1", "t": "Not PubMed", "u": "https://example.com/x"}]
    setup(page, card=True, data=card_data(note="Moving air cuts time awake [1]; <b>not bold</b> [2] [7].", note_refs=refs))
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    words = "__card.shadowRoot.querySelector('.words')"
    assert page.evaluate(f"{words}.querySelector('.ai').innerText") == "Moving air cuts time awake1; <b>not bold</b>."
    assert page.evaluate(f"[...{words}.querySelectorAll('.ai sup a')].map(a => a.href)") == [refs[0]["u"]]
    assert page.evaluate(f"{words}.querySelector('.refs').innerText") == "1 Tsuzuki et al. 2008"  # only PubMed links
    assert page.evaluate(f"{words}.querySelectorAll('b').length") == 0


@pytest.mark.parametrize(("started_by", "popup", "people", "shown"), [
    ("u2", True, [], False),       # someone else started it
    ("u1", False, [], False),      # pop-up turned off
    (None, True, [], True),        # an automation: everyone
    (None, True, ["u2"], False),   # an automation: only the people picked
    (None, True, ["u1"], True),
])
def test_who_sees_the_popup(page, started_by, popup, people, shown):
    data = card_data(started_by=started_by, note=NOTE)
    data.update(popup=popup, popup_users=people)
    setup(page, data=data)
    page.clock.run_for(2500)
    assert page.evaluate(f"!!{SHEET}") is shown


def test_hold_opens_the_controls(page):
    setup(page, states=states(on=True))
    page.mouse.move(100, 40)
    page.mouse.down()
    page.clock.run_for(150)
    page.mouse.up()
    page.clock.run_for(800)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")  # (a start pop-up, not the sheet)
    assert page.evaluate("__tileClicks") == 1  # a tap is the tile's own
    page.mouse.down()
    page.clock.run_for(600)
    assert page.evaluate(f"!!{SHEET}")  # opens while the finger is down
    blocked = page.evaluate("(() => { const e = new Event('selectstart', {cancelable: true, bubbles: true});"
                            " document.getElementById('tile').dispatchEvent(e); return e.defaultPrevented; })()")
    assert blocked  # no text selection under the finger
    page.mouse.up()
    page.clock.run_for(1200)
    assert page.evaluate("__tileClicks") == 1  # the release didn't reach the tile
    assert in_sheet(page, "s.querySelector('ha-card')") is None  # no card box inside the sheet
    assert in_sheet(page, "[...s.querySelectorAll('.chips.modes button')].map(b => b.textContent)") == [
        "Heat", "Cool", "Dry", "Turbo"]
    page.evaluate(f"{SHEET}.remove()")
    page.mouse.down()
    page.mouse.move(100, 90, steps=4)  # scrolling cancels
    page.clock.run_for(600)
    page.mouse.up()
    assert not page.evaluate(f"!!{SHEET}")


def test_controls_call_the_integration(page):
    setup(page, card=True)
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    plus = "__card.shadowRoot.querySelector('[data-k=temp][data-d=\"1\"]').click()"
    page.evaluate(plus)
    page.evaluate(plus)
    page.clock.run_for(800)
    calls = [c for c in page.evaluate("__calls") if c[0] == "sleep_climate"]
    assert calls[-1][1] == "adjust" and calls[-1][2] == {"temperature": 84}
    page.evaluate("__card.shadowRoot.querySelector('.plan').click()")
    assert page.evaluate("__calls")[-1][1] == "back_to_plan"


def test_translations_fall_back_to_english(page):
    page.evaluate("STRINGS.de = { tonight: 'Heute Nacht', phase_early: 'Tiefschlafstunden' }")
    setup(page, card=True, language="de-DE")
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    assert page.evaluate("__card.shadowRoot.querySelector('.k1t').textContent") == "Heute Nacht"
    assert page.evaluate("__card.shadowRoot.querySelector('.status').textContent").startswith("Tiefschlafstunden")
    assert page.evaluate("__card.shadowRoot.querySelector('.go').textContent") == "End tonight's program"


def test_ai_night_badge_and_reasons(page):
    """The AI program option: the AI's night has a badge on the card and the pop-up, and its reasons are listed."""
    refs = [{"id": "18192289", "t": "Raymann et al. 2008", "u": "https://pubmed.ncbi.nlm.nih.gov/18192289/"}]
    changes = [{"short": "Warmer late night", "why": "You woke 4 times after 3 AM.", "refs": refs}]
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()  # the pop-up shows right after a start
    setup(page, card=True, data=card_data(ai=True, ai_mode=True, summary="AI: warmer late", started=just_now,
                                          note="Your late nights were restless, so it stays warmer [1].",
                                          note_refs=refs, changes=changes))
    page.clock.run_for(1500)
    pop = f"{SHEET}.shadowRoot"
    label = page.evaluate(f"{pop}.querySelector('h2 .aib').getAttribute('aria-label')")
    assert label == "Designed by AI from your recent nights"
    assert page.evaluate(f"{pop}.querySelector('h2 .aib').textContent") == "AI biorhythm"
    assert "AI's night" in page.evaluate(f"{pop}.querySelector('.key').innerText")
    assert "Your biorhythm" in page.evaluate(f"{pop}.querySelector('.key').innerText")  # the dashed line, named
    assert page.evaluate(f"{pop}.querySelector('h2 .tt').textContent") == "Warmer late"  # what tonight is
    page.evaluate(f"{SHEET}.remove()")
    root = "__card.shadowRoot"
    assert page.evaluate(f"!!{root}.querySelector('h2 .aib')")
    words = page.evaluate(f"{root}.querySelector('.words').innerText")
    assert "stays warmer" in words and "You woke 4 times after 3 AM." in words and "Raymann et al. 2008" in words
    assert page.evaluate(f"getComputedStyle({root}.querySelector('.aib')).animationName").startswith("sc-ai-flow")


def test_ai_not_ready_says_why(page):
    setup(page, card=True, data=card_data(ai=False, ai_mode=True, ai_fallback="still designing"))
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    assert not page.evaluate("!!__card.shadowRoot.querySelector('.aib')")
    assert page.evaluate("__card.shadowRoot.querySelector('.aifb').innerText") == \
        "AI biorhythm: still designing. Your biorhythm runs."


def test_times_are_the_houses(browser):
    """Away from home, a phone an hour ahead (Denver) still shows the house's times (Los Angeles): the wake-up is at
    6:45 AM, not 7:45 (owner 12-01)."""
    ctx = browser.new_context(viewport={"width": 430, "height": 900}, timezone_id="America/Denver")
    page = ctx.new_page()
    page.clock.install(time=NOW)
    page.goto(PAGE)
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()
    setup(page, data=card_data(started=just_now), timeZone="America/Los_Angeles")
    page.clock.run_for(1500)
    assert page.evaluate(f"{SHEET}.shadowRoot.querySelector('.sub').textContent") == "Wakes you at 6:35 AM · off at 6:45 AM"
    labels = page.evaluate(f"[...{SHEET}.shadowRoot.querySelectorAll('text.ax')].map(t => t.textContent)")
    hours = [x for x in labels if x.endswith(("a", "p"))]
    assert hours[0] == "12a"  # the house's midnight, not the phone's 1a
    ctx.close()


def test_title_says_what_tonight_is(page):
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()
    setup(page, data=card_data(started=just_now))
    page.clock.run_for(1500)
    assert page.evaluate(f"{SHEET}.shadowRoot.querySelector('h2 .tt').textContent") == "Late night +2°"
    assert page.evaluate(f"{SHEET}.shadowRoot.querySelector('h2 .mode').textContent") == "Your biorhythm"
    assert not page.evaluate(f"!!{SHEET}.shadowRoot.querySelector('h2 .aib')")  # gold only for the AI
    page.evaluate(f"{SHEET}.remove()")


def test_usual_night_title(page):
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()
    setup(page, data=card_data(started=just_now, summary="Normal", changes=[]))
    page.clock.run_for(1500)
    assert page.evaluate(f"{SHEET}.shadowRoot.querySelector('h2 .tt').textContent") == "Your usual night"


def test_recommended_pill(page):
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()
    setup(page, data=card_data(started=just_now, program_source="recommended"))
    page.clock.run_for(1500)
    assert page.evaluate(f"{SHEET}.shadowRoot.querySelector('h2 .mode').textContent") == "Recommended"


def test_long_title_keeps_the_pill_beside_it(page):
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()
    setup(page, data=card_data(started=just_now, ai=True, ai_mode=True, summary="AI: Cool deep sleep, calmer late night"))
    page.clock.run_for(1500)
    assert page.evaluate(f"{SHEET}.shadowRoot.querySelector('h2 .tt').textContent") == "Cool deep sleep"
    els = f"[...{SHEET}.shadowRoot.querySelectorAll('h2 .tt, h2 .aib')]"
    tops = page.evaluate(f"{els}.map(e => Math.round(e.getBoundingClientRect().top / 10))")
    assert abs(tops[0] - tops[1]) <= 1  # one line


def test_recommended_night_is_named(page):
    """The recommended program is fixed: an unchanged night says so, and the dashed line is named after it."""
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()
    setup(page, data=card_data(started=just_now, program_source="recommended", summary="Normal", changes=[]))
    page.clock.run_for(1500)
    pop = f"{SHEET}.shadowRoot"
    assert page.evaluate(f"{pop}.querySelector('h2 .tt').textContent") == "The recommended night"
    assert "Recommended" in page.evaluate(f"{pop}.querySelector('.key').innerText")
    assert "Normal" not in page.evaluate(f"{pop}.querySelector('.key').innerText")


def _open_sheet(page):
    setup(page, states=states(on=True))
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")  # (a start pop-up, not the sheet)
    page.mouse.move(100, 40)
    page.mouse.down()
    page.clock.run_for(600)
    page.mouse.up()
    page.clock.run_for(800)
    assert page.evaluate(f"!!{SHEET}")


def test_sheet_buttons_are_alike_and_no_second_off(page):
    _open_sheet(page)
    sizes = in_sheet(page, "[...s.querySelectorAll('.pm')].map(b => [b.offsetWidth, b.offsetHeight])")
    assert len(sizes) == 4 and len(set(map(tuple, sizes))) == 1  # temperature and fan: the same size
    assert in_sheet(page, "s.querySelector('.go').hidden")  # while it runs, "Turn off" ends it
    assert in_sheet(page, "!!s.querySelector('.off')")


def _drag(page, dy, ms):
    """A one-finger drag on the sheet's top, dy px down over ms (synthetic touches)."""
    page.evaluate("""([dy, ms]) => {
      const root = document.querySelector('.sleep-climate-pop').shadowRoot, pop = root.querySelector('.pop');
      const r = pop.getBoundingClientRect(), x = r.left + r.width / 2, y0 = r.top + 20;
      const at = (y) => new Touch({identifier: 1, target: pop, clientX: x, clientY: y});
      const fire = (type, y) => pop.dispatchEvent(new TouchEvent(type, {bubbles: true, composed: true, cancelable: true,
        touches: type === 'touchend' ? [] : [at(y)], changedTouches: [at(y)]}));
      fire('touchstart', y0);
      for (let i = 1; i <= 6; i++) fire('touchmove', y0 + dy * i / 6);
      window.__dragEnd = () => fire('touchend', y0 + dy);
    }""", [dy, ms])
    page.clock.run_for(ms)
    page.evaluate("__dragEnd()")


def test_sheet_swipes_down_to_close(page):
    if os.environ.get("BROWSER", "chromium") != "chromium":
        pytest.skip("synthetic touches: Chromium")
    _open_sheet(page)
    _drag(page, 40, 400)  # a short, slow pull: springs back
    page.clock.run_for(400)
    assert page.evaluate(f"!!{SHEET}")
    _drag(page, 400, 300)  # past a quarter of its height: closes
    page.clock.run_for(400)
    assert not page.evaluate(f"!!{SHEET}")


def test_back_to_plan_shares_the_row_with_turn_off(page):
    _open_sheet(page)
    assert in_sheet(page, "!s.querySelector('.more')")  # no "More" button
    in_sheet(page, "(s.querySelector('.plan').hidden = true, s.querySelector('.hold').hidden = true)")  # on plan: "Turn off" alone
    wide = in_sheet(page, "s.querySelector('.off').offsetWidth")
    in_sheet(page, "(s.querySelector('.plan').hidden = false, s.querySelector('.hold').hidden = false)")  # changed from the plan
    off, hold, plan = in_sheet(page, "[...s.querySelectorAll('.off, .hold, .plan')].map(b => [b.offsetWidth, b.offsetTop])")
    assert off[1] == hold[1] == plan[1] and abs(off[0] - plan[0]) <= 1 and abs(off[0] - hold[0]) <= 1 \
        and off[0] < wide * 0.4  # one row, a third each


def test_hold_sits_between_turn_off_and_back_to_plan(page):
    _open_sheet(page)
    assert not in_sheet(page, "s.querySelector('.hold').hidden")  # the fixture's bed is off the plan: Hold shows
    in_sheet(page, "(s.querySelector('.plan').hidden = false, s.querySelector('.hold').hidden = false)")
    row = in_sheet(page, "[...s.querySelectorAll('.row button')].map(b => [b.className, b.offsetTop, b.offsetWidth])")
    assert [r[0] for r in row] == ["off", "hold", "plan"] and len({r[1] for r in row}) == 1  # one row
    page.evaluate("window.__calls = []")
    in_sheet(page, "s.querySelector('.hold').click()")
    assert page.evaluate("window.__calls.filter(c => c[1] === 'hold').map(c => c[2])") == [{"hold": True}]


def test_held_shows_holding(page):
    st = states(on=True)
    st[SW]["attributes"] = {"hold": True}
    setup(page, states=st)
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    page.mouse.move(100, 40)
    page.mouse.down()
    page.clock.run_for(600)
    page.mouse.up()
    page.clock.run_for(800)
    assert in_sheet(page, "s.querySelector('.hold').textContent") == "Holding"
    assert not in_sheet(page, "s.querySelector('.plan').hidden || s.querySelector('.plan').classList.contains('away')")
    assert in_sheet(page, "s.querySelector('.note').classList.contains('quiet')")  # no "until ..." note while held
    assert in_sheet(page, "s.querySelector('.status').textContent") == "Holding · until 6:45 AM"  # the program's end
    assert in_sheet(page, "s.querySelector('.tl').textContent") == "Temperature"  # no step time or plan value
    assert in_sheet(page, "s.querySelector('.fl').textContent") == "Fan"
    page.evaluate("window.__calls = []")
    in_sheet(page, "s.querySelector('.hold').click()")
    assert page.evaluate("window.__calls.filter(c => c[1] === 'hold').map(c => c[2])") == [{"hold": False}]


def test_on_plan_hold_shows_and_no_note(page):
    data = card_data()
    bed = dict(BED, attributes=dict(BED["attributes"], temperature=80, fan_mode="35%"))   # the deep-sleep step as planned
    st = states(on=True)
    st["climate.bed"] = bed
    setup(page, data=data, states=st)
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    page.mouse.move(100, 40)
    page.mouse.down()
    page.clock.run_for(600)
    page.mouse.up()
    page.clock.run_for(800)
    assert not in_sheet(page, "s.querySelector('.hold').hidden")  # hold the step as it is
    # nothing to go back to: its place is kept (invisible), so Turn off and Hold don't move when it comes
    assert in_sheet(page, "s.querySelector('.plan').classList.contains('away') && s.querySelector('.plan').disabled")
    assert in_sheet(page, "s.querySelector('.note').classList.contains('quiet')")  # no "Changes hold" without a change
    assert "Plan" not in in_sheet(page, "s.querySelector('.tl').textContent")  # no "Plan 80°" when it is 80°
    assert in_sheet(page, "s.querySelector('.fl').textContent") == "Fan"  # no "plan 35%" either


def test_drag_up_on_the_sheet_keeps_the_page_still(page):
    if os.environ.get("BROWSER", "chromium") != "chromium":
        pytest.skip("synthetic touches: Chromium")
    _open_sheet(page)
    prevented = page.evaluate("""() => {
      const root = document.querySelector('.sleep-climate-pop').shadowRoot, pop = root.querySelector('.pop');
      const chip = pop.querySelector('sleep-climate-card').shadowRoot.querySelector('.chips.modes button');
      const r = chip.getBoundingClientRect(), x = r.left + 10, y0 = r.top + 10;
      const at = (y) => new Touch({identifier: 1, target: chip, clientX: x, clientY: y});
      const fire = (type, y) => { const ev = new TouchEvent(type, {bubbles: true, composed: true, cancelable: true,
        touches: type === 'touchend' ? [] : [at(y)], changedTouches: [at(y)]}); chip.dispatchEvent(ev); return ev.defaultPrevented; };
      fire('touchstart', y0);
      const out = [fire('touchmove', y0 - 10), fire('touchmove', y0 - 30)];
      fire('touchend', y0 - 30);
      return out.concat([pop.scrollHeight > pop.clientHeight + 1]);
    }""")
    assert prevented[2] or prevented[:2] == [True, True]  # a sheet that fits: the drag up goes nowhere


def test_controls_keep_their_place_when_a_change_adds_lines(page):
    """Owner 2026-12-08: the sheet grew and shifted after a change and taps hit the wrong button."""
    _open_sheet(page)
    pos = "[...s.querySelectorAll('.pm, .row button')].map(b => [b.getBoundingClientRect().top, b.getBoundingClientRect().left])"
    in_sheet(page, "(s.querySelector('.tl').textContent = 'Temperature', "
                   "s.querySelector('.note').classList.add('quiet'), s.querySelector('.plan').classList.add('away'))")
    before = in_sheet(page, pos)
    in_sheet(page, "(s.querySelector('.tl').textContent = '▲ 2° above plan', "
                   "s.querySelector('.note').classList.remove('quiet'), s.querySelector('.plan').classList.remove('away'))")
    assert in_sheet(page, pos) == before
    assert in_sheet(page, "s.querySelector('.row').compareDocumentPosition(s.querySelector('.note'))") & 4  # note after buttons


def test_controls_tick(page):
    _open_sheet(page)
    page.evaluate("window.__h = []; window.addEventListener('haptic', e => window.__h.push(e.detail))")
    in_sheet(page, "s.querySelector('.pm:not(:disabled)').click()")
    in_sheet(page, "s.querySelector('.hold').click()")
    assert page.evaluate("window.__h") == ["selection", "light"]


def test_numbers_level_with_their_buttons(page):
    """Owner 2026-12-08: the temperature and fan are centred on − and +, their labels below (not lifting them)."""
    _open_sheet(page)
    in_sheet(page, "s.querySelector('.tl').textContent = 'Ease down until 3:09 AM\\nPlan 88°'")
    rows = in_sheet(page, "[...s.querySelectorAll('.ctl')].map(c => { const r = (e) => e.getBoundingClientRect(); "
                          "const p = r(c.querySelector('.pm')), v = r(c.querySelector('.big, .med')); "
                          "const l = r(c.querySelector('.lbl')); "
                          "return [p.top + p.height / 2, v.top + v.height / 2, l.top >= v.top + v.height / 2]; })")
    for mid_pm, mid_v, below in rows:
        assert abs(mid_pm - mid_v) < 1 and below


def test_timeline_of_tonight(page):
    """Owner 2026-12-08: tonight's stages as a strip (as Best Nest's timeline), a tap on one says what it does."""
    _open_sheet(page)
    segs = in_sheet(page, "s.querySelectorAll('.tline .seg').length")
    assert segs >= 3 and not in_sheet(page, "s.querySelector('.tline').hidden")
    assert 0 < in_sheet(page, "parseFloat(s.querySelector('.nowm').style.left)") < 100
    assert in_sheet(page, "s.querySelector('.tline .seg.past') !== null")  # the warm-up is behind us
    assert in_sheet(page, "s.querySelector('.tline .cap').textContent").startswith("Next: Late night at 2:22 AM")
    in_sheet(page, "[...s.querySelectorAll('.tline .seg')].find(b => b.ariaLabel === 'Deep-sleep hours').click()")
    assert in_sheet(page, "s.querySelector('.tline .cap').textContent").startswith("Deep-sleep hours · 11:22 PM–2:22 AM")
    # again: back to what's next
    in_sheet(page, "[...s.querySelectorAll('.tline .seg')].find(b => b.ariaLabel === 'Deep-sleep hours').click()")
    assert in_sheet(page, "s.querySelector('.tline .cap').textContent").startswith("Next:")


def test_change_striped_and_note_short(page):
    _open_sheet(page)   # the bed is at 82°, the plan 80°
    assert not in_sheet(page, "s.querySelector('.tline .chg').hidden")
    assert in_sheet(page, "s.querySelector('.note').textContent") == "Your change holds until 2:22 AM."
    assert in_sheet(page, "s.querySelector('.tl').textContent") == "▲ 2° above plan"


def test_number_plain_and_bed_now_in_title(page):
    """Owner 2026-12-08: a blue 82° while heating read as cooling; the bed's temperature now sits in the title row."""
    _open_sheet(page)
    assert in_sheet(page, "s.querySelector('.tv').className") == "big tv"
    assert in_sheet(page, "s.querySelector('.top .state').textContent").startswith("Now ")
    assert in_sheet(page, "s.querySelector('.ctl-wrap .state')") is None


def test_modes_are_one_segmented_pill(page):
    _open_sheet(page)
    page.clock.run_for(1000)
    page.wait_for_timeout(400)
    th, on = in_sheet(page, "[s.querySelector('.chips.modes .thumb'), s.querySelector('.chips.modes button.on')]"
                            ".map(e => { const r = e.getBoundingClientRect(); return [r.left, r.width].map(Math.round); })")
    assert th == on
    assert in_sheet(page, "s.querySelector('.chips.modes').dataset.on") == "heat"


def test_sheet_badge_opens_tonights_note(page):
    """Owner 2026-12-08: a quieter AI badge in the sheet; a tap shows tonight's note with its studies."""
    refs = [{"id": "18192289", "t": "Raymann et al. 2008", "u": "https://pubmed.ncbi.nlm.nih.gov/18192289/"}]
    setup(page, states=states(on=True), data=card_data(ai=True, ai_mode=True, summary="AI: warmer late",
                                                        note="It stays warmer late [1].", note_refs=refs))
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    page.mouse.move(100, 40)
    page.mouse.down()
    page.clock.run_for(600)
    page.mouse.up()
    page.clock.run_for(800)
    assert in_sheet(page, "getComputedStyle(s.querySelector('.aib')).animationName") == "none"
    assert in_sheet(page, "s.querySelector('.why').hidden")
    in_sheet(page, "s.querySelector('button.aibw').click()")
    assert "stays warmer" in in_sheet(page, "s.querySelector('.why').innerText")
    assert "Raymann et al. 2008" in in_sheet(page, "s.querySelector('.why').innerText")
    assert in_sheet(page, "s.querySelector('button.aibw').getAttribute('aria-expanded')") == "true"
    in_sheet(page, "s.querySelector('button.aibw').click()")
    assert in_sheet(page, "s.querySelector('.why').hidden")


def test_digits_roll_on_a_change(page):
    _open_sheet(page)
    assert in_sheet(page, "s.querySelector('.tv').className") == "big tv"  # not on the first fill
    in_sheet(page, "s.querySelector('.ctl.temp .pm[data-d=\"1\"]').click()")
    assert "roll-up" in in_sheet(page, "s.querySelector('.tv').className")
    in_sheet(page, "s.querySelector('.ctl.fanp .pm[data-d=\"-1\"]').click()")
    assert "roll-down" in in_sheet(page, "s.querySelector('.fv').className")
