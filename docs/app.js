/* Half-Life Index: renders data/study.json, registry.json and retention.json as a bento
   dashboard. Plain SVG, no dependencies. */
"use strict";

const SVG = "http://www.w3.org/2000/svg";
const ORANGE = "var(--orange)";
const CAUSES = [
  ["fade", "Fade", "Under $100 of volume a day for the quiet-run length"],
  ["stillborn", "Stillborn", "Never had a $100 day before it died"],
  ["rug", "Rug", "A collapse with an 80%+ fall in one day"],
  ["collapse", "Collapse", "Price at or below 5% of its peak"],
];
const DEX = {
  pumpswap: ["pump.fun / PumpSwap", "P"], meteora: ["Meteora", "M"], raydium: ["Raydium", "R"],
  orca: ["Orca", "O"], stonkfun: ["stonkfun", "S"], other: ["Other venues", "+"],
};
const BANDS = {
  day1_vol_under_10k: "Under $10k on day 1",
  day1_vol_10k_100k: "$10k to $100k on day 1",
  day1_vol_over_100k: "Over $100k on day 1",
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
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

let DATA = null;

// ------------------------------------------------------------------ helpers
const $ = (id) => document.getElementById(id);
const pct = (x, d = 1) => (x == null || !isFinite(x) ? "–" : `${(x * 100).toFixed(d)}%`);
const num = (x) => (x == null ? "–" : Number(x).toLocaleString("en-US"));
const compact = (x) => (x >= 1e6 ? `${(x / 1e6).toFixed(1)}M` : x >= 1e3 ? `${(x / 1e3).toFixed(1)}K` : `${x}`);
const days = (x) => (x == null ? "–" : `${+x.toFixed(1)} day${x === 1 ? "" : "s"}`);
const utc = (iso) => (iso ? `${iso.slice(0, 16).replace("T", " ")} UTC` : "–");
const dayMonth = (iso) => { const d = new Date(iso); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; };
const dayRange = (a, b) => {
  const x = new Date(a), y = new Date(b);
  return x.getUTCMonth() === y.getUTCMonth() ? `${x.getUTCDate()}–${dayMonth(b)}` : `${dayMonth(a)} – ${dayMonth(b)}`;
};
// Near 0% or 100%, whole percents hide the interval: one decimal there.
const digits = (s) => (Math.min(s, 1 - s) < 0.05 ? 1 : 0);

function el(tag, attrs = {}, parent = null, text = null) {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text != null) n.textContent = text;
  if (parent) parent.appendChild(n);
  return n;
}

function svgFor(container, height, label) {
  container.innerHTML = "";
  const width = Math.max(container.clientWidth, 240);
  const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label }, container);
  return { svg, width, height };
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
function hover(node, html) {
  node.addEventListener("mousemove", (evt) => showTip(evt, html));
  node.addEventListener("mouseleave", hideTip);
}

// Segmented meter: five rounded segments of 20% each, filled to `share`.
function segs(share) {
  return `<div class="segs" aria-hidden="true">${[0, 1, 2, 3, 4].map((i) => {
    const f = Math.max(0, Math.min(1, share * 5 - i));
    return `<i>${f > 0 ? `<b style="width:${(f * 100).toFixed(1)}%"></b>` : ""}</i>`;
  }).join("")}</div>`;
}

function deadWithin(summary, h) {
  const v = summary.survival_at[String(h)];
  return v && v.s != null ? { s: 1 - v.s, lo: 1 - v.upper, hi: 1 - v.lower } : null;
}

// A KM curve as step points from day 0 to the end of follow-up.
function steps(summary) {
  const pts = [{ t: 0, s: 1, lo: 1, hi: 1, risk: summary.n }];
  for (const p of summary.curve) pts.push({ t: p.t, s: p.survival, lo: p.lower, hi: p.upper, risk: p.at_risk });
  const end = summary.max_follow_up_days, last = pts[pts.length - 1];
  if (end > last.t) pts.push({ ...last, t: end });
  return pts;
}
const at = (pts, t) => { let v = pts[0]; for (const p of pts) { if (p.t <= t) v = p; else break; } return v; };

// ------------------------------------------------------------------ row 1: headline panel
function renderHero(study) {
  const o = study.overall;
  const hs = Object.keys(o.survival_at).map(Number).sort((a, b) => b - a);
  const h = hs.find((k) => o.survival_at[k].s != null);
  if (h == null) {
    $("hero-caption").textContent = "No survival horizon is observable yet.";
  } else {
    const v = deadWithin(o, h), d = digits(v.s);
    $("hero-figure").textContent = pct(v.s, d);
    $("hero-caption").innerHTML =
      `of new Solana tokens were dead within ${HORIZON_WORDS[h] || `${h} days`} of launch ` +
      `(95% CI ${pct(v.lo, d)}–${pct(v.hi, d)}).`;
  }
  const born = study.cohort ? dayRange(study.cohort.born_from, study.cohort.born_to) : "–";
  $("hero-foot").innerHTML =
    `<span>Born <b>${born}</b></span><span><b>${num(o.n)}</b> tokens</span><span><b>${days(o.max_follow_up_days)}</b> followed</span>`;

  $("study-pill").textContent = `Study · ${dayMonth(study.generated_at)}`;
  $("cohort-n").textContent = num(o.n);
  $("cohort-born").textContent = study.cohort ? `tokens born ${born}` : "tokens";
  $("follow-days").textContent = days(o.max_follow_up_days);
  const share = Math.min(1, o.max_follow_up_days / 7);
  $("follow-bar").style.width = `${share * 100}%`;
  $("follow-tick").style.left = `calc(${share * 100}% - 1px)`;

  $("study-tag").textContent = `${num(o.deaths)} deaths`;
  $("pillars").innerHTML = [1, 3, 7, 30, 90].map((k) => {
    const v = deadWithin(o, k);
    const label = k === 1 ? "1 day" : `${k} days`;
    if (!v) return `<div class="pillar" title="Not yet observable"><span>–</span><span class="what">${label}</span></div>`;
    return `<div class="pillar on" title="Dead within ${label}: ${pct(v.s, 1)} (95% CI ${pct(v.lo, 1)}–${pct(v.hi, 1)})">` +
      `<div class="fill" style="height:${(v.s * 100).toFixed(1)}%"></div>` +
      `<span>${pct(v.s, digits(v.s))}</span><span class="what">${label}</span></div>`;
  }).join("");

  const dead = (study.causes_of_death || []).reduce((acc, r) => {
    for (const [k] of CAUSES) acc[k] = (acc[k] || 0) + (r[k] || 0);
    return acc;
  }, {});
  const stillborn = o.n ? (dead.stillborn || 0) / o.n : 0;
  $("stillborn-pct").textContent = Math.round(stillborn * 100);
  $("stillborn-dots").innerHTML = Array.from({ length: 10 }, (_, i) => `<i class="${i < Math.round(stillborn * 10) ? "on" : ""}"></i>`).join("");
}

function renderBirths(reg) {
  if (!reg) { $("births-chart").innerHTML = ""; return; }
  const hours = reg.births_per_hour;
  const mean = hours.reduce((a, r) => a + r.pools, 0) / hours.length;
  $("births-total").textContent = `${num(reg.pools)} pools`;
  $("births-rate").textContent = num(Math.round(mean));
  $("births-span").textContent = `${dayMonth(reg.first_birth)} to ${dayMonth(reg.last_birth)}`;
  const { svg, width, height } = svgFor($("births-chart"), 64, "Solana pools born per hour");
  const max = Math.max(...hours.map((r) => r.pools));
  const step = width / hours.length, bw = Math.max(1.5, Math.min(4, step * 0.45));
  hours.forEach((r, i) => {
    const h = Math.max(3, (r.pools / max) * (height - 4));
    const bar = el("rect", { x: i * step + (step - bw) / 2, y: height - h, width: bw, height: h, rx: bw / 2, fill: ORANGE, opacity: 0.85 }, svg);
    hover(bar, `<div class="t-title">${utc(r.hour)}</div>${num(r.pools)} pools born`);
  });
}

function renderStats(study, reg) {
  const o = study.overall;
  $("stat-pools").textContent = reg ? compact(reg.pools) : "–";
  $("stat-tokens").textContent = compact(o.n);
  $("stat-deaths").textContent = num(o.deaths);
}

function renderMedian(o) {
  $("median-pill").textContent = o.median_days == null ? "Not reached" : days(o.median_days);
  const [lo, hi] = o.median_ci || [];
  $("median-tag").textContent = lo == null ? "half still alive" : `95% CI ${lo}–${hi ?? "?"} d`;
  const v = o.survival_at["1"];
  $("alive1").textContent = v && v.s != null ? (v.s * 100).toFixed(1) : "–";
  $("alive1-note").textContent = v && v.s != null
    ? `95% CI ${pct(v.lower)}–${pct(v.upper)}. Half of all new tokens are dead by day ${o.median_days ?? "?"}.`
    : "";
}

// ------------------------------------------------------------------ row 2: curve, causes, venues
function renderCurve(o) {
  $("curve-tag").textContent = `n = ${num(o.n)}`;
  $("km-sub").textContent = `Share of tokens still alive by age, with a 95% band. The curve stops at ${days(o.max_follow_up_days)}, where the data does.`;
  const { svg, width, height } = svgFor($("km-chart"), 260, `Survival curve for ${o.n} tokens`);
  const m = { l: 34, r: 10, t: 14, b: 26 };
  const W = width - m.l - m.r, H = height - m.t - m.b;
  const xMax = Math.max(1, o.max_follow_up_days);
  const x = (t) => m.l + (t / xMax) * W;
  const y = (s) => m.t + (1 - s) * H;
  for (const s of [0, 0.25, 0.5, 0.75, 1]) {
    el("line", { class: "grid", x1: m.l, x2: m.l + W, y1: y(s), y2: y(s) }, svg);
    el("text", { x: m.l - 8, y: y(s) + 4, "text-anchor": "end" }, svg, `${s * 100}%`);
  }
  for (let t = 0; t <= xMax + 1e-9; t += xMax > 4 ? 1 : 0.5) {
    el("line", { class: "grid", x1: x(t), x2: x(t), y1: m.t, y2: m.t + H, "stroke-dasharray": "3 4" }, svg);
    el("text", { x: x(t), y: m.t + H + 18, "text-anchor": "middle" }, svg, `Day ${+t.toFixed(1)}`);
  }
  const p = steps(o);
  let band = `M${x(p[0].t)},${y(p[0].hi)}`;
  for (let i = 1; i < p.length; i++) band += `H${x(p[i].t)}V${y(p[i].hi)}`;
  band += `V${y(p[p.length - 1].lo)}`;
  for (let i = p.length - 1; i > 0; i--) band += `V${y(p[i - 1].lo)}H${x(p[i - 1].t)}`;
  el("path", { d: band + "Z", fill: "var(--orange-soft)", stroke: "none" }, svg);
  let line = `M${x(p[0].t)},${y(p[0].s)}`;
  for (let i = 1; i < p.length; i++) line += `H${x(p[i].t)}V${y(p[i].s)}`;
  el("path", { d: line, fill: "none", stroke: ORANGE, "stroke-width": 2.5, "stroke-linejoin": "round" }, svg);
  const end = p[p.length - 1];
  el("circle", { cx: x(end.t), cy: y(end.s), r: 5, fill: ORANGE, stroke: "#fff", "stroke-width": 2 }, svg);

  // Marker pills at the two steps that carry the story.
  for (const t of [0.5, 1]) {
    const v = at(p, t);
    if (t > xMax) continue;
    const label = `${pct(v.s, digits(v.s))}`;
    const w = label.length * 6.6 + 14, cx = Math.min(Math.max(x(t), m.l + w / 2), m.l + W - w / 2);
    const cy = Math.max(m.t + 10, y(v.s) - 18);
    el("rect", { x: cx - w / 2, y: cy - 10, width: w, height: 20, rx: 10, fill: t === 1 ? "var(--red)" : "var(--green)" }, svg);
    el("text", { x: cx, y: cy + 4, "text-anchor": "middle", fill: "#fff", style: "fill:#fff;font-weight:500" }, svg, label);
  }

  const cross = el("line", { class: "crosshair", y1: m.t, y2: m.t + H, visibility: "hidden" }, svg);
  const hit = el("rect", { x: m.l, y: m.t, width: W, height: H, fill: "transparent" }, svg);
  hit.addEventListener("mousemove", (evt) => {
    const box = svg.getBoundingClientRect();
    const px = ((evt.clientX - box.left) / box.width) * width;
    const t = Math.min(xMax, Math.max(0, ((px - m.l) / W) * xMax));
    cross.setAttribute("x1", x(t)); cross.setAttribute("x2", x(t)); cross.setAttribute("visibility", "visible");
    const v = at(p, t);
    showTip(evt, `<div class="t-title">Day ${t.toFixed(1)}</div><b>${pct(v.s)}</b> alive <span class="t-dim">(${pct(v.lo)}–${pct(v.hi)})</span><br><span class="t-dim">${num(v.risk)} tokens at risk</span>`);
  });
  hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
}

function renderCauses(rows) {
  const totals = CAUSES.map(([k, label, desc]) => ({ k, label, desc, n: rows.reduce((a, r) => a + (r[k] || 0), 0) }));
  const all = totals.reduce((a, c) => a + c.n, 0);
  if (!all) { $("causes").innerHTML = `<p class="muted small">No deaths observed yet.</p>`; return; }
  $("causes").innerHTML = totals.map((c) =>
    `<div class="seg-row" title="${c.desc}">` +
    `<div class="seg-head"><span class="name"><span class="flag"></span>${c.label}</span>` +
    `<span class="pct">${pct(c.n / all, c.n / all < 0.01 ? 1 : 0)}</span></div>` +
    `${segs(c.n / all)}<p class="muted tiny">${num(c.n)} token${c.n === 1 ? "" : "s"}. ${c.desc}.</p></div>`).join("");
}

function renderVenues(byDex) {
  const groups = Object.entries(byDex.groups || {}).sort((a, b) => b[1].n - a[1].n);
  if (!groups.length) { $("venue-list").innerHTML = `<p class="muted small">Not enough tokens per venue yet.</p>`; return; }
  const lr = byDex.logrank;
  $("venue-list").innerHTML = groups.map(([k, g], i) => {
    const [name, letter] = DEX[k] || [k, k[0].toUpperCase()];
    const alive = g.survival_at["1"].s;
    const tag = `<span class="tag green" title="Alive one day after launch">${pct(alive, 1)} alive</span>`;
    const head = `<span class="badge${i === 0 ? " dark" : ""}">${letter}</span>` +
      `<div><p class="title">${name}</p><p class="sub">${num(g.n)} tokens · ${num(g.deaths)} died</p></div>${tag}`;
    if (i !== 0) return `<div class="venue">${head}</div>`;
    const dead = 1 - alive, on = Math.round(dead * 20);
    return `<div class="venue open">${head}<div class="venue-detail">` +
      `<div class="row-between small"><span class="muted">Dead within a day</span><span class="strong">${pct(dead, 1)}</span></div>` +
      `<div class="load" aria-hidden="true">${Array.from({ length: 20 }, (_, j) => `<i class="${j < on ? "on" : ""}"></i>`).join("")}</div>` +
      `<p class="tiny muted">Alive figures are one day after launch. Venues with 30+ tokens${lr ? `; curves differ, log-rank p = ${lr.p_value.toPrecision(2)}` : ""}.</p>` +
      `</div></div>`;
  }).join("");
}

// ------------------------------------------------------------------ row 3: traits, bands, retention
function renderHR(study) {
  const cox = study.cox_all, out = study.traits_left_out || {};
  const outText = Object.entries(out).map(([k, why]) => `${TRAITS[k] || k} (${why})`);
  $("hr-left-out").textContent = outText.length ? `Left out of the model: ${outText.join("; ")}.` : "";
  const v = study.validation;
  $("cindex-tag").textContent = v ? `C-index ${v.c_index_test.toFixed(2)}` : "";
  if (!cox || !cox.traits.length) { $("hr-chart").innerHTML = `<p class="empty">Not enough deaths to fit the model yet.</p>`; return; }
  const rows = cox.traits;
  const narrow = $("hr-chart").clientWidth < 520, rowH = narrow ? 48 : 34;
  const { svg, width } = svgFor($("hr-chart"), 40 + rows.length * rowH, "Hazard ratios by launch trait");
  const m = { l: narrow ? 8 : Math.min(230, width * 0.4), r: 14, t: 6 };
  const W = width - m.l - m.r, H = rows.length * rowH;
  const lo = Math.max(0.05, Math.min(0.5, ...rows.map((r) => r.hr_lower_95 || 1)));
  const hi = Math.min(20, Math.max(2, ...rows.map((r) => r.hr_upper_95 || 1)));
  const x = (val) => m.l + ((Math.log(Math.min(hi, Math.max(lo, val))) - Math.log(lo)) / (Math.log(hi) - Math.log(lo))) * W;
  for (const t of [0.05, 0.1, 0.25, 0.5, 1, 2, 4, 10, 20].filter((t) => t >= lo && t <= hi)) {
    el("line", { class: t === 1 ? "axis" : "grid", x1: x(t), x2: x(t), y1: m.t, y2: m.t + H, "stroke-dasharray": t === 1 ? "" : "3 4" }, svg);
    el("text", { x: x(t), y: m.t + H + 16, "text-anchor": "middle" }, svg, `${t}×`);
  }
  rows.forEach((r, i) => {
    const cy = m.t + (narrow ? 30 : 16) + i * rowH;
    el("text", { x: 0, y: narrow ? cy - 12 : cy + 4, class: "label-ink" }, svg, TRAITS[r.trait] || r.trait);
    el("rect", { x: m.l, y: cy - 7, width: W, height: 14, rx: 7, fill: "var(--panel)" }, svg);
    el("line", { x1: x(r.hr_lower_95), x2: x(r.hr_upper_95), y1: cy, y2: cy, stroke: ORANGE, "stroke-width": 6, "stroke-linecap": "round", opacity: 0.35 }, svg);
    const dot = el("circle", { cx: x(r.hazard_ratio), cy, r: 6, fill: ORANGE, stroke: "#fff", "stroke-width": 2 }, svg);
    const hit = el("rect", { x: m.l, y: cy - 14, width: W, height: 28, fill: "transparent" }, svg);
    const html = `<div class="t-title">${TRAITS[r.trait] || r.trait}</div>Hazard ratio <b>${r.hazard_ratio.toFixed(2)}×</b><br>` +
      `<span class="t-dim">95% CI ${r.hr_lower_95.toFixed(2)}–${r.hr_upper_95.toFixed(2)} · p = ${r.p.toPrecision(2)}</span>`;
    hover(hit, html); hover(dot, html);
  });
  el("text", { x: m.l + W / 2, y: m.t + H + 32, "text-anchor": "middle" }, svg, "Hazard ratio, log scale (1× = no difference)");
  svg.setAttribute("viewBox", `0 0 ${width} ${m.t + H + 38}`);
}

function renderBands(byBand) {
  const order = Object.keys(BANDS).filter((k) => byBand.groups && byBand.groups[k]);
  if (!order.length) { $("bands").innerHTML = `<p class="muted small">Not enough tokens yet.</p>`; return; }
  $("bands").innerHTML = order.map((k) => {
    const g = byBand.groups[k], alive = g.survival_at["1"].s;
    return `<div class="seg-row"><div class="seg-head"><span class="name"><span class="flag"></span>${BANDS[k]}</span>` +
      `<span class="pct">${pct(alive, 1)}</span></div>${segs(alive / 0.2)}` +
      `<p class="muted tiny">${num(g.n)} tokens. Bars run from 0% to 20% alive.</p></div>`;
  }).join("");
}

function ageLabel(h) { return h < 24 ? `${h} hours` : `${Math.round(h / 24)} days`; }

function renderRetention(ret) {
  if (!ret || !ret.by_age || !ret.by_age.length || !ret.by_age[0].per_minute) {
    $("ret-chart").innerHTML = `<p class="empty">Retention not measured yet.</p>`;
    return;
  }
  const base = ret.by_age[0].per_minute;
  const rows = ret.by_age.map((r) => ({ ...r, share: (r.per_minute || 0) / base }));
  const { svg, width, height } = svgFor($("ret-chart"), 170, "Pools still listed by cohort age");
  const m = { l: 6, r: 6, t: 24, b: 22 };
  const W = width - m.l - m.r, H = height - m.t - m.b;
  const yMax = Math.max(1.2, ...rows.map((r) => r.share));
  const y = (v) => m.t + H - (v / yMax) * H;
  const band = W / rows.length, bw = Math.min(46, band * 0.62);
  rows.forEach((r, i) => {
    const cx = m.l + band * (i + 0.5), x0 = cx - bw / 2;
    el("rect", { x: x0, y: m.t, width: bw, height: H, rx: 12, fill: "url(#hatch)" }, svg);
    const top = y(r.share), h = Math.max(6, m.t + H - top);
    const bar = el("rect", { x: x0, y: m.t + H - h, width: bw, height: h, rx: 12, fill: ORANGE }, svg);
    hover(bar, `<div class="t-title">Born ${ageLabel(r.hours_ago)} ago</div>${num(r.pools)} pools over ${r.minutes_covered} minutes of births<br><b>${pct(r.share, 0)}</b> of the 2-hour rate`);
    el("text", { x: cx, y: m.t + H - h - 8, "text-anchor": "middle", class: "label-ink" }, svg, pct(r.share, 0));
    el("text", { x: cx, y: height - 4, "text-anchor": "middle" }, svg, ageLabel(r.hours_ago));
  });
  const defs = el("defs", {}, svg);
  const pat = el("pattern", { id: "hatch", width: 8, height: 8, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
  el("rect", { width: 8, height: 8, fill: "#f6f6f6" }, pat);
  el("rect", { width: 4, height: 8, fill: "#e9e9e9" }, pat);
  $("ret-note").textContent =
    `Measured ${utc(ret.measured_at)} on one-hour birth windows. Read the shape, not exact values: ` +
    `a study that reads cohorts weeks later sees mostly survivors.`;
}

// ------------------------------------------------------------------ method
function renderMethod(study, meta) {
  const r = study.rules, o = study.overall;
  $("rules").textContent =
    `Fade: under $${r.min_daily_volume_usd} of volume a day for ${r.quiet_days} days in a row. ` +
    `Collapse: price at or below ${r.collapse_fraction * 100}% of its peak; a rug if it fell ${r.rug_one_day_drop * 100}%+ in one day. ` +
    `Stillborn: any of these in a token that never had a $${r.min_daily_volume_usd} day. Death is the first day a rule fires.`;
  const limits = [
    `Followed for at most ${days(o.max_follow_up_days)} so far. Survival beyond that is shown as not yet observable, never extrapolated.`,
    `A fade takes ${r.quiet_days} days to confirm, so each token's last ${r.quiet_days - 1} days are left out, for every cause of death. Counting them would make tokens that had just gone quiet look like survivors.`,
    `A token counts as faded after ${r.quiet_days} quiet days, not 7, so deaths are observable before the deadline. On 265 older pools, 10% of tokens quiet for 3 days later traded over $1,000 on 3+ days, against 5% after 7 days.`,
    ...(study.cohort ? [`Tokens born ${utc(study.cohort.born_from)} to ${utc(study.cohort.born_to)}: a few days of launches, so results can differ in other market conditions.`] : []),
    `Tokens with a pool older than their captured launch pool are left out: their real birth is unknown.`,
    ...(study.validation ? [`The model ranks tokens well on newer launches (C-index ${study.validation.c_index_test.toFixed(2)}, flattered because launch-day volume also decides whether a token is stillborn), but its survival probabilities run far too high. Read the hazard ratios as directions, not odds.`] : []),
    `A launch trait enters the model only with ${study.model_spec.min_trait_tokens}+ tokens and ${study.model_spec.min_trait_deaths}+ deaths on each side.`,
  ];
  $("limits").innerHTML = limits.map((t) => `<li>${t}</li>`).join("");
  $("sha").textContent = `SHA-256 ${meta.study_sha256 || "–"}`;
  $("memo").innerHTML = meta.memo_tx
    ? `Written to Solana in a Memo transaction: <a href="https://solscan.io/tx/${meta.memo_tx}">${meta.memo_tx.slice(0, 16)}…</a>`
    : "Hash the downloaded study.json yourself to check it is the file these numbers come from.";
  $("generated").textContent = `Study generated ${utc(study.generated_at)}.`;
}

// ------------------------------------------------------------------ main
function render() {
  if (!DATA) return;
  const { study, retention, meta, registry } = DATA;
  renderHero(study);
  renderBirths(registry);
  renderStats(study, registry);
  renderMedian(study.overall);
  renderCurve(study.overall);
  renderCauses(study.causes_of_death || []);
  renderVenues(study.by_dex || { groups: {} });
  renderHR(study);
  renderBands(study.by_volume_band || { groups: {} });
  renderRetention(retention);
  renderMethod(study, meta);
}

async function load() {
  try {
    const get = (p) => fetch(p, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    const [study, retention, meta, registry] = await Promise.all(
      ["data/study.json", "data/retention.json", "data/meta.json", "data/registry.json"].map(get));
    if (!study) throw new Error("data/study.json not found");
    DATA = { study, retention, meta: meta || {}, registry };
    render();
  } catch (err) {
    $("hero-caption").textContent = `Could not load the study: ${err.message}`;
  }
}

let resizeTimer;
window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(render, 150); });
load();
