// Sleep Climate card: tonight's program against the sleeper's normal one (a line chart, with what changed and why),
// and controls for the bed that work with any climate device: temperature, fan, mode, back to plan, off.
//
//   type: custom:sleep-climate-card
//   entity: switch.sleep_climate_alex_night_program
//   controls: true        # optional, default true
//   chart: true           # optional: false shows just the status and the controls
//   name: Alex's bed      # optional
//
// The usual way to use it is a button: a tile (or button card) for the Night program switch with tap_action toggle and
// hold_action none. A tap starts tonight's program and the pop-up shows tonight's program on that phone; pressing and
// holding the button opens the bed's controls in a sheet. The card below is optional. A card can also open them with
// tap_action: {action: fire-dom-event, sleep_climate_controls: switch.…}.
//
// The integration loads this file on every dashboard; there is no resource to add.

const VERSION = "0.9.0";
const SVGNS = "http://www.w3.org/2000/svg";
const PUBMED = /^https:\/\/pubmed\.ncbi\.nlm\.nih\.gov\/\d+\/$/;
const PREVIEW_REFRESH = 5 * 60e3;
const SEND_DELAY = 700;
const HOLD_LOCAL = 4000;

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
// A big number; a % small and raised like a ° (redrawn only on change).
const withUnit = (el, text) => {
  if (el.dataset.v === text) return;
  const was = el.dataset.v;
  el.dataset.v = text;
  if (was !== undefined && el.matches(".big, .med")) {   // (owner 2026-12-08: subtle motion, as Best Nest)
    const a = parseFloat(was), b = parseFloat(text);
    el.classList.remove("roll-up", "roll-down");
    void el.offsetWidth;
    if (!Number.isNaN(a) && !Number.isNaN(b) && a !== b) el.classList.add(b > a ? "roll-up" : "roll-down");
  }
  const m = /^(.*?\d)(%)$/.exec(text);   // the % only: a ° is already small and raised
  el.innerHTML = m ? `${esc(m[1])}<span class="u">${esc(m[2])}</span>` : esc(text);
};
const ms = (x) => new Date(x).getTime();
const pctOf = (m) => { const r = /^\s*(\d{1,3})\s*%\s*$/.exec(String(m ?? "")); return r ? Number(r[1]) : null; };
const num = (v) => (v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? null : Number(v));
const round = (v, step) => Math.round(v / step) * step;
const fmtTemp = (v, step) => (v === null ? "—" : `${step < 1 ? v.toFixed(1).replace(/\.0$/, "") : Math.round(v)}°`);

function niceStep(range) {
  for (const s of [1, 2, 5, 10, 20]) if (range / s <= 5) return s;
  return 50;
}

// ---------- chart ----------
function steps(list) {
  return (list || []).map((s) => ({ ...s, start: ms(s.start), end: ms(s.end), temp: Number(s.temp) })).filter((s) => s.end > s.start);
}

function chartSvg(run, { width = 360, height = 150, lang, now = true } = {}) {
  const tonight = steps(run.schedule), normal = steps(run.normal_schedule);
  const all = [...tonight, ...normal];
  if (!all.length) return "";
  const pad = { l: 32, r: 8, t: 16, b: 20 };
  const x0 = Math.min(...all.map((s) => s.start)), x1 = Math.max(...all.map((s) => s.end));
  const temps = all.map((s) => s.temp);
  const y0 = Math.min(...temps) - 2, y1 = Math.max(...temps) + 2;
  const X = (t) => pad.l + ((t - x0) / (x1 - x0 || 1)) * (width - pad.l - pad.r);
  const Y = (v) => pad.t + (1 - (v - y0) / (y1 - y0 || 1)) * (height - pad.t - pad.b);
  const path = (list) => list.map((s, i) =>
    `${i ? "L" : "M"}${X(s.start).toFixed(1)},${Y(s.temp).toFixed(1)} L${X(s.end).toFixed(1)},${Y(s.temp).toFixed(1)}`).join(" ");
  const label = run.plan_used ? t("chart_label_vs") : t("chart_label");
  let svg = `<svg xmlns="${SVGNS}" viewBox="0 0 ${width} ${height}" width="100%" role="img" aria-label="${esc(label)}">`;
  const gs = niceStep(y1 - y0);
  for (let v = Math.ceil(y0 / gs) * gs; v <= y1; v += gs) {
    svg += `<line x1="${pad.l}" x2="${width - pad.r}" y1="${Y(v)}" y2="${Y(v)}" class="grid"/>`;
    svg += `<text x="${pad.l - 4}" y="${Y(v) + 3}" class="ax" text-anchor="end">${v}°</text>`;
  }
  const hours = (x1 - x0) / 3600e3, every = hours > 9 ? 3 : hours > 5 ? 2 : 1;
  const h0 = new Date(x0); h0.setMinutes(0, 0, 0);
  for (let t = h0.getTime() + 3600e3; t < x1; t += 3600e3) {
    if (houseHour(t) % every) continue;
    const txt = clock(t, lang, { hour: "numeric" }).replace(/\s?([AP])M$/i, (_, a) => a.toLowerCase());
    svg += `<text x="${X(t)}" y="${height - 5}" class="ax" text-anchor="middle">${esc(txt)}</text>`;
  }
  // Each step that differs from normal: shaded between the two temperatures, with the difference.
  tonight.forEach((s) => {
    const n = num(s.normal_temp);
    if (n === null || n === s.temp) return;
    const top = Y(Math.max(s.temp, n)), bot = Y(Math.min(s.temp, n));
    svg += `<rect x="${X(s.start).toFixed(1)}" y="${top.toFixed(1)}" width="${(X(s.end) - X(s.start)).toFixed(1)}" height="${(bot - top).toFixed(1)}" class="${s.temp > n ? "sh-warm" : "sh-cool"}"/>`;
  });
  if (run.plan_used) svg += `<path d="${path(normal)}" class="normal"/>`;
  svg += `<path d="${path(tonight)}" class="tonight"/>`;
  tonight.forEach((s) => {
    const n = num(s.normal_temp);
    if (n === null || n === s.temp || X(s.end) - X(s.start) < 18) return;
    const d = Math.round((s.temp - n) * 10) / 10, cx = (X(s.start) + X(s.end)) / 2;
    const y = d > 0 ? Y(s.temp) - 5 : Y(s.temp) + 13;
    svg += `<text x="${cx}" y="${y}" class="delta ${d > 0 ? "up" : "down"}" text-anchor="middle">${d > 0 ? "+" : ""}${d}°</text>`;
  });
  const nEnd = normal.length ? normal[normal.length - 1] : null, tEnd = tonight.length ? tonight[tonight.length - 1].end : null;
  if (run.plan_used && nEnd && tEnd && Math.abs(nEnd.end - tEnd) > 5 * 60e3) {
    svg += `<circle cx="${X(nEnd.end)}" cy="${Y(nEnd.temp)}" r="2.5" class="nend"/>`;
    svg += `<text x="${X(nEnd.end)}" y="${Y(nEnd.temp) + 13}" class="ax" text-anchor="middle">${esc(t("normal_off"))}</text>`;
  }
  const tNow = Date.now();
  if (now && tNow > x0 && tNow < x1) svg += `<line x1="${X(tNow)}" x2="${X(tNow)}" y1="${pad.t - 6}" y2="${height - pad.b}" class="nowl"/>`;
  return svg + "</svg>";
}

// Material Design icons (Apache 2.0), drawn as SVG so the sheet's buttons match exactly.
const MDI_MINUS = "M19,13H5V11H19V13Z";
const MDI_PLUS = "M19,13H13V19H11V13H5V11H11V5H13V11H19V13Z";
const MDI_CLOSE = "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z";
const MDI_COG = "M12,15.5A3.5,3.5 0 0,1 8.5,12A3.5,3.5 0 0,1 12,8.5A3.5,3.5 0 0,1 15.5,12A3.5,3.5 0 0,1 12,15.5M19.43,12.97C19.47,12.65 19.5,12.33 19.5,12C19.5,11.67 19.47,11.34 19.43,11L21.54,9.37C21.73,9.22 21.78,8.95 21.66,8.73L19.66,5.27C19.54,5.05 19.27,4.96 19.05,5.05L16.56,6.05C16.04,5.66 15.5,5.32 14.87,5.07L14.5,2.42C14.46,2.18 14.25,2 14,2H10C9.75,2 9.54,2.18 9.5,2.42L9.13,5.07C8.5,5.32 7.96,5.66 7.44,6.05L4.95,5.05C4.73,4.96 4.46,5.05 4.34,5.27L2.34,8.73C2.21,8.95 2.27,9.22 2.46,9.37L4.57,11C4.53,11.34 4.5,11.67 4.5,12C4.5,12.33 4.53,12.65 4.57,12.97L2.46,14.63C2.27,14.78 2.21,15.05 2.34,15.27L4.34,18.73C4.46,18.95 4.73,19.03 4.95,18.95L7.44,17.94C7.96,18.34 8.5,18.68 9.13,18.93L9.5,21.58C9.54,21.82 9.75,22 10,22H14C14.25,22 14.46,21.82 14.5,21.58L14.87,18.93C15.5,18.67 16.04,18.34 16.56,17.94L19.05,18.95C19.27,19.03 19.54,18.95 19.66,18.73L21.66,15.27C21.78,15.05 21.73,14.78 21.54,14.63L19.43,12.97Z";
// The integration's page in Home Assistant's settings (Configure opens the settings dialog).
function openSettings() {
  history.pushState(null, "", "/config/integrations/integration/sleep_climate");
  window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
}
const icon = (d, size = 24) => `<svg viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true"><path fill="currentColor" d="${d}"/></svg>`;

// ---------- words ----------
// Every word the card and the pop-ups show. To add a language, copy the "en" block under its language code (as
// Home Assistant names it: "de", "nl", "fr", "es", "pt-BR", ...) and translate the values; {x} are filled in.
// A missing word falls back to English. (The plan's own lines and labels come from the integration, in English;
// the AI note is written in Home Assistant's language.)
const STRINGS = {
  en: {
    chart_label: "Tonight's temperatures", chart_label_vs: "Tonight's temperatures against the normal program",
    normal_off: "normal off", writing: "Writing tonight's summary…",
    normal_tonight: "Nothing in your nights calls for a change.", normal_no_plan: "No fresh Oura data, so no changes.",
    rec_tonight: "Warm to fall asleep, cooler for deep sleep, warm to wake you.",
    rec_no_plan: "No fresh Oura data, so no changes.", rec_night: "The recommended night",
    rec_basis: "The recommended program is built from sleep research.", why: "Why",
    goal_asleep: "Fall asleep faster", goal_deep: "Deeper sleep", goal_awake: "Fewer wake-ups", goal_mornings: "Easier mornings",
    last_asleep: "{n} min to fall asleep", last_deep: "{n} min deep sleep", last_awake: "{n} min awake",
    last_mornings: "{n} of 14 mornings from light sleep",
    lately_asleep: "{n} min to fall asleep lately", lately_deep: "{n} min deep sleep lately", lately_awake: "{n} min awake lately",
    lately_mornings: "{n} of 14 mornings from light sleep",
    usual_asleep: "Usually {n} min to fall asleep", usual_deep: "Usually {n} min deep sleep", usual_awake: "Usually {n} min awake",
    usual_mornings: "Usually {n} of 14 mornings from light sleep",
    goal_usually: "usually {n}", goal_was: "was {n}",
    away_one: "Left out: 1 night away from home.", away_more: "Left out: {n} nights away from home.",
    cfg_entity: "Night program", cfg_name: "Name", cfg_controls: "Show the bed's controls",
    cfg_missing: "Pick a Sleep Climate night program switch (entity)",
    settings: "Settings", close: "Close", cooler: "Cooler", warmer: "Warmer", less_fan: "Less fan", more_fan: "More fan",
    loading: "Loading…", tonight: "Tonight", if_started_now: "If started now", normal: "Normal",
    tonights_steps: "Tonight's steps", start: "Start tonight's program", end: "End tonight's program",
    status_running: "{step} stage · until {time}", status_held: "Holding · until {time}", status_starting: "Starting · until {time}",
    status_preview: "{summary} · would run until {time}",
    heating: "Heating", cooling: "Cooling", heat_cool_state: "Heating and cooling", auto_state: "Auto", drying: "Drying",
    fan_only_state: "Fan only", off_state: "Off", now: "Now {temp}", unreachable: "Can't be reached",
    temperature: "Temperature", below_plan: "▼ {d} below plan", above_plan: "▲ {d} above plan", fan: "Fan",
    fan_plan: "Fan · plan {fan}%", mode_heat: "Heat", mode_cool: "Cool", mode_heat_cool: "Heat/Cool", mode_auto: "Auto",
    mode_dry: "Dry", mode_fan_only: "Fan", no_program: "No program running: these work like a normal remote.",
    starting: "Starting the program…",
    hold_next: "Your change holds until {time}.", hold_end: "Your change holds until the program ends at {time}.",
    line_next: "Next: {step} at {time} · {what}", line_end: "The program ends at {time}",
    line_pick: "{step} · {from}–{to} · {what}", line_held: "Held as it is until {time}", line_fan: "fan {fan}%",
    back_to_plan: "Back to plan", turn_off: "Turn off", hold: "Hold", holding: "Holding",
    started: "{name}: night program started", until: "Until {time}", ok: "OK", bed_controls: "Bed controls",
    phase_warmup: "Warm-up", phase_ease: "Ease down", phase_early: "Deep-sleep hours", phase_late: "Late night",
    phase_prewake: "Before waking", phase_wake: "Wake",
    card_description: "Tonight's night program against your normal one, with the reasons, and the bed's controls.",
    ai_badge_label: "Designed by AI from your recent nights", ai_tonight: "AI's night", ai_if_started_now: "AI's night if started now",
    ai_fallback: "No AI night: {reason}.",
    your_biorhythm: "Your biorhythm", recommended: "Recommended", usual_night: "Your usual night",
    pop_sub: "Wakes you at {start} · off at {time}", pop_sub_off: "Off at {time}",
    mode_ai: "AI biorhythm", mode_mine: "Your biorhythm", mode_recommended: "Recommended",
    runs_for: "Runs for", len_min: "{n} min", len_h: "{n} h", len_wake: "Until {time}", left_hm: "{h} h {m} min",
    turns_off: "Turns off at {time} · {left} left", own_timer: "Turns off in {left} (the bed's own timer)",
    runs_next: "Runs for {len} once you pick a mode.", runs_next_wake: "Runs until {time} once you pick a mode.",
    mode_sick: "Sick plan", sick_night: "Sick night", sick_head: "{d}° cooler tonight",
    sick_by_ring: "On because your ring showed a fever-like night",
    sick_is_on: "Sick plan is on", sick_is_off: "Your regular plan is on", sick_why: "Your ring showed a fever-like night",
    sick_regular: "Use my regular plan", sick_back: "Use the sick plan",
  },
};
let LANG = "en";
// Times are shown in the house's time zone (where the bed is), not the phone's: away from home a phone an hour ahead
// showed "Until 7:45 AM" for a 6:45 AM wake-up (owner 12-01).
let HOUSE_TZ;
const setLang = (h) => {
  LANG = (h && (h.locale?.language || h.language)) || navigator.language || "en";
  if (h && h.config && h.config.time_zone) HOUSE_TZ = h.config.time_zone;
};
const clock = (t, lang, opts = { hour: "numeric", minute: "2-digit" }) => {
  try { return new Date(t).toLocaleTimeString(lang, { ...opts, timeZone: HOUSE_TZ }); } catch (e) { return new Date(t).toLocaleTimeString(lang, opts); }
};
const houseHour = (t) => {
  try { return Number(new Intl.DateTimeFormat("en-US", { hour: "numeric", hourCycle: "h23", timeZone: HOUSE_TZ }).format(new Date(t))); } catch (e) { return new Date(t).getHours(); }
};
function t(key, vars = {}) {
  const pick = (l) => STRINGS[l] && STRINGS[l][key];
  const text = pick(LANG) ?? pick(String(LANG).split("-")[0]) ?? STRINGS.en[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, k) => (vars[k] ?? ""));
}
// Runs for: the lengths offered (minutes, or the next wake-up), and how they read.
const LENGTHS = ["30", "60", "120", "wake"];
function lenName(x, wake = "") {
  if (x === "wake") return t("len_wake", { time: wake });
  const n = Number(x);
  return n % 60 ? t("len_min", { n }) : t("len_h", { n: n / 60 });
}
function leftName(min) {
  if (min < 60) return t("len_min", { n: min });
  const h = Math.floor(min / 60), m = min % 60;
  return m ? t("left_hm", { h, m: String(m).padStart(2, "0") }) : t("len_h", { n: h });
}
// A step's name in the viewer's language (the integration sends English labels).
const phaseName = (s) => (STRINGS[LANG]?.[`phase_${s.key}`] || STRINGS[String(LANG).split("-")[0]]?.[`phase_${s.key}`] || s.label);

const NOTE_WAIT = 40e3;  // the AI note is waited for this long after a start

// The AI program option: a night designed by the AI gets this badge (card title and pop-up).
const SPARK = '<svg viewBox="0 0 24 24" width="11" height="11" aria-hidden="true"><path fill="currentColor" d="M12 1.5l2.6 7.9 7.9 2.6-7.9 2.6L12 22.5l-2.6-7.9L1.5 12l7.9-2.6z"/></svg>';
// The mode pill on the titles: which program tonight is; gold only for the AI biorhythm.
// A sick night (the sick plan runs instead of the usual plan or the AI's night) says so, and why it is on.
const modePill = (run) => (run.sick
  ? `<span class="mode sick" title="${esc(t("sick_by_ring"))}">${esc(t("mode_sick"))}</span>`
  : run.ai
  ? `<span class="mode aib" role="img" title="${t("ai_badge_label")}" aria-label="${t("ai_badge_label")}">${SPARK}<b>${t("mode_ai")}</b></span>`
  : `<span class="mode">${esc(run.program_source === "recommended" ? t("mode_recommended") : t("mode_mine"))}</span>`);
const sickChange = (run) => (run.changes || []).find((c) => c.key === "sick") || null;

const refLink = (r, text) => `<a href="${r.u}" target="_blank" rel="noopener">${text}</a>`;

// The pop-up's title: what tonight is (the AI's or the plan's own words), not just "started".
function headline(run) {
  if (run.sick) {   // the pill says "Sick plan": the title says what that does tonight
    const c = sickChange(run), d = c ? -Number(c.temp) : 0;
    return d > 0 ? t("sick_head", { d: Math.round(d * 10) / 10 }) : t("sick_night");
  }
  let s = String(run.summary || "").replace(/^AI:\s*/, "").replace(/ · .*$/, "").trim();
  if (!s || (!run.ai && (!run.plan_used || /^normal/i.test(s)))) return t(run.program_source === "recommended" ? "rec_night" : "usual_night");
  if (s.length > 22 && s.includes(",")) s = s.split(",")[0].trim();  // short, so the mode pill fits beside it
  return s.charAt(0).toUpperCase() + s.slice(1);
}
// The pop-up's subtitle: when it wakes you (the wake step's warm burst) and when the bed goes off. A sick night has
// no burst: it only says when the bed goes off.
function wakeText(run, lang) {
  const wake = (run.schedule || []).find((s) => s.key === "wake");
  const off = clock(run.end, lang);
  if (!wake || run.sick || ["day", "lie_in"].includes(run.kind)) return t("pop_sub_off", { time: off });
  return t("pop_sub", { start: clock(wake.start, lang), time: off });
}
// The dashed line: the sleeper's own program, unchanged ("Normal"); in AI mode, which one it is.
const normalName = (run) => (run.program_source === "recommended" ? t("recommended") : t("your_biorhythm"));

// Why tonight is as it is, in one line: the AI's own, else the plan's (the reasons had "way too many
// words"). A night the AI should have designed but didn't says that instead; its reasons are still there when asked for.
const MARKS = /\s?\[\d+(?:\s*,\s*\d+)*\]/g;   // (study numbers in a note written by an earlier version)
function leadText(run, pending) {
  if (run.ai_mode && !run.ai && run.ai_fallback) return t("ai_fallback", { reason: run.ai_fallback });
  if (run.note) return run.note.replace(MARKS, "");
  if (pending) return null;
  return run.why || t(`${run.program_source === "recommended" ? "rec" : "normal"}_${run.plan_used ? "tonight" : "no_plan"}`);
}
function leadHtml(run, pending) {
  const text = leadText(run, pending);
  return text === null ? `<p class="lead wait">${esc(t("writing"))}</p>` : `<p class="lead">${esc(text)}</p>`;
}

// The sleeper's goal and how it is going: lately against before once there are two weeks of it, else last night
// against the usual.
const TARGET = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/></g><circle cx="12" cy="12" r="1.6" fill="currentColor"/></svg>';
const GOALS = ["asleep", "deep", "awake", "mornings"];
function goalHtml(run) {
  const g = run.goal;
  if (!g || !GOALS.includes(g.goal)) return "";
  const usual = num(g.usual), lately = num(g.lately), last = num(g.last);
  const line = lately !== null
    ? [t(`lately_${g.goal}`, { n: lately }), usual !== null && t("goal_was", { n: usual })]
    : last !== null ? [t(`last_${g.goal}`, { n: last }), usual !== null && t("goal_usually", { n: usual })]
      : usual !== null ? [t(`usual_${g.goal}`, { n: usual })] : [];
  return `<div class="goal">${TARGET}<div><b>${esc(t(`goal_${g.goal}`))}</b>${line.length
    ? `<span>${esc(line.filter(Boolean).join(" · "))}</span>` : ""}</div></div>`;
}

// Behind "Why": each reason with its studies, the nights that were left out, then tonight's steps. Nothing is said about
// what stays as it was.
function whyHtml(run, unit, lang, current) {
  const rf = (refs) => (refs || []).filter((r) => r && PUBMED.test(r.u)).map((r) => ` ${refLink(r, `<span class="rf">${esc(r.t)}</span>`)}`).join("");
  const list = (run.changes || []).map((c) => `<li>${esc(c.why || c.short)}${rf(c.refs)}</li>`);
  if ((run.basis || []).length) list.push(`<li>${esc(t("rec_basis"))}${rf(run.basis)}</li>`);
  const away = num(run.away && run.away.nights);
  if (away) list.push(`<li class="away">${esc(t(away === 1 ? "away_one" : "away_more", { n: away }))}</li>`);
  const rows = stepsHtml(run, unit, lang, current);
  return `<details class="more"><summary>${esc(t(list.length ? "why" : "tonights_steps"))}</summary>
    ${list.length ? `<ul class="ch">${list.join("")}</ul><div class="cap2">${esc(t("tonights_steps"))}</div>` : ""}<table>${rows}</table></details>`;
}

// The words under the chart, the same in the pop-up, the card and the bed's controls.
const wordsHtml = (d, lang, current = -1) =>
  leadHtml(d.run, notePending(d)) + goalHtml(d.run) + whyHtml(d.run, d.unit, lang, current);
// Written only when they changed, and "Why" stays open if it was.
function putWords(el, html) {
  if (el.__words === html) return;
  const open = !!el.querySelector("details.more[open]");
  el.__words = html;
  el.innerHTML = html;
  if (open) el.querySelector("details.more").open = true;
}

// Tonight's steps: label, start, temperature and fan, with the difference from normal.
function stepsHtml(run, unit, lang, current = -1) {
  const unitStep = unit === "°C" ? 0.5 : 1;
  const time = (t) => clock(t, lang);
  return (run.schedule || []).map((s, i) => {
    const nt = num(s.normal_temp), dt = nt !== null && nt !== Number(s.temp) ? Number(s.temp) - nt : 0;
    const nf = num(s.normal_fan), df = nf !== null && s.fan !== null && nf !== Number(s.fan) ? Number(s.fan) - nf : 0;
    return `<tr><td class="${current === i ? "on" : ""}">${esc(phaseName(s))}</td><td>${esc(time(s.start))}</td>
      <td class="r">${fmtTemp(Number(s.temp), unitStep)}${dt ? `<span class="dlt">${dt > 0 ? "+" : ""}${Math.round(dt * 10) / 10}</span>` : ""}</td>
      <td class="r">${s.fan === null || s.fan === undefined ? "" : `${s.fan}%${df ? `<span class="dlt">${df > 0 ? "+" : ""}${df}</span>` : ""}`}</td></tr>`;
  }).join("");
}

const notePending = (d) => !!(d && d.running && d.run.note_pending && Date.now() - ms(d.run.started) < NOTE_WAIT);

const STYLE = `
  :host { display: block; }
  .hc { display: block; padding: 16px; box-sizing: border-box; }
  .top { display: flex; align-items: flex-start; gap: 12px; }
  .top .t { flex: 1; min-width: 0; }
  h2 { margin: 0; font-size: 18px; font-weight: 500; line-height: 1.3; }
  .sub { color: var(--secondary-text-color); font-size: 13px; margin-top: 2px; line-height: 1.35; }
  .gear { border: 0; background: none; color: var(--secondary-text-color); cursor: pointer; padding: 4px; border-radius: 50%;
          line-height: 0; }
  .go { display: block; width: 100%; margin: 12px 0 4px; padding: 11px; border: 0; border-radius: 12px; font: inherit;
        font-size: 15px; font-weight: 600; cursor: pointer; background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .go.stop { background: color-mix(in srgb, var(--primary-text-color) 9%, transparent); color: var(--primary-text-color); }
  .go:disabled { opacity: .5; cursor: default; }
  .go[hidden] { display: none; }
  .key { display: flex; gap: 14px; font-size: 12px; color: var(--secondary-text-color); margin: 10px 0 2px; flex-wrap: wrap; }
  .key i { display: inline-block; width: 18px; height: 0; vertical-align: middle; margin-right: 5px; }
  .key .k1 { border-top: 2.5px solid var(--state-climate-heat-color, #ff8100); }
  .key .k2 { border-top: 1.5px dashed var(--secondary-text-color); }
  .key .k3 { width: 12px; height: 10px; border-radius: 2px; background: var(--state-climate-heat-color, #ff8100); opacity: .3; }
  .key .k4 { width: 12px; height: 10px; border-radius: 2px; background: var(--state-climate-cool-color, #2b9af9); opacity: .35; }
  svg { display: block; overflow: visible; }
  .grid { stroke: var(--divider-color); stroke-width: 1; }
  .ax { fill: var(--secondary-text-color); font-size: 10px; font-family: inherit; }
  .normal { fill: none; stroke: var(--secondary-text-color); stroke-width: 1.5; stroke-dasharray: 4 3; opacity: .8; }
  .tonight { fill: none; stroke: var(--state-climate-heat-color, #ff8100); stroke-width: 2.5; stroke-linejoin: round; }
  .delta { font-size: 11px; font-weight: 600; font-family: inherit; }
  .delta.up { fill: var(--state-climate-heat-color, #ff8100); }
  .delta.down { fill: var(--state-climate-cool-color, #2b9af9); }
  .sh-warm { fill: var(--state-climate-heat-color, #ff8100); opacity: .16; }
  .sh-cool { fill: var(--state-climate-cool-color, #2b9af9); opacity: .2; }
  .nend { fill: var(--secondary-text-color); }
  .nowl { stroke: var(--primary-color); stroke-width: 1.5; }
  .lead { font-size: 15px; line-height: 1.45; margin: 12px 0 0; text-wrap: pretty; }
  .goal { display: flex; align-items: flex-start; gap: 10px; margin: 12px 0 0; }
  .goal svg { flex: none; margin-top: 1px; color: color-mix(in srgb, #c99a2e 80%, var(--primary-text-color)); }
  .goal b { display: block; font-size: 14px; font-weight: 600; line-height: 20px; }
  .goal span { display: block; font-size: 13px; line-height: 18px; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
  /* The AI badge: polished gold with a slow sweep of light (still with reduced motion). */
  .aib { position: relative; overflow: hidden; display: inline-flex; align-items: center; gap: 3px; margin-left: 8px;
         padding: 2px 8px 2px 6px; border-radius: 999px; vertical-align: 2px; color: #3b2a05; font-size: 11px;
         letter-spacing: .08em; line-height: 16px; white-space: nowrap;
         background: linear-gradient(115deg, #8a6514 0%, #c9a227 22%, #f7e08a 45%, #fff6c8 50%, #e8c454 58%, #b8891c 80%, #8a6514 100%);
         background-size: 220% 100%; border: 1px solid rgba(138, 101, 20, .55);
         box-shadow: 0 0 8px rgba(212, 175, 55, .45), inset 0 1px 0 rgba(255, 255, 255, .6);
         animation: sc-ai-flow 4s ease-in-out infinite alternate, sc-ai-glow 2.6s ease-in-out infinite; }
  .aib b { font-weight: 800; }
  .mode:not(.aib) { display: inline-flex; align-items: center; margin-left: 8px; padding: 2px 9px; border-radius: 999px;
                    vertical-align: 2px; font-size: 11px; line-height: 16px; letter-spacing: .02em; white-space: nowrap;
                    color: var(--secondary-text-color); border: 1px solid var(--divider-color); background: rgba(127,127,127,.08); }
  /* A sick night: the same quiet pill, in the cool colour (the night runs cooler) */
  .mode.sick { color: var(--primary-text-color);
               border-color: color-mix(in srgb, var(--state-climate-cool-color, #2b9af9) 50%, transparent);
               background: color-mix(in srgb, var(--state-climate-cool-color, #2b9af9) 14%, transparent); }
  .aib svg { animation: sc-ai-spin 6s linear infinite; }
  .aib::after { content: ""; position: absolute; inset: 0; transform: translateX(-130%);
                background: linear-gradient(100deg, transparent 35%, rgba(255, 255, 255, .85) 50%, transparent 65%);
                animation: sc-ai-shine 3.2s ease-in-out infinite; }
  @keyframes sc-ai-flow { to { background-position: 100% 0; } }
  @keyframes sc-ai-glow { 50% { box-shadow: 0 0 14px rgba(212, 175, 55, .75), inset 0 1px 0 rgba(255, 255, 255, .6); } }
  @keyframes sc-ai-shine { 60%, 100% { transform: translateX(130%); } }
  @keyframes sc-ai-spin { to { transform: rotate(360deg); } }
  @media (prefers-reduced-motion: reduce) { .aib, .aib::after, .aib svg { animation: none; } .aib::after { display: none; } }
  .lead.wait { color: var(--secondary-text-color); animation: sc-pulse 1.4s ease-in-out infinite; }
  @keyframes sc-pulse { 50% { opacity: .45; } }
  /* "Why ›": everything else there is to say, a tap away. The caret turns over when it is open. */
  details { margin-top: 6px; font-size: 13px; }
  summary { display: inline-flex; align-items: center; gap: 6px; padding: 8px 12px 8px 0; cursor: pointer; list-style: none;
            color: var(--secondary-text-color); -webkit-tap-highlight-color: transparent; }
  summary::-webkit-details-marker { display: none; }
  summary::after { content: ""; width: 6px; height: 6px; margin-top: -1px; border: solid currentColor; border-width: 1.5px 1.5px 0 0;
                   transform: rotate(45deg); transition: transform .2s; }
  details[open] > summary::after { transform: rotate(135deg); margin-top: -4px; }
  @media (prefers-reduced-motion: reduce) { summary::after { transition: none; } }
  ul.ch { margin: 2px 0 0; padding: 0; list-style: none; line-height: 1.45; }
  ul.ch li { margin-bottom: 8px; }
  .rf { font-size: 11px; }
  ul.ch a { color: var(--secondary-text-color); white-space: nowrap; }
  .cap2 { margin: 12px 0 0; color: var(--secondary-text-color); font-size: 12px; }
  table { width: 100%; border-collapse: collapse; margin-top: 4px; font-variant-numeric: tabular-nums; }
  td { padding: 4px 0; border-bottom: 1px solid var(--divider-color); }
  td.r { text-align: right; }
  td.on { font-weight: 600; }
  .dlt { color: var(--secondary-text-color); font-size: 11px; margin-left: 3px; }
  .ctl-wrap { margin-top: 14px; border-top: 1px solid var(--divider-color); padding-top: 10px; }
  .ctl-wrap[hidden], .chartpart[hidden] { display: none; }
  .ctl-wrap, .ctl-wrap * { -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; }
  .ctl-wrap button { touch-action: manipulation; -webkit-tap-highlight-color: transparent; font: inherit; }
  .state { font-size: 13px; color: var(--secondary-text-color); margin-bottom: 4px; }
  .ctl { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 6px 0; }
  .ctl[hidden] { display: none; }
  .pm { width: 52px; height: 52px; flex: none; border-radius: 50%; border: 0; padding: 0; line-height: 0; cursor: pointer;
        display: flex; align-items: center; justify-content: center;
        background: color-mix(in srgb, var(--primary-text-color) 9%, transparent); color: var(--primary-text-color); }
  .pm:active { transform: scale(.94); }
  .pm:disabled { opacity: .3; cursor: default; }
  .mid { text-align: center; flex: 1; min-width: 0; }
  /* temperature and fan: one size, met in the middle (owner 2026-12-06; were 34 and 22 px) */
  /* the % small and raised like a °, so "82°" and "35%" are about the same width and line up when centred */
  .u { font-size: .5em; vertical-align: .85em; margin-left: 1px; font-weight: 600; }
  .big, .med { font-size: 28px; font-weight: 600; font-variant-numeric: tabular-nums; line-height: 1.1; }
  .lbl { font-size: 12px; color: var(--secondary-text-color); margin-top: 2px; white-space: pre-line; }
  /* Nothing in the controls moves when a change brings its extra line (owner 2026-12-08: the sheet grew and shifted
     under the finger and taps hit the wrong button): two lines kept for each label, the note's two lines kept below
     the buttons, Back to plan's place kept during a program. */
  .ctl .lbl { line-height: 1.4; min-height: 1.4em; margin-top: -9px; }
  /* The number is level with − and + (its line as tall as they are), its label hanging below (owner 2026-12-08) */
  .ctl { align-items: flex-start; }
  .ctl .big, .ctl .med { line-height: 52px; height: 52px; }
  .roll-up { animation: sc-roll-up .22s cubic-bezier(.2, .7, .3, 1); }
  .roll-down { animation: sc-roll-down .22s cubic-bezier(.2, .7, .3, 1); }
  @keyframes sc-roll-up { from { transform: translateY(30%); opacity: 0; } }
  @keyframes sc-roll-down { from { transform: translateY(-30%); opacity: 0; } }
  .note { transition: opacity .2s ease, visibility 0s; }
  @media (prefers-reduced-motion: reduce) { .roll-up, .roll-down { animation: none; } .row button.plan, .note { transition: none; } }
  .ctl .u { line-height: 1; }
  .chips { display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }
  .chips[hidden] { display: none; }
  .chips button { flex: 1 1 0; min-width: 64px; height: 38px; border-radius: 12px; border: 0; cursor: pointer; font-size: 14px;
                  font-weight: 600; color: var(--primary-text-color);
                  background: color-mix(in srgb, var(--primary-text-color) 8%, transparent); }
  /* The bed's modes: one quiet segmented pill, a highlight sliding to the mode on, in its colour (owner 2026-12-08) */
  .chips.modes { position: relative; gap: 0; flex-wrap: nowrap; padding: 3px; border-radius: 14px; margin-top: 10px;
                 background: color-mix(in srgb, var(--primary-text-color) 7%, transparent);
                 --mc: var(--state-climate-heat-color, #ff8100); }
  .chips.modes[data-on="cool"], .chips.modes[data-on="dry"], .chips.modes[data-on="fan_only"] { --mc: var(--state-climate-cool-color, #2b9af9); }
  .chips.modes[data-on="heat_cool"], .chips.modes[data-on="auto"] { --mc: var(--state-climate-auto-color, #008000); }
  .chips.modes button { position: relative; z-index: 1; min-width: 0; height: 34px; border-radius: 11px; background: none;
                        color: var(--secondary-text-color); transition: color .2s; }
  .chips.modes button.on { color: var(--mc); }
  .chips.modes .thumb { position: absolute; top: 3px; bottom: 3px; left: 0; width: 0; border-radius: 11px; pointer-events: none;
                        background: color-mix(in srgb, var(--mc) 20%, transparent); }
  .chips.modes .thumb.slide { transition: transform .3s cubic-bezier(.3, .7, .2, 1), width .3s cubic-bezier(.3, .7, .2, 1); }
  .chips.modes .thumb[hidden] { display: none; }
  /* The bed's temperature now, in the title row (was a line of its own over the controls) */
  .top .state { flex: none; margin: 3px 0 0; font-size: 13px; color: var(--secondary-text-color); white-space: nowrap; }
  .top .state[hidden] { display: none; }
  /* Tonight at a glance (owner 2026-12-08, as Best Nest's timeline): a stage per segment, coloured by its temperature
     (cooler blue to warmer orange), the past dimmed, now marked; a change or a hold striped from now for as long as it
     lasts. A tap on a stage says what it does. */
  .tline { margin: 4px 0 6px; }
  .tline[hidden] { display: none; }
  .tline .bar { position: relative; height: 12px; margin: 6px 0 8px; }
  .tline .seg { position: absolute; top: 0; bottom: 0; padding: 0; border: 0; border-radius: 4px; cursor: pointer;
                background: color-mix(in oklch, var(--state-climate-heat-color, #ff8100) var(--w),
                                      var(--state-climate-cool-color, #2b9af9)); }
  .tline .seg::before { content: ""; position: absolute; inset: -10px 0; }  /* a finger-sized target */
  .tline .seg.past { opacity: .35; }
  .tline .seg.pick { box-shadow: 0 0 0 2px var(--primary-text-color); }
  .tline .chg { position: absolute; top: 0; bottom: 0; border-radius: 4px; pointer-events: none;
                background: repeating-linear-gradient(135deg, rgba(255, 255, 255, .5) 0 2px, transparent 2px 6px); }
  .tline .chg[hidden] { display: none; }
  .tline .nowm { position: absolute; top: -4px; bottom: -4px; width: 4px; margin-left: -2px; border-radius: 2px; pointer-events: none;
                 background: var(--primary-text-color); box-shadow: 0 0 0 2px var(--card-background-color, var(--ha-card-background, #1c1c1c)); }
  .tline .cap { font-size: 12px; color: var(--secondary-text-color); line-height: 1.4; min-height: 1.4em;
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .chips.fan button.on, .chips.len button.on { background: color-mix(in srgb, var(--primary-color) 26%, transparent); color: var(--primary-text-color); }
  /* Runs for (owner 2026-12-18): how long the bed runs without a program; the wake-up chip says its time */
  .lenw { margin-top: 12px; }
  .lenw[hidden] { display: none; }
  .lenw .lbl { text-align: left; margin: 0 2px; }
  .chips.len { margin-top: 6px; flex-wrap: nowrap; }
  .chips.len button { min-width: 0; height: 34px; font-size: 13px; }
  .chips.len button.w { flex-grow: 1.8; }
  .chips button:disabled { opacity: .4; cursor: default; }
  .note { font-size: 12px; color: var(--secondary-text-color); margin: 10px 0 0; line-height: 1.4; min-height: 1.4em; }
  .note.quiet { visibility: hidden; opacity: 0; transition: opacity .2s ease, visibility 0s linear .2s; }
  .row button.plan { transition: opacity .2s ease, transform .2s ease, visibility 0s; }
  .row button.plan.away { visibility: hidden; opacity: 0; transform: scale(.96);
                          transition: opacity .2s ease, transform .2s ease, visibility 0s linear .2s; }
  .row { display: flex; gap: 8px; margin-top: 10px; }
  .row button { flex: 1; padding: 10px; border: 0; border-radius: 12px; font-size: 14px; font-weight: 600; cursor: pointer;
                background: color-mix(in srgb, var(--primary-text-color) 9%, transparent); color: var(--primary-text-color); }
  .row button.plan { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .row button.hold { background: color-mix(in srgb, var(--primary-color) 14%, transparent); color: var(--primary-color); }
  .row button.hold.on { box-shadow: inset 0 0 0 2px var(--primary-color); }
  .row button.off { background: color-mix(in srgb, var(--error-color, #db4437) 16%, transparent); color: var(--error-color, #db4437); }
  .row button[hidden] { display: none; }
  .row button:disabled { opacity: .4; cursor: default; }
  /* While the ring says ill: one quiet row under the controls, with the way back to the regular plan */
  .sickrow { display: flex; align-items: center; gap: 12px; margin-top: 10px; padding-top: 10px;
             border-top: 1px solid var(--divider-color); }
  .sickrow[hidden] { display: none; }
  .sickrow .sk { flex: 1; min-width: 0; }
  .sickrow .skn { font-size: 14px; font-weight: 600; }
  .sickrow .sks { font-size: 12px; color: var(--secondary-text-color); line-height: 1.4; }
  .skb { flex: none; min-height: 40px; padding: 8px 12px; border: 0; border-radius: 12px; cursor: pointer; font: inherit;
         font-size: 13px; font-weight: 600; color: var(--primary-text-color);
         background: color-mix(in srgb, var(--primary-text-color) 9%, transparent); }
  .err { color: var(--error-color, #db4437); font-size: 13px; }
`;

// The sleeper's Night program switch: what the card, the pop-up and a tile's hold are about.
const isProgramSwitch = (h, id) => {
  const e = id && h && h.entities && h.entities[id];
  if (!e || e.platform !== "sleep_climate" || !id.startsWith("switch.")) return false;
  return e.translation_key ? e.translation_key === "night_program" : true;
};

class SleepClimateCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._key = null;
    this._fetching = false;
    this._fetchedAt = 0;
    this._local = {};
    this._timers = {};
    this._sentAt = 0;
    this._busy = false;
  }

  static getConfigForm() {
    return {
      schema: [
        { name: "entity", required: true, selector: { entity: { filter: { integration: "sleep_climate", domain: "switch" } } } },
        { name: "name", selector: { text: {} } },
        { name: "controls", selector: { boolean: {} } },
      ],
      computeLabel: (s) => ({ entity: t("cfg_entity"), name: t("cfg_name"), controls: t("cfg_controls") })[s.name],
    };
  }

  static getStubConfig(hass) {
    const id = Object.keys(hass.entities || {}).find((e) => isProgramSwitch(hass, e));
    return { entity: id || "", controls: true };
  }

  setConfig(config) {
    if (!config || !config.entity) throw new Error(t("cfg_missing"));
    const changed = !this._config || this._config.entity !== config.entity;
    this._config = { controls: true, chart: true, ...config };
    if (changed) { this._data = null; this._key = null; }
    this._built = false;
    if (this._hass) { this._build(); this._maybeFetch(); }
  }

  getCardSize() { return this._config?.chart === false ? 5 : this._config?.controls === false ? 5 : 9; }

  set hass(hass) {
    this._hass = hass;
    setLang(hass);
    if (!this._built) this._build();
    this._maybeFetch();
    this._draw();
  }

  connectedCallback() {
    this._tick = setInterval(() => { this._maybeFetch(); this._drawChart(); this._draw(); }, 60e3);   // (the timeline's now moves)
  }

  disconnectedCallback() {
    clearInterval(this._tick);
    clearTimeout(this._noteTimer);
    clearTimeout(this._sickTimer);
    for (const k of Object.keys(this._timers)) if (this._timers[k]) { clearTimeout(this._timers[k]); this._send(k); }
  }

  // ---------- data ----------
  _ids() { return (this._data && this._data.entities) || {}; }
  // The sleeper's Night program switch (also when another of their entities was picked for the card).
  _sw() { return this._ids().night_program || this._config.entity; }

  _maybeFetch() {
    const h = this._hass;
    if (!h || this._fetching) return;
    const sw = h.states[this._sw()];
    const ids = this._ids();
    const st = (id) => { const s = id && h.states[id]; return s ? `${s.state}|${s.last_updated}` : ""; };
    const key = [st(this._sw()), st(ids.phase), st(ids.plan)].join("/");
    const stale = !(sw && sw.state === "on") && Date.now() - this._fetchedAt > PREVIEW_REFRESH;
    if (key === this._key && !stale && this._data) return;
    this._key = key;
    this._fetching = true;
    h.callWS({ type: "sleep_climate/card", entity_id: this._config.entity })
      .then((d) => { this._data = d; this._error = null; this._fetchedAt = Date.now(); this._built || this._build(); this._fill(); })
      .catch((e) => { this._error = e.message || String(e); this._fill(); })
      .finally(() => { this._fetching = false; });
  }

  // ---------- layout ----------
  _build() {
    const c = this._config;
    const sheet = c.embedded ? `
      :host, .hc, .hc * { -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; }
      .hc { padding: 4px 18px 8px; position: relative; }
      .gear { display: none !important; }  /* the sheet has its own, next to its close button */
      /* A quieter badge in the sheet (owner 2026-12-08: the gold pill shouted); a tap opens tonight's note */
      .aib { animation: none; box-shadow: none; padding: 1px 7px 1px 5px; letter-spacing: .04em; font-size: 10.5px;
             background: color-mix(in srgb, #d4af37 15%, transparent); border: 1px solid rgba(212, 175, 55, .35);
             color: color-mix(in srgb, #c99a2e 75%, var(--primary-text-color)); }
      .aib::after { display: none; }
      .aib svg { animation: none; }
      .aib b { font-weight: 700; }
      button.aibw { border: 0; background: none; padding: 6px 0; margin: -6px 0; font: inherit; color: inherit; cursor: pointer;
                    -webkit-tap-highlight-color: transparent; }
      button.aibw:active .mode { transform: scale(.95); }
      .why { margin: 10px 0 2px; animation: sc-why .25s ease-out; }
      .why .lead { font-size: 14px; margin-top: 0; }
      @keyframes sc-why { from { opacity: 0; transform: translateY(-4px); } }` : "";
    // Inside the controls sheet the sheet is the card: a plain block, so no dashboard theme draws a card in it.
    const tag = c.embedded ? "div" : "ha-card";
    this.shadowRoot.innerHTML = `<style>${STYLE}${sheet}</style>
      <${tag} class="hc">
        <div class="top"><div class="t"><h2><span class="name"></span><${c.embedded ? 'button class="aibw" aria-expanded="false"' : 'span class="aibw"'}></${c.embedded ? "button" : "span"}></h2><div class="sub status"></div></div>
          <div class="state" ${c.controls === false ? "hidden" : ""}></div>
          <button class="gear" title="${t("settings")}" aria-label="${t("settings")}" hidden>${icon(MDI_COG, 22)}</button></div>
        <div class="why" hidden></div>
        <button class="go"></button>
        <div class="chartpart" ${c.chart === false ? "hidden" : ""}>
        <div class="key"><span><i class="k1"></i><span class="k1t">${t("tonight")}</span></span><span class="kn"><i class="k2"></i><span class="knt">${t("normal")}</span></span>
          <span class="kw"><i class="k3"></i>${t("warmer")}</span><span class="kc"><i class="k4"></i>${t("cooler")}</span></div>
        <div class="chart"></div>
        <div class="words"></div>
        </div>
        <div class="ctl-wrap" ${c.controls === false ? "hidden" : ""}>
          <div class="tline" hidden><div class="bar"></div><div class="cap"></div></div>
          <div class="ctl temp"><button class="pm" data-k="temp" data-d="-1" aria-label="${t("cooler")}">${icon(MDI_MINUS, 26)}</button>
            <div class="mid"><div class="big tv"></div><div class="lbl tl"></div></div>
            <button class="pm" data-k="temp" data-d="1" aria-label="${t("warmer")}">${icon(MDI_PLUS, 26)}</button></div>
          <div class="ctl fanp"><button class="pm" data-k="fan" data-d="-1" aria-label="${t("less_fan")}">${icon(MDI_MINUS, 26)}</button>
            <div class="mid"><div class="med fv"></div><div class="lbl fl"></div></div>
            <button class="pm" data-k="fan" data-d="1" aria-label="${t("more_fan")}">${icon(MDI_PLUS, 26)}</button></div>
          <div class="chips fan"></div>
          <div class="chips modes"></div>
          <div class="lenw" hidden><div class="lbl">${t("runs_for")}</div><div class="chips len" role="radiogroup" aria-label="${t("runs_for")}"></div></div>
          <div class="row"><button class="off">${t("turn_off")}</button><button class="hold" hidden>${t("hold")}</button><button class="plan" hidden>${t("back_to_plan")}</button></div>
          <p class="note"></p>
          <div class="sickrow" hidden><div class="sk"><div class="skn"></div><div class="sks">${t("sick_why")}</div></div>
            <button class="skb"></button></div>
        </div>
      </${tag}>`;
    const $ = (q) => this.shadowRoot.querySelector(q);
    $(".go").addEventListener("click", () => this._toggle());
    $(".gear").addEventListener("click", () => openSettings());
    if (c.embedded) $(".aibw").addEventListener("click", () => { this._whyOpen = !this._whyOpen; this._fill(); });
    this.shadowRoot.querySelectorAll("[data-k]").forEach((b) => b.addEventListener("click", () => this._step(b.dataset.k, Number(b.dataset.d))));
    $(".plan").addEventListener("click", () => this._backToPlan());
    $(".hold").addEventListener("click", () => this._hold());
    $(".off").addEventListener("click", () => this._off());
    $(".skb").addEventListener("click", () => this._sick());
    // A haptic tick on every control but the settings (owner 2026-12-08; the sheet's X is outside the card)
    this.shadowRoot.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b || b.disabled || b.matches(".gear")) return;
      window.dispatchEvent(new CustomEvent("haptic", { detail: b.matches(".pm, .chips button, .seg") ? "selection" : "light" }));
    });
    this._built = true;
    this._fill();
  }

  _lang() { return this._hass?.locale?.language || navigator.language; }
  _time(t) { return clock(t, this._lang()); }

  // The parts that change with the run (fetched): title, chart, changes, steps.
  _fill() {
    if (!this._built) return;
    const $ = (q) => this.shadowRoot.querySelector(q);
    const d = this._data, h = this._hass;
    $(".name").textContent = this._config.name || (d ? d.title : "Sleep Climate");
    if (!d) {
      $(".status").innerHTML = this._error ? `<span class="err">${esc(this._error)}</span>` : esc(t("loading"));
      return;
    }
    $(".gear").hidden = !(h && h.user && h.user.is_admin);
    const run = d.run;
    $(".kn").hidden = !run.plan_used;
    $(".knt").textContent = normalName(run);
    const shaded = steps(run.schedule).map((s) => [num(s.normal_temp), s.temp]).filter(([n, t]) => n !== null && n !== t);
    $(".kw").hidden = !shaded.some(([n, t]) => t > n);
    $(".kc").hidden = !shaded.some(([n, t]) => t < n);
    $(".k1t").textContent = run.ai ? (d.running ? t("ai_tonight") : t("ai_if_started_now"))
      : d.running ? t("tonight") : t("if_started_now");
    $(".aibw").innerHTML = modePill(run);
    // In the sheet: the badge opens why tonight is as it is.
    const why = $(".why");
    const open = !!this._config.embedded && !!this._whyOpen;
    const cur = this._current();
    const words = wordsHtml(d, this._lang(), cur ? cur.i : -1);
    if (open) putWords(why, words);
    why.hidden = !open;
    $(".aibw").setAttribute("aria-expanded", String(open));
    this._drawChart();
    putWords($(".words"), words);
    // While the AI note is on its way, look again shortly (its arrival also updates the phase sensor).
    clearTimeout(this._noteTimer);
    if (notePending(d)) this._noteTimer = setTimeout(() => { this._key = null; this._maybeFetch(); }, 3000);
    this._draw();
  }

  _drawChart() {
    if (!this._built || !this._data) return;
    this.shadowRoot.querySelector(".chart").innerHTML = chartSvg(this._data.run, { lang: this._lang(), now: this._data.running });
  }

  // The step running now (only while a program runs).
  _current() {
    const d = this._data;
    if (!d || !d.running) return null;
    const now = Date.now(), list = d.run.schedule || [];
    const i = list.findIndex((s) => ms(s.start) <= now && now < ms(s.end));
    if (i < 0) return null;
    const next = list.slice(i + 1).find((s) => ms(s.end) > ms(s.start)) || null;
    return { i, step: list[i], next };
  }

  // ---------- the bed, live ----------
  _view() {
    const h = this._hass, d = this._data;
    const c = d && h.states[d.climate_entity];
    const a = c ? c.attributes : {};
    const ok = !!c && c.state !== "unavailable" && c.state !== "unknown";
    const on = ok && c.state !== "off";
    const step = num(a.target_temp_step) || (d && d.unit === "°C" ? 0.5 : 1);
    const target = num(a.temperature) ?? (num(a.target_temp_low) !== null && num(a.target_temp_high) !== null
      ? (num(a.target_temp_low) + num(a.target_temp_high)) / 2 : null);
    const temp = this._local.temp ?? (target === null ? null : round(target, step));
    const fans = (a.fan_modes || []).map((m) => [pctOf(m), m]).filter(([p]) => p !== null).sort((x, y) => x[0] - y[0]);
    const fan = this._local.fan ?? pctOf(a.fan_mode);
    const presets = (d && d.presets) || [];
    const preset = presets.find((p) => p === a.preset_mode) || null;
    const cur = this._current();
    const plan = cur ? cur.step : null;
    const pT = plan ? Number(plan.temp) : null, pF = plan ? num(plan.fan) : null;
    return {
      c, a, ok, on, step, temp, fans, fan, presets, preset, cur, plan, pT, pF,
      lo: num(a.min_temp) ?? -Infinity, hi: num(a.max_temp) ?? Infinity,
      off: (v, p) => p !== null && v !== null && Math.abs(v - p) > 1e-6,
    };
  }

  _draw() {
    if (!this._built || !this._hass) return;
    const $ = (q) => this.shadowRoot.querySelector(q);
    const d = this._data, h = this._hass;
    const sw = h.states[this._sw()];
    const running = sw ? sw.state === "on" : !!(d && d.running);
    const go = $(".go");
    go.textContent = running ? t("end") : t("start");
    go.classList.toggle("stop", running);
    // While a program runs, the controls' "Turn off" ends it: no second button for the same thing (a card without
    // the controls keeps it, as its only way to end the program).
    go.hidden = running && this._config.controls !== false;
    go.disabled = this._busy || !sw || sw.state === "unavailable";
    if (!d) return;
    const run = d.run, cur = this._current();
    if (running && sw?.attributes?.hold) {   // held: only the program's end still applies
      $(".status").textContent = t("status_held", { time: this._time(run.end) });
    } else if (running && cur) {
      $(".status").textContent = t("status_running", { step: phaseName(cur.step), time: this._time(run.end) });
    } else if (running) {
      $(".status").textContent = t("status_starting", { time: this._time(run.end) });
    } else {
      $(".status").textContent = t("status_preview", { summary: run.summary.replace(/ · until .*$/, ""), time: this._time(run.end) });
    }
    if (this._config.controls === false) return;

    if (Date.now() - this._sentAt > HOLD_LOCAL && !Object.values(this._timers).some(Boolean)) this._local = {};
    const v = this._v = this._view();
    const names = { heat: t("heating"), cool: t("cooling"), heat_cool: t("heat_cool_state"), auto: t("auto_state"), dry: t("drying"), fan_only: t("fan_only_state"), off: t("off_state") };
    const cur_t = num(v.a.current_temperature);
    // The mode is the highlighted one below: only the bed's temperature now here (or why there is none).
    $(".state").textContent = !v.ok ? t("unreachable") : !v.on ? names.off
      : cur_t !== null ? t("now", { temp: fmtTemp(cur_t, v.step) }) : (v.preset || names[v.c.state] || "");
    // Temperature.
    // plain: blue while heating read as cooling (owner 2026-12-08)
    withUnit($(".tv"), v.on ? fmtTemp(v.temp, v.step) : "—");
    // Held (owner 2026-12-06): no step times or plan values, the program isn't changing the bed.
    const held = running && !!sw?.attributes?.hold;
    // Only how far from the plan, once the bed differs from it (owner 2026-12-06); the stage and its times are on the
    // timeline (owner 2026-12-08).
    const dT = v.plan && !held && v.on && v.off(v.temp, v.pT) ? v.temp - v.pT : 0;
    $(".tl").textContent = dT ? t(dT < 0 ? "below_plan" : "above_plan", { d: fmtTemp(Math.abs(dT), v.step) }) : t("temperature");
    // Fan: − / + over percentage speeds, or the bed's own fan modes as chips.
    $(".fanp").hidden = !v.fans.length;
    withUnit($(".fv"), v.on && v.fan !== null ? `${v.fan}%` : "—");
    $(".fl").textContent = v.plan && !held && v.pF !== null && v.off(v.fan, v.pF) ? t("fan_plan", { fan: v.pF }) : t("fan");
    const named = !v.fans.length ? (v.a.fan_modes || []) : [];
    const fanBox = $(".chips.fan");
    fanBox.hidden = !named.length;
    if (fanBox.dataset.k !== named.join("|")) {
      fanBox.dataset.k = named.join("|");
      fanBox.innerHTML = named.map((m) => `<button data-fan="${esc(m)}">${esc(m)}</button>`).join("");
      fanBox.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => this._adjust({ fan_mode: b.dataset.fan })));
    }
    fanBox.querySelectorAll("button").forEach((b) => { b.classList.toggle("on", b.dataset.fan === v.a.fan_mode); b.disabled = !v.on; });
    this.shadowRoot.querySelectorAll("[data-k]").forEach((b) => {
      const k = b.dataset.k, dir = Number(b.dataset.d);
      if (k === "temp") b.disabled = !v.on || v.temp === null || (dir < 0 ? v.temp - v.step < v.lo - 1e-6 : v.temp + v.step > v.hi + 1e-6);
      else b.disabled = !v.on || v.fan === null || (dir < 0 ? v.fan <= v.fans[0][0] : v.fan >= v.fans[v.fans.length - 1][0]);
    });
    // Modes: the bed's HVAC modes (not off: that has its own button) and presets such as a boost.
    const ORDER = ["heat", "heat_cool", "auto", "cool", "dry", "fan_only"];
    const rank = (m) => (ORDER.indexOf(m) < 0 ? 99 : ORDER.indexOf(m));
    const hv = (v.a.hvac_modes || []).filter((m) => m !== "off").sort((x, y) => rank(x) - rank(y));
    const modes = [...hv.map((m) => ["m", m]), ...v.presets.map((p) => ["p", p])];
    const modeBox = $(".chips.modes");
    const mk = modes.map((x) => x.join(":")).join("|");
    modeBox.hidden = modes.length < 1;
    if (modeBox.dataset.k !== mk) {
      modeBox.dataset.k = mk;
      const label = { heat: t("mode_heat"), cool: t("mode_cool"), heat_cool: t("mode_heat_cool"), auto: t("mode_auto"), dry: t("mode_dry"), fan_only: t("mode_fan_only") };
      modeBox.innerHTML = '<i class="thumb" hidden></i>' + modes.map(([t, m]) => `<button data-t="${t}" data-m="${esc(m)}" class="m-${esc(m)}">${esc(t === "m" ? label[m] || m : m)}</button>`).join("");
      modeBox.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
        if (b.classList.contains("on")) return;
        this._adjust(b.dataset.t === "m" ? { hvac_mode: b.dataset.m } : { preset_mode: b.dataset.m });
      }));
    }
    modeBox.querySelectorAll("button").forEach((b) => {
      const active = b.dataset.t === "p" ? v.preset === b.dataset.m : !v.preset && v.ok && v.c.state === b.dataset.m;
      b.classList.toggle("on", active);
      b.disabled = !v.ok;
    });
    this._placeThumb(modeBox);
    // Runs for (no program): how long a run from the controls lasts; picked while it runs = from now.
    // Nothing picked yet: a BedJet runs on its own 30-minute timer, so 30 min shows as picked (owner 2026-12-18).
    const lenSel = this._lenLocal !== undefined && Date.now() - this._lenAt < HOLD_LOCAL ? this._lenLocal
      : sw?.attributes?.run_length ?? (d.timer_entity ? "30" : null);
    const lenw = $(".lenw");
    lenw.hidden = running;
    if (!running) {
      const box = $(".chips.len");
      const wake = d.wake ? this._time(d.wake) : "";
      const lk = wake;
      if (box.dataset.k !== lk) {
        box.dataset.k = lk;
        box.innerHTML = LENGTHS.map((x) => `<button role="radio" data-len="${x}" class="${x === "wake" ? "w" : ""}">${esc(lenName(x, wake))}</button>`).join("");
        box.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => this._runFor(b.dataset.len)));
      }
      box.querySelectorAll("button").forEach((b) => {
        const on = lenSel !== null && lenSel !== undefined && String(lenSel) === b.dataset.len;
        b.classList.toggle("on", on);
        b.setAttribute("aria-checked", String(on));
      });
    }
    // What happens next.
    const changed = v.on && v.plan && (v.preset || v.off(v.temp, v.pT) || (v.fans.length && v.off(v.fan, v.pF)));
    // Hold (owner 2026-12-06): keep a change for the rest of the night instead of only this step.
    $(".plan").hidden = !running;
    $(".plan").classList.toggle("away", !(changed || held));   // its place kept, so Turn off and Hold don't move
    $(".plan").disabled = !(changed || held);
    const hb = $(".hold");
    hb.hidden = !(running && (v.cur || held));   // any time in a program: hold the step as it is too (owner 2026-12-06)
    hb.textContent = held ? t("holding") : t("hold");
    hb.classList.toggle("on", held);
    hb.setAttribute("aria-pressed", String(held));
    $(".off").disabled = !v.on && !running;
    const nx = v.cur && v.cur.next;
    // Held: the Holding button says it. On plan: nothing to explain (owner 2026-12-06).
    const quiet = held || (running && v.cur && !changed);
    $(".note").classList.toggle("quiet", quiet);   // (its space kept; its words fade out with it)
    if (!quiet) {
      $(".note").textContent = !running ? this._manualNote(v, sw, lenSel) : !v.cur ? t("starting")
        : nx ? t("hold_next", { time: this._time(nx.start) }) : t("hold_end", { time: this._time(v.cur.step.end) });
    }
    this._drawLine(v, running, held, changed);
    this._drawSick();
  }

  // While the ring says ill: the sick plan is on by itself, or the sleeper went back to their regular plan.
  _sickOn() {
    const d = this._data, on = d.sick_plan ? !!d.sick_plan.on : d.running && d.run.sick ? true : null;
    // A tap shows at once; what Home Assistant says takes over as soon as it agrees (or after a few seconds).
    if (this._sickLocal && (on === null || this._sickLocal.on === on || Date.now() - this._sickLocal.at >= HOLD_LOCAL)) this._sickLocal = null;
    return this._sickLocal ? this._sickLocal.on : on;
  }

  _drawSick() {
    const row = this.shadowRoot.querySelector(".sickrow"), on = this._sickOn();
    row.hidden = on === null;
    if (on === null) return;
    row.querySelector(".skn").textContent = t(on ? "sick_is_on" : "sick_is_off");
    row.querySelector(".skb").textContent = t(on ? "sick_regular" : "sick_back");
  }

  // Without a program: when the bed turns off (our run's end, else the bed's own timer), or how long the next start runs.
  _manualNote(v, sw, lenSel) {
    const until = sw?.attributes?.turns_off_at;
    if (v.on && until) return t("turns_off", { time: this._time(until), left: leftName(Math.max(1, Math.ceil((ms(until) - Date.now()) / 60e3))) });
    const tm = this._data.timer_entity && this._hass.states[this._data.timer_entity];
    const own = tm ? Number(tm.state) : NaN;
    if (v.on && own > 0) return t("own_timer", { left: leftName(Math.round(own)) });
    if (!v.on && lenSel !== null && lenSel !== undefined) {
      return String(lenSel) === "wake" ? t("runs_next_wake", { time: this._data.wake ? this._time(this._data.wake) : "" })
        : t("runs_next", { len: lenName(String(lenSel)) });
    }
    return t("no_program");
  }

  // The mode highlight slides under the mode that is on (placed without sliding the first time).
  _placeThumb(box) {
    const th = box.querySelector(".thumb"), on = box.querySelector("button.on");
    box.dataset.on = on ? (on.dataset.t === "p" ? "preset" : on.dataset.m) : "";
    if (!th) return;
    if (!on || !box.offsetWidth) { th.hidden = true; th.classList.remove("slide"); return; }
    const place = () => {
      const was = !th.hidden && th.classList.contains("slide");
      th.hidden = false;
      th.style.width = `${on.offsetWidth}px`;
      th.style.transform = `translateX(${on.offsetLeft}px)`;
      if (!was) { void th.offsetWidth; requestAnimationFrame(() => th.classList.add("slide")); }   // (placed, then it slides)
    };
    place();
  }

  // Tonight's stages as a strip (only while a program runs, and where the card has no chart of its own).
  _drawLine(v, running, held, changed) {
    const box = this.shadowRoot.querySelector(".tline");
    const d = this._data;
    const list = running && d && this._config.chart === false ? steps(d.run.schedule) : [];
    box.hidden = !list.length;
    if (!list.length) return;
    const x0 = list[0].start, x1 = list[list.length - 1].end, span = x1 - x0 || 1, now = Date.now();
    const pc = (x) => Math.max(0, Math.min(100, ((x - x0) / span) * 100));
    const temps = list.map((s) => s.temp), lo = Math.min(...temps), hi = Math.max(...temps);
    const bar = box.querySelector(".bar");
    const key = list.map((s) => `${s.key}:${s.start}:${s.end}:${s.temp}`).join("|");
    if (bar.dataset.k !== key) {
      bar.dataset.k = key;
      this._pick = null;
      bar.innerHTML = list.map((s, i) => {
        const w = hi > lo ? Math.round(((s.temp - lo) / (hi - lo)) * 100) : 50;
        return `<button class="seg" data-i="${i}" aria-label="${esc(phaseName(s))}"
          style="left: calc(${pc(s.start)}% + 1px); width: calc(${pc(s.end) - pc(s.start)}% - 2px); --w: ${w}%"></button>`;
      }).join("") + '<i class="chg" hidden></i><i class="nowm"></i>';
      bar.querySelectorAll(".seg").forEach((b) => b.addEventListener("click", () => {
        const i = Number(b.dataset.i);
        this._pick = this._pick === i ? null : i;
        clearTimeout(this._pickTimer);
        if (this._pick !== null) this._pickTimer = setTimeout(() => { this._pick = null; this._draw(); }, 6000);
        this._draw();
      }));
    }
    const cur = list.findIndex((s) => s.start <= now && now < s.end);
    bar.querySelectorAll(".seg").forEach((b) => {
      const i = Number(b.dataset.i);
      b.classList.toggle("past", list[i].end <= now);
      b.classList.toggle("pick", i === this._pick);
    });
    bar.querySelector(".nowm").style.left = `${pc(now)}%`;
    const chg = bar.querySelector(".chg");
    const until = held ? x1 : changed && cur >= 0 ? list[cur].end : null;
    chg.hidden = until === null || until <= now;
    if (!chg.hidden) Object.assign(chg.style, { left: `${pc(now)}%`, width: `${pc(until) - pc(now)}%` });
    const what = (s) => fmtTemp(s.temp, v.step) + (s.fan !== null && s.fan !== undefined && v.fans.length ? ` · ${t("line_fan", { fan: s.fan })}` : "");
    const pick = this._pick !== null ? list[this._pick] : null;
    const next = cur >= 0 ? list[cur + 1] : list.find((s) => s.start > now);
    box.querySelector(".cap").textContent = pick
      ? t("line_pick", { step: phaseName(pick), from: this._time(pick.start), to: this._time(pick.end), what: what(pick) })
      : held ? t("line_held", { time: this._time(x1) })
      : next ? t("line_next", { step: phaseName(next), time: this._time(next.start), what: what(next) })
      : t("line_end", { time: this._time(x1) });
  }

  // ---------- actions ----------
  _call(service, data) {
    return this._hass.callService("sleep_climate", service, data, { entity_id: this._sw() })
      .catch((e) => { this._error = e.message || String(e); });
  }

  _adjust(change) {
    this._sentAt = Date.now();
    return this._call("adjust", change);
  }

  _step(k, dir) {
    const v = this._v;
    if (!v) return;
    if (k === "temp") {
      if (v.temp === null) return;
      this._local.temp = Math.min(v.hi, Math.max(v.lo, round(v.temp + dir * v.step, v.step)));
    } else {
      if (!v.fans.length || v.fan === null) return;
      const list = v.fans.map(([p]) => p);
      // The next speed the bed has, 5 % at a time where it allows it.
      const want = v.fan + dir * 5;
      const next = dir > 0 ? list.find((p) => p >= want) ?? list[list.length - 1] : [...list].reverse().find((p) => p <= want) ?? list[0];
      this._local.fan = next;
    }
    clearTimeout(this._timers[k]);
    this._timers[k] = setTimeout(() => this._send(k), SEND_DELAY);
    this._draw();
  }

  _send(k) {
    this._timers[k] = null;
    if (k === "temp" && this._local.temp !== undefined) this._adjust({ temperature: this._local.temp });
    if (k === "fan" && this._local.fan !== undefined) this._adjust({ fan: this._local.fan });
  }

  _runFor(len) {
    this._lenLocal = len;
    this._lenAt = this._sentAt = Date.now();
    this._call("run_for", { length: len === "wake" ? "wake" : Number(len) });
    this._draw();
  }

  _backToPlan() {
    this._local = {};
    this._sentAt = Date.now();
    this._call("back_to_plan", {});
  }

  _hold() {
    const sw = this._hass.states[this._sw()];
    this._sentAt = Date.now();
    this._call("hold", { hold: !(sw && sw.attributes && sw.attributes.hold) });
  }

  // Back to the regular plan for this illness, or to the sick plan after all (a program running now changes over).
  _sick() {
    const on = !this._sickOn();
    this._sickLocal = { on, at: Date.now() };
    this._hass.callService("sleep_climate", "regular_plan", { entity_id: this._sw(), regular: !on })
      .then(() => { this._key = null; this._maybeFetch(); })
      .catch((e) => { this._sickLocal = null; this._error = e.message || String(e); this._draw(); });
    clearTimeout(this._sickTimer);
    this._sickTimer = setTimeout(() => this._draw(), HOLD_LOCAL + 50);   // (back to the real state if nothing came)
    this._draw();
  }

  _off() {
    const sw = this._hass.states[this._sw()];
    if (sw && sw.state === "on") {
      this._hass.callService("switch", "turn_off", { entity_id: this._sw() });
    } else {
      this._adjust({ hvac_mode: "off" });
    }
  }

  async _toggle() {
    const sw = this._hass.states[this._sw()];
    if (!sw) return;
    const on = sw.state === "on";
    this._busy = true;
    this._draw();
    try {
      await this._hass.callService("switch", on ? "turn_off" : "turn_on", { entity_id: this._sw() });
    } finally {
      this._busy = false;
      this._key = null;
      this._maybeFetch();
      this._draw();
    }
  }
}

// ---------- the pop-up when a program starts ----------
// Shown on the phone or browser of whoever started the program (everyone's, if an automation started it), on any
// dashboard, once per start; while the program runs, opening the app later still shows it. Each sleeper can turn it
// off in the integration's settings (AI note and pop-up).
const POPUP_STYLE = STYLE + `
  .back { position: fixed; inset: 0; background: rgba(0,0,0,.45); z-index: 9999; display: flex; align-items: flex-end;
          justify-content: center; }
  .pop { background: var(--card-background-color, #fff); color: var(--primary-text-color, #111); width: 100%; max-width: 520px;
         max-height: 88vh; overflow: auto; overscroll-behavior: contain; border-radius: 20px 20px 0 0; padding: 18px 18px calc(18px + env(safe-area-inset-bottom));
         box-sizing: border-box; font-family: var(--ha-font-family-body, system-ui, sans-serif); }
  @media (min-width: 600px) { .back { align-items: center; } .pop { border-radius: 20px; } }
  .pop h2 { margin: 0 0 2px; }
  /* Title and mode pill on one line: a long title ends in "…" rather than pushing the pill down. */
  .ttl { display: flex; align-items: center; gap: 10px; }
  .ttl .tt { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ttl .mode { flex: none; margin-left: 0; vertical-align: 0; }
  .pop .ok { display: block; width: 100%; margin-top: 14px; padding: 11px; border: 0; border-radius: 12px; font: inherit;
             font-size: 15px; font-weight: 600; background: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); cursor: pointer; }
`;
const popupSeen = new Set();
const popupBusy = new Set();
function wasShown(key) {
  if (popupSeen.has(key)) return true;
  try { return localStorage.getItem(key) === "1"; } catch (e) { return false; }
}
function markShown(key) {
  popupSeen.add(key);
  try { localStorage.setItem(key, "1"); } catch (e) { /* private browsing: kept in memory */ }
}
const hassNow = () => document.querySelector("home-assistant")?.hass;

function openPopup(h, d) {
  document.querySelectorAll(".sleep-climate-pop").forEach((n) => n.remove());
  const host = document.createElement("div");
  host.className = "sleep-climate-pop";
  const root = host.attachShadow({ mode: "open" });
  setLang(h);
  const lang = h.locale?.language || navigator.language;
  const until = clock(d.run.end, lang);
  root.innerHTML = `<style>${POPUP_STYLE}</style>
    <div class="back"><div class="pop" role="dialog" aria-label="${esc(t("started", { name: d.title }))}">
      <h2 class="ttl"><span class="tt">${esc(headline(d.run))}</span>${modePill(d.run)}</h2>
      <div class="sub">${esc(wakeText(d.run, lang))}</div>
      <div class="key"><span><i class="k1"></i>${d.run.ai ? t("ai_tonight") : t("tonight")}</span>${d.run.plan_used ? `<span><i class="k2"></i>${esc(normalName(d.run))}</span>` : ""}</div>
      ${chartSvg(d.run, { height: 130, lang, now: true })}
      <div class="words"></div>
      <button class="ok">${t("ok")}</button>
    </div></div>`;
  putWords(root.querySelector(".words"), wordsHtml(d, lang));
  const close = () => { clearInterval(poll); host.remove(); };
  root.querySelector(".ok").addEventListener("click", close);
  root.querySelector(".back").addEventListener("click", (e) => { if (e.target.classList.contains("back")) close(); });
  swipeToClose(root, close);
  // The AI note follows a few seconds after the start: fill it in when it arrives.
  let data = d;
  const poll = setInterval(async () => {
    if (!host.isConnected || !notePending(data)) { clearInterval(poll); return; }
    try { data = await hassNow().callWS({ type: "sleep_climate/card", entity_id: d.entities.night_program }); } catch (e) { return; }
    if (data.run.started !== d.run.started) { clearInterval(poll); return; }
    putWords(root.querySelector(".words"), wordsHtml(data, lang));
  }, 2000);
  document.body.appendChild(host);
}

async function checkPopups() {
  const h = hassNow();
  if (!h || !h.user || !h.entities || document.visibilityState === "hidden") return;
  for (const [id, e] of Object.entries(h.entities)) {
    if (!isProgramSwitch(h, id)) continue;
    const st = h.states[id];
    if (!st || st.state !== "on") continue;
    const key = `sleep-climate-popup:${id}:${st.last_changed}`;
    if (wasShown(key) || popupBusy.has(key)) continue;
    popupBusy.add(key);
    try {
      const d = await h.callWS({ type: "sleep_climate/card", entity_id: id });
      if (!d.running || !d.popup || ((d.entities || {}).night_program || id) !== id) { markShown(key); continue; }
      // Started by someone else: their pop-up, not this one. Started by an automation or a voice assistant: the
      // people picked in the settings (everyone, if nobody is picked).
      if (d.run.started_by && d.run.started_by !== h.user.id) { markShown(key); continue; }
      if (!d.run.started_by && (d.popup_users || []).length && !d.popup_users.includes(h.user.id)) { markShown(key); continue; }
      markShown(key);
      openPopup(h, d);
    } catch (err) {
      // Not loaded yet, or no access: try again on the next check.
    } finally {
      popupBusy.delete(key);
    }
  }
}

if (!window.__sleepClimatePopups) {
  window.__sleepClimatePopups = true;
  setInterval(checkPopups, 1000);
  document.addEventListener("visibilitychange", checkPopups);
}

// Swipe down to close a sheet (as the floor plan's room sheet): a drag that starts on the sheet while it's scrolled to
// the top moves it with the finger; let go past a quarter of its height, or flick, and it closes, else it springs
// back. Those moves are taken (preventDefault), so the app behind never sees a pull-down (iOS would refresh it). A tap
// that turned into a drag doesn't press the button it started on.
function swipeToClose(root, close) {
  const back = root.querySelector(".back"), pop = root.querySelector(".pop");
  let d = null, swallow = false;
  back.addEventListener("touchstart", (e) => {
    swallow = false;
    d = e.touches.length === 1 ? { y0: e.touches[0].clientY, t0: Date.now(), dy: 0, on: pop.contains(e.target), active: false } : null;
  }, { passive: true });
  back.addEventListener("touchmove", (e) => {
    if (!d || !d.on) { e.preventDefault(); return; }   // the backdrop, or two fingers: keep the app still
    const y = e.touches[0].clientY, step = y - (d.y ?? d.y0), dy = y - d.y0;
    d.y = y;
    if (!d.active) {
      // Up: the sheet's own content, only if it has more below; else the page behind would scroll (owner 2026-12-06:
      // a drag from the Heat chip scrolled the dashboard).
      if (step < 0 || dy <= 0) { if (pop.scrollTop + pop.clientHeight >= pop.scrollHeight - 1) e.preventDefault(); return; }
      if (pop.scrollTop > 0) return;                     // back up the sheet's own content
      if (dy < 8) { e.preventDefault(); return; }
      d.active = true;
      pop.style.transition = "none";
    }
    e.preventDefault();
    d.dy = Math.max(0, dy);
    pop.style.transform = `translateY(${d.dy}px)`;
    back.style.background = `rgba(0,0,0,${(0.45 * Math.max(0, 1 - d.dy / (pop.offsetHeight || 400))).toFixed(3)})`;
  }, { passive: false });
  const end = () => {
    const g = d; d = null;
    if (!g || !g.active) return;
    swallow = true;
    const fast = g.dy > 40 && g.dy / Math.max(1, Date.now() - g.t0) > 0.6;
    pop.style.transition = "transform .2s ease";
    if (g.dy > (pop.offsetHeight || 400) / 4 || fast) {
      pop.style.transform = "translateY(100%)";
      back.style.transition = "background .2s"; back.style.background = "rgba(0,0,0,0)";
      setTimeout(close, 200);
    } else {
      pop.style.transform = ""; back.style.background = "";
    }
  };
  back.addEventListener("touchend", end);
  back.addEventListener("touchcancel", end);
  back.addEventListener("click", (e) => { if (swallow) { swallow = false; e.stopPropagation(); e.preventDefault(); } }, true);
}

// ---------- the controls sheet: press and hold a Night program tile ----------
function openControls(entityId) {
  const h = hassNow();
  if (!h || !h.states[entityId]) return;
  setLang(h);
  document.querySelectorAll(".sleep-climate-pop").forEach((n) => n.remove());
  const host = document.createElement("div");
  host.className = "sleep-climate-pop";
  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = `<style>${POPUP_STYLE}
      .pop { position: relative; padding: 46px 0 calc(10px + env(safe-area-inset-bottom));
             background: linear-gradient(var(--card-background-color, #fff), var(--card-background-color, #fff)),
                         var(--primary-background-color, #fff); }
      /* The sheet opens under a finger that is still down: nothing in it may be selected (as the old remote) */
      .back, .back * { -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; }
      .btns { position: absolute; right: 10px; top: 6px; display: flex; gap: 2px; z-index: 1; }
      .btns button { width: 40px; height: 40px; border: 0; background: none; border-radius: 50%; cursor: pointer; padding: 0;
           display: flex; align-items: center; justify-content: center; color: var(--secondary-text-color); }
      .btns button[hidden] { display: none; }
      .btns button:active { background: color-mix(in srgb, var(--primary-text-color, #111) 9%, transparent); }
      .grab { position: absolute; left: 50%; top: 12px; width: 40px; height: 5px; margin-left: -20px; border-radius: 3px;
              background: var(--divider-color, #8884); }
    </style><div class="back"><div class="pop" role="dialog" aria-label="${t("bed_controls")}">
      <div class="grab"></div>
      <div class="btns"><button class="cog" aria-label="${t("settings")}" hidden>${icon(MDI_COG)}</button>
        <button class="x" aria-label="${t("close")}">${icon(MDI_CLOSE)}</button></div></div></div>`;
  const card = document.createElement("sleep-climate-card");
  card.setConfig({ entity: entityId, chart: false, controls: true, embedded: true });
  root.querySelector(".pop").appendChild(card);
  card.hass = h;
  const feed = setInterval(() => {
    if (!host.isConnected) { clearInterval(feed); return; }
    const now = hassNow();
    if (now && now !== card._hass) card.hass = now;
  }, 300);
  const close = () => { clearInterval(feed); host.remove(); };
  root.querySelector(".x").addEventListener("click", close);
  const cog = root.querySelector(".cog");
  cog.hidden = !(h.user && h.user.is_admin);
  cog.addEventListener("click", () => { close(); openSettings(); });
  root.querySelector(".back").addEventListener("click", (e) => { if (e.target.classList.contains("back")) close(); });
  swipeToClose(root, close);
  document.body.appendChild(host);
  clearSelection();
}

function clearSelection() {
  try { window.getSelection()?.removeAllRanges(); } catch (e) { /* nothing selected */ }
}

// Press and hold: the sheet opens after HOLD while the finger is still down, with a haptic tick. Home Assistant's own
// hold fires only on release and can come out as a tap (which would start or end the program), so the tile's
// hold_action should be "none". Once the sheet has opened, that press's release and click are swallowed here (window,
// capture phase: before the tile sees them). Moving the finger (scrolling) cancels the hold.
const HOLD = 450, MOVE = 10;
function nightTile(e) {
  const h = hassNow();
  for (const n of e.composedPath ? e.composedPath() : []) {
    if (n && (n.tagName === "HUI-TILE-CARD" || n.tagName === "HUI-BUTTON-CARD")) {
      // A Night program tile, or any tile whose hold asks for the sheet (hold_action: {action: fire-dom-event,
      // sleep_climate_controls: switch.…}), e.g. a stand-in shown while the bed runs without a program.
      const c = n._config || {};
      const id = (c.hold_action && c.hold_action.sleep_climate_controls) || c.entity;
      return isProgramSwitch(h, id) ? id : null;
    }
  }
  return null;
}
if (!window.__sleepClimateHold) {
  window.__sleepClimateHold = true;
  let press = null, swallow = 0, down = null;
  // The press that opens the sheet never ends for the tile (its release is swallowed), so the tile's ripple stayed
  // "pressed" and the tile shaded until the page reloaded (owner 2026-12-14): it's told the press was cancelled.
  window.addEventListener("pointerdown", (e) => {
    down = { el: e.composedPath()[0], pointerId: e.pointerId, pointerType: e.pointerType };
  }, { capture: true, passive: true });
  const unpress = () => {
    const d = down; down = null;
    if (!d || !d.el || !d.el.isConnected) return;
    try {
      d.el.dispatchEvent(new PointerEvent("pointercancel", { bubbles: true, composed: true, isPrimary: true,
        pointerId: d.pointerId, pointerType: d.pointerType, buttons: 1 }));
    } catch (err) { /* no PointerEvent: nothing to end */ }
  };
  const start = (e, x, y) => {
    if (press) return;
    const id = nightTile(e);
    if (!id) return;
    press = { x, y, t: setTimeout(() => {
      press = null;
      swallow = Date.now() + 1500;
      window.dispatchEvent(new CustomEvent("haptic", { detail: "medium" }));
      unpress();
      openControls(id);
    }, HOLD) };
  };
  const cancel = () => { if (press) { clearTimeout(press.t); press = null; } };
  const move = (x, y) => { if (press && Math.hypot(x - press.x, y - press.y) > MOVE) cancel(); };
  const eat = (e) => {
    if (Date.now() < swallow) {
      e.stopPropagation(); e.stopImmediatePropagation();
      if (e.cancelable) e.preventDefault();
      if (e.type === "click") swallow = 0;
      return true;
    }
    return false;
  };
  const opt = { capture: true, passive: false };
  window.addEventListener("touchstart", (e) => { const t = e.touches[0]; if (e.touches.length === 1) start(e, t.clientX, t.clientY); else cancel(); }, opt);
  window.addEventListener("touchmove", (e) => { const t = e.touches[0]; if (t) move(t.clientX, t.clientY); }, opt);
  window.addEventListener("mousedown", (e) => { if (e.button === 0 && !e.sourceCapabilities?.firesTouchEvents) start(e, e.clientX, e.clientY); }, opt);
  window.addEventListener("mousemove", (e) => move(e.clientX, e.clientY), opt);
  for (const ev of ["touchend", "touchcancel", "mouseup", "pointerup", "click"]) {
    window.addEventListener(ev, (e) => {
      if (!eat(e)) cancel();
      else if (ev === "touchend" || ev === "mouseup") {
        clearSelection();
        setTimeout(() => { clearSelection(); if (swallow) swallow = Math.min(swallow, Date.now() + 400); }, 0);
      }
    }, opt);
  }
  window.addEventListener("contextmenu", (e) => { if (nightTile(e)) e.preventDefault(); }, opt);
  document.addEventListener("selectstart", (e) => { if (press || Date.now() < swallow) e.preventDefault(); }, opt);
  window.addEventListener("ll-custom", (e) => { const id = e.detail && e.detail.sleep_climate_controls; if (id) openControls(id); });
}

if (!customElements.get("sleep-climate-card")) {
  customElements.define("sleep-climate-card", SleepClimateCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "sleep-climate-card",
    name: "Sleep Climate",
    description: t("card_description"),
    preview: false,
    documentationURL: "https://github.com/papptronix/ha-sleep-climate",
  });
  console.info(`%c SLEEP-CLIMATE-CARD %c ${VERSION} `, "background:#ff8100;color:#fff", "");
}
