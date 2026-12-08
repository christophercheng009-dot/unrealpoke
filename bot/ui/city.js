/* Scout City: the bots as buildings in a little isometric city. You're the boss: walk into any building to see
   that bot's daily report, its quality issues and ideas, and talk to it. The Manager (City Hall) oversees quality,
   chairs meetings and reports to you. Nothing happens without your OK: bots propose, you approve. */
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `Request failed (${r.status})`);
  return d;
}
function toast(msg, err) { const t = $("#toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.hidden = false;
  clearTimeout(t._t); t._t = setTimeout(() => (t.hidden = true), 3200); }
const ago = iso => { const s = (Date.now() - new Date(iso)) / 1000; return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" }); };

const C = { manager: "#a78bfa", scout: "#38bdf8", builder: "#f59e0b", writer: "#34d399", planner: "#f472b6", boss: "#fbbf24" };
const ICON = { manager: "◆", scout: "◎", builder: "▲", writer: "✎", planner: "◷", boss: "★" };
const S = { city: null, open: null, tab: null, chats: {}, sending: false, daily: null, done: new Set(JSON.parse(localStorage.getItem("cityDone") || "[]")) };

/* ------------------------------------------------------------ drawing the city (isometric) */
const TW = 120, TH = 60;
const P = (i, j, z = 0) => [(i - j) * TW / 2, (i + j) * TH / 2 - z];
const pts = a => a.map(p => p.map(n => n.toFixed(1)).join(",")).join(" ");
function shade(hex, f) { const n = parseInt(hex.slice(1), 16), r = n >> 16, g = (n >> 8) & 255, b = n & 255;
  const m = v => Math.max(0, Math.min(255, Math.round(f < 0 ? v * (1 + f) : v + (255 - v) * f)));
  return `rgb(${m(r)},${m(g)},${m(b)})`; }
function box(i, j, w, d, h, col, z0 = 0) {
  const A = P(i, j, z0), B = P(i + w, j, z0), Cc = P(i + w, j + d, z0), D = P(i, j + d, z0);
  const up = p => [p[0], p[1] - h];
  return `<polygon points="${pts([B, Cc, up(Cc), up(B)])}" fill="${shade(col, -.45)}"/>
    <polygon points="${pts([D, Cc, up(Cc), up(D)])}" fill="${shade(col, -.25)}"/>
    <polygon points="${pts([up(A), up(B), up(Cc), up(D)])}" fill="${shade(col, .12)}"/>`;
}
function windows(i, j, w, d, h, z0, rows, cols, lit) {
  // windows on both visible faces
  let s = "";
  const face = (from, to, side) => {
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const t0 = (c + .25) / cols, t1 = (c + .75) / cols, zA = z0 + h * (r + .3) / rows, zB = z0 + h * (r + .75) / rows;
      const L = (t, z) => { const p = [from[0] + (to[0] - from[0]) * t, from[1] + (to[1] - from[1]) * t]; const q = P(p[0], p[1], z); return q; };
      const on = (r * 7 + c * 3 + side) % 5 !== 0;
      s += `<polygon class="win" points="${pts([L(t0, zA), L(t1, zA), L(t1, zB), L(t0, zB)])}" fill="${on ? lit : "#1b2236"}" opacity="${on ? .9 : .6}"/>`;
    }
  };
  face([i + w, j], [i + w, j + d], 0); face([i, j + d], [i + w, j + d], 1);
  return s;
}
function ground() {
  const N = 9;
  let s = `<defs><radialGradient id="glowg"><stop offset="0" stop-color="#2a3a78" stop-opacity=".55"/><stop offset="1" stop-color="#2a3a78" stop-opacity="0"/></radialGradient></defs>
    <ellipse cx="0" cy="${P(N / 2, N / 2)[1]}" rx="620" ry="330" fill="url(#glowg)"/>
    <polygon points="${pts([P(0, 0), P(N, 0), P(N, N), P(0, N)])}" fill="#0f1830" stroke="#22305a" stroke-width="2"/>`;
  for (let k = 1; k < N; k++) s += `<line x1="${P(k, 0)[0]}" y1="${P(k, 0)[1]}" x2="${P(k, N)[0]}" y2="${P(k, N)[1]}" stroke="#16224a" stroke-width="1"/>
    <line x1="${P(0, k)[0]}" y1="${P(0, k)[1]}" x2="${P(N, k)[0]}" y2="${P(N, k)[1]}" stroke="#16224a" stroke-width="1"/>`;
  // edge thickness
  s += `<polygon points="${pts([P(N, 0), P(N, N), [P(N, N)[0], P(N, N)[1] + 18], [P(N, 0)[0], P(N, 0)[1] + 18]])}" fill="#0a1022"/>
        <polygon points="${pts([P(0, N), P(N, N), [P(N, N)[0], P(N, N)[1] + 18], [P(0, N)[0], P(0, N)[1] + 18]])}" fill="#0c1428"/>`;
  return s;
}
// building spots (grid i, j, size w x d)
const SPOT = {
  manager: { i: 1.3, j: 1.3, w: 2, d: 2 },
  scout: { i: .9, j: 5.6, w: 1.3, d: 1.3 },
  builder: { i: 3.9, j: 3.9, w: 2, d: 1.5 },
  writer: { i: 5.6, j: .9, w: 1.7, d: 1.5 },
  planner: { i: 5.2, j: 6.6, w: 1.3, d: 1.3 },
  boss: { i: 7.3, j: 4.4, w: 1.2, d: 1.2 },
};
const center = (k, z = 0) => { const s = SPOT[k]; return P(s.i + s.w / 2, s.j + s.d / 2, z); };
const HEIGHT = { manager: 95, scout: 150, builder: 72, writer: 80, planner: 170, boss: 200 };
function roads() {
  const link = (a, b, id) => { const p = center(a), q = center(b); return `<path id="${id}" d="M${p[0]},${p[1]} L${q[0]},${q[1]}"/>`; };
  const paths = [["scout", "builder", "r-sb"], ["builder", "writer", "r-bw"], ["writer", "planner", "r-wp"], ["planner", "boss", "r-pB"],
    ["manager", "scout", "r-ms"], ["manager", "builder", "r-mb"], ["manager", "writer", "r-mw"], ["manager", "boss", "r-mB"]];
  const defs = paths.map(([a, b, id]) => link(a, b, id)).join("");
  const draw = paths.map(([, , id]) => `<use href="#${id}" stroke="#1d2949" stroke-width="22" stroke-linecap="round" fill="none"/>
    <use href="#${id}" stroke="#33446f" stroke-width="2" stroke-dasharray="8 10" fill="none"/>`).join("");
  return `<defs>${defs}</defs>${draw}`;
}
function car(road, color, dur, delay = 0, rev = false) {
  return `<circle class="car" r="5" fill="${color}" style="color:${color}"><animateMotion dur="${dur}s" begin="${delay}s" repeatCount="indefinite"
    ${rev ? 'keyPoints="1;0" keyTimes="0;1" calcMode="linear"' : ""}><mpath href="#${road}"/></animateMotion></circle>`;
}
function tree(i, j, s = 1) { const [x, y] = P(i, j); return `<g opacity=".95"><rect x="${x - 2}" y="${y - 14 * s}" width="4" height="${14 * s}" fill="#3b2a1e"/>
  <circle cx="${x}" cy="${y - 20 * s}" r="${11 * s}" fill="#14532d"/><circle cx="${x - 4}" cy="${y - 24 * s}" r="${7 * s}" fill="#166534"/></g>`; }
function building(k) {
  const s = SPOT[k], col = C[k], h = HEIGHT[k];
  const [cx, cy] = center(k);
  let g = `<ellipse class="ring" cx="${cx}" cy="${cy}" rx="${s.w * 55}" ry="${s.w * 28}" stroke="${col}" style="transform-origin:${cx}px ${cy}px"/>`;
  g += `<ellipse cx="${cx}" cy="${cy + 4}" rx="${s.w * 50}" ry="${s.w * 24}" fill="#000" opacity=".35"/>`;
  if (k === "manager") {   // City Hall: wide base, columns, dome, flag
    g += box(s.i, s.j, s.w, s.d, 26, "#cbd5e1") + box(s.i + .15, s.j + .15, s.w - .3, s.d - .3, h - 26, "#94a3b8", 26);
    g += windows(s.i + .15, s.j + .15, s.w - .3, s.d - .3, h - 26, 26, 3, 4, "#fde68a");
    const [tx, ty] = center(k, h);
    g += `<ellipse cx="${tx}" cy="${ty}" rx="44" ry="20" fill="${shade(col, -.3)}"/><path d="M${tx - 40},${ty} A40,44 0 0 1 ${tx + 40},${ty}" fill="${col}"/>
      <line x1="${tx}" y1="${ty - 44}" x2="${tx}" y2="${ty - 80}" stroke="#e2e8f0" stroke-width="2"/><path d="M${tx},${ty - 80} l24,7 l-24,7z" fill="${col}"/>`;
  } else if (k === "scout") {   // Radar Tower
    g += box(s.i + .3, s.j + .3, s.w - .6, s.d - .6, h, "#64748b") + windows(s.i + .3, s.j + .3, s.w - .6, s.d - .6, h, 0, 6, 1, "#7dd3fc");
    const [tx, ty] = center(k, h);
    g += `<line x1="${tx}" y1="${ty}" x2="${tx}" y2="${ty - 20}" stroke="#cbd5e1" stroke-width="3"/>
      <g class="dish"><ellipse cx="${tx}" cy="${ty - 26}" rx="34" ry="12" fill="${col}" opacity=".9"/><ellipse cx="${tx}" cy="${ty - 28}" rx="22" ry="7" fill="${shade(col, .4)}"/>
      <line x1="${tx}" y1="${ty - 28}" x2="${tx + 30}" y2="${ty - 40}" stroke="#e0f2fe" stroke-width="2"/></g>
      <circle cx="${tx}" cy="${ty - 60}" r="4" fill="#f43f5e"><animate attributeName="opacity" values="1;.2;1" dur="1.2s" repeatCount="indefinite"/></circle>`;
  } else if (k === "builder") {   // Design Studio with a sawtooth roof
    g += box(s.i, s.j, s.w, s.d, h, "#78716c") + windows(s.i, s.j, s.w, s.d, h, 0, 2, 4, "#fcd34d");
    for (let n = 0; n < 4; n++) {
      const a = P(s.i + n * s.w / 4, s.j, h), b = P(s.i + (n + 1) * s.w / 4, s.j, h), b2 = P(s.i + (n + 1) * s.w / 4, s.j + s.d, h), a2 = P(s.i + n * s.w / 4, s.j + s.d, h);
      const up = p => [p[0], p[1] - 22];
      g += `<polygon points="${pts([a, up(b), up(b2), a2])}" fill="${n % 2 ? col : shade(col, -.2)}"/>`;
    }
  } else if (k === "writer") {   // Post Office with an envelope sign
    g += box(s.i, s.j, s.w, s.d, h, "#475569") + windows(s.i, s.j, s.w, s.d, h, 0, 3, 3, "#a7f3d0");
    g += box(s.i - .05, s.j - .05, s.w + .1, s.d + .1, 10, col, h);
    const [fx, fy] = P(s.i + s.w / 2, s.j + s.d, h * .55);
    g += `<g transform="translate(${fx - 20},${fy - 14})"><rect width="40" height="26" rx="3" fill="#ecfdf5"/><path d="M0,0 L20,15 L40,0" stroke="${col}" stroke-width="3" fill="none"/></g>`;
  } else if (k === "planner") {   // Clock Tower
    g += box(s.i + .2, s.j + .2, s.w - .4, s.d - .4, h, "#6b7280") + windows(s.i + .2, s.j + .2, s.w - .4, s.d - .4, h - 50, 0, 5, 1, "#fbcfe8");
    const [fx, fy] = P(s.i + s.w / 2, s.j + s.d - .2, h - 28);
    g += `<circle cx="${fx}" cy="${fy}" r="20" fill="#fdf2f8" stroke="${col}" stroke-width="4"/>
      <line x1="${fx}" y1="${fy}" x2="${fx}" y2="${fy - 13}" stroke="#1f2937" stroke-width="2.5" stroke-linecap="round"><animateTransform attributeName="transform" type="rotate" from="0 ${fx} ${fy}" to="360 ${fx} ${fy}" dur="60s" repeatCount="indefinite"/></line>
      <line x1="${fx}" y1="${fy}" x2="${fx + 9}" y2="${fy}" stroke="#1f2937" stroke-width="3" stroke-linecap="round"><animateTransform attributeName="transform" type="rotate" from="0 ${fx} ${fy}" to="360 ${fx} ${fy}" dur="720s" repeatCount="indefinite"/></line>`;
    const [tx, ty] = center(k, h);
    g += `<path d="M${tx - 34},${ty + 2} L${tx},${ty - 46} L${tx + 34},${ty + 2} Z" fill="${col}"/>`;
  } else if (k === "boss") {   // your HQ: glass tower, gold crown
    g += box(s.i, s.j, s.w, s.d, h, "#1e3a5f") + windows(s.i, s.j, s.w, s.d, h, 0, 9, 2, "#fde68a");
    g += box(s.i + .2, s.j + .2, s.w - .4, s.d - .4, 18, col, h);
    const [tx, ty] = center(k, h + 18);
    g += `<text x="${tx}" y="${ty - 8}" text-anchor="middle" font-size="26" fill="${col}">★</text>`;
  }
  const [lx, ly] = P(s.i + s.w, s.j + s.d);
  const name = k === "boss" ? "Your HQ" : (S.city?.agents.find(a => a.id === k)?.building || k);
  const role = k === "boss" ? "Today's plan & the daily paper" : (S.city?.agents.find(a => a.id === k)?.name || "");
  g += `<text class="label-name" x="${lx}" y="${ly + 26}" text-anchor="middle">${esc(name)}</text>
        <text class="label-role" x="${lx}" y="${ly + 41}" text-anchor="middle">${esc(role)}</text>`;
  return `<g class="bld" id="b-${k}" data-k="${k}" style="--glow:${col}">${g}</g>`;
}
function drawCity() {
  const trees = [[.3, .4], [3.9, .3], [.3, 3.5], [8.6, .5], [8.6, 8.4], [.5, 8.5], [3.4, 8.6], [8.6, 2.7], [2.8, 3.3], [6.6, 3.1], [3.2, 6.4], [7.8, 7.6], [4.6, 2.2]];
  const order = ["manager", "writer", "scout", "builder", "boss", "planner"];   // back to front
  $("#city").innerHTML = ground() + roads() + `<g id="cars"></g>` + trees.map(([i, j]) => tree(i, j, .9 + (i * j % 3) * .15)).join("")
    + order.map(building).join("");
  $$(".bld").forEach(b => b.addEventListener("click", () => openOffice(b.dataset.k)));
}
function drawCars() {
  const a = Object.fromEntries((S.city?.agents || []).map(x => [x.id, x.state]));
  let s = car("r-ms", C.manager, 7) + car("r-mB", C.manager, 8, 2);
  if (a.scout === "working") s += car("r-sb", C.scout, 2.5) + car("r-sb", C.scout, 2.5, 1.2);
  else s += car("r-sb", C.scout, 9);
  if (a.builder === "working") s += car("r-bw", C.builder, 2.5) + car("r-bw", C.builder, 2.5, 1.2) + car("r-mb", C.manager, 3, .5, true);
  else s += car("r-bw", C.builder, 10, 3);
  s += car("r-wp", C.writer, a.writer === "working" ? 3 : 11, 1) + car("r-pB", C.planner, a.planner === "waiting" ? 4 : 12, 2) + car("r-mw", C.manager, 9, 4, true);
  $("#cars").innerHTML = s;
}

/* ------------------------------------------------------------ live state: bubbles, feed, pipeline */
function bubbleAt(k) {
  const svg = $("#city"), m = svg.getScreenCTM(); if (!m) return [0, 0];
  const [x, y] = center(k, HEIGHT[k] + (k === "manager" ? 90 : k === "scout" ? 70 : k === "planner" ? 55 : k === "boss" ? 45 : 35));
  const pt = svg.createSVGPoint(); pt.x = x; pt.y = y; const s = pt.matrixTransform(m);
  const st = $(".stage").getBoundingClientRect();
  return [s.x - st.left, s.y - st.top];
}
function drawBubbles() {
  if (!S.city) return;
  const tasks = S.city.tasks || [];
  const html = [...S.city.agents, { id: "boss", state: tasks.some(t => ["prep", "reply"].includes(t.kind)) ? "waiting" : "idle",
    doing: tasks.length ? `${S.city.task_count || tasks.length} things on your list today` : "All clear, boss" }].map(a => {
    const [x, y] = bubbleAt(a.id);
    const g = S.city.quality.grades[a.id];
    const badge = a.id === "manager" ? (S.city.quality.summary.high ? `<span class="badge" style="color:var(--bad)">${S.city.quality.summary.high} ⚑</span>` : "")
      : g && g !== "–" ? `<span class="badge g-${g}">${g}</span>` : "";
    return `<div class="bubble ${a.state}" style="left:${x}px;top:${y}px"><span class="dot"></span>${badge}${esc(a.doing)}</div>`;
  }).join("");
  $("#bubbles").innerHTML = html;
  // keep bubbles from covering each other: push the higher one up until they clear
  const els = [...$$("#bubbles .bubble")];
  for (let pass = 0; pass < 6; pass++) {
    let moved = false;
    for (let a = 0; a < els.length; a++) for (let b = 0; b < els.length; b++) {
      if (a === b) continue;
      const r1 = els[a].getBoundingClientRect(), r2 = els[b].getBoundingClientRect();
      const overlap = r1.left < r2.right + 6 && r2.left < r1.right + 6 && r1.top < r2.bottom + 6 && r2.top < r1.bottom + 6;
      if (overlap && r1.top <= r2.top) {
        els[a].style.top = (parseFloat(els[a].style.top) - (r1.bottom - r2.top + 8)) + "px"; moved = true;
      }
    }
    if (!moved) break;
  }
}
function drawState() {
  const c = S.city;
  c.agents.forEach(a => { const el = $(`#b-${a.id}`); if (el) el.setAttribute("class", `bld ${a.state}${S.open === a.id ? " sel" : ""}`); });
  const boss = $("#b-boss"); if (boss) boss.setAttribute("class", `bld ${c.tasks.some(t => ["prep", "reply"].includes(t.kind)) ? "waiting" : "idle"}${S.open === "boss" ? " sel" : ""}`);
  $("#pipe").innerHTML = c.pipeline.filter(s => s.stage !== "not_interested").map((s, i) => {
    const [n, label, tip] = s.stage === "built" ? [c.built_total ?? s.count, "Sites built", "Every site we've built: links, scores and changes"]
      : [s.count, s.label, STAGE_TIP[s.stage] || ""];
    return `${i ? '<div class="arrow">›</div>' : ""}<button class="chip${S.stage === s.stage ? " on" : ""}" data-stage="${s.stage}" title="${esc(tip)}"><b>${n}</b>${esc(label)}</button>`;
  }).join("");
  $("#feed").innerHTML = c.activity.slice(0, 30).map(e => `<li><i style="background:${C[e.agent] || "#888"}">${ICON[e.agent] || "•"}</i>
    <div>${esc(e.text)}<small>${ago(e.at)}</small></div></li>`).join("") || `<li><i style="background:${C.manager}">◆</i><div>Quiet so far. Things the bots do show up here.<small>now</small></div></li>`;
  $("#due").hidden = !c.meeting_due || !!$("#meeting:not([hidden])");
  drawBubbles(); drawCars();
}
async function refresh() {
  try { S.city = await api("/api/city"); } catch (e) { return; }
  if (!$("#city").innerHTML) drawCity();
  drawState();
  if (S.open && ["desk", "ideas", "quality", "meetings", "activity", "plan"].includes(S.tab) && !$("#say-in").value) renderTab(false);
}

/* ------------------------------------------------------------ offices */
const TABS = {
  manager: [["talk", "Talk"], ["briefing", "Daily briefing"], ["quality", "Quality"], ["ideas", "Ideas board"], ["meetings", "Meetings"]],
  boss: [["plan", "Today's plan"], ["paper", "The Scout City Daily"], ["memos", "Memos to the team"]],
  bot: [["talk", "Talk"], ["report", "Daily report"], ["desk", "On my desk"], ["ideas", "My ideas"], ["activity", "What I did"]],
};
const CHIPS = {
  manager: ["How are we doing?", "What should I approve today?", "Which bot needs the most help?", "Plan my week"],
  scout: ["Where should we scan next?", "Why was a restaurant skipped?", "Show the best leads without a site"],
  builder: ["Which leads should you build next?", "What do our new sites still miss?", "Build the top 3 strong leads"],
  writer: ["Draft emails for every built site", "How tailored are my emails?", "Show me Goki's email"],
  planner: ["What's on today?", "Who needs a follow-up?", "Any meetings this week?"],
};
function agentOf(k) { return k === "boss" ? { id: "boss", name: "You", role: "The boss", building: "Your HQ", about: "Everything that needs you today, the morning paper from your team, and memos you send them.", state: "idle", doing: "" }
  : S.city.agents.find(a => a.id === k); }
function openOffice(k, tab) {
  S.open = k; const a = agentOf(k);
  const tabs = TABS[k] || TABS.bot;
  S.tab = tab || tabs[0][0];
  const off = $("#office"); off.hidden = false; off.style.setProperty("--glow", C[k]);
  const g = S.city.quality.grades[k];
  $("#office-head").innerHTML = `<div class="avatar" style="background:${C[k]}">${ICON[k]}</div>
    <div><h2>${esc(a.building)} · ${esc(a.name)}${g && g !== "–" ? `<span class="grade g-${g}" title="The Manager's quality grade">${g}</span>` : ""}</h2><p>${esc(a.role)}. ${esc(a.about)}</p></div>
    ${a.doing ? `<div class="now"><b>Right now:</b> ${esc(a.doing)}</div>` : ""}`;
  $("#tabs").innerHTML = tabs.map(([id, l]) => `<button data-t="${id}" class="${id === S.tab ? "on" : ""}">${l}${tabCount(k, id)}</button>`).join("");
  $$("#tabs button").forEach(b => b.addEventListener("click", () => { S.tab = b.dataset.t; $$("#tabs button").forEach(x => x.classList.toggle("on", x === b)); renderTab(true); }));
  $("#say").hidden = k === "boss";
  $("#say-in").placeholder = `Talk to ${a.name}…`;
  drawState(); renderTab(true);
}
function tabCount(k, id) {
  const c = S.city, n = id === "desk" ? c.quality.flags.filter(f => f.agent === k).length
    : id === "quality" ? c.quality.summary.high + c.quality.summary.medium
    : id === "ideas" ? c.ideas.filter(i => i.status === "proposed" && (k === "manager" || i.owner === k)).length
    : id === "plan" ? c.tasks.length : id === "memos" ? (c.memos || []).length : 0;
  return n ? `<span class="n">${n}</span>` : "";
}
async function renderTab(scroll) {
  const k = S.open, t = S.tab, body = $("#tab-body"), c = S.city;
  if (t === "talk") return renderChat(scroll);
  if (t === "memos") {
    const ms = c.memos || [];
    body.innerHTML = `<div class="item"><b>Tell the whole team</b><small>A decision or change every bot should follow (e.g. "Calls are Google Meet now").
      Every bot reads the latest memos before each chat and meeting.</small>
      <textarea id="memo-in" rows="3" style="width:100%;margin-top:8px" placeholder="Memo to the team…"></textarea>
      <div style="margin-top:8px"><button class="btn main sm" id="memo-go">Send to the team</button></div></div>`
      + (ms.length ? ms.map(m => `<div class="item"><small>${new Date(m.at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</small>
        <div>${esc(m.text)}</div><div><button class="btn sm ghost" data-del="${esc(m.id)}">Remove</button></div></div>`).join("")
        : `<div class="empty">No memos yet.</div>`);
    $("#memo-go").addEventListener("click", async () => {
      const text = $("#memo-in").value.trim(); if (!text) return;
      try { await api("/api/city/memo", { text }); toast("Memo sent: every bot will follow it"); await refresh(); renderTab(false); }
      catch (e) { toast(e.message); }
    });
    $$("#tab-body [data-del]").forEach(b => b.addEventListener("click", async () => {
      await api("/api/city/memo", { delete: b.dataset.del }); await refresh(); renderTab(false); }));
    return;
  }
  if (t === "report" || t === "briefing" || t === "paper") {
    if (!S.daily || scroll) { body.innerHTML = `<div class="empty">Collecting the reports…</div>`; S.daily = await api("/api/city/daily").catch(() => null); }
    const D = S.daily; if (!D) { body.innerHTML = `<div class="empty">Couldn't load the reports.</div>`; return; }
    const one = r => { const a = c.agents.find(x => x.id === r.agent);
      return `<div class="item"><b><span style="color:${C[r.agent]}">${ICON[r.agent]}</span> ${esc(a.name)}'s report <span class="grade g-${r.grade}">${r.grade}</span></b>
        <small>${esc(r.headline)}</small>
        <h5>Numbers</h5><div>${r.numbers.map(n => `<span class="tag">${esc(n)}</span>`).join("")}</div>
        <h5>What I did today</h5>${r.did.length ? `<ul style="margin-left:16px">${r.did.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : `<small>Nothing logged yet today.</small>`}
        ${r.issues.length ? `<h5>Problems the Manager flagged</h5><ul style="margin-left:16px">${r.issues.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
        <h5>Next</h5><ul style="margin-left:16px">${r.next.map(x => `<li>${esc(x)}</li>`).join("")}</ul></div>`; };
    const dayPick = `<div class="row" style="display:flex;gap:8px;align-items:center"><select id="day" class="btn sm">${(D.days.length ? D.days : [D.date]).map(d => `<option${d === D.date ? " selected" : ""}>${d}</option>`).join("")}</select>
      <button class="btn sm" id="refile">Refile today's reports</button></div>`;
    const mgr = `<div class="item" style="border-color:rgba(167,139,250,.5)"><b><span style="color:${C.manager}">◆</span> From the Manager</b><div>${esc(D.manager.summary)}</div>
      <div>${Object.entries(D.manager.grades).map(([a, g]) => `<span class="tag">${esc(c.agents.find(x => x.id === a)?.name)} <span class="grade g-${g}">${g}</span></span>`).join("")}</div>
      ${D.manager.decide.length ? `<h5>Waiting for your decision</h5><ul style="margin-left:16px">${D.manager.decide.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>`;
    if (t === "report") body.innerHTML = dayPick + (D.reports.filter(r => r.agent === k).map(one).join("") || `<div class="empty">No report.</div>`);
    else body.innerHTML = (t === "paper" ? `<h2 style="font-family:'Space Grotesk';text-align:center;letter-spacing:.04em">The Scout City Daily</h2>
      <p class="empty" style="text-align:center">${new Date(D.date + "T12:00").toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" })}</p>` : "")
      + dayPick + mgr + D.reports.map(one).join("");
    $("#day")?.addEventListener("change", async e => { S.daily = await api(`/api/city/daily?date=${e.target.value}`); renderTab(false); });
    $("#refile")?.addEventListener("click", async () => { S.daily = await api("/api/city/daily?refresh=1"); toast("Reports refiled"); renderTab(false); });
    return;
  }
  if (t === "desk" || t === "quality") {
    const fl = c.quality.flags.filter(f => t === "quality" || f.agent === k);
    const grades = t === "quality" ? `<div class="stats">${Object.entries(c.quality.grades).map(([a, g]) => `<div><b class="g-${g}" style="background:none">${g}</b><small>${esc(c.agents.find(x => x.id === a)?.name)}</small></div>`).join("")}</div>
      <p class="empty">Every lead, site and email is checked against the bar: new sites score ${85}+, emails are short, tailored, signed, with an opt-out line and no price.</p>` : "";
    body.innerHTML = grades + (fl.length ? fl.map(f => `<div class="item"><b><span class="sev ${f.severity}">${f.severity}</span>${esc(f.title)}</b><small>${esc(f.detail)}</small>
      ${t === "quality" ? `<small>Owner: ${esc(c.agents.find(x => x.id === f.agent)?.name)}</small>` : ""}
      ${f.slug ? `<div class="row"><a class="btn sm" target="_blank" href="/reports/${encodeURIComponent(f.scan_id)}/sites/${encodeURIComponent(f.slug)}/index.html">Open site ↗</a>
        <a class="btn sm" target="_blank" href="/reports/${encodeURIComponent(f.scan_id)}/sites/${encodeURIComponent(f.slug)}/report.html">Report ↗</a></div>` : ""}</div>`).join("")
      : `<div class="empty">Nothing flagged. Clean desk.</div>`);
    return;
  }
  if (t === "ideas") {
    const list = c.ideas.filter(i => k === "manager" || i.owner === k);
    body.innerHTML = (list.length ? list.map(ideaCard).join("") : `<div class="empty">No ideas yet. They come out of team meetings.</div>`)
      + (k === "manager" ? `<button class="btn" id="meet-here">Call a meeting to come up with ideas</button>` : "");
    wireIdeas(body); $("#meet-here")?.addEventListener("click", () => startMeeting("weekly"));
    return;
  }
  if (t === "meetings") {
    body.innerHTML = `<div class="row" style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn main sm" id="m-week">Weekly review</button><button class="btn sm" id="m-stand">Quick stand-up</button>
      <button class="btn sm" id="m-topic">Discuss a topic…</button></div>`
      + (c.meetings.length ? c.meetings.map((m, i) => `<div class="item"><b>${esc(m.label)}${m.topic ? `: ${esc(m.topic)}` : ""}</b><small>${new Date(m.held).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} · ${m.how === "Claude" ? "with Claude" : "rule-based"} · ${m.ideas.length} ideas</small>
        <div>${esc(m.summary)}</div><div class="row"><button class="btn sm" data-replay="${i}">Read the minutes</button></div></div>`).join("") : `<div class="empty">No meetings yet.</div>`);
    $("#m-week").onclick = () => startMeeting("weekly"); $("#m-stand").onclick = () => startMeeting("standup");
    $("#m-topic").onclick = () => { const tp = prompt("What should the team discuss?"); if (tp) startMeeting("topic", tp); };
    $$("[data-replay]").forEach(b => b.addEventListener("click", () => showMeeting(c.meetings[+b.dataset.replay], false)));
    return;
  }
  if (t === "activity") {
    const ev = c.activity.filter(e => e.agent === k);
    body.innerHTML = ev.length ? ev.map(e => `<div class="item"><div>${esc(e.text)}</div><small>${ago(e.at)}</small></div>`).join("") : `<div class="empty">Nothing yet.</div>`;
    return;
  }
  if (t === "plan") {
    const ic = { settings: "⚙️", prep: "📅", reply: "💬", outcome: "✅", follow_up: "↩️", send: "✉️", draft: "✍️", build: "✨" };
    body.innerHTML = `<div class="stats">${c.pipeline.slice(0, 6).map(s => `<div><b>${s.count}</b><small>${esc(s.label)}</small></div>`).join("")}</div>`
      + (c.tasks.length ? c.tasks.map(t => `<div class="item"><b>${ic[t.kind] || "•"} ${esc(t.title)}</b><small>${esc(t.why)}</small></div>`).join("") : `<div class="empty">Nothing on your list. Nice.</div>`)
      + `<p class="empty">Do these in the <a href="/" style="text-decoration:underline">scanner app</a>'s Plan tab, or ask a bot to set them up for you.</p>`;
  }
}
function ideaCard(i) {
  const o = S.city.agents.find(a => a.id === i.owner);
  return `<div class="item" data-idea="${i.id}"><b><span style="color:${C[i.owner]}">${ICON[i.owner]}</span> ${esc(i.title)}</b>
    <small>${esc(o?.name)} · ${esc(i.meeting || "")} · impact ${esc(i.impact)} · effort ${esc(i.effort)} · <b style="font-size:.74rem">${esc(i.status)}</b></small>
    <div><b style="font-size:.78rem">Why:</b> ${esc(i.why)}</div><div><b style="font-size:.78rem">Change:</b> ${esc(i.change)}</div>
    <div class="row">${i.status === "proposed" ? `<button class="btn ok sm" data-d="approved">Approve</button><button class="btn no sm" data-d="rejected">Reject</button>` : ""}
      ${i.status === "approved" ? `<button class="btn sm" data-copy="1">Copy as a task for Claude Code</button><button class="btn sm" data-d="done">Mark done</button>` : ""}</div></div>`;
}
function wireIdeas(root) {
  root.querySelectorAll("[data-idea]").forEach(el => {
    const id = el.dataset.idea;
    el.querySelectorAll("[data-d]").forEach(b => b.addEventListener("click", async () => {
      try { const r = await api("/api/city/idea", { id, decision: b.dataset.d });
        if (b.dataset.d === "approved") { await navigator.clipboard.writeText(r.task).catch(() => {}); toast("Approved. Task copied: paste it into Claude Code to build it."); }
        else toast(b.dataset.d === "rejected" ? "Rejected" : "Marked done");
        await refresh(); if (S.open) renderTab(false); if (!$("#meeting").hidden) $$("#room-ideas [data-idea='" + id + "']").forEach(x => x.outerHTML = ideaCard(r)); }
      catch (e) { toast(e.message, true); }
    }));
    el.querySelector("[data-copy]")?.addEventListener("click", async () => {
      const r = await api("/api/city/idea", { id, decision: "approved" }); await navigator.clipboard.writeText(r.task).catch(() => {}); toast("Task copied");
    });
  });
}

/* ------------------------------------------------------------ talking */
async function renderChat(scroll) {
  const k = S.open, body = $("#tab-body");
  if (!S.chats[k]) S.chats[k] = (await api(`/api/city/chat?agent=${k}`).catch(() => ({ history: [] }))).history;
  const h = S.chats[k];
  const intro = `<div class="msg bot">${esc(k === "manager" ? "Hi boss. I keep an eye on everyone's work and quality. Ask me how things are going, what needs your OK, or what to do next."
    : `Hi boss, ${agentOf(k).name} here. Ask me anything about my work, or tell me what to do and I'll set it up for your OK.`)}</div>
    <div class="chips">${(CHIPS[k] || []).map(c => `<button>${esc(c)}</button>`).join("")}</div>
    ${!S.city.has_claude ? `<div class="item"><small>No Anthropic key yet, so bots answer with status reports. Add one in the scanner app's Settings for real conversations.</small></div>` : ""}`;
  body.innerHTML = intro + h.map(m => m.role === "boss" ? `<div class="msg boss">${esc(m.text)}</div>`
    : `<div class="msg bot">${esc(m.text)}<small>${ago(m.at)}</small></div>` + (m.cards || []).map(actionCard).join("")).join("")
    + (S.sending === k ? `<div class="typing"><span></span><span></span><span></span></div>` : "");
  body.querySelectorAll(".chips button").forEach(b => b.addEventListener("click", () => send(b.textContent)));
  body.querySelectorAll("[data-act]").forEach(b => b.addEventListener("click", () => approve(b.dataset.act, b.dataset.yes === "1")));
  if (scroll !== false) body.scrollTop = body.scrollHeight;
}
function actionCard(c) {
  const done = S.done.has(c.id);
  const what = c.kind === "scan" ? `Scan ${esc(c.location)} (${c.radius_mi} mi)` : c.kind === "meeting" ? `Team meeting${c.topic ? ": " + esc(c.topic) : ""}`
    : c.kind === "book_meeting" ? `Book a ${c.minutes}-min Google Meet with ${esc(c.items[0].name)} on ${new Date(c.when).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}`
    : `${c.kind === "build" ? "Build sites for" : "Draft emails for"} ${c.items.map(i => esc(i.name)).join(", ")}`;
  return `<div class="card-a${done ? " done" : ""}"><b>Needs your OK</b><div>${esc(c.summary)}</div><small style="color:var(--muted)">${what}</small>
    <div class="row">${done ? `<span class="tag">${S.done.has(c.id + ":no") ? "Declined" : "Approved ✓"}</span>` : `<button class="btn ok sm" data-act="${c.id}" data-yes="1">Approve</button><button class="btn no sm" data-act="${c.id}">Decline</button>`}</div></div>`;
}
function findCard(id) { for (const h of Object.values(S.chats)) for (const m of h) for (const c of m.cards || []) if (c.id === id) return c; }
async function approve(id, yes) {
  const c = findCard(id); if (!c) return;
  const mark = () => { S.done.add(id); if (!yes) S.done.add(id + ":no"); localStorage.setItem("cityDone", JSON.stringify([...S.done])); renderChat(false); };
  if (!yes) return mark();
  try {
    if (c.kind === "scan") { const g = await api(`/api/geocode?q=${encodeURIComponent(c.location)}`);
      await api("/api/scan", { lat: g.lat, lng: g.lng, label: g.label || c.location, radius_mi: c.radius_mi }); toast("Scout is on it: scan started"); }
    else if (c.kind === "build") { await api("/api/build", { scan_id: c.scan_id, keys: c.items.map(i => i.key) }); toast(`Builder queued ${c.items.length} site${c.items.length > 1 ? "s" : ""}`); }
    else if (c.kind === "draft_email") { toast("Writer is drafting…"); for (const i of c.items) await api("/api/email", { scan_id: c.scan_id, slug: i.slug }); toast("Emails drafted: review them in the scanner app"); }
    else if (c.kind === "book_meeting") { await api("/api/meeting", { scan_id: c.scan_id, slug: c.items[0].slug, when: c.when, minutes: c.minutes }); toast("Meeting booked"); }
    else if (c.kind === "meeting") { mark(); return startMeeting("topic", c.topic); }
    mark(); refresh();
  } catch (e) { toast(e.message, true); }
}
async function send(text) {
  text = (text || "").trim(); const k = S.open; if (!text || S.sending) return;
  S.chats[k] = S.chats[k] || []; S.chats[k].push({ role: "boss", text, at: new Date().toISOString() });
  S.sending = k; $("#say-in").value = ""; if (S.tab !== "talk") { S.tab = "talk"; openOffice(k, "talk"); } else renderChat();
  try { const r = await api("/api/city/chat", { agent: k, text }); S.chats[k].push(r); }
  catch (e) { S.chats[k].push({ role: "bot", text: `Sorry, something went wrong: ${e.message}`, at: new Date().toISOString() }); }
  S.sending = false; if (S.open === k && S.tab === "talk") renderChat(); refresh();
}
$("#say").addEventListener("submit", e => { e.preventDefault(); send($("#say-in").value); });
$("#say-in").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send($("#say-in").value); } });
$("#office-x").addEventListener("click", () => { $("#office").hidden = true; S.open = null; drawState(); });

/* ------------------------------------------------------------ meetings */
async function startMeeting(kind, topic = "") {
  $("#due").hidden = true;
  const m = $("#meeting"); m.hidden = false;
  $("#room-head").innerHTML = `<h2>${kind === "standup" ? "Stand-up" : kind === "topic" ? "Team discussion" : "Weekly review"}${topic ? `: ${esc(topic)}` : ""}</h2><p>The team is gathering in City Hall…</p>`;
  seats(null); $("#transcript").innerHTML = `<div class="typing"><span></span><span></span><span></span></div>`; $("#room-ideas").innerHTML = ""; $("#minutes").innerHTML = ""; $("#speak").hidden = true;
  try { const rec = await api("/api/city/meeting", { kind, topic }); showMeeting(rec, true); refresh(); }
  catch (e) { $("#transcript").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}
function seats(talking) {
  const ids = ["boss", ...S.city.agents.map(a => a.id)];
  $("#table").innerHTML = ids.map(id => `<div class="seat ${id === "boss" ? "boss" : ""} ${id === talking ? "talk" : ""}"><div class="avatar" style="background:${C[id]}">${ICON[id]}</div>${id === "boss" ? "You" : esc(S.city.agents.find(a => a.id === id).name)}</div>`).join("");
}
function showMeeting(rec, live) {
  $("#meeting").hidden = false;
  $("#room-head").innerHTML = `<h2>${esc(rec.label)}${rec.topic ? `: ${esc(rec.topic)}` : ""}</h2>
    <p>${new Date(rec.held).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} · ${rec.how === "Claude" ? "the bots talked it through with Claude" : "rule-based meeting (add an Anthropic key for real discussions)"}${rec.note ? " · " + esc(rec.note) : ""}</p>`;
  const T = $("#transcript"); T.innerHTML = ""; $("#minutes").innerHTML = "";
  S.meetRec = rec; S.meetGen = (S.meetGen || 0) + 1; const gen = S.meetGen;
  $("#speak").hidden = false; $("#speak-in").value = "";
  const finish = () => {
    seats(null);
    $("#minutes").innerHTML = `<div class="item" style="border-color:rgba(167,139,250,.5);margin-top:12px"><b>Minutes for the boss</b><div>${esc(rec.summary)}</div></div>`;
    const ids = new Set(rec.ideas || []);
    const ideas = (rec.new_ideas || S.city.ideas.filter(i => ids.has(i.id)));
    $("#room-ideas").innerHTML = ideas.length ? `<h5>Ideas for your decision</h5>` + ideas.map(i => ideaCard(S.city.ideas.find(x => x.id === i.id) || i)).join("") : "";
    wireIdeas($("#room-ideas"));
  };
  if (!live) { rec.transcript.forEach(l => T.insertAdjacentHTML("beforeend", meetLine(l))); return finish(); }
  let n = 0;
  S.meetFlush = () => { if (gen !== S.meetGen) return; while (n < rec.transcript.length) T.insertAdjacentHTML("beforeend", meetLine(rec.transcript[n++])); finish(); };
  const step = () => {
    if (gen !== S.meetGen || S.meetPaused) return;
    if (n >= rec.transcript.length || $("#meeting").hidden) return finish();
    const l = rec.transcript[n++]; seats(l.speaker); T.insertAdjacentHTML("beforeend", meetLine(l));
    T.lastElementChild.scrollIntoView({ behavior: "smooth", block: "nearest" });
    setTimeout(step, Math.min(3200, 900 + l.text.length * 18));
  };
  step();
}
function meetLine(l) {
  const a = l.speaker === "boss" ? { name: "You" } : (S.city.agents.find(x => x.id === l.speaker) || { name: l.speaker });
  return `<div class="line${l.speaker === "boss" ? " boss" : ""}"><div class="avatar" style="background:${C[l.speaker] || "#888"}">${ICON[l.speaker] || "•"}</div><div><b style="color:${C[l.speaker]}">${esc(a.name)}</b><p>${esc(l.text)}</p></div></div>`;
}
// The boss speaks up: the rest of the meeting so far is shown at once, then the team answers you
$("#speak").addEventListener("submit", async e => {
  e.preventDefault();
  const text = $("#speak-in").value.trim(), rec = S.meetRec;
  if (!text || !rec || S.speaking) return;
  S.speaking = true; $("#speak-go").disabled = true; $("#speak-in").value = "";
  if (S.meetFlush) { S.meetFlush(); S.meetFlush = null; }
  const T = $("#transcript");
  T.insertAdjacentHTML("beforeend", meetLine({ speaker: "boss", text }));
  T.insertAdjacentHTML("beforeend", `<div class="typing" id="meet-typing"><span></span><span></span><span></span></div>`);
  seats("boss"); T.lastElementChild.scrollIntoView({ behavior: "smooth", block: "nearest" });
  try {
    const r = await api("/api/city/meeting/say", { id: rec.id, text });
    $("#meet-typing")?.remove();
    const turns = r.turns.slice(1);
    for (const l of turns) {
      seats(l.speaker); T.insertAdjacentHTML("beforeend", meetLine(l));
      T.lastElementChild.scrollIntoView({ behavior: "smooth", block: "nearest" });
      await new Promise(res => setTimeout(res, Math.min(2600, 700 + l.text.length * 14)));
    }
    seats(null);
    rec.transcript.push(...r.turns);
    if (r.memo) T.insertAdjacentHTML("beforeend", `<div class="note-line">📌 Sent to the whole team as a memo: “${esc(r.memo.text)}”</div>`);
    if (r.new_ideas?.length) {
      await refresh();
      $("#room-ideas").insertAdjacentHTML("afterbegin", `<h5>Added from what you said (approved)</h5>` + r.new_ideas.map(i => ideaCard(S.city.ideas.find(x => x.id === i.id) || i)).join(""));
      wireIdeas($("#room-ideas"));
    }
  } catch (err) { $("#meet-typing")?.remove(); T.insertAdjacentHTML("beforeend", `<div class="empty">${esc(err.message)}</div>`); }
  S.speaking = false; $("#speak-go").disabled = false; $("#speak-in").focus();
});
$("#meeting-x").addEventListener("click", () => { $("#meeting").hidden = true; drawState(); });
$("#btn-meet").addEventListener("click", () => startMeeting("weekly"));
$("#due-go").addEventListener("click", () => startMeeting("weekly"));
$("#btn-plan").addEventListener("click", () => openOffice("boss"));
window.addEventListener("resize", drawBubbles);
document.addEventListener("keydown", e => { if (e.key === "Escape") { if (!$("#stage").hidden) closeStage(); else if (!$("#meeting").hidden) $("#meeting").hidden = true; else { $("#office").hidden = true; S.open = null; } } });

/* ------------------------------------------------------------ pipeline bubbles: click to see what's behind them */
const STAGE_TIP = { found: "Best leads without a site from us yet", drafted: "Emails written and waiting for you to send",
  sent: "Emails you've sent, waiting on a reply", replied: "Restaurants that wrote back", meeting: "Calls booked", won: "Customers" };
const STAGE_HEAD = {
  found: ["Strong leads", "The best restaurants we found that don't have a site from us yet, best first. Build one to start."],
  built: ["Sites built", "Every site we've built: open it, read the change report, and see the scores and what's still to do."],
  drafted: ["Emails drafted", "Read each email, tweak it if you like, then open it in Gmail with everything filled in. You press Send."],
  sent: ["Emailed", "Sent and waiting on a reply. Gmail is checked every 10 minutes; a reply moves them to Replied."],
  replied: ["Replied", "Restaurants that wrote back. Answers are drafted in Today's plan."],
  meeting: ["Meetings", "Google Meet calls booked with restaurants."],
  won: ["Won", "Restaurants that said yes."],
};
function gmailUrl(to, subject, body, me) {
  const q = new URLSearchParams({ view: "cm", fs: "1", to: to || "", su: subject || "", body: body || "" });
  if (/@/.test(me || "")) q.set("authuser", me);
  return "https://mail.google.com/mail/?" + q.toString();
}
const when = iso => iso ? new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";
const scoreCls = n => n >= 85 ? "ok" : n >= 70 ? "warn" : "bad";
function siteLinks(i) {
  return `<div class="links">
    <a class="btn sm" href="${esc(i.site_url)}" target="_blank" rel="noopener">View the site ↗</a>
    <a class="btn sm ghost" href="${esc(i.report_url)}" target="_blank" rel="noopener">Change report ↗</a>
    ${i.preview_link ? `<a class="btn sm ghost" href="${esc(i.preview_link)}" target="_blank" rel="noopener">Public preview ↗</a>` : ""}
    ${i.old_url ? `<a class="btn sm ghost" href="${esc(i.old_url)}" target="_blank" rel="noopener">Their current site ↗</a>` : ""}
  </div>`;
}
function scores(i) {
  const before = i.old_status === "has_site" || i.old_score ? `<span class="sc ${scoreCls(i.old_score)}">${i.old_score}</span>` : `<span class="sc none">no site</span>`;
  return `<div class="scores" title="Our 23-point checklist, out of 100">${before}<span class="to">→</span><span class="sc ${scoreCls(i.new_score)}">${i.new_score}</span><small>/100</small></div>`;
}
const STAGE_NAME = { built: "No email yet", drafted: "Email drafted", sent: "Emailed", replied: "Replied", meeting: "Meeting", won: "Won", not_interested: "Not interested" };
function emailLine(i) {
  const e = i.email; if (!e) return `<p class="muted">No email yet.</p>`;
  const r = (e.replies || []).slice(-1)[0];
  return `<p class="muted">${e.status === "draft" ? "Drafted" : "Sent"} to <b>${esc(e.to || "no address yet")}</b>: “${esc(e.subject || "")}”${e.bounced ? ` · <span class="bad">bounced</span>` : ""}</p>
    ${r ? `<blockquote>${esc(r.summary || r.text || "").slice(0, 400)}<small>${when(r.at)}${r.handled ? " · answered" : " · waiting for your answer"}</small></blockquote>` : ""}
    ${e.meeting?.when ? `<p class="muted">📅 ${when(e.meeting.when)}${e.meeting.needs_confirm ? " · needs your confirmation" : ""}${e.meeting.meet ? ` · <a href="${esc(e.meeting.meet)}" target="_blank" rel="noopener">Meet link ↗</a>` : ""}</p>` : ""}`;
}
function builtCard(i, n) {
  const ch = i.changes || [], todo = i.todo || [], fail = i.checks_failed || [];
  return `<article class="lead-card" data-n="${n}">
    <header><div><h3>${esc(i.name)}${marker(i)}</h3><small>${esc(i.scan)} · built ${when(i.built)} · ${esc(i.layout)} layout${i.theme ? `, ${esc(i.theme)} colors` : ""}</small></div>
      ${scores(i)}<span class="pill s-${i.stage}">${STAGE_NAME[i.stage] || i.stage}</span></header>
    ${siteLinks(i)}
    <details ${n === 0 ? "open" : ""}><summary>What we changed (${ch.length})</summary>
      <ol class="changes">${ch.map(c => `<li><b>${esc(c.title || c.change)}</b>${c.title && c.change ? ` ${esc(c.change)}` : ""}<small>${esc(c.why)}</small></li>`).join("")}</ol></details>
    ${todo.length ? `<details><summary>Still to do (${todo.length})</summary><ul class="todo">${todo.map(t => `<li>${esc(t)}</li>`).join("")}</ul></details>` : ""}
    ${fail.length ? `<details><summary>Checks not passing yet (${fail.length} of ${i.checks_total}${i.checks_manual ? `, plus ${i.checks_manual} to check by hand` : ""})</summary><ul class="todo">${fail.map(f => `<li><b>${esc(f.title)}</b> <span class="muted">${esc(f.status)}</span>${f.missing ? `: ${esc(f.missing)}` : ""}</li>`).join("")}</ul></details>` : ""}
    <div class="em">${emailLine(i)}${i.email ? (i.stage === "drafted" ? `<button class="btn sm" data-goto="drafted">Review the email</button>` : "")
      : `<button class="btn sm main" data-draft="${n}">✎ Draft the email</button>`}</div>
  </article>`;
}
function marker(i) {
  if (i.blanks) return ` <span class="no-email blanks">Has blanks: redraft</span>` + marker({ ...i, blanks: false });
  const e = i.email, m = e ? (e.contact_marker || (e.to ? "" : "No email found")) : (i.contact?.marker || "");
  return m && !(e && e.status !== "draft") ? ` <span class="no-email">${esc(m)}</span>` : "";
}
function contactLine(i) {
  const e = i.email || {}, c = i.contact || {};
  if (e.to) return `✓ ${esc(e.to)}${e.to_source ? ` · from ${esc(e.to_source)}` : ""}${e.to_confidence === "check" ? " · <b>double-check it</b>" : ""}`
    + (c.others?.length ? ` · also found ${c.others.map(esc).join(", ")}` : "");
  return esc(e.contact_note || "No email address yet: press Find their email.")
    + (c.contact_form ? ` <a href="${esc(c.contact_form)}" target="_blank" rel="noopener">Contact form ↗</a>` : "")
    + (c.instagram ? ` <a href="${esc(c.instagram)}" target="_blank" rel="noopener">Instagram ↗</a>` : "");
}
function draftCard(i, n) {
  const e = i.email;
  return `<article class="lead-card" data-n="${n}">
    <header><div><h3>${esc(i.name)}${marker(i)}</h3><small>${esc(i.scan)} · drafted ${when(e.edited || i.built)}</small></div>${scores(i)}</header>
    ${siteLinks(i)}
    ${e.preview ? "" : i.preview_link ? "" : `<p class="muted tiny">No public preview link in this email (previews aren't set up).</p>`}
    <label>To<span class="to-row"><input class="f-to" value="${esc(e.to || "")}" placeholder="their email address">
      <button class="btn sm" data-find="${n}" title="Search their site, link-in-bio pages and the web again">${e.to ? "Search again" : "🔎 Find their email"}</button></span></label>
    <p class="contact-note${e.to ? "" : " warn"}">${contactLine(i)}</p>
    <label>Subject<input class="f-su" value="${esc(e.subject || "")}"></label>
    <label>Email<textarea class="f-body" rows="12">${esc(e.body || "")}</textarea></label>
    <div class="links">
      <button class="btn sm main" data-gmail="${n}">Review &amp; send in Gmail ↗</button>
      <button class="btn sm" data-save="${n}">Save changes</button>
      <span class="sent-q" hidden>Sent it? <button class="btn sm ok" data-sent="${n}">Yes, mark as sent</button></span>
    </div>
  </article>`;
}
function leadCard(i, n) {
  return `<article class="lead-card slim" data-n="${n}">
    <header><div><h3>${esc(i.name)}</h3><small>${esc(i.scan)} · ${esc(i.address)}${i.phone ? ` · ${esc(i.phone)}` : ""}</small></div>
      <span class="sc ${scoreCls(100 - i.opportunity)}" title="Opportunity: how much they'd gain">${i.opportunity}</span></header>
    <p class="muted">${esc(i.missing.join(" · ") || i.site_status)}</p>
    <div class="links">${i.website ? `<a class="btn sm ghost" href="${esc(i.website)}" target="_blank" rel="noopener">Their site ↗</a>` : ""}
      <button class="btn sm main" data-build="${n}">▲ Build their site</button></div>
  </article>`;
}
function laterCard(i, n) {
  return `<article class="lead-card" data-n="${n}">
    <header><div><h3>${esc(i.name)}</h3><small>${esc(i.scan)}</small></div>${scores(i)}<span class="pill s-${i.stage}">${STAGE_NAME[i.stage] || i.stage}</span></header>
    ${siteLinks(i)}<div class="em">${emailLine(i)}</div>
  </article>`;
}
async function openStage(stage) {
  S.stage = stage; drawState();
  const [t, sub] = STAGE_HEAD[stage] || [stage, ""];
  $("#stage-head").innerHTML = `<h2>${esc(t)}</h2><p>${esc(sub)}</p>`;
  $("#stage-list").innerHTML = `<div class="empty">Loading…</div>`;
  $("#stage").hidden = false;
  let d;
  try { d = await api(`/api/city/stage?stage=${encodeURIComponent(stage)}`); } catch (e) { $("#stage-list").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  if (S.stage !== stage) return;
  S.stageData = d;
  const miss = d.sender_missing || [], nb = d.blank_drafts || 0;
  const showSender = miss.length && ["drafted", "built"].includes(stage);
  $("#stage-head").innerHTML = `<h2>${esc(t)} <span class="count">${d.total}</span></h2><p>${esc(sub)}</p>
    ${d.total > d.items.length ? `<p class="muted">Showing the first ${d.items.length}.</p>` : ""}
    ${showSender ? `<div class="sender-banner"><b>Add your name and mailing address in Settings, then draft.</b>
      Missing: ${esc(miss.join(", "))}. Every sales email needs them (CAN-SPAM), so nothing is drafted until they're set.
      A PO box or mailbox service works as the address. <a href="/#settings" target="_blank" rel="noopener">Open Settings ↗</a></div>` : ""}
    ${stage === "drafted" && nb ? `<div class="links redraft-row"><button class="btn sm main" id="redraft-blanks"${miss.length ? " disabled" : ""}
      title="${miss.length ? "Fill in Settings first" : "Writes these drafts again with your details; any address you typed stays"}">Redraft all with blanks (${nb})</button>
      <span class="muted">${nb} draft${nb === 1 ? " was" : "s were"} written while Settings were empty and still say [your name] / [your mailing address].</span></div>` : ""}`;
  const card = stage === "built" ? builtCard : stage === "drafted" ? draftCard : stage === "found" ? leadCard : laterCard;
  $("#stage-list").innerHTML = d.items.map(card).join("") || `<div class="empty">Nothing here yet.</div>`;
}
// Re-run only the drafts written with blanks; the server refuses if Settings are still missing.
async function redraftBlanks(btn) {
  const list = (S.stageData?.items || []).filter(i => i.blanks);
  if (!list.length) return;
  if (!confirm(`Redraft ${list.length} email${list.length === 1 ? "" : "s"} with your name and mailing address?\n\nEach one is written again from scratch, so edits you made to the text are replaced. Addresses you typed in To stay. Nothing is sent.`)) return;
  btn.disabled = true;
  let ok = 0; const failed = [];
  for (const [n, i] of list.entries()) {
    btn.textContent = `Redrafting ${n + 1} of ${list.length}…`;
    try { await api("/api/email", { scan_id: i.scan_id, slug: i.slug }); ok++; }
    catch (err) { failed.push(`${i.name}: ${err.message}`); if (/Settings, then draft/.test(err.message)) break; }
  }
  toast(`${ok} redrafted${failed.length ? `. Couldn't redraft: ${failed.join("; ")}` : ". Review each one, then send it from Gmail."}`, !!failed.length);
  refresh(); openStage("drafted");
}
function closeStage() { $("#stage").hidden = true; S.stage = null; drawState(); }
function draftFields(n) {
  const el = $(`#stage-list [data-n="${n}"]`);
  return { to: el.querySelector(".f-to").value.trim(), subject: el.querySelector(".f-su").value, body: el.querySelector(".f-body").value, el };
}
async function saveDraft(n, status) {
  const i = S.stageData.items[n], f = draftFields(n);
  return api("/api/email/save", { scan_id: i.scan_id, slug: i.slug, to: f.to, subject: f.subject, body: f.body, ...(status ? { status } : {}) });
}
$("#pipe").addEventListener("click", e => { const b = e.target.closest("[data-stage]"); if (b) openStage(b.dataset.stage); });
$("#stage-x").addEventListener("click", closeStage);
$("#stage").addEventListener("click", async e => {
  if (e.target.id === "stage") return closeStage();
  const t = e.target.closest("button"); if (!t) return;
  const items = S.stageData?.items || [];
  if (t.dataset.goto) return openStage(t.dataset.goto);
  if (t.id === "redraft-blanks") return redraftBlanks(t);
  if (t.dataset.gmail !== undefined) {
    const n = +t.dataset.gmail, f = draftFields(n);
    if (!f.to) return toast(`No email address for ${items[n].name}: add one in the To box, or use their contact form`, true);
    window.open(gmailUrl(f.to, f.subject, f.body, S.stageData.from_email), "_blank");   // opened during the click so it isn't blocked
    saveDraft(n).catch(() => {});
    f.el.querySelector(".sent-q").hidden = false;
    return toast("Opened in Gmail: press Send there. Nothing is sent from here.");
  }
  if (t.dataset.find !== undefined) {
    const n = +t.dataset.find, i = items[n], el = $(`#stage-list [data-n="${n}"]`);
    t.disabled = true; t.textContent = "Searching…";
    try {
      const c = await api("/api/email/find", { scan_id: i.scan_id, slug: i.slug });
      const inp = el.querySelector(".f-to");
      if (!inp.value && (c.to || c.email)) inp.value = c.to || c.email;
      i.contact = c; i.email.to = inp.value; i.email.to_source = c.email ? c.source : ""; i.email.to_confidence = c.confidence; i.email.contact_note = c.note;
      el.querySelector(".contact-note").innerHTML = contactLine(i);
      el.querySelector(".contact-note").classList.toggle("warn", !inp.value);
      i.email.contact_marker = inp.value ? (c.confidence === "check" ? c.marker : "") : (c.marker || "No email found");
      el.querySelector("h3").innerHTML = esc(i.name) + marker(i);
      toast(c.email ? `Found ${c.email}` : `No email found for ${i.name}`, !c.email);
    } catch (err) { toast(err.message, true); }
    t.disabled = false; t.textContent = "Search again"; return;
  }
  if (t.dataset.save !== undefined) {
    try { await saveDraft(+t.dataset.save); toast("Saved"); } catch (err) { toast(err.message, true); } return;
  }
  if (t.dataset.sent !== undefined) {
    const n = +t.dataset.sent;
    try { await saveDraft(n, "sent"); toast(`${items[n].name} marked as sent`); draftFields(n).el.remove(); refresh(); } catch (err) { toast(err.message, true); } return;
  }
  if (t.dataset.draft !== undefined) {
    const i = items[+t.dataset.draft]; t.disabled = true; t.textContent = "Writer is drafting…";
    try { await api("/api/email", { scan_id: i.scan_id, slug: i.slug }); toast(`Email drafted for ${i.name}`); refresh(); openStage("drafted"); }
    catch (err) { toast(err.message, true); t.disabled = false; t.textContent = "✎ Draft the email"; } return;
  }
  if (t.dataset.build !== undefined) {
    const i = items[+t.dataset.build]; t.disabled = true;
    try { await api("/api/build", { scan_id: i.scan_id, keys: [i.key] }); t.textContent = "Building… (watch the Design Studio)"; toast(`Builder started on ${i.name}`); }
    catch (err) { toast(err.message, true); t.disabled = false; } return;
  }
});

(async function boot() { await refresh(); setInterval(refresh, 4000); })();
