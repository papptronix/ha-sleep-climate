<img src="custom_components/sleep_climate/brand/icon@2x.png" alt="" width="96" align="right">

# Sleep Climate

A Home Assistant integration that runs your bed heater or cooler through a night program and adjusts it every night
from your Oura ring.

You set a normal program once: a warm-up, an ease-down while you fall asleep, the deep-sleep hours, the late night,
a warm-up before waking and a short wake burst. Each evening Sleep Climate compares your recent Oura nights with your
own baseline (the last 60 nights) and makes a few small, capped changes. Each change comes from a published study on
temperature and sleep. The program always ends at your wake-up time, which can also come from your Oura history.

## Supported devices

| Device | How | Notes |
|---|---|---|
| **BedJet** (via [ha-bedjet](https://github.com/natekspencer/ha-bedjet)) | built-in adapter | Fan speed per step; keeps the BedJet's own run timer ahead of the program |
| **Sleepme Dock Pro / ChiliPad** | any `climate` entity | Use the "Cooling pad" starting program |
| **Eight Sleep** (via a climate wrapper such as [ha-eight-sleep-climate](https://github.com/amosyuen/ha-eight-sleep-climate)) | any `climate` entity | |
| Anything else with a `climate` entity | generic adapter | Sets the HVAC mode and target temperature, plus fan speed if its fan modes are percentages |

New adapters are small: see [Adding a device](#adding-a-device).

## Install

1. In HACS, add this repository as a custom repository (category **Integration**) and install **Sleep Climate**.
   Then restart Home Assistant.
2. Create an Oura application at [developer.ouraring.com](https://developer.ouraring.com/applications). Set its
   redirect URI to `https://my.home-assistant.io/redirect/oauth`. An app you already made for another Oura
   integration works too.
3. In Home Assistant, go to **Settings → Devices & services → Add integration → Sleep Climate**. Enter the app's
   client ID and secret, then sign in to Oura.
4. Pick whose side of the bed it is, the bed's `climate` entity, a starting program, and how mornings end.
5. Enter your **normal program**: what you run on an ordinary night, without any changes. On a BedJet that is the
   biorhythm you usually use; copy its steps from the BedJet app. Each phase has a temperature, a fan speed (beds with a
   fan) and a length. The late night has no length: it runs until the program has to wake you.

Each Oura account is one sleeper. For two people, add the integration twice, each with their own Oura sign-in and
their own side of the bed.

## Using it

Turn on **Night program** at bedtime: from the card, a dashboard tile, an automation (for example when the bedroom TV
turns off), or a voice assistant.

### The card

Add the **Sleep Climate** card to a dashboard (it is loaded for you; no resource to add):

```yaml
type: custom:sleep-climate-card
entity: switch.sleep_climate_alex_night_program
controls: true   # optional: hide the bed's controls with false
```

- **Chart:** tonight's temperatures (solid) against your normal program (dashed). Warmer or cooler steps are shaded and
  labelled with the difference. Before you start, it shows the program you'd get if you started now.
- **Why:** one line per change, with links to the studies behind it. **Steps** lists every phase with its time,
  temperature and fan.
- **Controls:** work with any bed: temperature − / +, fan − / + (or the bed's own fan modes), its modes and presets
  (a BedJet shows Turbo, not its saved biorhythms), and Off. During a program a change holds for the step running
  now, and the card says when the program takes over again. **Back to plan** sets the step as planned. Turning the bed
  off ends the program.
- The ⚙︎ button opens the settings (admins).

### Settings

**Settings → Devices & services → Sleep Climate → Configure:**
- **Normal program:** your unmodified program, phase by phase.
- **Mornings:** how weekdays and weekends end (below).
- **Limits:** the night length without a wake-up time, the coolest and warmest night temperatures, and the fan range.

Changes apply from the next start; a program that is running carries on.

**Entities** (per sleeper):

| Entity | |
|---|---|
| `switch.…_night_program` | On while tonight's program runs. Off ends it and switches the bed off. |
| `sensor.…_tonight_s_plan` | Tonight's plan in a few words. Its attributes hold the steps, the changes with reasons and references, and the data behind them. |
| `sensor.…_phase` | The step running now. Its attributes hold tonight's timed schedule next to the normal one. |
| `sensor.…_program_ends` | When tonight's program ends. |

**Services** (target: the Night program switch)
- **`sleep_climate.adjust`:** change the bed now: `temperature`, `fan` (%), `fan_mode`, `hvac_mode` or `preset_mode`.
  During a program it holds for the step running now; `hvac_mode: "off"` ends the program.
- **`sleep_climate.back_to_plan`:** the step running now, as planned.

**Events**
- **`sleep_climate_started`:** the summary, tonight's schedule, the normal schedule and the changes. Use it to build a
  notification or a chart.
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
start.

## What changes, and why

| When your Oura data shows | Tonight | Based on |
|---|---|---|
| Slow to fall asleep lately | ease-down 15–30 min longer | Kräuchi 1999; Raymann 2008; Haghayegh 2019 |
| Awake in the second half of the night, or up an hour early | late night +2–3 °F, less air | Haskell 1981; Okamoto-Mizuno 2012 |
| Less deep sleep than usual | deep-sleep hours −2 °F, more air | Haskell 1981; Okamoto-Mizuno 2012; Tsuzuki 2008 |
| Skin temperature well above baseline | every night step −2–3 °F, more air | Tsuzuki 2008 |
| Skin temperature well below baseline | night +1 °F, less air | Tsuzuki 2008 |
| Low HRV balance or resting heart rate score | deep-sleep hours −1 °F | Okamoto-Mizuno 2012 |
| When your deep sleep usually happens | deep-sleep hours end where 75% of your deep sleep is done (2–4 h) | Haskell 1981 |

**Limits on every plan:**
- No night step moves more than 6 °F (3.5 °C) from your normal program, or past the device's limits or your own.
- The fan stays within your night range.
- The warm-up and wake steps never change.

Temperatures follow Home Assistant's unit system.

Each change carries its references as PubMed links in the plan's attributes. This is a comfort tool, not medical advice.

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

## Roadmap

- Native Eight Sleep adapter (heating levels, per side) without a climate wrapper
- More sleep sources (Withings, Whoop, Fitbit), and a mode that needs no sleep tracker
- A pop-up when the program starts, on the phone that started it
- An optional AI-written one-line summary of tonight's changes, through Home Assistant's AI task

## Licence

MIT
