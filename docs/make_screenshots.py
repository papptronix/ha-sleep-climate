"""Makes docs/screens.png, the fanned phone screenshots at the top of the README, from the card itself (the browser
test page, tests_frontend/page.html) with demo data: no real sleeper's nights.

  PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python docs/make_screenshots.py

Three screens: the card on a dashboard (a night adjusted from Oura), tonight's AI biorhythm pop-up, and the bed's
controls.
"""
from __future__ import annotations

import base64
import datetime as dt
import pathlib
import sys

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "tests_frontend"))
import test_card as T  # noqa: E402  (card_data, setup, PAGE, SHEET, program)

W, H, SCALE = 390, 844, 3
DARK = """
  body { background: #101317 !important; color: #e3e3e3; padding: 0 !important; --primary-background-color: #101317;
         --card-background-color: #1d2127; --primary-text-color: #e3e3e3; --secondary-text-color: #9aa0a6;
         --divider-color: rgba(255,255,255,.12); --primary-color: #5b8def; --text-primary-color: #fff; }
  hui-tile-card { position: absolute; top: 150px; left: 16px; opacity: 0; }  /* pressed and held for the controls */
  #wrap { max-width: none; margin: 0 12px; }
  .dash { pointer-events: none; font-family: system-ui, sans-serif; }
  .dash .bar { height: 56px; margin-top: 44px; display: flex; align-items: center; gap: 14px; padding: 0 16px;
               font-size: 20px; border-bottom: 1px solid rgba(255,255,255,.08); }
  .dash .bar i { width: 22px; height: 3px; background: #9aa0a6; box-shadow: 0 -7px #9aa0a6, 0 7px #9aa0a6; }
  .dash h3 { margin: 22px 16px 10px; font-size: 15px; font-weight: 500; color: #9aa0a6; }
  .dash .tiles { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 0 12px; }
  .dash .tile { background: #1d2127; border-radius: 14px; padding: 14px; font-size: 15px; }
  .dash .tile small { display: block; color: #9aa0a6; font-size: 13px; margin-top: 3px; }
  .dash .tile.on { background: #2a2420; }
"""
# A plain Home Assistant dashboard behind the pop-ups: a header and a few tiles (not the Sleep Climate card, which looked
# like a second pop-up behind the first).
DASH = """<div class="dash"><div class="bar"><i></i>Home</div>
  <h3>Bedtime</h3><div class="tiles"><div class="tile on">Alex's bed<small>On</small></div>
  <div class="tile">Sam's bed<small>Off</small></div></div>
  <h3>Climate</h3><div class="tiles"><div class="tile">Bedroom<small>67 °F · 45%</small></div>
  <div class="tile">Thermostat<small>Heat · 68 °F</small></div></div>
  <h3>Lights</h3><div class="tiles"><div class="tile">Bedside<small>Off</small></div>
  <div class="tile">Hallway<small>10%</small></div></div></div>"""
CARD_ONLY = """<div class="dash"><div class="bar"><i></i>Home</div><h3>Alex's bed</h3></div>"""
BELOW_CARD = """<div class="dash"><h3>Climate</h3><div class="tiles"><div class="tile">Bedroom<small>67 °F · 45%</small></div>
  <div class="tile">Thermostat<small>Heat · 68 °F</small></div></div>
  <h3>Lights</h3><div class="tiles"><div class="tile">Bedside<small>Off</small></div>
  <div class="tile">Hallway<small>10%</small></div></div></div>"""
STUDIES = {
    "raymann": {"id": "18192289", "t": "Raymann et al. 2008", "u": "https://pubmed.ncbi.nlm.nih.gov/18192289/"},
    "haskell": {"id": "6165549", "t": "Haskell et al. 1981", "u": "https://pubmed.ncbi.nlm.nih.gov/6165549/"},
    "tassi": {"id": "12531174", "t": "Tassi & Muzet 2000", "u": "https://pubmed.ncbi.nlm.nih.gov/12531174/"},
}


def night(temps: dict[str, tuple[float, int]], start: dt.datetime, end: dt.datetime) -> list[dict]:
    normal = T.program.preset("warm_air", "°F")
    tonight = [dict(s, normal_temp=s["temp"], normal_fan=s["fan"]) for s in normal]
    for s in tonight:
        if s["key"] in temps:
            s["temp"], s["fan"] = temps[s["key"]]
    return T.program.schedule(tonight, start, end)


def screens(browser) -> list[bytes]:
    start = dt.datetime(2026, 11, 27, 22, 30, tzinfo=T.TZ)  # bedtime: the pop-up shows right after a start
    end = dt.datetime(2026, 11, 28, 6, 45, tzinfo=T.TZ)
    now = start + dt.timedelta(seconds=3)
    shots = []

    def page(at=None, behind=DASH):
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=SCALE,
                                  timezone_id="America/Los_Angeles", color_scheme="dark")
        pg = ctx.new_page()
        pg.clock.install(time=at or now)
        pg.goto(T.PAGE)
        pg.add_style_tag(content=DARK)
        pg.evaluate("(h) => document.body.insertAdjacentHTML('afterbegin', h)", behind)
        return ctx, pg

    adjusted = night({"late": (82, 30)}, start, end)
    midnight = dt.datetime(2026, 11, 28, 1, 0, tzinfo=T.TZ)  # the deep-sleep hours
    bed = dict(T.BED, attributes=dict(T.BED["attributes"], temperature=80, current_temperature=80.5))

    # 1. The card on a dashboard: tonight (adjusted from last night's Oura data) against your biorhythm, and why
    ctx, pg = page(at=midnight, behind=CARD_ONLY)
    T.setup(pg, card={"controls": False}, states={**T.states(on=True), "climate.bed": bed},
            data=T.card_data(started=start.isoformat(), program_source="mine", summary="Late night +2°",
                             schedule=adjusted, why="You were restless late last night.",
                             goal={"goal": "mornings", "last": None, "usual": 7, "lately": 10},
                             changes=[{"short": "Late night +2°: restless late last night",
                                       "why": "You were awake 45 min after 3 AM, so the late night runs 2° warmer.",
                                       "refs": [STUDIES["raymann"]]}]))
    pg.clock.run_for(2500)
    pg.evaluate(f"{T.SHEET} && {T.SHEET}.remove()")
    pg.evaluate("(h) => document.getElementById('wrap').insertAdjacentHTML('afterend', h)", BELOW_CARD)
    pg.clock.run_for(500)
    shots.append(pg.screenshot())
    ctx.close()

    # 2. The AI biorhythm's pop-up at bedtime: one line on why, and how the goal is going
    ctx, pg = page()
    T.setup(pg, data=T.card_data(
        started=start.isoformat(), ai=True, ai_mode=True, program_source="mine",
        summary="AI: Cool deep sleep, calmer late night",
        schedule=night({"warmup": (98, 40), "ease": (88, 35), "early": (78, 35), "late": (79, 40), "prewake": (84, 30)},
                       start, end),
        note="You had little deep sleep and long awake spells this week.",
        goal={"goal": "awake", "last": 62, "usual": 41, "lately": None},
        changes=[{"short": "Cooler deep sleep", "why": "Your deep sleep came short on 3 of the last 5 nights.",
                  "refs": [STUDIES["haskell"]]},
                 {"short": "Calmer late night", "why": "You were awake 35-75 min after 3 AM most nights.",
                  "refs": [STUDIES["raymann"]]}]))
    pg.clock.run_for(1500)
    pg.clock.run_for(1500)
    shots.append(pg.screenshot())
    ctx.close()

    # 3. The bed's controls (press and hold the tile), mid-night
    ctx, pg = page(at=midnight)
    T.setup(pg, states={**T.states(on=True), "climate.bed": bed},
            data=T.card_data(started=start.isoformat(), program_source="mine", summary="Late night +2°",
                             schedule=adjusted))
    pg.mouse.move(100, 170)
    pg.mouse.down()
    pg.clock.run_for(150)
    pg.mouse.up()
    pg.clock.run_for(800)
    pg.evaluate(f"{T.SHEET} && {T.SHEET}.remove()")
    pg.mouse.down()
    pg.clock.run_for(600)
    pg.mouse.up()
    pg.clock.run_for(1500)
    shots.append(pg.screenshot())
    ctx.close()
    return shots


FAN = """<!doctype html><html><head><meta charset="utf-8"><style>
  html, body { margin: 0; width: 1600px; height: 1180px; overflow: hidden; background: transparent; }
  .stage { position: relative; width: 1600px; height: 1180px; }
  .phone { position: absolute; top: 120px; width: 390px; height: 844px; padding: 14px; border-radius: 62px;
           background: linear-gradient(145deg, #3a3d44, #15171b); box-shadow: 0 40px 80px rgba(0,0,0,.45),
           inset 0 0 0 2px rgba(255,255,255,.08); }
  .phone img { display: block; width: 390px; height: 844px; border-radius: 48px; }
  .phone::after { content: ""; position: absolute; top: 26px; left: 50%; width: 110px; height: 30px;
                  margin-left: -55px; border-radius: 20px; background: #000; }
  .l { left: 170px; transform: rotate(-9deg) translateY(40px); z-index: 1; }
  .m { left: 591px; transform: scale(1.06); z-index: 3; top: 95px; }
  .r { left: 1012px; transform: rotate(9deg) translateY(40px); z-index: 2; }
</style></head><body><div class="stage">
  <div class="phone l"><img src="data:image/png;base64,{L}"></div>
  <div class="phone m"><img src="data:image/png;base64,{M}"></div>
  <div class="phone r"><img src="data:image/png;base64,{R}"></div>
</div></body></html>"""


def main() -> None:
    out = HERE / "screens.png"
    with sync_playwright() as p:
        b = p.webkit.launch()
        card, ai, controls = screens(b)
        html = (FAN.replace("{L}", base64.b64encode(card).decode()).replace("{M}", base64.b64encode(ai).decode())
                .replace("{R}", base64.b64encode(controls).decode()))
        ctx = b.new_context(viewport={"width": 1600, "height": 1180}, device_scale_factor=1)
        pg = ctx.new_page()
        pg.set_content(html)
        pg.screenshot(path=str(out), omit_background=True)
        b.close()
    print(f"{out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
