<img src="docs/banner.png" alt="Sleep Climate" width="100%">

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

<p align="center"><img src="docs/screens.png" alt="Sleep Climate on a phone: the card on a dashboard (a night adjusted from Oura), the AI biorhythm pop-up with one line on why and how the sleeper's goal is going, and the bed's controls with tonight's stages as a timeline" width="800"></p>

## Why Sleep Climate

- ⚡ **Set up in minutes.** Install, sign in to Oura, pick your bed: a research-based program is ready to go.
- 🌙 **One tap at bedtime.** Your whole night runs itself: warm-up, ease-down, deep sleep, late night, wake-up.
- 💍 **Tuned by your ring.** Last night's Oura data adjusts tonight: warmer after restless nights, cooler when deep sleep runs short.
- 🎯 **Works toward your goal.** Fall asleep faster, deeper sleep, fewer wake-ups or easier mornings: pick one, and see how it's going.
- 🤒 **Eases off when you're ill.** After a fever-like night on your ring, a sick plan comes on by itself: a cooler night, with no wake-up burst.
- 🧳 **Knows when you're away.** Your ring travels, your bed doesn't: nights spent elsewhere can be left out.
- ⏰ **Wakes you at the right moment.** It ends at your alarm, or at the time your Oura history says you wake easiest.
- 📚 **Backed by science.** Every change cites a peer-reviewed study, from a library kept fresh from PubMed.
- ✨ **Or let AI design it.** Switch to the AI biorhythm: a fully custom night from your Oura data, with its reasons.
- 📈 **See why.** A chart of tonight against your normal night and one plain line on why; each change's reason is a tap away.
- 🧠 **Learns from you.** Keep adjusting a step and it offers to make that your normal.
- 👥 **Two sleepers, two sides.** Each person gets their own ring, program and bed side.
- 🔒 **Private.** Runs in your Home Assistant; your sleep data goes nowhere else unless you turn on an AI feature.

## How it works

Each night has six phases: a warm-up, an ease-down while you fall asleep, the deep-sleep hours, the late night, a
warm-up before waking and a short wake burst. They come from the recommended program (built from sleep research),
your bed's own program, or the AI biorhythm. Each evening Sleep Climate compares your recent Oura nights with your
own baseline (the last 60 nights) and makes a few small, capped changes. Each change comes from a published study on
temperature and sleep. If you picked a [goal](#goals), the night also leans a little toward it. The program always ends at your wake-up time, which can also come from your Oura history.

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
   against your normal program, one line on why, and how your [goal](#goals) is going if you picked one. **Why** opens
   the reason for each change with its studies, and tonight's steps. Tap OK and go to sleep.
2. **Press and hold it** for the bed's controls: temperature − / +, fan − / + (or the bed's own fan modes), its modes
   and presets (the bed's own presets, such as Turbo), and off. During a program a change holds for the step
   running now, and the sheet says when the program takes over again; **Hold** keeps it as it is for the rest of the
   night instead (tap **Holding** to let the next step take over again); **Back to plan** sets the step as planned.
   Without a program, **Runs for** (30 min · 1 h · 2 h · Until your wake-up) says how long the bed runs: picked while
   it runs, from now; picked while it's off, for the next start from the controls. The last pick is remembered, the
   sheet shows when the bed turns off, and Sleep Climate switches it off then (a BedJet's own timer is set to match).
   Until a length is picked, the bed's own timer decides (a BedJet's 30 min shows as picked). While the
   [sick plan](#sick-plan) is on, a line at the bottom says so and takes you back to your regular plan. The sheet opens
   while your finger is still down, so a long press never comes out as a tap.
3. **Tap it again** to end the program early (the bed switches off). A second tap within 3 seconds of starting is
   ignored, so a double tap can't start and end it.

A button card works the same way. Each sleeper gets their own button; the pop-up shows on the phone or browser that
started the program (everyone's, if an automation or a voice assistant started it), and opening the app later while
the program runs shows it once.

You can also start the program from an automation (for example when the bedroom TV turns off) or a voice assistant:
it's an ordinary switch.

### Goals

Pick the one thing that matters most to you under **Settings → Goal**. The bed leans that way each night, a little, and
the pop-up shows how it's going. Each sleeper has their own goal, or none.

| Goal | The bed leans | What the pop-up shows |
|---|---|---|
| **Fall asleep faster** | 2 °F (1 °C) warmer while you fall asleep (Kräuchi 1999; Raymann 2005) | minutes to fall asleep |
| **Deeper sleep** | deep-sleep hours 2 °F cooler, a little more air (Haskell 1981; Okamoto-Mizuno 2012) | minutes of deep sleep |
| **Fewer wake-ups** | the late night, by last night's skin temperature and the bedroom: 2 °F cooler with more air when you or the room ran warm (Tsuzuki 2008), otherwise 1 °F warmer with less (Raymann 2008) | minutes awake between falling asleep and waking up |
| **Easier mornings** | 2 °F warmer before waking, for 15 minutes longer (Tassi & Muzet 2000) | how many of 14 mornings started from light sleep |

- **How it's going.** The pop-up shows last night against your usual (the median of up to 60 nights before you set the
  goal): *"62 min awake · usually 41"*. After two weeks with the goal it compares the newest 14 nights with the nights
  before: *"38 min awake lately · was 50"*. The numbers are shown as they are, also when they got worse. They can't say
  why: a new routine, the season or a baby shows in them as well.
- **It stays small.** A lean doesn't add up with a nightly change the same way (the larger one applies), stays inside
  your limits, and leaves a phase alone that you keep turning back by hand. With the AI biorhythm, the AI gets your goal
  and decides itself where to lean. On a [sick night](#sick-plan) the goal rests.
- **It is a preference, not a proven rule.** The leans come from the studies named above. Unlike the nightly changes
  [below](#what-changes-and-why) they weren't checked on past nights.

### The pop-up's one line

The pop-up has one line on why tonight is as it is, like *"You woke a lot last night and the bedroom is cool."*
Everything else waits behind **Why**: a reason for each change with the studies behind it, and tonight's steps. The pop-up
can be turned off under **Settings → Pop-up and AI**.

Pick an **AI task** there (any provider you've set up in Home Assistant: OpenAI, Anthropic, Google, a local model) and
the AI writes that line, in your language. It is written in the background and never holds up the bed; without an AI
task, or if it doesn't answer within 30 seconds or writes more than one line, the plan's own line is shown. Only
tonight's plan is sent: the steps against your normal program, the changes and their reasons, the end time and the
sleeper's name as you entered it.

### AI biorhythm (optional)

Under **Settings → Night program**, choose **AI biorhythm** (it needs an AI task) and the AI designs the night
instead of the nightly rules: each step's temperature, fan speed and length, from your last 14 Oura nights (bedtimes,
deep sleep, REM, time awake, heart rate, HRV, body temperature, and the newest three nights' sleep stages) and a
study for each part of the night from the library below. Your own program is its starting point: it changes a phase
only for a reason in your nights or for your [goal](#goals), stays within 6 °F (3.5 °C) of what you set and inside your limits, and doesn't push
a phase the way you keep turning back by hand. It designs the night once your newest Oura night is complete (and
again when you change your program, goal or limits), so a start doesn't wait for it; the bedroom's temperature is read when
the program starts. The night still ends at your Mornings wake-up. The pop-up and the card mark its nights with an
**AI** badge and chart them against your normal program, with the AI's one line on why; behind **Why** is each of its
reasons with the studies it rests on. If there's no design for your newest night yet, or it fails, your own biorhythm
runs and the card says why.
While the [sick plan](#sick-plan) is on, that runs instead.

This sends your recent Oura numbers and your goal to your AI provider, so it is off by default and up to you: choosing it shows a
warning first, naming the provider (for example Claude, from your AI task's integration) and exactly what is sent, and
it only turns on after a yes. Nights that looked like a fever are left out of what is sent, and so are
[nights away](#nights-away) if you set that up: of those the AI is told how many there were, and right after one your heart
rate, HRV and body temperature from it. Oura's API agreement also
restricts giving Oura data to AI models.

### Sick plan

After a night that looked like a fever on your ring, the bed runs a **sick night** by itself: your own program,
changed in up to three places.

| | On a sick night | Why |
|---|---|---|
| Deep-sleep hours and late night | 3 °F (1.5 °C) cooler, with 15% more air where the bed has a fan | Fever-like nights ran hot and broken from start to finish |
| Wake-up | no burst: the bed stays as it was before waking, then turns off | On those nights the sleepers woke 30–65 minutes later than usual: a burst would wake you |
| Warm-up | a short burst that your program then eases off from lasts 20 minutes | Chills come first |

Falling asleep and the phase before waking stay as you set them, and the night ends at your usual time. While it is
on it replaces the nightly changes and the AI's night; no AI line is written, and nothing is learned from what you
change by hand.

**On and off.** It follows your newest night: on after a fever-like one, off again after a normal one. A night counts
as fever-like when your skin temperature ran 1.0 °C or more over your baseline, or 0.5 °C or more together with faster
breathing or a raised lowest heart rate, each against your own last 60 nights. A night's verdict holds until your next
night has been read (about three hours after you got up), so a morning back in bed is still a sick night. Without a
newer night it runs out 32 hours after the night ended: a ring that wasn't worn or hasn't synced doesn't keep the sick
plan on for a second evening.

**Going back to your regular plan.** There is nothing to switch on: the sick plan always comes on by itself. Changing
the temperature or fan, or **Hold**, works as on any night. To drop the sick plan altogether, tap **Use my regular
plan** at the bottom of the bed's controls: your regular plan (your biorhythm, the recommended program or the AI's)
runs instead, and a program that is running changes over from its current phase. That holds for this illness, also when
the next night is fever-like again; after a normal night, the next fever-like one brings the sick plan back. **Use the
sick plan** in the same place undoes it. For automations: `sleep_climate.regular_plan`.

**How it was checked.** On about 2,400 ring nights of two sleepers, 45 were fever-like (1–3% of nights). They had
27–45 minutes more waking, spread over the whole night, 16–27 minutes less deep sleep, and a heart rate that stayed
high all night. The night after a fever-like one was fever-like again in a quarter to over half of the cases; once a
night was clear, the next one never was (16 cases). The night before the first one looked like any other, so
the first evening of an illness runs as usual: change the bed by hand and tap **Hold**. The sick night is a comfort
plan drawn from those nights and the usual course of a fever. No trial has tested it, and it is not medical advice.

### Nights away

Your ring comes along on a trip, this bed doesn't. Without more to go on, a week in a hotel counts like a week at home: it
moves your usual values, and your first night back is tuned to how you slept there. Under **Settings → Nights away**, pick
what says when you're away:

| Pick | You're away |
|---|---|
| a person or a device tracker | when it isn't `home` (another zone is away too) |
| a toggle or switch, a calendar, a schedule | while it is on |
| a bed or presence sensor (`occupancy`, `presence`) | while it is off |

- **What counts as a night away:** you were away for more than half of the time between going to bed and getting up. A
  tracker that wasn't known for most of the night says nothing, and the night counts as usual.
- **What they're left out of:** tonight's changes, your usual values and wake-up time, the best wake-up, your
  [goal](#goals)'s numbers and the [AI biorhythm](#ai-biorhythm-optional). The three weeks a phase is
  [left alone](#it-learns-from-you) don't run on while you're away. And the AI designs nothing until you're back.
- **What still counts:** what is about you and not the bed. A fever-like night brings the [sick plan](#sick-plan) in any bed,
  and a low HRV balance or resting heart rate score still cools the deep-sleep hours on your first night back.
- **Past nights:** the last 10 days or so are filled in from Home Assistant's history when you pick something, and each
  night is remembered from then on. An entity left out of the recorder can't be used.

If your bed has an away mode without an entity for it (an Eight Sleep, say), make a **toggle** helper, pick it here, and let one
automation or script switch both. Behind **Why**, the pop-up says how many nights of the last two weeks were left out. Nothing
picked (the default): every night counts.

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
started now), the line on why, your goal, the reasons and steps behind **Why**, the same controls as the hold sheet, and a ⚙︎ button to the
settings (admins). Any card can open the controls sheet with
`tap_action: {action: fire-dom-event, sleep_climate_controls: switch.…}`. Put the same in a tile's `hold_action` and
press and hold opens the sheet on it like on the Night program tile (handy for a tile shown while the bed runs without
a program: with no program the sheet works like a normal remote, Turn off included).

### Settings

**Settings → Devices & services → Sleep Climate → Configure** (or the ⚙ on the card). Pick a part; submitting its page
saves it and brings you back to the list; close the window when you're done.
- **Night program:** the recommended program (from sleep research), your biorhythm (your bed's usual program, phase
  by phase), or the AI biorhythm (a fully custom night from your Oura data; offered once an AI task is set up, and it
  asks before sending anything). The first two are fine-tuned each night from Oura.
- **Goal:** the one thing that matters most to you, or none ([Goals](#goals)).
- **Mornings:** how weekdays and weekends end (below).
- **Nights away:** what says when you're away, so that nights in another bed aren't used ([Nights away](#nights-away)).
- **Limits:** the night length without a wake-up time, the coolest and warmest night temperatures, the fan range, a
  bedroom temperature sensor (left empty, the bed's own room sensor if it has one, like a BedJet's ambient
  temperature).
- **Pop-up and AI:** the pop-up on or off, who sees it (the person who started it; for automations and voice
  assistants, everyone or the people you pick), and the AI task (optional) for the pop-up's line and the AI biorhythm.

Changes apply from the next start; a program that is running carries on.

### It learns from you

When you change the bed during a program (from its remote, its app or the controls), Sleep Climate notes what it was
set to at the end of each phase. Two things come of it:

- **It stops pushing.** Turn a phase back up (or down) from the plan on two nights, and tonight's changes and the AI's
  design leave that phase where you have it; tonight's lines say so (*"Late night not cooler than 80°: you turned it
  up on recent nights"*). That holds for three weeks after the last time you did it. Then it is tried once more, and
  one more correction holds it for another three.
- **It offers a new normal.** Set a phase warmer or cooler than both the plan and your own program on 3 of its last 5
  nights, and it suggests making what you keep choosing your normal, under **Settings → Repairs**: *"Alex: make the
  late night 84°F normally?"* Submit and your normal program changes; ignore it and nothing does.

Nothing is noted on a held night or a sick night. Tonight's plan keeps adjusting from your Oura data on top.

**Entities** (per sleeper):

| Entity | |
|---|---|
| `switch.…_night_program` | On while tonight's program runs. Off ends it and switches the bed off. Attributes `run_length` (the last Runs for pick: minutes or `wake`) and `turns_off_at` (when a run without a program ends); during a program also `sick` (it is a sick night). |
| `sensor.…_tonight_s_plan` | Tonight's plan in a few words. Its attributes hold the steps, the changes with reasons and references, and the data behind them (`facts`, with how your goal is going and the nights away that were left out); and while your ring says you're ill, `sick_plan`: `on` (false: you went back to your regular plan), `signs` (what the ring showed, over your usual) and `since` (the first fever-like night). |
| `sensor.…_phase` | The step running now. Its attributes hold tonight's timed schedule next to the normal one, `why` (the pop-up's one line; the AI's, when it wrote one, is `note`) and `goal` (how it is going); while no program runs, the last run (started, ended, how it ended, summary, note). |
| `sensor.…_program_ends` | When tonight's program ends. |

**Services** (target: the Night program switch)
- **`sleep_climate.adjust`:** change the bed now: `temperature`, `fan` (%), `fan_mode`, `hvac_mode` or `preset_mode`.
  During a program it holds for the step running now; `hvac_mode: "off"` ends the program.
- **`sleep_climate.hold`:** keep the bed as it is for the rest of tonight's program (`hold: false` lets the next step
  follow the program again). While held, the program doesn't learn from the bed's settings.
- **`sleep_climate.back_to_plan`:** the step running now, as planned; ends a hold.
- **`sleep_climate.regular_plan`:** while the [sick plan](#sick-plan) is on, your regular plan instead, for this illness;
  with `regular: false`, the sick plan again. Does nothing when the ring shows no fever-like night.
- **`sleep_climate.run_for`:** how long the bed runs without a program: `length` in minutes (5 to 720) or `wake` (the
  next wake-up, at most 12 hours away). Applied from now if the bed is on, and remembered for the next start from the
  controls; Sleep Climate switches the bed off at the end. Does nothing during a program.

**Events**
- **`sleep_climate_started`:** the summary, tonight's schedule, the normal schedule, the changes, and `sick` (it is a
  sick night). Use it to build a notification or a chart.
- **`sleep_climate_note`:** the AI's line for tonight, when one is written (`text`), and the studies behind tonight's
  reasons (`refs`).
- **`sleep_climate_finished`:** fired when the program ends, with the reason: finished, switched off by hand, or the
  device couldn't be reached.

**How a run behaves:**
- Each step is sent to the bed once. If the bed can't be reached then, the step is tried again every 2 minutes while
  it lasts; a step that was sent is never sent again, so your own changes stay.
- Switching the bed off yourself (remote, app) for 30 seconds ends the program, and nothing is sent to a bed that was
  just switched off.
- At the end the bed is switched off. If it can't be reached then, that is tried again every minute for half an hour.
- A run carries on after a Home Assistant restart, without sending the current step again. If the program ended
  during the restart, the bed is still switched off (up to 30 minutes after the end; 2 hours for a bed without a run
  timer of its own).
- A BedJet's own run timer is kept ahead of the program. If it ran out while the BedJet couldn't be reached, and the
  BedJet comes back switched off, it is switched back on (not in the program's last 2 minutes, and not after a
  restart). Sleep Climate can't tell that apart from someone switching it off by hand during the same outage.
- If Oura can't be reached, or the plan is more than 3 hours old, the bed runs your normal program. The sick plan
  needs no fresh plan: it is made from your program.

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
program runs its usual time in bed from 7:50, and the pop-up says so; tap the tile again to end it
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
| Last night's skin temperature 0.4 °C or more above your baseline | every night step −2–3 °F, more air | Tsuzuki 2008 |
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
  were the best ones, so there was nothing to warm. Oura's slower temperature *trend* isn't a trigger by itself: on
  2,400 nights, a raised trend without a raised night was followed by ordinary nights.
- **Which nights count:** a night that ended less than 3 hours ago isn't read yet (a ring that syncs in the middle of
  the night would give half a night). "Last night" must have ended within the last 24 hours, and "the last 3 nights"
  lie within 4 days of it, so after days without the ring, old nights don't steer tonight. A fever-like night is left
  to the [sick plan](#sick-plan), and [nights away](#nights-away) aren't used if you set that up.
- **No stacking:** changes the same way on one step (a [goal](#goals)'s lean included) don't add up; the largest applies. One rough night, such as an
  illness, often trips several rules at once (raised skin temperature, low HRV, little deep sleep), and on about 10% of
  nights the old sum reached 4–6 °F. Now no night moves more than 3 °F from your normal program.

**Limits on every plan:**
- No night step moves more than 6 °F (3.5 °C) from your normal program, or past the device's limits or your own (with
  the rules above, 3 °F in practice).
- Your limits stop the changes, never your own settings: a step you set outside them yourself runs as you set it.
- The fan stays within your night range (a speed you set outside it yourself stays).
- A phase you keep turning back by hand isn't pushed that way again ([It learns from you](#it-learns-from-you)).
- The warm-up and wake steps never change (only the [sick plan](#sick-plan) touches them).

Temperatures follow Home Assistant's unit system.

These are the studies the rules were built on. Each night's reasons draw on a wider, growing set:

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
evidence and newer papers a little ahead), up to six in all. They stand with that change's reason, behind **Why**. Studies
shown in the last 30 days step back so others get their turn. The searches send PubMed only fixed search terms, nothing about you, within NCBI's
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
your language code and translate the values. Anything not translated falls back to English. The AI's line is written in
Home Assistant's language already.

## Roadmap

- Native Eight Sleep adapter (heating levels, per side) without a climate wrapper
- More sleep sources (Withings, Whoop, Fitbit), and a mode that needs no sleep tracker

## Licence

MIT
