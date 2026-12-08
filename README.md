<img src="custom_components/sleep_climate/brand/logo@2x.png" alt="Sleep Climate" width="420">

[![Release](https://img.shields.io/github/v/release/papptronix/ha-sleep-climate?color=c8922a&label=release)](https://github.com/papptronix/ha-sleep-climate/releases/latest)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.1%2B-41BDF5?logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![HACS](https://img.shields.io/badge/HACS-Default-41BDF5?logo=homeassistantcommunitystore&logoColor=white)](https://hacs.xyz/)
[![License: MIT](https://img.shields.io/github/license/papptronix/ha-sleep-climate?color=c8922a)](LICENSE)

[![hassfest](https://github.com/papptronix/ha-sleep-climate/actions/workflows/hassfest.yml/badge.svg)](https://github.com/papptronix/ha-sleep-climate/actions/workflows/hassfest.yml)
[![HACS validation](https://github.com/papptronix/ha-sleep-climate/actions/workflows/hacs.yml/badge.svg)](https://github.com/papptronix/ha-sleep-climate/actions/workflows/hacs.yml)
[![Tests](https://github.com/papptronix/ha-sleep-climate/actions/workflows/tests.yml/badge.svg)](https://github.com/papptronix/ha-sleep-climate/actions/workflows/tests.yml)
[![Browser tests](https://github.com/papptronix/ha-sleep-climate/actions/workflows/browser-tests.yml/badge.svg)](https://github.com/papptronix/ha-sleep-climate/actions/workflows/browser-tests.yml)


**Your bed's climate, tuned every night from your Oura ring.** For BedJet, Sleepme, Eight Sleep or any Home Assistant
`climate` device.

<p align="center"><img src="docs/screens.png" alt="Sleep Climate on a phone: the card on a dashboard (a night adjusted from Oura), the AI biorhythm pop-up, and the bed's controls with tonight's stages as a timeline" width="800"></p>

## Why Sleep Climate

- ⚡ **Set up in minutes.** Install, sign in to Oura, pick your bed: a research-based program is ready to go.
- 🌙 **One tap at bedtime.** Your whole night runs itself: warm-up, ease-down, deep sleep, late night, wake-up.
- 💍 **Tuned by your ring.** Last night's Oura data adjusts tonight: warmer after restless nights, cooler when deep sleep runs short.
- ⏰ **Wakes you at the right moment.** It ends at your alarm, or at the time your Oura history says you wake easiest.
- 📚 **Backed by science.** Every change cites a peer-reviewed study, from a library kept fresh from PubMed.
- ✨ **Or let AI design it.** Switch to the AI biorhythm: a fully custom night from your Oura data, with its reasons.
- 📈 **See why.** A chart of tonight against your normal night, with a plain-language reason for each change.
- 🧠 **Learns from you.** Keep adjusting a step and it offers to make that your normal.
- 👥 **Two sleepers, two sides.** Each person gets their own ring, program and bed side.
- 🔒 **Private.** Runs in your Home Assistant; your sleep data goes nowhere else unless you turn on an AI feature.

## How it works

Each night has six phases: a warm-up, an ease-down while you fall asleep, the deep-sleep hours, the late night, a
warm-up before waking and a short wake burst. They come from the recommended program (built from sleep research),
your bed's own program, or the AI biorhythm. Each evening Sleep Climate compares your recent Oura nights with your
own baseline (the last 60 nights) and makes a few small, capped changes. Each change comes from a published study on
temperature and sleep. The program always ends at your wake-up time, which can also come from your Oura history.

## Supported devices

| Device | How | Notes |
|---|---|---|
| **BedJet** (via [ha-bedjet](https://github.com/natekspencer/ha-bedjet)) | built-in adapter | Fan speed per step; keeps the BedJet's own run timer ahead of the program |
| **Sleepme Dock Pro / ChiliPad** | any `climate` entity | Gets the cooled-pad recommended program automatically |
| **Eight Sleep** (via a climate wrapper such as [ha-eight-sleep-climate](https://github.com/amosyuen/ha-eight-sleep-climate)) | any `climate` entity | |
| Anything else with a `climate` entity | generic adapter | Sets the HVAC mode and target temperature, plus fan speed if its fan modes are percentages |

New adapters are small: see [Adding a device](#adding-a-device).

## Install (about 5 minutes)

1. **Get it.** [![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=papptronix&repository=ha-sleep-climate&category=integration)
   or search for **Sleep Climate** in HACS (Settings → Marketplace in Home Assistant 2026.11 and later). Download it,
   then restart Home Assistant.
2. **Make an Oura app** (once). At [developer.ouraring.com/applications](https://developer.ouraring.com/applications),
   create an application with the redirect URI `https://my.home-assistant.io/redirect/oauth` (any name and website).
   Keep its client ID and secret. An app you made for another Oura integration works too.
3. **Add it.** [![Add integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=sleep_climate)
   Paste the client ID and secret, sign in to Oura, then pick your name, your bed and when you wake up. That's it: the
   **Recommended** program (from sleep research, for your kind of bed) is ready. Prefer your bed's own program? Choose
   **My own** and enter its steps.
4. **Add the button** to a dashboard: see [Using it](#using-it-one-button).

A second sleeper: add the integration again and sign in with their Oura account, for their side of the bed.

## Using it: one button

Add a button for your **Night program** to a dashboard (Edit dashboard → Add card → Tile, pick
`switch.sleep_climate_<name>_night_program`), or paste this:

```yaml
type: tile
entity: switch.sleep_climate_alex_night_program
name: Alex's bed
tap_action:
  action: toggle
icon_tap_action:
  action: toggle
hold_action:
  action: none
icon_hold_action:
  action: none
```

1. **Tap it at bedtime.** Tonight's program starts, and a pop-up shows it on your phone: a small chart of tonight
   against your normal program, what changes and why (written by AI if you pick one in the settings), the studies
   behind it, and tonight's steps. Tap OK and go to sleep.
2. **Press and hold it** for the bed's controls: temperature − / +, fan − / + (or the bed's own fan modes), its modes
   and presets (the bed's own presets, such as Turbo), and off. During a program a change holds for the step
   running now, and the sheet says when the program takes over again; **Hold** keeps it as it is for the rest of the
   night instead (tap **Holding** to let the next step take over again); **Back to plan** sets the step as planned. The
   sheet opens while your finger is still down, so a long press never comes out as a tap.
3. **Tap it again** to end the program early (the bed switches off). A second tap within 3 seconds of starting is
   ignored, so a double tap can't start and end it.

A button card works the same way. Each sleeper gets their own button; the pop-up shows on the phone or browser that
started the program (everyone's, if an automation or a voice assistant started it), and opening the app later while
the program runs shows it once.

You can also start the program from an automation (for example when the bedroom TV turns off) or a voice assistant:
it's an ordinary switch.

### Pop-up and AI note

Pick an **AI task** in the settings (any provider you've set up in Home Assistant: OpenAI, Anthropic, Google, a local
model) and the pop-up adds one or two sentences on what changes tonight and why. The note is written in the
background and never holds up the bed; without an AI task, or if it doesn't answer within 30 seconds, the plan's own
short lines are shown. Only tonight's plan is sent: the steps against your normal program, the changes and their
reasons, the end time, the sleeper's name as you entered it, and tonight's studies (below). The note backs its reasons
with those studies, citing them as small linked numbers with the list underneath. The pop-up can be turned off in the
same settings.

### AI biorhythm (optional)

Under **Settings → Night program**, choose **AI biorhythm** (it needs an AI task) and the AI designs the whole night
instead of your biorhythm and the nightly rules: each step's temperature, fan speed and length, from your last 14 Oura nights
(bedtimes, deep sleep, REM, time awake, heart rate, HRV, body temperature, and the newest three nights' sleep stages)
and a study for each part of the night from the library below. It designs the night once your newest Oura night is in
(and again when you change your program or limits), so a start doesn't wait for it. Everything it sets stays inside
your limits; the night still ends at your Mornings wake-up. The pop-up and the card mark its nights with an **AI**
badge, chart them against your normal program, and show its note and each of its reasons with the studies they rest
on. If there's no design for your newest night yet, or it fails, your own biorhythm runs and the card says why.

This sends your recent Oura numbers to your AI provider, so it is off by default and up to you: choosing it shows a
warning first, naming the provider (for example Claude, from your AI task's integration) and exactly what is sent, and
it only turns on after a yes. Oura's API agreement also restricts giving Oura data to AI models.

### The card (optional)

If you'd rather see tonight's plan on the dashboard all the time, add the **Sleep Climate** card (loaded for you; no
resource to add):

```yaml
type: custom:sleep-climate-card
entity: switch.sleep_climate_alex_night_program
controls: true   # optional: false hides the bed's controls
chart: true      # optional: false shows just the status and the controls
```

It shows the chart (warmer or cooler steps shaded and labelled; before you start, the program you'd get if you
started now), the reasons with their studies, the steps, the same controls as the hold sheet, and a ⚙︎ button to the
settings (admins). Any card can open the controls sheet with
`tap_action: {action: fire-dom-event, sleep_climate_controls: switch.…}`.

### Settings

**Settings → Devices & services → Sleep Climate → Configure** (or the ⚙ on the card). Pick a part; submitting its page
saves it and brings you back to the list; close the window when you're done.
- **Night program:** the recommended program (from sleep research), your biorhythm (your bed's usual program, phase
  by phase), or the AI biorhythm (a fully custom night from your Oura data; offered once an AI task is set up, and it
  asks before sending anything). The first two are fine-tuned each night from Oura.
- **Mornings:** how weekdays and weekends end (below).
- **Limits:** the night length without a wake-up time, the coolest and warmest night temperatures, the fan range, and
  a bedroom temperature sensor (left empty, the bed's own room sensor if it has one, like a BedJet's ambient
  temperature).
- **Pop-up and AI:** the pop-up on or off, who sees it (the person who started it; for automations and voice
  assistants, everyone or the people you pick), and the AI task (optional) for the AI note and the AI biorhythm.

Changes apply from the next start; a program that is running carries on.

### It learns from you

When you change the bed during a program (from its remote, its app or the controls), Sleep Climate notes what it was
set to at the end of each phase. If you set a phase warmer or cooler than planned on 3 of its last 5 nights, it
suggests making that your normal, under **Settings → Repairs**: *"Alex: make the late night 84°F normally?"* Submit and
your normal program changes; ignore it and nothing does. Tonight's plan keeps adjusting from your Oura data on top.

**Entities** (per sleeper):

| Entity | |
|---|---|
| `switch.…_night_program` | On while tonight's program runs. Off ends it and switches the bed off. |
| `sensor.…_tonight_s_plan` | Tonight's plan in a few words. Its attributes hold the steps, the changes with reasons and references, and the data behind them. |
| `sensor.…_phase` | The step running now. Its attributes hold tonight's timed schedule next to the normal one; while no program runs, the last run (started, ended, how it ended, summary, note). |
| `sensor.…_program_ends` | When tonight's program ends. |

**Services** (target: the Night program switch)
- **`sleep_climate.adjust`:** change the bed now: `temperature`, `fan` (%), `fan_mode`, `hvac_mode` or `preset_mode`.
  During a program it holds for the step running now; `hvac_mode: "off"` ends the program.
- **`sleep_climate.hold`:** keep the bed as it is for the rest of tonight's program (`hold: false` lets the next step
  follow the program again). While held, the program doesn't learn from the bed's settings.
- **`sleep_climate.back_to_plan`:** the step running now, as planned; ends a hold.

**Events**
- **`sleep_climate_started`:** the summary, tonight's schedule, the normal schedule and the changes. Use it to build a
  notification or a chart.
- **`sleep_climate_note`:** the AI's note for tonight, when one is written.
- **`sleep_climate_finished`:** fired when the program ends, with the reason: finished, switched off by hand, or the
  device couldn't be reached.

**How a run behaves:**
- Switching the bed off yourself (remote, app) for 30 seconds ends the program.
- A run carries on after a Home Assistant restart.
- If Oura can't be reached, or the plan is more than 3 hours old, the bed runs your normal program.

## Mornings

Weekdays and weekends each have a rule:

| Rule | Ends |
|---|---|
| **Best time in a window** | at the time in your window that, across up to two years of your Oura nights, most often found you in light sleep. Deep sleep counts twice against a time, REM half. |
| **My usual wake time** | at your usual Oura wake time (median of recent nights) |
| **Enough sleep, within a window** | about 7–8 h after you'd fall asleep, at the point where your own nights show little deep sleep and REM, kept within the window |
| **A fixed time** | always at that time |

Starting more than 15 hours before the next wake-up (a nap, or a night shift) runs your usual time in bed from the
start. So does starting less than an hour before it (a lie-in): started at 7:50 AM with an 8:00 AM wake-up, the
program runs its usual time in bed from 7:50, and the pop-up and the AI note say so; tap the tile again to end it
sooner.

## The recommended program

What runs when you haven't entered your own program or chosen the AI biorhythm. Beds that blow air (a BedJet and
similar) get the heated-air version; pads and covers that cool (Sleepme, Eight Sleep) get the cooled version.

| Phase | Heated air | Cooled pad | Why |
|---|---|---|---|
| Warm-up | 100 °F, fan 50%, 7 min | 68 °F, 20 min | Warm skin, hands and feet first speed falling asleep (Kräuchi 1999; Raymann 2005; Haghayegh 2019) |
| Ease down | 90 °F, 45 min | 70 °F, 45 min | A little warmth while you fall asleep, easing toward neutral (Raymann 2005) |
| Deep-sleep hours | 80 °F, 3 h | 64 °F, 3 h | Near neutral, never hot: heat cuts deep sleep; moving air helps (Haskell 1981; Okamoto-Mizuno 2012; Tsuzuki 2008) |
| Late night | 80 °F, until before waking | 67 °F | Never cold: the body barely regulates its temperature in REM (Haskell 1981); warmed after restless nights (Raymann 2008) |
| Before waking | 83 °F, 30 min | 72 °F, 30 min | Warming toward getting up, out of lighter sleep (Tassi & Muzet 2000) |
| Wake | 100 °F, fan 50%, 10 min | 80 °F, 10 min | A short warm burst at your wake-up time (Hilditch & McHill 2019) |

In °C the same values are converted. Every night it is fine-tuned from your Oura data like any other program.

## What changes, and why

| When your Oura data shows | Tonight | Based on |
|---|---|---|
| Awake in the second half of last night, with your skin no warmer than usual (and the bedroom not warm) | late night +2–3 °F, less air | Raymann 2008; Haskell 1981 |
| Less deep sleep than usual over the last 3 nights | deep-sleep hours −2 °F, more air | Haskell 1981; Okamoto-Mizuno 2012; Tsuzuki 2008 |
| Skin temperature well above baseline | every night step −2–3 °F, more air | Tsuzuki 2008 |
| Low HRV balance or resting heart rate score | deep-sleep hours −1 °F | Okamoto-Mizuno 2012 |
| When your deep sleep usually happens (if the deep-sleep hours are the cooler part of your program) | deep-sleep hours end where 75% of your deep sleep is done (2–4 h) | Haskell 1981 |
| The bedroom is cool (under 64 °F) or warm (over 72 °F), from a room sensor or the bed's own | deep-sleep hours and late night 1–3 °F warmer or cooler | Okamoto-Mizuno 2012 |

**How the rules were checked.** Each rule was replayed on about 1,400 past Oura nights of two sleepers, from before
any adjustment ran, to see whether the night that triggers it predicts the night it acts on:
- **Kept:** awake late (+13–17 min awake late the next night), little deep sleep (7–11 min less), and low HRV or resting
  heart rate all carry over. Warm-skin nights were the most broken ones: more waking, less deep sleep.
- **Late-night warming is conditional:** about a third of restless nights came with warm skin, and warming the bed
  then would work against what those nights show. Late-night waking peaked in December and January.
- **Left out:** being slow to fall asleep didn't carry over, so a longer ease-down would answer noise. The nights after
  waking early for good weren't more broken, and early waking peaked in spring (light), not winter. Cool-skin nights
  were the best ones, so there was nothing to warm.
- **No stacking:** changes the same way on one step don't add up; the largest applies. One rough night, such as an
  illness, often trips several rules at once (raised skin temperature, low HRV, little deep sleep), and on about 10% of
  nights the old sum reached 4–6 °F. Now no night moves more than 3 °F from your normal program.

**Limits on every plan:**
- No night step moves more than 6 °F (3.5 °C) from your normal program, or past the device's limits or your own (with
  the rules above, 3 °F in practice).
- The fan stays within your night range.
- The warm-up and wake steps never change.

Temperatures follow Home Assistant's unit system.

These are the studies the rules were built on. Each night's note draws on a wider, growing set:

### Tonight's studies

Once a week, Sleep Climate searches PubMed for studies on sleep and the bed's climate, two searches per topic above
(deep sleep, the late night, skin temperature, heart rate, the bedroom, airflow, waking up, and the bed's climate in general): the most
relevant studies, and the most relevant of the last two years, so new research joins. Papers about animals, sleep
apnea and the like are set aside, and only papers it hasn't seen before are fetched: the first time about 210 (20
requests, about 3.6 MB), after that about 19 small requests and 0.2 MB a week, spaced well within NCBI's limit of three
requests a second. With an AI task picked, each new paper's abstract is boiled
down once to one sentence on what it found (eight papers per request, so the first fill is about 23 requests, then
one or two a week; a paper it can't sum up is retried at most three times); without one, the abstract's own
conclusion is used. The library (~100 KB) is kept in
`.storage/sleep_climate.studies`.

Each night, for each change, it picks the two studies whose findings best fit that change's reasons (stronger
evidence and newer papers a little ahead), up to six in all. Studies cited in the last 30 days step back so others
get their turn. The AI note gets their one-sentence findings, so a typical night adds about 200 words to its
request and no extra requests. Only the studies the note actually cites are listed under it. Without an AI note, each
change lists its own two studies. The searches send PubMed only fixed search terms, nothing about you, within NCBI's
limit of three requests a second. Without internet access to PubMed, the studies in the table above are used. If
the very first fill fails, it's tried again after an hour (after that, every 12 hours until it works).

This is a comfort tool, not medical advice.

## Adding a device

A device adapter is a class in [`devices.py`](custom_components/sleep_climate/devices.py) with these methods:

- `async_apply(step, minutes, last)`: run one step (target temperature, optional fan) for `minutes`.
- `async_adjust(change, step_minutes)`: a change from the card's controls.
- `async_turn_off()`: switch the bed off.
- `async_wait_available(timeout)`: wait until the device can be reached.

`device_for()` picks an adapter from the integration that provides the entity. Most devices only need the generic
`ClimateBed`. Write an adapter when a device needs more, as the BedJet does with its run timer.

The planning engine ([`engine/`](custom_components/sleep_climate/engine)) has no Home Assistant imports. Run the tests
with:

```sh
pip install -r requirements_test.txt
pytest
```

The dashboard side (card, pop-up, press and hold) has its own tests in a real browser engine:

```sh
pip install -r requirements_frontend.txt && python -m playwright install chromium
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -c tests_frontend/pytest.ini tests_frontend
```

## Translations

The setup and settings screens use Home Assistant's translation files
([`translations/`](custom_components/sleep_climate/translations)): add `<language>.json` next to `en.json`. The words
on the card and in the pop-ups are in one table at the top of
[`sleep-climate-card.js`](custom_components/sleep_climate/frontend/sleep-climate-card.js): copy its `en` block under
your language code and translate the values. Anything not translated falls back to English. The AI note is written in
Home Assistant's language already.

## Roadmap

- Native Eight Sleep adapter (heating levels, per side) without a climate wrapper
- More sleep sources (Withings, Whoop, Fitbit), and a mode that needs no sleep tracker

## Licence

MIT
