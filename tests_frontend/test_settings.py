"""The settings screen (sleep-climate-settings.js) in a real browser engine: root list, pages without buttons, back,
one Save, the unsaved-changes warning and the AI biorhythm warning."""
from __future__ import annotations

import importlib.util
import os
import pathlib

import pytest
from playwright.sync_api import sync_playwright

_spec = importlib.util.spec_from_file_location(
    "sc_program", pathlib.Path(__file__).parents[1] / "custom_components/sleep_climate/engine/program.py")
program = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(program)

PAGE = (pathlib.Path(__file__).parent / "settings.html").resolve().as_uri()
ROOT = "__el.shadowRoot"


def sleeper(title="Alex", eid="e1", **settings):
    s = {"source": "mine", "program": program.preset("warm_air", "°F"),
         "mornings": {"weekday": {"type": "best", "earliest": "06:00", "latest": "06:45"}, "weekend": {"type": "usual"}},
         "length": 480, "room_sensor": None, "temp_min": None, "temp_max": None, "fan_min": 20, "fan_max": 50,
         "popup": True, "popup_to": "starter", "popup_people": [], "ai_task_entity": "ai_task.claude"}
    s.update(settings)
    return {"entry_id": eid, "title": title, "unit": "°F", "has_fan": True, "recommended": program.preset("warm_air", "°F"),
            "ai_tasks": [{"entity_id": "ai_task.claude", "provider": "Claude (Anthropic)"}], "settings": s}


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = getattr(p, os.environ.get("BROWSER", "chromium")).launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    ctx = browser.new_context(viewport={"width": 430, "height": 900})
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.goto(PAGE)
    yield pg
    assert pg.errors == []
    ctx.close()


def start(page, sleepers=None, save=None):
    page.evaluate("([s, r]) => __setup(s, r)", [sleepers or [sleeper()], save])
    page.wait_for_function(f"{ROOT}.querySelector('.list')")


def js(page, expr):
    return page.evaluate(f"(() => {{ const r = {ROOT}; return {expr}; }})()")


def test_root_lists_the_parts_and_save_waits_for_a_change(page):
    start(page)
    rows = js(page, "[...r.querySelectorAll('.row .t1')].map(x => x.textContent)")
    assert rows == ["Night program", "Mornings", "Limits", "Pop-up and AI"]
    assert js(page, "r.querySelectorAll('.row .t2')[0].textContent") == "Your biorhythm"
    assert js(page, "r.querySelectorAll('.row .t2')[1].textContent") == "Weekdays best 06:00–06:45 · weekends usual time"
    assert js(page, "r.querySelector('.save').disabled") is True
    assert js(page, "r.querySelector('.bar .nav').getAttribute('aria-label')") == "Close"


def test_a_page_has_no_buttons_and_back_keeps_the_change(page):
    start(page)
    page.evaluate(f"{ROOT}.querySelector('.row[data-p=program]').click()")
    assert js(page, "r.querySelector('.save')") is None  # no button on a page
    assert js(page, "r.querySelector('.bar .nav').getAttribute('aria-label')") == "Back"
    options = js(page, "r.querySelector('ha-form').schema[0].selector.select.options.map(o => o.value)")
    assert options == ["recommended", "mine", "ai"]
    page.evaluate(f"{ROOT}.querySelector('ha-form').change({{source: 'recommended'}})")
    assert "Warm-up" in js(page, "r.querySelector('table').innerText")  # the recommended steps
    page.evaluate(f"{ROOT}.querySelector('.bar .nav').click()")
    assert js(page, "r.querySelectorAll('.row .t2')[0].textContent") == "Recommended, from sleep research"
    assert js(page, "r.querySelector('.save').disabled") is False
    assert js(page, "r.querySelector('.foot .st').textContent") == "Unsaved changes"


def test_save_sends_everything_once(page):
    start(page)
    page.evaluate(f"{ROOT}.querySelector('.row[data-p=limits]').click()")
    page.evaluate(f"{ROOT}.querySelector('ha-form').change({{length: 500}})")
    page.evaluate(f"{ROOT}.querySelector('.bar .nav').click()")
    page.evaluate(f"{ROOT}.querySelector('.save').click()")
    page.wait_for_function(f"{ROOT}.querySelector('.foot .st').textContent === 'Saved'")
    saves = page.evaluate("__calls.filter(m => m.type === 'sleep_climate/settings/save')")
    assert len(saves) == 1 and saves[0]["entry_id"] == "e1" and saves[0]["settings"]["length"] == 500
    assert js(page, "r.querySelector('.save').disabled") is True


def test_closing_with_changes_warns(page):
    start(page)
    page.evaluate(f"{ROOT}.querySelector('.row[data-p=summary]').click()")
    page.evaluate(f"{ROOT}.querySelector('ha-form').change({{popup: false}})")
    page.evaluate(f"{ROOT}.querySelector('.bar .nav').click()")   # back to the root
    page.evaluate(f"{ROOT}.querySelector('.bar .nav').click()")   # close
    assert js(page, "r.querySelector('.modal h2').textContent") == "Discard your changes?"
    page.evaluate(f"{ROOT}.querySelector('.modal .btn:not(.danger)').click()")  # keep editing
    assert js(page, "r.querySelector('.modal')") is None
    assert js(page, "r.querySelector('.foot .st').textContent") == "Unsaved changes"


def test_ai_biorhythm_warns_first(page):
    start(page)
    page.evaluate(f"{ROOT}.querySelector('.row[data-p=program]').click()")
    page.evaluate(f"{ROOT}.querySelector('ha-form').change({{source: 'ai'}})")
    assert js(page, "r.querySelector('.modal h2').textContent") == "Send Alex's sleep data to Claude (Anthropic)?"
    assert "last 14 nights" in js(page, "r.querySelector('.modal').innerText")
    page.evaluate(f"{ROOT}.querySelector('.modal .btn:not(.main)').click()")  # cancel
    assert js(page, "r.querySelector('ha-form').data.source") == "mine"
    page.evaluate(f"{ROOT}.querySelector('ha-form').change({{source: 'ai'}})")
    page.evaluate(f"{ROOT}.querySelector('.modal .btn.main').click()")  # send it and turn on
    page.evaluate(f"{ROOT}.querySelector('.bar .nav').click()")
    assert js(page, "r.querySelectorAll('.row .t2')[0].textContent") == "AI biorhythm · Claude (Anthropic)"


def test_mornings_ask_for_the_times_their_rule_needs(page):
    start(page)
    page.evaluate(f"{ROOT}.querySelector('.row[data-p=mornings]').click()")
    assert js(page, "r.querySelector('ha-form').schema.map(s => s.name)") == [
        "weekday_rule", "weekday_earliest", "weekday_latest", "weekend_rule"]
    page.evaluate(f"{ROOT}.querySelector('ha-form').change({{weekend_rule: 'fixed'}})")
    assert js(page, "r.querySelector('ha-form').schema.map(s => s.name)")[-1] == "weekend_time"


def test_switching_sleeper_with_changes_warns(page):
    start(page, [sleeper(), sleeper("Sam", "e2")])
    assert js(page, "[...r.querySelectorAll('.chip')].map(c => c.textContent)") == ["Alex", "Sam"]
    page.evaluate(f"{ROOT}.querySelector('.row[data-p=limits]').click()")
    page.evaluate(f"{ROOT}.querySelector('ha-form').change({{length: 500}})")
    page.evaluate(f"{ROOT}.querySelector('.bar .nav').click()")
    page.evaluate(f"{ROOT}.querySelectorAll('.chip')[1].click()")
    assert js(page, "r.querySelector('.modal h2').textContent") == "Discard your changes?"
    page.evaluate(f"{ROOT}.querySelector('.modal .btn.danger').click()")
    assert js(page, "r.querySelector('.chip.on').textContent") == "Sam"


def test_save_errors_mark_the_part(page):
    start(page, save={"ok": False, "errors": {"mornings": "Weekdays: the earliest time must come before the latest."}})
    page.evaluate(f"{ROOT}.querySelector('.row[data-p=limits]').click()")
    page.evaluate(f"{ROOT}.querySelector('ha-form').change({{length: 500}})")
    page.evaluate(f"{ROOT}.querySelector('.bar .nav').click()")
    page.evaluate(f"{ROOT}.querySelector('.save').click()")
    page.wait_for_function(f"{ROOT}.querySelector('.row.bad')")
    assert "earliest time" in js(page, "r.querySelector('.row.bad .t2').textContent")
