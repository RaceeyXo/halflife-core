/* Half-Life Index: renders data/study.json. Plain SVG, no dependencies. */
"use strict";

const SVG = "http://www.w3.org/2000/svg";
const CAUSES = [
  ["fade", "Fade", "Under $100 of volume a day for the quiet-run length"],
  ["collapse", "Collapse", "Price at or below 5% of its peak"],
  ["rug", "Rug", "A collapse with an 80%+ fall in one day"],
  ["stillborn", "Stillborn", "Never had a $100 day before it died"],
];
const DEX = {
  pumpswap: ["pump.fun / PumpSwap", 1], meteora: ["Meteora", 2], raydium: ["Raydium", 3],
  orca: ["Orca", 4], stonkfun: ["stonkfun", 5], other: ["Other venues", 6],
};
const TRAITS = {
  log_day1_volume: "Day-1 volume (per 10× more)",
  log_day1_range: "Day-1 price range (per 10× wider)",
  quote_is_stable: "Paired with USDC or USDT",
  dex_pumpswap: "Launched on pump.fun / PumpSwap",
  dex_raydium: "Launched on Raydium",
  dex_meteora: "Launched on Meteora",
  dex_stonkfun: "Launched on stonkfun",
  weekend_launch: "Launched on a weekend",
};
const HORIZON_WORDS = { 1: "one day", 3: "three days", 7: "a week", 30: "a month", 90: "three months" };

let DATA = null;

// ------------------------------------------------------------------ helpers
const $ = (id) => document.getElementById(id);
const series = (i) => `var(--series-${i})`;
const pct = (x, d = 1) => (x == null || !isFinite(x) ? "–" : `${(x * 100).toFixed(d)}%`);
const num = (x) => (x == null ? "–" : Number(x).toLocaleString("en-US"));
const utc = (iso) => (iso ? `${iso.slice(0, 16).replace("T", " ")} UTC` : "–");
const days = (x) => (x == null ? "–" : `${+x.toFixed(1)} day${x === 1 ? "" : "s"}`);

function el(tag, attrs = {}, parent = null, text = null) {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text != null) n.textContent = text;
  if (parent) parent.appendChild(n);
  return n;
}

function svgFor(container, height, label) {
  container.innerHTML = "";
  const width = Math.max(container.clientWidth, 280);
  const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label }, container);
  return { svg, width, height };
}

function empty(container, message) {
  container.innerHTML = `<p class="empty">${message}</p>`;
}

function table(container, headers, rows) {
  const head = `<tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr>`;
  const body = rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("");
  container.innerHTML = `<table>${head}${body}</table>`;
}

function legend(container, items, kind = "swatch") {
  container.innerHTML = items
    .map(([label, color]) => `<span class="key"><span class="${kind}" style="background:${color}"></span>${label}</span>`)
    .join("");
}

const tip = $("tooltip");
function showTip(evt, html) {
  tip.innerHTML = html;
  tip.hidden = false;
  const pad = 14, r = tip.getBoundingClientRect();
  let x = evt.clientX + pad, y = evt.clientY + pad;
  if (x + r.width > window.innerWidth - 8) x = evt.clientX - r.width - pad;
  if (y + r.height > window.innerHeight - 8) y = evt.clientY - r.height - pad;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
}
const hideTip = () => { tip.hidden = true; };
const tipRow = (color, text) => `<div class="t-row"><span class="swatch" style="background:${color}"></span>${text}</div>`;

function niceDayStep(max) {
  for (const s of [0.5, 1, 2, 5, 7, 14, 30, 60]) if (max / s <= 8) return s;
  return 90;
}

// A KM curve as step points from day 0 to the end of follow-up.
function steps(summary) {
  const pts = [{ t: 0, s: 1, lo: 1, hi: 1, risk: summary.n }];
  for (const p of summary.curve) pts.push({ t: p.t, s: p.survival, lo: p.lower, hi: p.upper, risk: p.at_risk });
  const end = summary.max_follow_up_days;
  const last = pts[pts.length - 1];
  if (end > last.t) pts.push({ ...last, t: end });
  return pts;
}
const at = (pts, t) => { let v = pts[0]; for (const p of pts) { if (p.t <= t) v = p; else break; } return v; };

// ------------------------------------------------------------------ hero + tiles
function renderHero(o) {
  const hs = Object.keys(o.survival_at).map(Number).sort((a, b) => b - a);
  const h = hs.find((k) => o.survival_at[k].s != null);
  if (h == null) {
    $("hero-figure").textContent = "–";
    $("hero-caption").textContent = "No survival horizon is observable yet.";
    return;
  }
  const v = o.survival_at[h];
  // Near 0% or 100%, whole percents hide the interval: show one decimal there.
  const d = Math.min(v.s, 1 - v.s) < 0.05 ? 1 : 0;
  $("hero-figure").textContent = pct(1 - v.s, d);
  $("hero-caption").innerHTML =
    `of new Solana tokens were dead within ${HORIZON_WORDS[h] || `${h} days`} of launch ` +
    `<span class="ci">(95% CI ${pct(1 - v.upper, d)}–${pct(1 - v.lower, d)})</span>. ` +
    `${num(o.n)} tokens followed for up to ${days(o.max_follow_up_days)}; ${num(o.deaths)} died.`;
}

function renderTiles(o) {
  const tiles = Object.entries(o.survival_at).map(([h, v]) => {
    const label = `Alive after ${h} day${h === "1" ? "" : "s"}`;
    if (v.s == null) return `<div class="tile"><p class="label">${label}</p><p class="value pending">Not yet observable</p></div>`;
    return `<div class="tile"><p class="label">${label}</p><p class="value">${pct(v.s)}</p>` +
      `<p class="ci">95% CI ${pct(v.lower)}–${pct(v.upper)}</p></div>`;
  });
  const med = o.median_days == null
    ? `<p class="value pending">Not reached yet</p><p class="ci">over half are still alive</p>`
    : `<p class="value">${days(o.median_days)}</p>`;
  tiles.push(`<div class="tile"><p class="label">Median life</p>${med}</div>`);
  $("tiles").innerHTML = tiles.join("");
}

// ------------------------------------------------------------------ survival curves
function renderKM(container, groups, { band = false, label = "Survival curve" } = {}) {
  const { svg, width, height } = svgFor(container, 300, label);
  const m = { l: 44, r: 16, t: 12, b: 36 };
  const W = width - m.l - m.r, H = height - m.t - m.b;
  const xMax = Math.max(1, ...groups.map((g) => g.summary.max_follow_up_days || 0));
  const x = (t) => m.l + (t / xMax) * W;
  const y = (s) => m.t + (1 - s) * H;

  for (const s of [0, 0.25, 0.5, 0.75, 1]) {
    el("line", { class: s === 0 ? "axis" : "grid", x1: m.l, x2: m.l + W, y1: y(s), y2: y(s) }, svg);
    el("text", { x: m.l - 8, y: y(s) + 4, "text-anchor": "end" }, svg, `${s * 100}%`);
  }
  const step = niceDayStep(xMax);
  for (let t = 0; t <= xMax + 1e-9; t += step) {
    el("text", { x: x(t), y: m.t + H + 18, "text-anchor": "middle" }, svg, `${+t.toFixed(1)}`);
  }
  el("text", { x: m.l + W / 2, y: height - 2, "text-anchor": "middle" }, svg, "Days since launch");

  const all = groups.map((g) => ({ ...g, pts: steps(g.summary) }));
  for (const g of all) {
    const p = g.pts;
    if (band) {
      let d = `M${x(p[0].t)},${y(p[0].hi)}`;
      for (let i = 1; i < p.length; i++) d += `H${x(p[i].t)}V${y(p[i].hi)}`;
      // Back along the lower edge: on [t(i-1), t(i)) the band holds step i-1's value.
      d += `V${y(p[p.length - 1].lo)}`;
      for (let i = p.length - 1; i > 0; i--) d += `V${y(p[i - 1].lo)}H${x(p[i - 1].t)}`;
      el("path", { d: d + "Z", fill: g.color, "fill-opacity": 0.1, stroke: "none" }, svg);
    }
    let d = `M${x(p[0].t)},${y(p[0].s)}`;
    for (let i = 1; i < p.length; i++) d += `H${x(p[i].t)}V${y(p[i].s)}`;
    el("path", { d, fill: "none", stroke: g.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
    const end = p[p.length - 1];
    el("circle", { cx: x(end.t), cy: y(end.s), r: 4, fill: g.color, stroke: "var(--surface-1)", "stroke-width": 2 }, svg);
  }

  const cross = el("line", { class: "crosshair", y1: m.t, y2: m.t + H, visibility: "hidden" }, svg);
  const hit = el("rect", { x: m.l, y: m.t, width: W, height: H, fill: "transparent" }, svg);
  hit.addEventListener("mousemove", (evt) => {
    const box = svg.getBoundingClientRect();
    const px = ((evt.clientX - box.left) / box.width) * width;
    const t = Math.min(xMax, Math.max(0, ((px - m.l) / W) * xMax));
    cross.setAttribute("x1", x(t)); cross.setAttribute("x2", x(t)); cross.setAttribute("visibility", "visible");
    const rows = all.map((g) => {
      const v = at(g.pts, t);
      return tipRow(g.color, `${g.name}: <b>${pct(v.s)}</b> alive (${pct(v.lo)}–${pct(v.hi)}), ${num(v.risk)} at risk`);
    });
    showTip(evt, `<div class="t-title">Day ${t.toFixed(1)}</div>${rows.join("")}`);
  });
  hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
}

function renderOverall(o) {
  $("km-sub").textContent =
    `Share of ${num(o.n)} tokens still alive by age, with a 95% band. ` +
    `Followed for up to ${days(o.max_follow_up_days)}; the curve stops where the data does.`;
  renderKM($("km-chart"), [{ name: "All tokens", color: series(1), summary: o }], {
    band: true, label: `Survival curve for ${o.n} tokens`,
  });
  table($("km-table"), ["Day", "Alive", "95% CI", "At risk"],
    steps(o).map((p) => [p.t, pct(p.s), `${pct(p.lo)}–${pct(p.hi)}`, num(p.risk)]));
}

function renderDex(byDex) {
  const names = Object.keys(byDex.groups || {}).sort((a, b) => (DEX[a]?.[1] ?? 9) - (DEX[b]?.[1] ?? 9));
  const groups = names.map((k) => ({
    name: DEX[k]?.[0] || k, color: series(DEX[k]?.[1] || 6), summary: byDex.groups[k],
  }));
  const lr = byDex.logrank;
  $("dex-sub").textContent = groups.length < 2
    ? `Only ${groups.map((g) => g.name).join(", ") || "no venue"} has 30 or more tokens so far; other venues appear as the sample grows.`
    : `Venues with 30+ tokens. Log-rank test that the curves differ: p = ${lr ? lr.p_value.toPrecision(2) : "–"}.`;
  if (!groups.length) { empty($("dex-chart"), "Not enough tokens per venue yet."); $("dex-legend").innerHTML = ""; return; }
  legend($("dex-legend"), groups.length > 1 ? groups.map((g) => [g.name, g.color]) : [], "line");
  renderKM($("dex-chart"), groups, { band: groups.length === 1, label: "Survival by launch venue" });
  table($("dex-table"), ["Venue", "Tokens", "Deaths", "Alive at 1 day", "Median life"],
    groups.map((g) => [g.name, num(g.summary.n), num(g.summary.deaths),
      pct(g.summary.survival_at["1"]?.s), g.summary.median_days == null ? "not reached" : days(g.summary.median_days)]));
}

// ------------------------------------------------------------------ causes of death
function renderCauses(rows) {
  const present = CAUSES.map((c, i) => [...c, series(i + 1)])
    .filter(([k]) => rows.some((r) => (r[k] || 0) > 0));
  const bins = rows.map((r) => ({ age: r.age_days, parts: present.map(([k]) => r[k] || 0) }))
    .map((b) => ({ ...b, total: b.parts.reduce((a, v) => a + v, 0) }))
    .filter((b) => b.total > 0);
  legend($("cause-legend"), present.map(([, label, , color]) => [label, color]));
  if (!bins.length) { empty($("cause-chart"), "No deaths observed yet."); $("cause-table").innerHTML = ""; return; }

  const { svg, width, height } = svgFor($("cause-chart"), 260, "Deaths by cause and age at death");
  const m = { l: 44, r: 16, t: 20, b: 36 };
  const W = width - m.l - m.r, H = height - m.t - m.b;
  const top = Math.max(...bins.map((b) => b.total));
  const tick = Math.pow(10, Math.floor(Math.log10(top))) * (top / Math.pow(10, Math.floor(Math.log10(top))) > 5 ? 2 : 1);
  const yMax = Math.ceil(top / tick) * tick;
  const y = (v) => m.t + H - (v / yMax) * H;
  for (let v = 0; v <= yMax; v += tick) {
    el("line", { class: v === 0 ? "axis" : "grid", x1: m.l, x2: m.l + W, y1: y(v), y2: y(v) }, svg);
    el("text", { x: m.l - 8, y: y(v) + 4, "text-anchor": "end" }, svg, num(v));
  }
  const band = W / bins.length, bw = Math.min(24, band * 0.6);
  bins.forEach((b, i) => {
    const cx = m.l + band * (i + 0.5), x0 = cx - bw / 2;
    let acc = 0;
    const segs = b.parts.map((v, j) => ({ v, j })).filter((s) => s.v > 0);
    segs.forEach((s, n) => {
      const y1 = y(acc + s.v), y0 = y(acc);
      acc += s.v;
      const isTop = n === segs.length - 1;
      const h = Math.max(0, y0 - y1 - (isTop ? 0 : 2)); // 2px surface gap between segments
      const yy = isTop ? y1 : y1 + 2;
      const r = isTop ? Math.min(4, h) : 0;
      const d = `M${x0},${yy + h}V${yy + r}q0,-${r} ${r},-${r}H${x0 + bw - r}q${r},0 ${r},${r}V${yy + h}Z`;
      const [, label, desc, color] = present[s.j];
      const seg = el("path", { d, fill: color }, svg);
      seg.addEventListener("mousemove", (evt) => showTip(evt,
        `<div class="t-title">Died aged ${b.age} days</div>${tipRow(color, `${label}: <b>${num(s.v)}</b> (${pct(s.v / b.total, 0)} of ${num(b.total)})`)}` +
        `<div style="color:var(--text-secondary)">${desc}</div>`));
      seg.addEventListener("mouseleave", hideTip);
    });
    el("text", { x: cx, y: y(b.total) - 6, "text-anchor": "middle", class: "label-primary" }, svg, num(b.total));
    el("text", { x: cx, y: m.t + H + 18, "text-anchor": "middle" }, svg, b.age);
  });
  el("text", { x: m.l + W / 2, y: height - 2, "text-anchor": "middle" }, svg, "Age at death (days)");
  table($("cause-table"), ["Age at death (days)", ...present.map(([, l]) => l), "Total"],
    bins.map((b) => [b.age, ...b.parts.map(num), num(b.total)]));
}

// ------------------------------------------------------------------ hazard ratios
function renderHR(study) {
  const cox = study.cox_all;
  const out = study.traits_left_out || {};
  const outText = Object.entries(out).map(([k, why]) => `${TRAITS[k] || k} (${why})`);
  $("hr-left-out").textContent = outText.length ? `Left out of the model: ${outText.join("; ")}.` : "";
  if (!cox || !cox.traits.length) { empty($("hr-chart"), "Not enough deaths to fit the model yet."); $("hr-table").innerHTML = ""; return; }
  const rows = cox.traits;
  const narrow = $("hr-chart").clientWidth < 560; // phones: each label on its own line above its row
  const rowH = narrow ? 52 : 36;
  const { svg, width } = svgFor($("hr-chart"), 40 + rows.length * rowH, "Hazard ratios by launch trait");
  const m = { l: narrow ? 12 : Math.min(240, width * 0.42), r: 20, t: 8, b: 32 };
  const W = width - m.l - m.r;
  const lo = Math.max(0.05, Math.min(0.5, ...rows.map((r) => r.hr_lower_95 || 1)));
  const hi = Math.min(20, Math.max(2, ...rows.map((r) => r.hr_upper_95 || 1)));
  const x = (v) => m.l + ((Math.log(Math.min(hi, Math.max(lo, v))) - Math.log(lo)) / (Math.log(hi) - Math.log(lo))) * W;
  const H = rows.length * rowH;
  for (const v of [0.05, 0.1, 0.25, 0.5, 1, 2, 4, 10, 20].filter((v) => v >= lo && v <= hi)) {
    el("line", { class: v === 1 ? "axis" : "grid", x1: x(v), x2: x(v), y1: m.t, y2: m.t + H }, svg);
    el("text", { x: x(v), y: m.t + H + 18, "text-anchor": "middle" }, svg, `${v}×`);
  }
  rows.forEach((r, i) => {
    const cy = m.t + (narrow ? 34 : 18) + i * rowH;
    el("text", { x: 0, y: narrow ? cy - 14 : cy + 4, class: "label-primary" }, svg, TRAITS[r.trait] || r.trait);
    el("line", { x1: x(r.hr_lower_95), x2: x(r.hr_upper_95), y1: cy, y2: cy, stroke: series(1), "stroke-width": 2, "stroke-linecap": "round" }, svg);
    const dot = el("circle", { cx: x(r.hazard_ratio), cy, r: 5, fill: series(1), stroke: "var(--surface-1)", "stroke-width": 2 }, svg);
    const hit = el("rect", { x: m.l, y: cy - 16, width: W, height: 32, fill: "transparent" }, svg);
    const html = `<div class="t-title">${TRAITS[r.trait] || r.trait}</div>` +
      `Hazard ratio <b>${r.hazard_ratio.toFixed(2)}×</b><br>95% CI ${r.hr_lower_95.toFixed(2)}–${r.hr_upper_95.toFixed(2)}<br>p = ${r.p.toPrecision(2)}`;
    for (const n of [hit, dot]) {
      n.addEventListener("mousemove", (evt) => showTip(evt, html));
      n.addEventListener("mouseleave", hideTip);
    }
  });
  el("text", { x: m.l + W / 2, y: m.t + H + 32, "text-anchor": "middle" }, svg, "Hazard ratio (log scale; 1× = no difference)");
  svg.setAttribute("viewBox", `0 0 ${width} ${m.t + H + 40}`);
  table($("hr-table"), ["Trait", "Hazard ratio", "95% CI", "p"],
    rows.map((r) => [TRAITS[r.trait] || r.trait, `${r.hazard_ratio.toFixed(2)}×`,
      `${r.hr_lower_95.toFixed(2)}–${r.hr_upper_95.toFixed(2)}`, r.p.toPrecision(2)]));
}

// ------------------------------------------------------------------ Megafilter retention
function ageLabel(h) { return h < 24 ? `${h} hours` : `${Math.round(h / 24)} days`; }

function renderRetention(ret) {
  if (!ret || !ret.by_age || !ret.by_age.length || !ret.by_age[0].per_minute) {
    empty($("ret-chart"), "Retention not measured yet (run scripts/day1_check.py).");
    return;
  }
  const base = ret.by_age[0].per_minute;
  const rows = ret.by_age.map((r) => ({ ...r, share: (r.per_minute || 0) / base }));
  const { svg, width, height } = svgFor($("ret-chart"), 240, "Pools still listed by age, against a two-hour-old cohort");
  const m = { l: 44, r: 16, t: 22, b: 36 };
  const W = width - m.l - m.r, H = height - m.t - m.b;
  const yMax = Math.max(1.25, Math.ceil(Math.max(...rows.map((r) => r.share)) * 4) / 4);
  const y = (v) => m.t + H - (v / yMax) * H;
  for (let v = 0; v <= yMax + 1e-9; v += 0.25) {
    el("line", { class: v === 0 ? "axis" : "grid", x1: m.l, x2: m.l + W, y1: y(v), y2: y(v) }, svg);
    el("text", { x: m.l - 8, y: y(v) + 4, "text-anchor": "end" }, svg, `${Math.round(v * 100)}%`);
  }
  const band = W / rows.length, bw = Math.min(24, band * 0.6);
  rows.forEach((r, i) => {
    const cx = m.l + band * (i + 0.5), x0 = cx - bw / 2, y1 = y(r.share), h = y(0) - y1, rr = Math.min(4, h);
    const d = `M${x0},${y(0)}V${y1 + rr}q0,-${rr} ${rr},-${rr}H${x0 + bw - rr}q${rr},0 ${rr},${rr}V${y(0)}Z`;
    const bar = el("path", { d, fill: series(1) }, svg);
    bar.addEventListener("mousemove", (evt) => showTip(evt,
      `<div class="t-title">Born ${ageLabel(r.hours_ago)} ago</div>${num(r.pools)} pools listed over ${r.minutes_covered} minutes of births` +
      `<br>${r.per_minute} per minute, <b>${pct(r.share, 0)}</b> of the 2-hour rate`));
    bar.addEventListener("mouseleave", hideTip);
    el("text", { x: cx, y: y1 - 6, "text-anchor": "middle", class: "label-primary" }, svg, pct(r.share, 0));
    el("text", { x: cx, y: m.t + H + 18, "text-anchor": "middle" }, svg, ageLabel(r.hours_ago));
  });
  el("text", { x: m.l + W / 2, y: height - 2, "text-anchor": "middle" }, svg, "Age of the birth cohort when listed");
  $("ret-note").textContent =
    `Measured ${utc(ret.measured_at)} on one-hour birth windows; single windows swing with launch ` +
    `rates by hour, so read the shape, not the exact values. A study that reads cohorts weeks later sees mostly survivors.`;
  table($("ret-table"), ["Cohort age", "Pools listed", "Minutes of births", "Per minute", "vs 2 hours"],
    rows.map((r) => [ageLabel(r.hours_ago), num(r.pools), r.minutes_covered, r.per_minute, pct(r.share, 0)]));
}

// ------------------------------------------------------------------ method, limits, verify
function renderMethod(study, meta) {
  const r = study.rules;
  $("rules").textContent =
    `Fade: under $${r.min_daily_volume_usd} of volume a day for ${r.quiet_days} days in a row. ` +
    `Collapse: price at or below ${r.collapse_fraction * 100}% of its peak; a rug if it fell ${r.rug_one_day_drop * 100}%+ in one day. ` +
    `Stillborn: any of these in a token that never had a $${r.min_daily_volume_usd} day. Death is the first day a rule fires.`;
  const o = study.overall;
  const limits = [
    `Followed for at most ${days(o.max_follow_up_days)} so far. Survival beyond that is shown as not yet observable, never extrapolated.`,
    `A token counts as faded after ${r.quiet_days} quiet days, not 7, so deaths are observable before the deadline. On 265 older pools, 10% of tokens quiet for 3 days later traded over $1,000 on 3+ days, against 5% after 7 days.`,
    `Tokens with a pool older than their captured launch pool are left out: their real birth is unknown.`,
    `A fade takes ${r.quiet_days} days to confirm, so each token's last ${r.quiet_days - 1} days are left out, for every cause of death. Counting them would make tokens that had just gone quiet look like survivors.`,
    ...(study.cohort ? [`Tokens born ${utc(study.cohort.born_from)} to ${utc(study.cohort.born_to)}. A few days of launches, so results can differ in other market conditions.`] : []),
    ...(study.validation ? [`The model ranks tokens well on newer launches (C-index ${study.validation.c_index_test.toFixed(2)}, flattered because launch-day volume also decides whether a token is stillborn), but its survival probabilities run far too high. Read the hazard ratios as directions, not odds.`] : []),
    `A launch trait enters the model only with ${study.model_spec.min_trait_tokens}+ tokens and ${study.model_spec.min_trait_deaths}+ deaths on each side.`,
  ];
  $("limits").innerHTML = limits.map((t) => `<li>${t}</li>`).join("");
  $("sha").textContent = meta.study_sha256;
  $("memo").innerHTML = meta.memo_tx
    ? `Written to Solana in a Memo transaction: <a href="https://solscan.io/tx/${meta.memo_tx}">${meta.memo_tx.slice(0, 16)}…</a>`
    : "Hash the downloaded file yourself to check it is the one shown here.";
  $("generated").textContent = `Study generated ${utc(study.generated_at)}.`;
}

// ------------------------------------------------------------------ main
function render() {
  if (!DATA) return;
  const { study, retention, meta } = DATA;
  renderHero(study.overall);
  renderTiles(study.overall);
  renderOverall(study.overall);
  renderCauses(study.causes_of_death || []);
  renderDex(study.by_dex || { groups: {} });
  renderHR(study);
  renderRetention(retention);
  renderMethod(study, meta);
}

async function load() {
  try {
    const get = (p) => fetch(p, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null));
    const [study, retention, meta] = await Promise.all([get("data/study.json"), get("data/retention.json"), get("data/meta.json")]);
    if (!study) throw new Error("data/study.json not found");
    DATA = { study, retention, meta: meta || {} };
    render();
  } catch (err) {
    $("hero-caption").textContent = `Could not load the study: ${err.message}`;
  }
}

let resizeTimer;
window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(render, 150); });
load();
