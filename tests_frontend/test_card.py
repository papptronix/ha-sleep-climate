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
           "note_pending": False, "why": "You were restless late last night.", "basis": [], "goal": None, "note_refs": [],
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
POP = f"{SHEET}.shadowRoot"
RAYMANN = {"t": "Raymann et al. 2008", "u": "https://pubmed.ncbi.nlm.nih.gov/18192289/"}


def popup(page, **run_extra):
    """The start pop-up of a program started just now."""
    setup(page, data=card_data(started=(NOW - dt.timedelta(seconds=2)).isoformat(), **run_extra))
    page.clock.run_for(1500)


def in_sheet(page, js):
    card = f"{SHEET}.shadowRoot.querySelector('sleep-climate-card').shadowRoot"
    return page.evaluate(f"(() => {{ const s = {card}; return {js}; }})()")


def test_card_renders(page):
    setup(page, card=True)
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    words = "__card.shadowRoot.querySelector('.words')"
    assert page.evaluate(f"{words}.innerText.trim()") == "You were restless late last night.\n\nWhy"  # the rest is a tap away
    page.evaluate(f"{words}.querySelector('summary').click()")
    text = page.evaluate(f"{words}.innerText")
    assert "Late night +2°" in text and "Haskell 1981" in text
    assert page.evaluate("__card.shadowRoot.querySelectorAll('svg path.tonight').length") == 1
    assert page.evaluate("__card.shadowRoot.querySelector('.status').textContent").startswith("Deep-sleep hours stage · until ")


def test_popup_fills_in_the_note(page):
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()  # "Writing…" shows only right after a start
    setup(page, data=card_data(note_pending=True, started=just_now), noteLater=NOTE)
    page.clock.run_for(1500)
    words = f"{POP}.querySelector('.lead').innerText"
    assert page.evaluate(words) == "Writing tonight's summary…"
    page.evaluate(f"{POP}.querySelector('details.more summary').click()")
    page.clock.run_for(4500)
    assert page.evaluate(words) == NOTE
    assert page.evaluate(f"{POP}.querySelector('details.more').open")  # opened before the note came: it stays open
    assert "Tonight's steps" in page.evaluate(f"{POP}.querySelector('details').innerText")
    page.evaluate(f"{SHEET}.shadowRoot.querySelector('.ok').click()")
    page.clock.run_for(3000)
    assert not page.evaluate(f"!!{SHEET}")  # once per start


def test_studies_are_behind_why(page):
    """The one line has no studies (nor the numbers an older version's note had); each reason has its own, PubMed only."""
    other = {"t": "Not PubMed", "u": "https://example.com/x"}
    setup(page, card=True, data=card_data(note="Moving air cuts time awake [1]; <b>not bold</b> [2, 3].",
                                          changes=[{"short": "x", "why": "<i>You</i> woke often.", "refs": [RAYMANN, other]}]))
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    words = "__card.shadowRoot.querySelector('.words')"
    assert page.evaluate(f"{words}.querySelector('.lead').innerText") == "Moving air cuts time awake; <b>not bold</b>."
    assert page.evaluate(f"{words}.querySelector('li').textContent") == "<i>You</i> woke often. Raymann et al. 2008"
    assert page.evaluate(f"[...{words}.querySelectorAll('a')].map(a => a.href)") == [RAYMANN["u"]]
    assert page.evaluate(f"{words}.querySelectorAll('.lead b, li i').length") == 0


@pytest.mark.parametrize(("goal", "name", "line"), [
    ({"goal": "awake", "last": 62, "usual": 41}, "Fewer wake-ups", "62 min awake · usually 41"),
    ({"goal": "asleep", "last": 12, "usual": None}, "Fall asleep faster", "12 min to fall asleep"),
    ({"goal": "deep", "last": None, "usual": 62}, "Deeper sleep", "Usually 62 min deep sleep"),
    ({"goal": "deep", "last": 70, "usual": 62, "lately": 0}, "Deeper sleep", "0 min deep sleep lately · was 62"),
    ({"goal": "mornings", "last": None, "usual": 8, "lately": 11}, "Easier mornings", "11 of 14 mornings from light sleep · was 8"),
    ({"goal": "awake", "last": None, "usual": None}, "Fewer wake-ups", None),
])
def test_goal_and_how_it_is_going(page, goal, name, line):
    popup(page, goal=goal)
    g = f"{POP}.querySelector('.goal')"
    assert page.evaluate(f"{g}.querySelector('b').textContent") == name
    assert page.evaluate(f"{g}.querySelector('span') && {g}.querySelector('span').textContent") == line
    # Between the one line and "Why", and one row each on a phone.
    kids = page.evaluate(f"[...{POP}.querySelector('.words').children].map(e => e.className)")
    assert kids == ["lead", "goal", "more"]
    assert page.evaluate(f"[...{g}.querySelectorAll('b, span')].every(e => e.offsetHeight < 24)")


@pytest.mark.parametrize("goal", [None, {"goal": "<b>x</b>", "last": 1, "usual": 2}])
def test_no_goal_no_line(page, goal):
    popup(page, goal=goal)
    assert not page.evaluate(f"!!{POP}.querySelector('.goal')")


@pytest.mark.parametrize(("away", "line"), [
    ({"nights": 5, "last": False}, "Left out: 5 nights away from home."),
    ({"nights": 1, "last": True}, "Left out: 1 night away from home."),
    ({"nights": 0, "last": False}, None), ({"nights": "<b>x</b>"}, None), (None, None),
])
def test_nights_away_are_said_behind_why(page, away, line):
    popup(page, away=away)
    assert "away" not in page.evaluate(f"{POP}.querySelector('.lead').innerText")  # never in the one line
    page.evaluate(f"{POP}.querySelector('details.more > summary').click()")
    said = page.evaluate(f"{POP}.querySelector('.ch .away')?.innerText ?? null")
    assert said == line
    if line:  # last of the reasons
        assert page.evaluate(f"{POP}.querySelector('.ch').lastElementChild.className") == "away"


def test_a_night_with_nothing_to_explain(page):
    """No reasons: nothing is called "Why", only tonight's steps are there to open."""
    popup(page, changes=[], why=None, summary="Normal")
    assert page.evaluate(f"{POP}.querySelector('.lead').innerText") == "Nothing in your nights calls for a change."
    assert page.evaluate(f"{POP}.querySelector('summary').innerText") == "Tonight's steps"
    page.evaluate(f"{POP}.querySelector('summary').click()")
    assert page.evaluate(f"{POP}.querySelectorAll('.words table tr').length") == 6
    assert page.evaluate(f"{POP}.querySelectorAll('.words li').length") == 0


def test_the_recommended_programs_studies_are_behind_why(page):
    popup(page, changes=[], why=None, program_source="recommended", basis=[RAYMANN])
    assert page.evaluate(f"{POP}.querySelector('summary').innerText") == "Why"
    assert page.evaluate(f"{POP}.querySelector('li').textContent") == \
        "The recommended program is built from sleep research. Raymann et al. 2008"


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
    page.evaluate("window.__cancels = 0; document.getElementById('tile').addEventListener('pointercancel', () => window.__cancels++)")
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
    assert page.evaluate("__cancels") == 1  # the tile's press ends (its ripple no longer stays shaded)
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


def test_hold_on_a_tile_that_asks_for_the_controls(page):
    """A tile of another entity (a stand-in while the bed runs without a program) opens the sheet when its hold asks."""
    setup(page, states=states(on=False))
    page.evaluate(f"document.getElementById('tile')._config = {{entity: 'binary_sensor.bed_warming', hold_action: "
                  f"{{action: 'fire-dom-event', sleep_climate_controls: '{SW}'}}}}")
    page.mouse.move(100, 40)
    page.mouse.down()
    page.clock.run_for(600)
    assert page.evaluate(f"!!{SHEET}")  # opens while the finger is down
    page.mouse.up()
    page.clock.run_for(1200)
    assert page.evaluate("__tileClicks") == 0  # the release didn't reach the tile (its tap would start the program)
    assert in_sheet(page, "s.querySelector('.note').textContent") == "No program running: these work like a normal remote."
    assert not in_sheet(page, "s.querySelector('.off').disabled")  # the bed is on: Turn off works
    in_sheet(page, "s.querySelector('.off').click()")
    assert page.evaluate("window.__calls.filter(c => c[0] !== 'ws').slice(-1)[0].slice(0, 3)") == [
        "sleep_climate", "adjust", {"hvac_mode": "off"}]
    page.evaluate(f"{SHEET}.remove(); document.getElementById('tile')._config = {{entity: 'binary_sensor.bed_warming'}}")
    page.mouse.down()
    page.clock.run_for(600)
    page.mouse.up()
    assert not page.evaluate(f"!!{SHEET}")  # any other tile: nothing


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
    changes = [{"short": "Warmer late night", "why": "You woke 4 times after 3 AM.", "refs": [RAYMANN]}]
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()  # the pop-up shows right after a start
    setup(page, card=True, data=card_data(ai=True, ai_mode=True, summary="AI: warmer late", started=just_now,
                                          note="Your late nights were restless.", changes=changes))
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
    assert page.evaluate(f"{root}.querySelector('.words .lead').innerText") == "Your late nights were restless."
    page.evaluate(f"{root}.querySelector('.words summary').click()")
    words = page.evaluate(f"{root}.querySelector('.words').innerText")
    assert "You woke 4 times after 3 AM." in words and "Raymann et al. 2008" in words
    assert page.evaluate(f"getComputedStyle({root}.querySelector('.aib')).animationName").startswith("sc-ai-flow")


def test_ai_not_ready_says_why(page):
    setup(page, card=True, data=card_data(ai=False, ai_mode=True, ai_fallback="still designing"))
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    assert not page.evaluate("!!__card.shadowRoot.querySelector('.aib')")
    assert page.evaluate("__card.shadowRoot.querySelector('.lead').innerText") == "No AI night: still designing."
    assert "Late night +2°" in page.evaluate("__card.shadowRoot.querySelector('.words details').textContent")  # the plan's reasons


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
    assert in_sheet(page, "!s.querySelector('button.more')")  # no "More" button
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
    """Owner 2026-12-08: a quieter AI badge in the sheet; a tap shows tonight's note, its reasons behind "Why"."""
    setup(page, states=states(on=True), data=card_data(ai=True, ai_mode=True, summary="AI: warmer late",
                                                        note="Your late nights were restless.",
                                                        changes=[{"short": "x", "why": "You woke often.", "refs": [RAYMANN]}]))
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
    assert in_sheet(page, "s.querySelector('.why .lead').innerText") == "Your late nights were restless."
    in_sheet(page, "s.querySelector('.why summary').click()")
    page.evaluate("document.querySelector('home-assistant').hass = Object.assign({}, document.querySelector('home-assistant').hass)")
    page.clock.run_for(400)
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


def test_runs_for_without_a_program(page):
    """No program: a Runs for row (the last pick highlighted) and when the bed turns off; a pick calls run_for."""
    ends = (NOW + dt.timedelta(minutes=84)).isoformat()
    st = states(on=False)
    st[SW]["attributes"] = {"run_length": 120, "turns_off_at": ends}
    data = card_data()
    data.update(running=False, wake=dt.datetime(2026, 11, 28, 6, 45, tzinfo=TZ).isoformat(),
                timer_entity="number.bed_runtime_remaining")
    setup(page, card=True, data=data, states=st)
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    c = "__card.shadowRoot"
    assert not page.evaluate(f"{c}.querySelector('.lenw').hidden")
    assert page.evaluate(f"[...{c}.querySelectorAll('.chips.len button')].map(b => b.textContent)") == [
        "30 min", "1 h", "2 h", "Until 6:45 AM"]
    assert page.evaluate(f"{c}.querySelector('.chips.len button.on').textContent") == "2 h"
    assert page.evaluate(f"{c}.querySelector('.note').textContent") == "Turns off at 2:24 AM · 1 h 24 min left"
    # Fits on one row in a phone-sized sheet: no chip wraps or overflows.
    tops = page.evaluate(f"[...{c}.querySelectorAll('.chips.len button')].map(b => [b.offsetTop, b.scrollWidth <= b.clientWidth])")
    assert len({t for t, _ in tops}) == 1 and all(fit for _, fit in tops)
    page.evaluate(f"{c}.querySelector('.chips.len button.w').click()")
    assert [c_ for c_ in page.evaluate("__calls") if c_[0] == "sleep_climate"][-1][1:3] == ["run_for", {"length": "wake"}]
    assert page.evaluate(f"{c}.querySelector('.chips.len button.on').textContent") == "Until 6:45 AM"


def test_runs_for_notes(page):
    """Without our end: the bed's own timer; off with a pick: how long the next start runs; in a program: no row."""
    st = states(on=False)
    st[SW]["attributes"] = {"run_length": 60, "turns_off_at": None}
    st["number.bed_runtime_remaining"] = {"state": "13", "attributes": {}, "last_updated": "1"}
    data = card_data()
    data.update(running=False, wake=None, timer_entity="number.bed_runtime_remaining")
    setup(page, card=True, data=data, states=st)
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")
    c = "__card.shadowRoot"
    assert page.evaluate(f"{c}.querySelector('.note').textContent") == "Turns off in 13 min (the bed's own timer)"
    st["climate.bed"] = dict(BED, state="off")
    page.evaluate("(s) => { __card.hass = Object.assign({}, __card._hass, { states: s }); }", st)
    assert page.evaluate(f"{c}.querySelector('.note').textContent") == "Runs for 1 h once you pick a mode."
    # Nothing picked yet: the BedJet's own 30 minutes shows as picked.
    st[SW]["attributes"] = {"run_length": None, "turns_off_at": None}
    page.evaluate("(s) => { __card.hass = Object.assign({}, __card._hass, { states: s }); }", st)
    picked = f"[...{c}.querySelectorAll('.chips.len button.on')].map((b) => b.textContent)"
    assert page.evaluate(picked) == ["30 min"]
    assert page.evaluate(f"{c}.querySelector('.note').textContent") == "Runs for 30 min once you pick a mode."
    setup(page, card=True)  # a program running
    page.clock.run_for(600)
    assert page.evaluate(f"{c}.querySelector('.lenw').hidden")


# ---------- the sick plan ----------
WHY = ("Last night: skin temperature +1.2 °C over your usual. So tonight: 3° cooler with more air, no burst at wake-up. It "
       "ends by itself after a normal night, or with “Use my regular plan” in the bed's controls.")
LEAD = "Your ring showed a fever-like night."
SIGNS = "skin temperature +1.2 °C"


def sick_data(**run_extra) -> dict:
    """A sick night as the integration sends it: the deep-sleep hours and the late night cooler, no wake-up burst."""
    start, end = dt.datetime(2026, 11, 27, 22, 30, tzinfo=TZ), dt.datetime(2026, 11, 28, 6, 45, tzinfo=TZ)
    tonight = [dict(s, normal_temp=s["temp"], normal_fan=s["fan"]) for s in program.preset("warm_air", "°F")]
    for i in (2, 3):
        tonight[i].update(temp=tonight[i]["temp"] - 3, fan=tonight[i]["fan"] + 15)
    tonight[5].update(temp=tonight[4]["temp"], fan=tonight[4]["fan"])
    run_extra.setdefault("why", LEAD)
    run_extra.setdefault("summary", "Sick plan · deep-sleep hours -3°, late night -3°")
    data = card_data(sick={"signs": {"skin": 1.2}, "since": "2026-11-27"}, schedule=program.schedule(tonight, start, end),
                     changes=[{"key": "sick", "temp": -3, "fan": 15, "why": WHY, "refs": [],
                               "short": "Sick plan: night −3°, more air, no wake-up burst"}], **run_extra)
    data["sick_plan"] = {"on": True, "signs": SIGNS, "since": "2026-11-27"}
    return data


def _hold_tile(page):
    page.clock.run_for(600)
    page.evaluate(f"{SHEET} && {SHEET}.remove()")  # (a start pop-up, not the sheet)
    page.mouse.move(100, 40)
    page.mouse.down()
    page.clock.run_for(600)
    page.mouse.up()
    page.clock.run_for(800)


def _data_now(page, data, n):
    """Home Assistant has worked tonight out again: the plan sensor changes, and the card reads this."""
    page.evaluate("""([d, n]) => { window.__data = d; const el = document.querySelector('home-assistant');
      const plan = { state: 'x', last_changed: n, last_updated: n, attributes: {} };
      el.hass = Object.assign({}, el.hass, { states: Object.assign({}, el.hass.states, { [d.entities.plan]: plan }) });
      if (window.__card) __card.hass = el.hass; }""", [data, str(n)])
    page.clock.run_for(400)


def test_sick_night_in_the_popup(page):
    """A sick night says so: its pill, what it does tonight, why it is on, and no "wakes you at" (there is no burst)."""
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()
    setup(page, card=True, data=sick_data(started=just_now))
    page.clock.run_for(1500)
    pop = f"{SHEET}.shadowRoot"
    assert page.evaluate(f"{pop}.querySelector('h2 .tt').textContent") == "3° cooler tonight"
    assert page.evaluate(f"{pop}.querySelector('h2 .mode').textContent") == "Sick plan"
    assert page.evaluate(f"{pop}.querySelector('h2 .mode').title") == "On because your ring showed a fever-like night"
    assert not page.evaluate(f"!!{pop}.querySelector('h2 .aib')")
    assert page.evaluate(f"{pop}.querySelector('.sub').textContent") == "Off at 6:45 AM"
    assert page.evaluate(f"{pop}.querySelector('.lead').innerText") == LEAD
    assert page.evaluate(f"[...{pop}.querySelectorAll('.words li')].map(e => e.textContent)") == [WHY]
    assert page.evaluate(f"{pop}.querySelectorAll('svg rect.sh-cool').length") == 3  # both night stages and the wake step
    page.evaluate(f"{SHEET}.remove()")
    # The card says the same.
    assert page.evaluate("__card.shadowRoot.querySelector('.aibw .mode').textContent") == "Sick plan"
    assert page.evaluate("__card.shadowRoot.querySelector('.lead').innerText") == LEAD


def test_sick_night_with_nothing_to_cool(page):
    just_now = (NOW - dt.timedelta(seconds=2)).isoformat()
    data = sick_data(started=just_now, summary="Sick plan")
    data["run"]["changes"][0].update(temp=0, why="The sick plan is on: your program runs as it is.")
    data["run"]["changes"].append({"key": "lie_in", "short": "Lie-in: the bed stays on until 9:00 AM", "refs": []})
    setup(page, data=data)
    page.clock.run_for(1500)
    pop = f"{SHEET}.shadowRoot"
    assert page.evaluate(f"{pop}.querySelector('h2 .tt').textContent") == "Sick night"
    words = page.evaluate(f"{pop}.querySelector('.words').textContent")
    assert "The sick plan is on: your program" in words and "Lie-in: the bed stays on until 9:00 AM" in words
    page.evaluate(f"{SHEET}.remove()")


ROW = "s.querySelector('.sickrow')"
LAST = "window.__calls.filter(c => c[0] !== 'ws').slice(-1)[0].slice(0, 3)"


def _sick_row(page):
    return in_sheet(page, f"['.skn', '.sks', '.skb'].map(q => {ROW}.querySelector(q).textContent)")


def test_back_to_the_regular_plan_in_the_sheet(page):
    """On a sick night one quiet row under the controls says so and why, with the way back to the regular plan."""
    setup(page, data=sick_data())
    _hold_tile(page)
    assert not in_sheet(page, f"{ROW}.hidden") and not in_sheet(page, "!!s.querySelector('[role=switch]')")
    why = "Your ring showed a fever-like night"
    assert _sick_row(page) == ["Sick plan is on", why, "Use my regular plan"]
    assert in_sheet(page, f"s.querySelector('.note').compareDocumentPosition({ROW})") & 4  # under everything else
    pos = "[...s.querySelectorAll('.pm, .row button')].map(b => [b.getBoundingClientRect().top, b.getBoundingClientRect().left])"
    before = in_sheet(page, pos)
    in_sheet(page, f"{ROW}.querySelector('.skb').click()")
    assert page.evaluate(LAST) == ["sleep_climate", "regular_plan", {"entity_id": SW, "regular": True}]
    assert _sick_row(page) == ["Your regular plan is on", why, "Use the sick plan"]  # at once
    back = card_data()
    back["sick_plan"] = {"on": False, "signs": SIGNS, "since": "2026-11-27"}
    _data_now(page, back, 2)
    page.clock.run_for(5000)
    assert _sick_row(page)[0] == "Your regular plan is on"
    assert in_sheet(page, "s.querySelector('.aibw .mode').textContent") != "Sick plan"
    in_sheet(page, f"{ROW}.querySelector('.skb').click()")
    assert page.evaluate(LAST) == ["sleep_climate", "regular_plan", {"entity_id": SW, "regular": False}]
    _data_now(page, sick_data(), 3)
    assert _sick_row(page)[0] == "Sick plan is on"
    assert in_sheet(page, pos) == before  # nothing moved under the finger, whatever the row says
    _data_now(page, card_data(), 4)  # well again
    assert in_sheet(page, f"{ROW}.hidden")


def test_a_tap_on_the_sick_row_that_does_not_arrive_goes_back(page):
    setup(page, data=sick_data())
    _hold_tile(page)
    in_sheet(page, f"{ROW}.querySelector('.skb').click()")
    assert _sick_row(page)[0] == "Your regular plan is on"
    page.clock.run_for(4500)  # Home Assistant never said so
    assert _sick_row(page)[0] == "Sick plan is on"


def test_no_sick_row_on_other_nights(page):
    _open_sheet(page)
    assert in_sheet(page, f"{ROW}.hidden")
