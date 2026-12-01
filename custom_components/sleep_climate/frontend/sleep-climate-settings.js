// Sleep Climate settings screen (/sleep-climate): a page of its own, because Home Assistant's settings dialog puts a
// Submit button on every page, can't go back, and doesn't warn before changes are lost.
//
// The root lists each part (Night program, Mornings, Limits, Pop-up and AI) with what's set now. Tapping one opens its
// page; whatever you pick there is kept in this page straight away (no button), and the back arrow returns to the root,
// where Save stores everything at once (settings.py checks it). Closing with unsaved changes asks first. Choosing the
// AI biorhythm warns, first, what data goes to which AI provider. The fields are Home Assistant's own (ha-form).

const S_MDI = {
  back: "M20,11V13H8L13.5,18.5L12.08,19.92L4.16,12L12.08,4.08L13.5,5.5L8,11H20Z",
  close: "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z",
  chevron: "M8.59,16.58L13.17,12L8.59,7.41L10,6L16,12L10,18L8.59,16.58Z",
  program: "M12,20A8,8 0 0,0 20,12A8,8 0 0,0 12,4A8,8 0 0,0 4,12A8,8 0 0,0 12,20M12,2A10,10 0 0,1 22,12A10,10 0 0,1 12,22C6.47,22 2,17.5 2,12A10,10 0 0,1 12,2M12.5,7V12.25L17,14.92L16.25,16.15L11,13V7H12.5Z",
  mornings: "M3,12H7A5,5 0 0,1 12,7A5,5 0 0,1 17,12H21A1,1 0 0,1 22,13A1,1 0 0,1 21,14H3A1,1 0 0,1 2,13A1,1 0 0,1 3,12M15,12A3,3 0 0,0 12,9A3,3 0 0,0 9,12H15M12,2L14.39,5.42C13.65,5.15 12.84,5 12,5C11.16,5 10.35,5.15 9.61,5.42L12,2Z",
  limits: "M15,13V5A3,3 0 0,0 9,5V13A5,5 0 1,0 15,13M12,4A1,1 0 0,1 13,5V8H11V5A1,1 0 0,1 12,4Z",
  summary: "M20,2H4A2,2 0 0,0 2,4V22L6,18H20A2,2 0 0,0 22,16V4A2,2 0 0,0 20,2M20,16H5.17L4,17.17V4H20V16Z",
  alert: "M13,14H11V10H13M13,18H11V16H13M1,21H23L12,2L1,21Z",
};
const sIcon = (d, size = 24) => `<svg viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true"><path fill="currentColor" d="${d}"/></svg>`;
const sEsc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const clone = (x) => JSON.parse(JSON.stringify(x));

const PHASES = [["warmup", "1 · Warm-up", "A short burst when you get into bed."], ["ease", "2 · Ease down", "While you fall asleep."],
  ["early", "3 · Deep-sleep hours", "The first sleep cycles, when most deep sleep happens."],
  ["late", "4 · Late night", "The rest of the night: it runs until the next phase, so you wake on time."],
  ["prewake", "5 · Before waking", "Warming toward getting up."], ["wake", "6 · Wake", "A short burst at your wake-up time, then off."]];
const SOURCES = { recommended: "Recommended, from sleep research", mine: "Your biorhythm", ai: "AI biorhythm" };
const RULES = { best: "Best (light sleep, in a window)", usual: "Usual Oura wake time",
  sleep_target: "Sleep target (in a window)", fixed: "Fixed time" };
const RULE_SHORT = { best: "best", usual: "usual", sleep_target: "sleep target", fixed: "fixed" };
const PAGES = {
  program: ["Night program", S_MDI.program], mornings: ["Mornings", S_MDI.mornings], limits: ["Limits", S_MDI.limits],
  summary: ["Pop-up and AI", S_MDI.summary],
};

// ha-form is Home Assistant's own form (radio lists, number boxes, time and entity pickers). It loads with HA's
// settings pages; on a page of our own, ask for one of them first.
async function loadHaForm() {
  if (customElements.get("ha-form")) return;
  try {
    if (window.loadCardHelpers) {
      const helpers = await window.loadCardHelpers();
      const c = await helpers.createCardElement({ type: "entities", entities: [] });
      if (c && c.constructor.getConfigElement) await c.constructor.getConfigElement();
    }
  } catch (e) { /* the other way below */ }
  if (!customElements.get("ha-form")) {
    try {
      await customElements.whenDefined("partial-panel-resolver");
      const ppr = document.createElement("partial-panel-resolver");
      const routes = ppr.getRoutes([{ component_name: "config", url_path: "a" }]);
      await routes?.routes?.a?.load?.();
    } catch (e) { /* ha-form may still come */ }
  }
  await Promise.race([customElements.whenDefined("ha-form"), new Promise((r) => setTimeout(r, 8000))]);
}

const STYLE = `
  :host { display: block; min-height: 100vh; background: var(--primary-background-color); color: var(--primary-text-color);
          font-family: var(--ha-font-family-body, Roboto, system-ui, sans-serif); }
  .bar { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: 4px; height: 56px; padding: 0 4px;
         padding-top: env(safe-area-inset-top); background: var(--app-header-background-color, var(--primary-color));
         color: var(--app-header-text-color, #fff); }
  .bar h1 { flex: 1; margin: 0 0 0 8px; font-size: 20px; font-weight: 400; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .ib { width: 48px; height: 48px; border: 0; background: none; color: inherit; border-radius: 50%; cursor: pointer;
        display: inline-flex; align-items: center; justify-content: center; }
  .ib:hover { background: rgba(255,255,255,.12); }
  main { max-width: 640px; margin: 0 auto; padding: 16px 16px calc(96px + env(safe-area-inset-bottom)); box-sizing: border-box; }
  .who { display: flex; gap: 8px; margin: 0 0 14px; flex-wrap: wrap; }
  .chip { border: 1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color);
          border-radius: 18px; padding: 7px 16px; font: inherit; font-size: 14px; cursor: pointer; }
  .chip.on { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color, #fff); }
  .list { background: var(--card-background-color); border-radius: var(--ha-card-border-radius, 12px); overflow: hidden;
          box-shadow: var(--ha-card-box-shadow, 0 1px 2px rgba(0,0,0,.12)); }
  .row { display: flex; align-items: center; gap: 16px; width: 100%; padding: 14px 12px 14px 16px; border: 0; background: none;
         color: inherit; font: inherit; text-align: left; cursor: pointer; border-top: 1px solid var(--divider-color); }
  .row:first-child { border-top: 0; }
  .row:hover { background: rgba(127,127,127,.08); }
  .row .ic { color: var(--secondary-text-color); display: flex; }
  .row .tx { flex: 1; min-width: 0; }
  .row .t1 { font-size: 16px; }
  .row .t2 { font-size: 13px; color: var(--secondary-text-color); margin-top: 2px; }
  .row .ch { color: var(--secondary-text-color); display: flex; }
  .row.bad .t2 { color: var(--error-color, #db4437); }
  .desc { font-size: 14px; color: var(--secondary-text-color); line-height: 1.5; margin: 0 0 12px; }
  .note { display: flex; gap: 10px; align-items: flex-start; font-size: 14px; line-height: 1.45; padding: 12px 14px; border-radius: 10px;
          margin: 12px 0; background: rgba(255,152,0,.12); }
  .note svg { flex: 0 0 auto; color: var(--warning-color, #ff9800); }
  .panel { background: var(--card-background-color); border-radius: var(--ha-card-border-radius, 12px); padding: 8px 16px 16px;
           box-shadow: var(--ha-card-box-shadow, 0 1px 2px rgba(0,0,0,.12)); }
  table { width: 100%; border-collapse: collapse; font-size: 14px; font-variant-numeric: tabular-nums; }
  td { padding: 6px 0; border-bottom: 1px solid var(--divider-color); }
  td.r { text-align: right; }
  .foot { position: fixed; left: 0; right: 0; bottom: 0; z-index: 2; display: flex; justify-content: center;
          padding: 12px 16px calc(12px + env(safe-area-inset-bottom)); background: var(--primary-background-color);
          border-top: 1px solid var(--divider-color); }
  .foot .in { display: flex; align-items: center; gap: 12px; width: 100%; max-width: 640px; }
  .foot .st { flex: 1; font-size: 14px; color: var(--secondary-text-color); }
  .save { border: 0; border-radius: 10px; padding: 11px 26px; font: inherit; font-size: 15px; font-weight: 500; cursor: pointer;
          background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .save:disabled { opacity: .4; cursor: default; }
  .modal { position: fixed; inset: 0; z-index: 10; background: rgba(0,0,0,.45); display: flex; align-items: center; justify-content: center; padding: 16px; }
  .box { background: var(--card-background-color); color: var(--primary-text-color); border-radius: 16px; max-width: 460px; width: 100%;
         padding: 20px; box-sizing: border-box; max-height: 86vh; overflow: auto; }
  .box h2 { margin: 0 0 10px; font-size: 19px; font-weight: 500; }
  .box p, .box li { font-size: 14px; line-height: 1.5; }
  .box ul { padding-left: 20px; margin: 6px 0; }
  .btns { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; flex-wrap: wrap; }
  .btn { border: 0; border-radius: 10px; padding: 10px 16px; font: inherit; font-size: 14px; font-weight: 500; cursor: pointer;
         background: none; color: var(--primary-color); }
  .btn.main { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .btn.danger { background: var(--error-color, #db4437); color: #fff; }
  .err { color: var(--error-color, #db4437); font-size: 14px; margin: 0 0 12px; }
  .loading { padding: 40px; text-align: center; color: var(--secondary-text-color); }
`;

class SleepClimateSettings extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._view = "root";
    this._errors = {};
    this._onUnload = (e) => { if (this._dirty()) { e.preventDefault(); e.returnValue = ""; } };
  }

  set hass(h) {
    this._hass = h;
    if (!this._started) { this._started = true; this._init(); return; }
    this.shadowRoot.querySelectorAll("ha-form").forEach((f) => { f.hass = h; });
  }
  get hass() { return this._hass; }
  set narrow(v) { this._narrow = v; }
  set route(v) { this._route = v; }
  set panel(v) { this._panel = v; }

  connectedCallback() { window.addEventListener("beforeunload", this._onUnload); }
  disconnectedCallback() { window.removeEventListener("beforeunload", this._onUnload); }

  async _init() {
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><div class="loading">Loading…</div>`;
    await loadHaForm();
    try {
      const r = await this._hass.callWS({ type: "sleep_climate/settings/get" });
      this._sleepers = r.sleepers || [];
    } catch (e) {
      this.shadowRoot.innerHTML = `<style>${STYLE}</style><div class="loading">${sEsc(e.message || "Couldn't load the settings")}</div>`;
      return;
    }
    const want = new URLSearchParams(location.search).get("entry");
    this._pick((this._sleepers.find((s) => s.entry_id === want) || this._sleepers[0] || {}).entry_id);
  }

  _pick(entryId) {
    this._s = this._sleepers.find((s) => s.entry_id === entryId);
    if (this._s) { this._orig = clone(this._s.settings); this._cur = clone(this._s.settings); }
    this._view = "root";
    this._errors = {};
    this._render();
  }

  _dirty() { return !!this._cur && JSON.stringify(this._cur) !== JSON.stringify(this._orig); }

  // ---------- what each part shows on the root ----------
  _unit() { return this._s.unit; }
  _summaryOf(page) {
    const c = this._cur, u = this._unit();
    if (page === "program") {
      const ai = c.source === "ai" ? ` · ${this._provider()}` : "";
      return `${SOURCES[c.source] || SOURCES.mine}${ai}`;
    }
    if (page === "mornings") {
      const one = (k, label) => {
        const r = (c.mornings || {})[k] || { type: "usual" };
        const t = (x) => (x || "").slice(0, 5);
        if (r.type === "fixed") return `${label} ${t(r.time)}`;
        if (r.type === "usual") return `${label} usual time`;
        return `${label} ${RULE_SHORT[r.type]} ${t(r.earliest)}–${t(r.latest)}`;
      };
      return `${one("weekday", "Weekdays")} · ${one("weekend", "weekends")}`;
    }
    if (page === "limits") {
      const h = Math.floor(c.length / 60), m = c.length % 60;
      const temps = c.temp_min != null || c.temp_max != null ? ` · ${c.temp_min ?? "…"}–${c.temp_max ?? "…"}${u}` : "";
      const fan = this._s.has_fan ? ` · fan ${c.fan_min}–${c.fan_max}%` : "";
      return `${h} h${m ? ` ${m} min` : ""} without a wake-up${temps}${fan}`;
    }
    const pop = !c.popup ? "Pop-up off" : c.popup_to === "people" ? "Pop-up: whoever started it, or the people picked" : "Pop-up: whoever started it";
    return `${pop} · AI: ${c.ai_task_entity ? this._provider(c.ai_task_entity) : "none"}`;
  }
  _provider(id) {
    const t = this._s.ai_tasks.find((x) => x.entity_id === (id || this._cur.ai_task_entity)) || this._s.ai_tasks[0];
    return t ? t.provider : "no AI set up";
  }

  // ---------- pages ----------
  _render() {
    const root = this.shadowRoot;
    if (!this._s) {
      root.innerHTML = `<style>${STYLE}</style><div class="bar"><button class="ib x" aria-label="Close">${sIcon(S_MDI.close)}</button><h1>Sleep Climate</h1></div>
        <main><p class="desc">No Sleep Climate sleeper is set up yet: add the integration under Settings › Devices &amp; services.</p></main>`;
      root.querySelector(".x").addEventListener("click", () => this._close());
      return;
    }
    const v = this._view;
    const sub = v !== "root";
    const title = v === "root" ? "Sleep Climate settings" : v === "biorhythm" ? `${this._s.title}'s biorhythm` : PAGES[v][0];
    root.innerHTML = `<style>${STYLE}</style>
      <div class="bar">
        <button class="ib nav" aria-label="${sub ? "Back" : "Close"}">${sIcon(sub ? S_MDI.back : S_MDI.close)}</button>
        <h1>${sEsc(title)}</h1>
      </div>
      <main>${sub ? this._subHtml(v) : this._rootHtml()}</main>
      ${sub ? "" : `<div class="foot"><div class="in"><span class="st">${this._dirty() ? "Unsaved changes" : (this._saved ? "Saved" : "")}</span>
        <button class="save" ${this._dirty() && !this._busy ? "" : "disabled"}>${this._busy ? "Saving…" : "Save"}</button></div></div>`}`;
    root.querySelector(".nav").addEventListener("click", () => (sub ? this._back() : this._close()));
    if (!sub) {
      root.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => this._switchTo(b.dataset.e)));
      root.querySelectorAll(".row[data-p]").forEach((b) => b.addEventListener("click", () => this._go(b.dataset.p)));
      root.querySelector(".save").addEventListener("click", () => this._save());
    } else {
      this._mountForms(v);
      root.querySelectorAll(".row[data-p]").forEach((b) => b.addEventListener("click", () => this._go(b.dataset.p)));
    }
  }

  _rootHtml() {
    const who = this._sleepers.length > 1 ? `<div class="who">${this._sleepers.map((s) =>
      `<button class="chip ${s.entry_id === this._s.entry_id ? "on" : ""}" data-e="${s.entry_id}">${sEsc(s.title)}</button>`).join("")}</div>` : "";
    const err = Object.keys(this._errors).length ? `<p class="err">Not saved: fix the parts marked below.</p>` : "";
    const rows = Object.entries(PAGES).map(([k, [t, ic]]) => `
      <button class="row ${this._errors[k] ? "bad" : ""}" data-p="${k}">
        <span class="ic">${sIcon(ic)}</span>
        <span class="tx"><div class="t1">${sEsc(t)}</div><div class="t2">${sEsc(this._errors[k] || this._summaryOf(k))}</div></span>
        <span class="ch">${sIcon(S_MDI.chevron)}</span></button>`).join("");
    return `${who}${err}<div class="list">${rows}</div>`;
  }

  _subHtml(v) {
    const c = this._cur, u = this._unit();
    if (v === "program") {
      let extra = "";
      if (c.source === "mine") {
        extra = `<div class="list" style="margin-top:12px"><button class="row" data-p="biorhythm"><span class="tx"><div class="t1">Edit your biorhythm</div>
          <div class="t2">What your bed runs on an ordinary night, phase by phase</div></span><span class="ch">${sIcon(S_MDI.chevron)}</span></button></div>`;
      } else if (c.source === "recommended") {
        extra = `<p class="desc" style="margin-top:14px">Built from the sleep studies in the library, for your kind of bed:</p>
          <div class="panel"><table>${this._s.recommended.map((st) => `<tr><td>${sEsc(st.label)}</td>
          <td class="r">${st.temp}${u}${st.fan != null ? ` · fan ${st.fan}%` : ""}</td><td class="r">${st.minutes == null ? "rest of the night" : `${st.minutes} min`}</td></tr>`).join("")}</table></div>`;
      } else if (c.source === "ai") {
        extra = `<p class="desc" style="margin-top:14px">Each day ${sEsc(this._provider())} designs the whole night from your recent Oura nights and the studies, inside your limits. Your current program is its fallback.</p>`;
      }
      const noAi = this._s.ai_tasks.length ? "" : `<div class="note">${sIcon(S_MDI.alert, 20)}<span>The AI biorhythm appears here once an AI is set up in Home Assistant: add an AI provider with an AI task (OpenAI, Anthropic, Google Gemini, Ollama, …) under Settings › Devices &amp; services.</span></div>`;
      return `<p class="desc">How your nights are set. The first two are fine-tuned each night with a few small, capped changes from your Oura data.</p>
        <div class="panel"><ha-form data-f="program"></ha-form></div>${noAi}${extra}`;
    }
    if (v === "biorhythm") {
      return `<p class="desc">Enter what your bed runs on an ordinary night, without any changes (if your bed's app has a saved program, such as a biorhythm or a schedule, copy its steps). Set a phase to 0 minutes to skip it.</p>
        <div class="panel"><ha-form data-f="biorhythm"></ha-form></div>`;
    }
    if (v === "mornings") {
      return `<p class="desc">When the night program ends. <b>Best</b> picks the time in your window that most often finds you in light sleep (from your Oura history); <b>usual</b> is your usual Oura wake time; <b>sleep target</b> gives you enough sleep, kept in the window; <b>fixed</b> is always the same time.</p>
        <div class="panel"><ha-form data-f="mornings"></ha-form></div>`;
    }
    if (v === "limits") {
      return `<p class="desc">The night's length when there's no wake-up time, the coolest and warmest temperatures the program may use (empty: the bed's own limits), the fan range for the night, and an optional bedroom temperature sensor.</p>
        <div class="panel"><ha-form data-f="limits"></ha-form></div>`;
    }
    const noAi = this._s.ai_tasks.length ? "" : `<div class="note">${sIcon(S_MDI.alert, 20)}<span>No AI is set up in Home Assistant yet: add an AI provider with an AI task under Settings › Devices &amp; services to get the AI note and the AI biorhythm.</span></div>`;
    return `<p class="desc">When a program starts, a pop-up shows tonight's program, why, and the studies behind it. With an AI task, it adds one or two sentences on what changes tonight and why (only tonight's plan is sent).</p>
      <div class="panel"><ha-form data-f="summary"></ha-form></div>${noAi}`;
  }

  // ---------- the forms (ha-form): schema and data for each page, and back ----------
  _form(v) {
    const c = this._cur, u = this._unit(), fan = this._s.has_fan;
    const opts = (o) => Object.entries(o).map(([value, label]) => ({ value, label }));
    const num = (min, max, step, unit) => ({ number: { min, max, step, mode: "box", unit_of_measurement: unit } });
    const tlo = u === "°C" ? 4 : 40, thi = u === "°C" ? 50 : 120, tst = u === "°C" ? 0.5 : 1;
    if (v === "program") {
      const src = { ...SOURCES };
      if (!this._s.ai_tasks.length) delete src.ai;
      return { schema: [{ name: "source", required: true, selector: { select: { options: opts(src), mode: "list" } } }],
        data: { source: c.source }, labels: { source: "Night program" } };
    }
    if (v === "biorhythm") {
      const by = Object.fromEntries((c.program || []).map((s) => [s.key, s]));
      const schema = PHASES.map(([key, title, help]) => ({
        type: "expandable", name: key, title, description: help, expanded: true, flatten: false,
        schema: [{ name: "temp", required: true, selector: num(tlo, thi, tst, u) },
          ...(fan ? [{ name: "fan", required: true, selector: num(0, 100, 5, "%") }] : []),
          ...(key === "late" ? [] : [{ name: "minutes", required: true, selector: num(0, 600, 1, "min") }])] }));
      const data = Object.fromEntries(PHASES.map(([key]) => {
        const s = by[key] || {};
        return [key, { temp: s.temp, ...(fan ? { fan: s.fan ?? 35 } : {}), ...(key === "late" ? {} : { minutes: s.minutes ?? 0 }) }];
      }));
      return { schema, data, labels: { temp: "Temperature", fan: "Fan", minutes: "Minutes" } };
    }
    if (v === "mornings") {
      const schema = [], data = {}, labels = {};
      for (const [k, label] of [["weekday", "Weekdays"], ["weekend", "Weekends"]]) {
        const r = (c.mornings || {})[k] || { type: "usual" };
        schema.push({ name: `${k}_rule`, required: true, selector: { select: { options: opts(RULES), mode: "dropdown" } } });
        labels[`${k}_rule`] = label;
        data[`${k}_rule`] = r.type;
        if (r.type === "fixed") {
          schema.push({ name: `${k}_time`, selector: { time: { no_second: true } }, required: true });
          labels[`${k}_time`] = `${label}: wake-up time`;
          data[`${k}_time`] = r.time ? `${r.time}:00` : "07:00:00";
        } else if (r.type !== "usual") {
          schema.push({ name: `${k}_earliest`, selector: { time: { no_second: true } }, required: true }, { name: `${k}_latest`, selector: { time: { no_second: true } }, required: true });
          labels[`${k}_earliest`] = `${label}: earliest`;
          labels[`${k}_latest`] = `${label}: latest`;
          data[`${k}_earliest`] = r.earliest ? `${r.earliest}:00` : "06:00:00";
          data[`${k}_latest`] = r.latest ? `${r.latest}:00` : "07:00:00";
        }
      }
      return { schema, data, labels };
    }
    if (v === "limits") {
      const schema = [
        { name: "length", required: true, selector: num(240, 720, 5, "min") },
        { name: "temp_min", selector: num(tlo, thi, tst, u) },
        { name: "temp_max", selector: num(tlo, thi, tst, u) },
        ...(fan ? [{ name: "fan_min", required: true, selector: num(0, 100, 5, "%") },
          { name: "fan_max", required: true, selector: num(0, 100, 5, "%") }] : []),
        { name: "room_sensor", selector: { entity: { domain: "sensor", device_class: "temperature" } } },
      ];
      const data = { length: c.length, temp_min: c.temp_min ?? undefined, temp_max: c.temp_max ?? undefined, room_sensor: c.room_sensor || undefined,
        ...(fan ? { fan_min: c.fan_min, fan_max: c.fan_max } : {}) };
      return { schema, data, labels: { length: "Night length without a wake-up time", temp_min: "Coolest night temperature (optional)",
        temp_max: "Warmest night temperature (optional)", fan_min: "Night fan: lowest", fan_max: "Night fan: highest", room_sensor: "Bedroom temperature sensor (optional)" } };
    }
    const schema = [
      { name: "popup", selector: { boolean: {} } },
      { name: "popup_to", required: true, selector: { select: { options: [
        { value: "starter", label: "The person who started it (everyone, when an automation or voice assistant starts it)" },
        { value: "people", label: "The person who started it; for automations and voice assistants, the people below" }], mode: "list" } } },
      ...(c.popup_to === "people" ? [{ name: "popup_people", selector: { entity: { domain: "person", multiple: true } } }] : []),
      { name: "ai_task_entity", selector: { entity: { domain: "ai_task", read_only: !this._s.ai_tasks.length } } },
    ];
    return { schema, data: { popup: c.popup, popup_to: c.popup_to, popup_people: c.popup_people || [], ai_task_entity: c.ai_task_entity || undefined },
      labels: { popup: "Pop-up when a program starts", popup_to: "Show the pop-up to", popup_people: "People",
        ai_task_entity: "AI task (AI note and AI biorhythm)" } };
  }

  _mountForms(v) {
    const el = this.shadowRoot.querySelector("ha-form");
    if (!el) return;
    const f = this._form(v);
    el.hass = this._hass;
    el.data = f.data;
    el.schema = f.schema;
    el.computeLabel = (s) => f.labels[s.name] ?? s.title ?? s.name;
    el.addEventListener("value-changed", (e) => this._changed(v, e.detail.value));
  }

  // A change on a page: kept here at once (Save on the root stores it).
  _changed(v, val) {
    const c = this._cur;
    if (v === "program") {
      if (val.source === c.source) return;
      if (val.source === "ai" && this._orig.source !== "ai") { this._askAi(); return; }
      c.source = val.source;
      this._render();
      return;
    }
    if (v === "biorhythm") {
      c.program = PHASES.map(([key]) => {
        const old = (c.program || []).find((s) => s.key === key) || { key };
        const x = val[key] || {};
        return { ...old, key, temp: x.temp ?? old.temp, fan: this._s.has_fan ? (x.fan ?? old.fan ?? null) : null,
          minutes: key === "late" ? null : (x.minutes ?? old.minutes ?? 0) };
      });
      return;
    }
    if (v === "mornings") {
      const before = JSON.stringify(Object.fromEntries(["weekday", "weekend"].map((k) => [k, (c.mornings[k] || {}).type])));
      const t = (x) => (x || "").slice(0, 5);
      c.mornings = Object.fromEntries(["weekday", "weekend"].map((k) => {
        const typ = val[`${k}_rule`] || "usual";
        if (typ === "fixed") return [k, { type: "fixed", time: t(val[`${k}_time`]) || t(val[`${k}_latest`]) || "07:00" }];
        if (typ === "usual") return [k, { type: "usual" }];
        return [k, { type: typ, earliest: t(val[`${k}_earliest`]) || "06:00", latest: t(val[`${k}_latest`]) || "07:00" }];
      }));
      const after = JSON.stringify(Object.fromEntries(["weekday", "weekend"].map((k) => [k, c.mornings[k].type])));
      if (before !== after) this._render();  // a different rule asks for different times
      return;
    }
    if (v === "limits") {
      Object.assign(c, { length: val.length, temp_min: val.temp_min ?? null, temp_max: val.temp_max ?? null, room_sensor: val.room_sensor || null });
      if (this._s.has_fan) Object.assign(c, { fan_min: val.fan_min, fan_max: val.fan_max });
      return;
    }
    const people = c.popup_to;
    Object.assign(c, { popup: !!val.popup, popup_to: val.popup_to || "starter", popup_people: val.popup_people || [], ai_task_entity: val.ai_task_entity || null });
    if (people !== c.popup_to) this._render();
  }

  // ---------- navigation ----------
  _go(page) { this._view = page; this._saved = false; this._render(); window.scrollTo(0, 0); }
  _back() { this._view = this._view === "biorhythm" ? "program" : "root"; this._render(); }

  _switchTo(entryId) {
    if (entryId === this._s.entry_id) return;
    if (!this._dirty()) { this._pick(entryId); return; }
    this._confirm("Discard your changes?", `<p>You changed ${sEsc(this._s.title)}'s settings without saving them.</p>`,
      [["Keep editing", "btn"], ["Discard", "btn danger", () => this._pick(entryId)]]);
  }

  _close() {
    const leave = () => {
      window.removeEventListener("beforeunload", this._onUnload);
      if (history.length > 1) history.back();
      else {
        history.replaceState(null, "", "/config/integrations/integration/sleep_climate");
        window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: true } }));
      }
    };
    if (!this._dirty()) { leave(); return; }
    this._confirm("Discard your changes?", "<p>Your changes will be lost. Choose Save first to keep them.</p>",
      [["Keep editing", "btn"], ["Discard", "btn danger", leave]]);
  }

  _confirm(title, html, buttons) {
    const m = document.createElement("div");
    m.className = "modal";
    m.innerHTML = `<div class="box" role="alertdialog" aria-label="${sEsc(title)}"><h2>${sEsc(title)}</h2>${html}
      <div class="btns">${buttons.map(([label, cls], i) => `<button class="${cls}" data-i="${i}">${sEsc(label)}</button>`).join("")}</div></div>`;
    m.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { m.remove(); const fn = buttons[+b.dataset.i][2]; fn && fn(); }));
    this.shadowRoot.appendChild(m);
    m.querySelector(".btn.main, .btn.danger")?.focus();
  }

  // Turning the AI biorhythm on: what goes to which provider, first.
  _askAi() {
    const p = sEsc(this._provider()), n = sEsc(this._s.title);
    this._confirm(`Send ${this._s.title}'s sleep data to ${this._provider()}?`, `
      <div class="note">${sIcon(S_MDI.alert, 20)}<span>The AI biorhythm sends ${n}'s sleep data to <b>${p}</b> every day, so it can design the night.</span></div>
      <ul><li>The last 14 nights from Oura: bed and wake times, time to fall asleep, deep sleep, REM, time awake, efficiency, heart rate, HRV and body temperature</li>
      <li>The newest 3 nights' sleep stages, 5 minutes at a time</li>
      <li>The name you entered, your program, your limits and the bedroom temperature</li></ul>
      <p>It leaves Home Assistant and is handled under ${p}'s own terms. Oura's API agreement also restricts giving Oura data to AI models. You can switch back any time.</p>`,
      [["Cancel", "btn", () => this._render()], ["Send it and turn on", "btn main", () => { this._cur.source = "ai"; this._render(); }]]);
  }

  async _save() {
    if (!this._dirty() || this._busy) return;
    this._busy = true;
    this._render();
    try {
      const r = await this._hass.callWS({ type: "sleep_climate/settings/save", entry_id: this._s.entry_id, settings: this._cur });
      if (r.ok) {
        const i = this._sleepers.findIndex((s) => s.entry_id === this._s.entry_id);
        this._sleepers[i] = r.sleeper;
        this._s = r.sleeper;
        this._orig = clone(r.sleeper.settings);
        this._cur = clone(r.sleeper.settings);
        this._errors = {};
        this._saved = true;
      } else {
        this._errors = r.errors || {};
      }
    } catch (e) {
      this._errors = { program: e.message || "Couldn't save" };
    }
    this._busy = false;
    this._render();
  }
}

if (!customElements.get("sleep-climate-settings")) customElements.define("sleep-climate-settings", SleepClimateSettings);
