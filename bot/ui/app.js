/* Restaurant Scout UI: map + radar, live scan, leads dashboard. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const MI = 1609.34;
const NO_SITE = ["no_site", "social_only", "ordering_only", "directory_site", "down", "parked"];
const GRADED = ["has_site", "directory_site"];
const STATUS_LABEL = { has_site: "Has website", no_site: "No website", social_only: "Social page only",
  ordering_only: "Ordering page only", directory_site: "Directory page only", down: "Website down", parked: "Domain expired", blocked: "Check by hand" };
const TRACK = [["new", "New"], ["contacted", "Contacted"], ["meeting", "Meeting set"], ["won", "Won"], ["no", "Not interested"]];

const S = {
  center: [34.1397, -118.0353], radiusMi: 1, label: "Arcadia, CA",
  view: "scan", scanning: false, es: null,
  scanId: null, meta: null, results: new Map(), status: {}, total: 0,
  filter: "best", sort: "opp", q: "", sel: null, pins: new Map(),
  hasKey: false, cap: 40,
  picked: new Set(),
  builds: {}, bstate: { pending: [], current: null, log: {}, errors: {} }, poll: null,
};

/* ------------------------------------------------------------ API */
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
function toast(msg, err = false) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.hidden = false;
  clearTimeout(t._h); t._h = setTimeout(() => (t.hidden = true), 3200);
}

/* ------------------------------------------------------------ map */
const map = L.map("map", { zoomControl: false, attributionControl: true }).setView(S.center, 14);
L.control.zoom({ position: "bottomright" }).addTo(map);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19, className: "dark-tiles",
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
}).addTo(map);
const pinLayer = L.layerGroup().addTo(map);

const circle = L.circle(S.center, { radius: S.radiusMi * MI, color: "#3ddc97", weight: 2, opacity: .9,
  fillColor: "#3ddc97", fillOpacity: .03, interactive: false }).addTo(map);
const radarIcon = () => {
  const px = radiusPx();
  return L.divIcon({ className: "radar" + (S.scanning ? " on" : ""), iconSize: [px * 2, px * 2],
    html: '<div class="disc"></div><div class="sweep"></div><div class="ping"></div>' });
};
const radar = L.marker(S.center, { icon: radarIcon(), interactive: false, keyboard: false, zIndexOffset: -1000 }).addTo(map);
const centerPin = L.marker(S.center, { draggable: true, zIndexOffset: 2000, title: "Drag to move the scan area",
  icon: L.divIcon({ className: "center-pin", iconSize: [18, 18] }) }).addTo(map);
const edgePin = L.marker(edgeLatLng(), { draggable: true, zIndexOffset: 2000, title: "Drag to change the radius",
  icon: L.divIcon({ className: "edge-pin", iconSize: [20, 20] }) }).addTo(map);
edgePin.bindTooltip("", { permanent: true, direction: "right", offset: [14, 0], className: "radius-label" });

function edgeLatLng() {
  const [lat, lng] = S.center;
  return L.latLng(lat, lng + (S.radiusMi * MI) / (111320 * Math.cos(lat * Math.PI / 180)));
}
function radiusPx() {
  const c = map.latLngToContainerPoint(S.center), e = map.latLngToContainerPoint(edgeLatLng());
  return Math.max(4, Math.abs(e.x - c.x));
}
function fmtMi(r) { return (r < 1 ? r.toFixed(2).replace(/0$/, "") : (+r.toFixed(2)).toString()) + " mi"; }
function drawArea() {
  circle.setLatLng(S.center).setRadius(S.radiusMi * MI);
  radar.setLatLng(S.center).setIcon(radarIcon());
  centerPin.setLatLng(S.center);
  edgePin.setLatLng(edgeLatLng()).setTooltipContent(fmtMi(S.radiusMi));
  const sl = $("#radius"); sl.value = Math.min(10, S.radiusMi);
  sl.style.setProperty("--fill", ((Math.min(10, S.radiusMi) - .25) / 9.75 * 100) + "%");
  $("#radius-val").textContent = fmtMi(S.radiusMi);
  $$("#radius-chips button").forEach(b => b.classList.toggle("on", +b.dataset.r === S.radiusMi));
}
function fitArea() { map.fitBounds(circle.getBounds(), { padding: [60, 60], maxZoom: 16 }); }
map.on("zoom zoomend viewreset", () => radar.setIcon(radarIcon()));

function setEditable(on) {
  [centerPin, edgePin].forEach(m => { on ? m.dragging.enable() : m.dragging.disable(); });
  edgePin.setOpacity(on ? 1 : 0); edgePin.getTooltip().setOpacity(on ? 1 : 0);
}

/* drag interactions */
centerPin.on("drag", e => { const p = e.target.getLatLng(); S.center = [p.lat, p.lng]; drawArea(); });
centerPin.on("dragend", () => reverseLabel());
edgePin.on("drag", e => {
  const d = map.distance(S.center, e.target.getLatLng()) / MI;
  S.radiusMi = Math.round(Math.min(25, Math.max(.1, d)) * 20) / 20;
  circle.setRadius(S.radiusMi * MI); radar.setIcon(radarIcon());
  edgePin.setTooltipContent(fmtMi(S.radiusMi));
  const sl = $("#radius"); sl.value = Math.min(10, S.radiusMi);
  sl.style.setProperty("--fill", ((Math.min(10, S.radiusMi) - .25) / 9.75 * 100) + "%");
  $("#radius-val").textContent = fmtMi(S.radiusMi);
});
edgePin.on("dragend", () => drawArea());
map.on("click", e => {
  if (S.view !== "scan" || S.scanning) return;
  S.center = [e.latlng.lat, e.latlng.lng]; drawArea(); reverseLabel();
});

let revTimer;
function reverseLabel() {
  clearTimeout(revTimer);
  $("#where-label").textContent = "…";
  revTimer = setTimeout(async () => {
    try { S.label = (await api(`/api/reverse?lat=${S.center[0]}&lng=${S.center[1]}`)).label; }
    catch { S.label = `${S.center[0].toFixed(4)}, ${S.center[1].toFixed(4)}`; }
    $("#where-label").textContent = S.label;
  }, 350);
}

/* ------------------------------------------------------------ scan form */
$("#search-form").addEventListener("submit", async e => {
  e.preventDefault();
  const q = $("#search").value.trim(); if (!q) return;
  try {
    const r = await api(`/api/geocode?q=${encodeURIComponent(q)}`);
    S.center = [r.lat, r.lng]; S.label = r.label; $("#where-label").textContent = r.label;
    drawArea(); fitArea();
  } catch (err) { toast(err.message, true); }
});
$("#locate").addEventListener("click", () => {
  if (!navigator.geolocation) return toast("Location isn't available here", true);
  navigator.geolocation.getCurrentPosition(p => {
    S.center = [p.coords.latitude, p.coords.longitude]; drawArea(); fitArea(); reverseLabel();
  }, () => toast("Couldn't get your location", true), { timeout: 10000 });
});
$("#radius").addEventListener("input", e => { S.radiusMi = +e.target.value; drawArea(); });
$("#radius").addEventListener("change", fitArea);
$$("#radius-chips button").forEach(b => b.addEventListener("click", () => { S.radiusMi = +b.dataset.r; drawArea(); fitArea(); }));
$("#opt-cap").addEventListener("change", capNote);
function capNote() {
  const n = +$("#opt-cap").value;
  $("#cap-note").textContent = `Up to ${n} requests · roughly ${n * 20} places max`;
}
$("#start").addEventListener("click", startScan);
$("#stop").addEventListener("click", async () => {
  $("#stop").disabled = true; $("#stop").textContent = "Stopping…";
  await api("/api/cancel", {}).catch(() => {});
});

async function startScan() {
  $("#start").disabled = true;
  try {
    await api("/api/scan", { lat: S.center[0], lng: S.center[1], radius_mi: S.radiusMi, label: S.label,
      include_chains: !$("#opt-chains").checked, render: $("#opt-render").checked,
      max_google_calls: +$("#opt-cap").value });
    beginLive();
  } catch (err) { toast(err.message, true); }
  $("#start").disabled = false;
}

/* ------------------------------------------------------------ live scan */
function beginLive() {
  S.scanning = true; S.results = new Map(); S.status = {}; S.scanId = null; S.total = 0; S.sel = null;
  pinLayer.clearLayers(); S.pins.clear(); closeDetail();
  $("#feed").innerHTML = ""; $("#log").innerHTML = "";
  $("#scan-title").textContent = `${S.label} · ${fmtMi(S.radiusMi)}`;
  ["#st-found", "#st-checked", "#st-nosite", "#st-hot"].forEach(s => ($(s).textContent = "0"));
  $("#scan-bar").style.width = "0"; $("#scan-count").textContent = "";
  $("#stop").disabled = false; $("#stop").textContent = "Stop scan";
  setEditable(false); radar.setIcon(radarIcon()); fitArea();
  $("#legend").hidden = false;
  show("scanning");
  if (S.es) S.es.close();
  S.es = new EventSource("/api/events?since=0");
  S.es.onmessage = m => onEvent(JSON.parse(m.data));
  S.es.onerror = () => { if (!S.scanning && S.es) S.es.close(); };
}

function onEvent(ev) {
  switch (ev.kind) {
    case "phase":
      $("#scan-phase").textContent = ev.label + "…";
      if (ev.center) { S.center = ev.center; drawArea(); }
      break;
    case "log": {
      const d = document.createElement("div"); d.textContent = ev.msg;
      $("#log").prepend(d); while ($("#log").children.length > 4) $("#log").lastChild.remove();
      break;
    }
    case "found":
      S.scanId = ev.scan_id; S.total = ev.total;
      $("#st-found").textContent = ev.total;
      $("#scan-count").textContent = ev.chains ? `${ev.chains} chains & franchises skipped` : "";
      (ev.places || []).forEach((p, i) => p.lat != null && setTimeout(() => addPin(p, null), Math.min(i * 18, 1800)));
      break;
    case "result": {
      const a = ev.audit, k = keyOf(a); S.results.set(k, a);
      addPin(null, a);
      const all = [...S.results.values()];
      $("#st-checked").textContent = ev.done;
      $("#st-nosite").textContent = all.filter(x => NO_SITE.includes(x.site_status)).length;
      $("#st-hot").textContent = all.filter(x => x.opportunity >= 60).length;
      $("#scan-bar").style.width = (ev.done / ev.total * 100) + "%";
      $("#scan-count").textContent = `${ev.done} of ${ev.total} websites checked`;
      const card = leadCard(a); $("#feed").prepend(card);
      while ($("#feed").children.length > 7) $("#feed").lastChild.remove();
      break;
    }
    case "error":
      toast(ev.msg, true); finishLive(false); break;
    case "progress":
      $("#st-checked").textContent = ev.done;
      $("#scan-bar").style.width = `${Math.round(100 * ev.done / ev.total)}%`;
      break;
    case "done":
      S.scanId = ev.scan_id; break;
    case "end":
      finishLive(true); break;
  }
}

async function finishLive(ok) {
  S.scanning = false; if (S.es) { S.es.close(); S.es = null; }
  radar.setIcon(radarIcon()); setEditable(true);
  if (ok && S.scanId) {
    await openScan(S.scanId);
    const n = [...S.results.values()].filter(a => NO_SITE.includes(a.site_status)).length;
    toast(`Scan complete: ${S.results.size} restaurants, ${n} without a real website. Tick the ones you want sites for.`);
  } else show("scan");
  loadHistory();
}

/* ------------------------------------------------------------ pins */
function keyOf(a) {
  const r = a.restaurant || a;
  return (r.google && r.google.place_id) || (r.osm && r.osm.id) || `${r.name}|${r.address || ""}`;
}
function tone(a) {
  if (!a) return "gray";
  if (a.site_status === "blocked") return "gray";
  if (NO_SITE.includes(a.site_status)) return "hot";
  return a.site_score < 70 ? "warm" : "ok";
}
function addPin(place, a) {
  const r = a ? a.restaurant : place;
  if (r.lat == null) return;
  const k = a ? keyOf(a) : `${r.name}|${r.lat}`;
  let m = S.pins.get(k) || (a && S.pins.get(`${r.name}|${r.lat}`));
  const icon = L.divIcon({ className: `pin ${tone(a)}${S.sel === k ? " sel" : ""}`, iconSize: [14, 14] });
  if (m) { m.setIcon(icon); if (a) { S.pins.delete(`${r.name}|${r.lat}`); S.pins.set(k, m); } }
  else {
    m = L.marker([r.lat, r.lng], { icon, title: r.name, riseOnHover: true }).addTo(pinLayer);
    S.pins.set(k, m);
  }
  m.off("click");
  if (a) {
    m.bindTooltip(`<b>${esc(r.name)}</b><br>${esc(STATUS_LABEL[a.site_status] || "")}`, { direction: "top", offset: [0, -8] });
    m.on("click", () => selectLead(k, false));
  }
}
function drawAllPins() {
  pinLayer.clearLayers(); S.pins.clear();
  S.results.forEach(a => addPin(null, a));
}

/* ------------------------------------------------------------ leads */
function oppTone(a) {
  if (a.site_status === "blocked") return "gray";
  return a.opportunity >= 75 ? "hot" : a.opportunity >= 50 ? "warm" : "cool";
}
function leadCard(a, pickable = false) {
  const r = a.restaurant, g = r.google || {}, k = keyOf(a);
  const el = document.createElement("div");
  el.className = "lead" + (S.sel === k ? " sel" : "") + (pickable ? " pickable" : "") + (S.picked.has(k) ? " picked" : "");
  const st = S.status[k] && S.status[k].status && S.status[k].status !== "new" ? S.status[k].status : null;
  const tagCls = NO_SITE.includes(a.site_status) ? "hot" : a.site_status === "blocked" ? "gray" : "warm";
  const tag = a.site_status !== "has_site" ? `<span class="tag ${tagCls}">${esc(STATUS_LABEL[a.site_status])}</span>`
    : `<span class="tag warm">Site ${a.site_score}</span>`;
  const trk = (st ? `<span class="tag blue">${esc(Object.fromEntries(TRACK)[st])}</span>` : "") + buildTag(k);
  const gap = (a.missing || [])[0] || "";
  const canPick = pickable && a.site_status !== "blocked";
  el.innerHTML = `${pickable ? `<button class="pick" ${canPick ? "" : "disabled"} aria-pressed="${S.picked.has(k)}"
      title="${canPick ? (S.builds[k] ? "Select to rebuild this site" : "Select to build a site") : "Couldn't check this one; open it to look by hand"}"
      aria-label="Select ${esc(r.name)}"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></button>` : ""}
    <div class="opp ${oppTone(a)}">${a.site_status === "blocked" ? "?" : a.opportunity}</div>
    <div style="min-width:0"><div class="nm">${esc(r.name)}</div>
      <div class="meta">${tag}${trk}${esc(gap)}</div></div>
    <div class="right">${g.rating ? `<b>${g.rating}★</b><br>${g.reviews || 0}` : (r.distance_m != null ? `${(r.distance_m / MI).toFixed(1)} mi` : "")}</div>`;
  el.addEventListener("click", e => {
    if (e.target.closest(".pick")) { e.stopPropagation(); if (canPick) togglePick(k); return; }
    selectLead(k, true);
  });
  return el;
}
function filtered() {
  const q = S.q.toLowerCase();
  let list = [...S.results.values()].filter(a => {
    const k = keyOf(a), tracked = S.status[k] && S.status[k].status && S.status[k].status !== "new";
    switch (S.filter) {
      case "best": return a.opportunity >= 60 && a.site_status !== "blocked";
      case "nosite": return NO_SITE.includes(a.site_status);
      case "needs": return a.site_status === "has_site" && a.site_score < 70;
      case "tracked": return tracked;
      case "blocked": return a.site_status === "blocked" || a.no_site_confidence === "verify";
      case "built": return !!S.builds[k];
      default: return true;
    }
  });
  if (q) list = list.filter(a => JSON.stringify([a.restaurant.name, a.restaurant.address, a.restaurant.cuisine, a.platform, a.missing]).toLowerCase().includes(q));
  const by = {
    opp: (a, b) => b.opportunity - a.opportunity || a.site_score - b.site_score,
    reviews: (a, b) => ((b.restaurant.google || {}).reviews || 0) - ((a.restaurant.google || {}).reviews || 0),
    score: (a, b) => a.site_score - b.site_score,
    dist: (a, b) => (a.restaurant.distance_m ?? 1e9) - (b.restaurant.distance_m ?? 1e9),
    name: (a, b) => a.restaurant.name.localeCompare(b.restaurant.name),
  }[S.sort];
  return list.sort(by);
}
function renderLeads() {
  const all = [...S.results.values()];
  const counts = {
    best: all.filter(a => a.opportunity >= 60 && a.site_status !== "blocked").length,
    nosite: all.filter(a => NO_SITE.includes(a.site_status)).length,
    needs: all.filter(a => a.site_status === "has_site" && a.site_score < 70).length,
    tracked: all.filter(a => { const s = S.status[keyOf(a)]; return s && s.status && s.status !== "new"; }).length,
    blocked: all.filter(a => a.site_status === "blocked" || a.no_site_confidence === "verify").length,
    built: Object.keys(S.builds).length,
    all: all.length,
  };
  $$("#tabs button").forEach(b => {
    b.classList.toggle("on", b.dataset.f === S.filter);
    b.innerHTML = `${b.textContent.replace(/\s*\d+$/, "")}<span class="n">${counts[b.dataset.f]}</span>`;
  });
  const list = filtered(), box = $("#leads");
  box.innerHTML = "";
  if (!list.length) box.innerHTML = `<div class="empty">Nothing here${S.q ? " for that search" : ""}.</div>`;
  list.forEach(a => box.appendChild(leadCard(a, true)));
  renderPickBar(list);
}
$$("#tabs button").forEach(b => b.addEventListener("click", () => { S.filter = b.dataset.f; renderLeads(); }));
$("#q").addEventListener("input", e => { S.q = e.target.value; renderLeads(); });
$("#sort").addEventListener("change", e => { S.sort = e.target.value; renderLeads(); });

async function openScan(id) {
  const d = await api(`/api/scans/${encodeURIComponent(id)}`);
  S.scanId = d.id; S.meta = d.meta || {}; S.status = d.status || {}; S.builds = d.builds || {};
  S.results = new Map(d.results.map(a => [keyOf(a), a]));
  if (S.meta.lat != null) { S.center = [S.meta.lat, S.meta.lng]; S.radiusMi = (S.meta.radius_m || MI) / MI; S.label = S.meta.location; }
  drawArea(); drawAllPins(); $("#legend").hidden = false;
  const all = d.results, ns = all.filter(a => NO_SITE.includes(a.site_status)).length;
  $("#leads-title").textContent = S.meta.location || id;
  const when = S.meta.finished || S.meta.started;
  $("#leads-sub").textContent = [S.meta.radius_m ? fmtMi(S.meta.radius_m / MI) + " radius" : "",
    when ? new Date(when).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "",
    S.meta.cancelled ? "stopped early" : ""].filter(Boolean).join(" · ");
  $("#leads-stats").innerHTML = `
    <div class="stat"><b>${all.length}</b><span>Checked</span></div>
    <div class="stat hot"><b>${ns}</b><span>No website</span></div>
    <div class="stat warm"><b>${all.filter(a => a.opportunity >= 60).length}</b><span>Strong</span></div>
    <button class="stat stat-btn" id="chains-btn" title="See which were skipped and why"><b>${(S.meta.chains_skipped || []).length}</b><span>Franchises skipped</span></button>`;
  const skipped = S.meta.chains_detail || (S.meta.chains_skipped || []).map(n => ({ name: n, why: "" }));
  $("#chains-btn").addEventListener("click", () => {
    const box = $("#chains-list");
    if (box) return box.remove();
    if (!skipped.length) return toast("No chains or franchises in this scan");
    const el = document.createElement("div"); el.id = "chains-list"; el.className = "chains-list";
    el.innerHTML = `<b>Skipped as chains / franchises</b><ul>${skipped.map(c => `<li>${esc(c.name)}${c.why ? `<small>${esc(c.why)}</small>` : ""}</li>`).join("")}</ul>`;
    $("#leads-stats").after(el);
  });
  const base = `/reports/${encodeURIComponent(id)}`;
  $("#exports").innerHTML = `<a href="${base}/leads.csv">CSV</a><a href="${base}/no_website.csv">No-site CSV</a><a href="${base}/report.html" target="_blank">Report</a>` +
    (Object.keys(S.builds).length ? `<a href="${base}/sites/index.html" target="_blank">Built sites</a>` : "");
  S.filter = ns ? "best" : "all"; S.q = ""; $("#q").value = "";
  renderLeads(); show("leads"); fitArea(); pollBuilds();
}

/* ------------------------------------------------------------ detail drawer */
function ring(val, label, color) {
  const c = 2 * Math.PI * 24, off = c * (1 - Math.max(0, Math.min(100, val)) / 100);
  return `<div class="ring"><svg viewBox="0 0 58 58"><circle class="bgc" cx="29" cy="29" r="24"/>
    <circle cx="29" cy="29" r="24" stroke="${color}" stroke-dasharray="${c}" stroke-dashoffset="${off}" stroke-linecap="round"/></svg>
    <div><b>${val}</b><small>${label}</small></div></div>`;
}
function selectLead(k, pan) {
  S.sel = k;
  S.pins.forEach((m, mk) => { const el = m.getElement(); if (el) el.classList.toggle("sel", mk === k); });
  $$("#leads .lead").forEach(el => el.classList.remove("sel"));
  renderDetail(k);
  if (S.view === "leads") renderLeads();
  const a = S.results.get(k);
  if (pan && a && a.restaurant.lat != null) map.panTo([a.restaurant.lat, a.restaurant.lng], { animate: true });
}
function closeDetail() { $("#detail").hidden = true; S.sel = null; S.pins.forEach(m => { const el = m.getElement(); if (el) el.classList.remove("sel"); }); }
$("#close-detail").addEventListener("click", () => { closeDetail(); if (S.view === "leads") renderLeads(); });
document.addEventListener("keydown", e => { if (e.key === "Escape") { const lb = $(".lightbox"); lb ? lb.remove() : closeDetail(); } });

function renderDetail(k) {
  const a = S.results.get(k); if (!a) return;
  const r = a.restaurant, g = r.google || {}, site = a.final_url || r.website;
  const st = (S.status[k] || {});
  const noSite = NO_SITE.includes(a.site_status), blocked = a.site_status === "blocked";
  const tagCls = noSite ? "hot" : blocked ? "gray" : "warm";
  const links = [
    site && `<a href="${esc(site)}" target="_blank" rel="noopener">↗ Website</a>`,
    g.maps_url && `<a href="${esc(g.maps_url)}" target="_blank" rel="noopener">📍 Google Maps</a>`,
    (r.yelp || {}).url && `<a href="${esc(r.yelp.url)}" target="_blank" rel="noopener">Yelp</a>`,
    r.phone && `<a href="tel:${esc(r.phone.replace(/[^\d+]/g, ""))}">📞 ${esc(r.phone)}</a>`,
    `<a href="https://www.google.com/search?q=${encodeURIComponent(r.name + " " + (r.address || ""))}" target="_blank" rel="noopener">🔎 Google it</a>`,
  ].filter(Boolean).join("");
  let notes = "";
  if (a.no_site_confidence === "verify") notes += `<div class="note warn">The scanner couldn't connect to this site. Open it yourself before pitching; it may be a temporary problem.</div>`;
  else if (a.no_site_confidence === "check") notes += `<div class="note warn">Only OpenStreetMap was checked. Google the name to make sure they really have no site.</div>`;
  else if (a.no_site_confidence === "high") notes += `<div class="note">Confirmed: their Google profile has no real website on file.</div>`;
  if (blocked) notes += `<div class="note warn">This site blocks automated visits. Open it on your phone and judge it yourself.</div>`;
  const shots = Object.entries(a.screenshots || {}).map(([n, f]) =>
    `<figure class="${n}"><img loading="lazy" src="/reports/${encodeURIComponent(S.scanId)}/screenshots/${encodeURIComponent(f)}" alt="${esc(n)} screenshot"><figcaption>${n === "phone" ? "On a phone" : "On a computer"}</figcaption></figure>`).join("");
  const missing = [...new Set(a.missing || [])];
  let checks = "";
  if (GRADED.includes(a.site_status)) {
    let grp = "";
    [...a.checks, ...a.listing_checks].forEach(c => {
      if (c.group !== grp) { grp = c.group; checks += `<div class="grp">${esc(grp)}</div>`; }
      const ic = { pass: "✓", warn: "!", fail: "✕", manual: "?" }[c.status];
      checks += `<div class="chk ${c.status}"><div class="ic">${ic}</div><div><b>${c.num < 100 ? c.num + ". " : ""}${esc(c.title)}</b><p>${esc(c.detail)}</p></div></div>`;
    });
  } else if (a.listing_checks.length) {
    a.listing_checks.forEach(c => {
      const ic = { pass: "✓", warn: "!", fail: "✕", manual: "?" }[c.status];
      checks += `<div class="chk ${c.status}"><div class="ic">${ic}</div><div><b>${esc(c.title)}</b><p>${esc(c.detail)}</p></div></div>`;
    });
  }
  const meta = [r.cuisine, r.address, r.distance_m != null ? `${(r.distance_m / MI).toFixed(1)} mi from center` : ""].filter(Boolean).map(esc).join(" · ");
  $("#detail-body").innerHTML = `
    <div class="d-head">
      <span class="tag ${tagCls}">${esc(STATUS_LABEL[a.site_status])}</span>${a.platform && !noSite ? `<span class="tag gray">${esc(a.platform)}</span>` : ""}
      <h2>${esc(r.name)}</h2>
      <div class="meta">${meta}</div>
      ${g.rating ? `<div class="meta" style="margin-top:4px">⭐ <b style="color:var(--ink)">${g.rating}</b> on Google · ${g.reviews || 0} reviews</div>` : ""}
      <div class="d-links">${links}</div>
      ${notes}
    </div>
    <div class="rings">
      ${ring(blocked ? 0 : a.opportunity, "Opportunity", oppTone(a) === "hot" ? "#ff5d5d" : oppTone(a) === "warm" ? "#ffb547" : "#3ddc97")}
      ${ring(a.site_score, noSite ? "No site to score" : blocked ? "Not checked" : "Site score / 100", a.site_score >= 70 ? "#3ddc97" : a.site_score >= 50 ? "#ffb547" : "#ff5d5d")}
    </div>
    <div class="sec" id="build-sec">${buildSection(k, a)}</div>
    <div class="sec">
      <h3>Track this lead</h3>
      <div class="track">${TRACK.map(([v, l]) => `<button data-s="${v}" class="${(st.status || "new") === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <textarea id="note" placeholder="Notes: who you talked to, when to follow up…">${esc(st.note || "")}</textarea>
    </div>
    ${missing.length ? `<div class="sec"><h3>${noSite ? "Why they need a website" : blocked ? "Note" : "What their site is missing"}</h3>
      <ul class="pitch ${noSite ? "" : "good"}">${missing.map(m => `<li>${esc(m)}</li>`).join("")}</ul></div>` : ""}
    ${shots ? `<div class="sec"><h3>How their site looks</h3><div class="shots">${shots}</div></div>` : ""}
    ${checks ? `<div class="sec"><h3>${a.site_status === "has_site" ? "23-point checklist" : a.site_status === "directory_site" ? "23-point checklist (their directory page)" : "Listings"}</h3><div class="checks">${checks}</div></div>` : ""}
    <div style="height:20px"></div>`;
  $("#detail").hidden = false; $("#detail").scrollTop = 0;
  $$("#detail .track button").forEach(b => b.addEventListener("click", () => saveLead(k, { status: b.dataset.s })));
  wireBuild(k);
  let nt; $("#note").addEventListener("input", e => { clearTimeout(nt); nt = setTimeout(() => saveLead(k, { note: e.target.value }, true), 600); });
  $$("#detail .shots img").forEach(img => img.addEventListener("click", () => {
    const lb = document.createElement("div"); lb.className = "lightbox"; lb.innerHTML = `<img src="${img.src}" alt="">`;
    lb.addEventListener("click", () => lb.remove()); document.body.appendChild(lb);
  }));
}
async function saveLead(k, patch, quiet) {
  if (!S.scanId) return;
  S.status[k] = { ...(S.status[k] || {}), ...patch };
  try {
    await api(`/api/scans/${encodeURIComponent(S.scanId)}/lead`, { key: k, ...patch });
    if (!quiet) { renderDetail(k); renderLeads(); toast("Saved"); }
  } catch (err) { toast(err.message, true); }
}

/* ------------------------------------------------------------ history */
async function loadHistory() {
  const box = $("#history");
  let scans = [];
  try { scans = await api("/api/scans"); } catch { }
  box.innerHTML = scans.length ? "" : `<div class="empty">No scans yet. Start one from the Scan tab.</div>`;
  scans.forEach(s => {
    const el = document.createElement("div"); el.className = "hist";
    el.innerHTML = `<button class="del" title="Delete this scan" aria-label="Delete">🗑</button>
      <b>${esc(s.location)}</b>
      <small>${new Date(s.when).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}${s.radius_m ? " · " + fmtMi(s.radius_m / MI) : ""}${s.cancelled ? " · stopped early" : ""}</small>
      <div class="nums"><span><em>${s.count}</em> checked</span><span class="h"><em>${s.no_site}</em> no website</span><span><em>${s.strong}</em> strong leads</span></div>`;
    el.addEventListener("click", () => openScan(s.id).catch(e => toast(e.message, true)));
    $(".del", el).addEventListener("click", async e => {
      e.stopPropagation();
      if (!confirm(`Delete the ${s.location} scan? This removes its report and screenshots.`)) return;
      await api(`/api/scans/${encodeURIComponent(s.id)}/delete`, {}); loadHistory();
    });
    box.appendChild(el);
  });
  return scans;
}

/* ------------------------------------------------------------ settings */
async function loadState() {
  const st = await api("/api/state"); S.state = st;
  S.hasKey = st.has_key; S.cap = st.max_google_calls;
  $("#keywarn").hidden = st.has_key;
  $("#key-status").textContent = st.has_key ? `A key ending in …${st.key_hint} is saved.` : "No key saved yet.";
  $("#anthropic-status").textContent = st.has_anthropic ? `A key ending in …${st.anthropic_hint} is saved.` : "No key saved: emails use the built-in template.";
  Object.entries(st.profile || {}).forEach(([k, v]) => { const el = $(`#pf-${k}`); if (el) el.value = v; });
  $("#brave-status").textContent = st.has_brave ? `A key ending in …${st.brave_hint} is saved.` : "No key saved: only likely web addresses are tried.";
  $("#opt-cap").value = [20, 40, 80, 150].includes(S.cap) ? S.cap : 40;
  $("#cap-default").value = $("#opt-cap").value;
  capNote();
  googleCard(st.google || {});
  $("#preview-status").innerHTML = st.previews?.ready
    ? `On: previews go online at <a href="${esc(st.previews.base)}" target="_blank" rel="noopener">${esc(st.previews.base.replace("https://", ""))}</a> · ${st.previews.count} published.`
    : "Off: emails offer to show the preview on the call instead of linking it.";
  return st;
}
$("#netlify-save").addEventListener("click", async () => {
  const tok = $("#netlify").value.trim();
  if (!tok) return toast("Paste your Netlify token first", true);
  $("#netlify-save").textContent = "Setting up…";
  try {
    const r = await api("/api/previews/setup", { token: tok });
    $("#netlify").value = ""; await loadState();
    toast(`Previews are on (${r.base}). Adding links to your ${r.drafts} existing draft${r.drafts === 1 ? "" : "s"} in the background.`);
  } catch (err) { toast(err.message, true); }
  $("#netlify-save").textContent = "Save & set up previews";
});
// Google account: Gmail replies (read-only) + Calendar
function googleCard(g) {
  $("#google-status").innerHTML = g.connected
    ? `Connected as <b>${esc(g.account || "your Google account")}</b>. Checking replies every ${g.every_min || 10} min.`
      + (g.error || g.check_error ? ` <span class="err-text">${esc(g.error || g.check_error)}</span>` : "")
    : g.has_client ? "Client saved. Click Connect Google to sign in." : "Not connected.";
  $("#google-setup").hidden = !!g.connected;
  $("#g-connect").textContent = g.connected ? "Reconnect ↗" : "Connect Google ↗";
  $("#g-connect").hidden = !g.has_client;
  $("#g-save").hidden = !!g.connected;
  $("#g-disconnect").hidden = !g.connected;
}
$("#g-save").addEventListener("click", async () => {
  const client_id = $("#g-id").value.trim(), client_secret = $("#g-secret").value.trim();
  if (!client_id || !client_secret) return toast("Paste both the client ID and the client secret", true);
  try { googleCard(await api("/api/google/save", { client_id, client_secret })); $("#g-secret").value = ""; toast("Saved. Now click Connect Google"); }
  catch (err) { toast(err.message, true); }
});
$("#g-disconnect").addEventListener("click", async () => {
  if (!confirm("Disconnect Google? The app stops watching for replies and adding calls to your calendar.")) return;
  googleCard(await api("/api/google/save", { disconnect: true })); toast("Disconnected");
});
$("#save-settings").addEventListener("click", async () => {
  const body = { max_google_calls: +$("#cap-default").value };
  if ($("#key").value.trim()) body.google_key = $("#key").value.trim();
  if ($("#brave").value.trim()) body.brave_key = $("#brave").value.trim();
  if ($("#anthropic").value.trim()) body.anthropic_key = $("#anthropic").value.trim();
  $$("[id^=pf-]").forEach(el => (body[el.id.slice(3)] = el.value.trim()));
  try { await api("/api/settings", body); $("#key").value = ""; $("#brave").value = ""; $("#anthropic").value = ""; await loadState();
    $("#saved").hidden = false; setTimeout(() => ($("#saved").hidden = true), 2000); }
  catch (err) { toast(err.message, true); }
});
$$("[data-goto]").forEach(a => a.addEventListener("click", e => { e.preventDefault(); show(a.dataset.goto); }));

/* ------------------------------------------------------------ views */
function show(v) {
  if (S.scanning && v === "scan") v = "scanning";
  S.view = v;
  $$(".view").forEach(s => (s.hidden = s.id !== `view-${v}`));
  const rail = v === "scanning" ? "scan" : v;
  $$(".rail-btn").forEach(b => b.classList.toggle("active", b.dataset.view === rail));
  const areaMode = v === "scan" || v === "scanning";
  setEditable(v === "scan" && !S.scanning);
  [circle, radar, centerPin, edgePin].forEach(l => areaMode || v === "leads" ? l.addTo(map) : null);
  if (v === "leads") { centerPin.setOpacity(.0); edgePin.setOpacity(0); edgePin.getTooltip().setOpacity(0); }
  else centerPin.setOpacity(1);
  if (v === "scan") { closeDetail(); }
  if (v === "history") loadHistory();
  if (v === "plan") loadPlan();
  if (v === "leads" && !S.results.size) $("#leads").innerHTML = `<div class="empty">Run a scan, or open one from History.</div>`;
}
$$(".rail-btn").forEach(b => b.addEventListener("click", () => show(b.dataset.view)));

/* ------------------------------------------------------------ planner */
const TASK_ICON = { settings: "⚙️", prep: "📅", reply: "💬", confirm: "🗓️", bounce: "⚠️", outcome: "✅", follow_up: "↩️", send: "✉️", draft: "✍️", build: "✨" };
const TASK_BTN = { settings: "Open Settings", prep: "Open", reply: "Book meeting", confirm: "Copy answer & open Gmail ↗", bounce: "Open lead", outcome: "Record outcome", follow_up: "Copy follow-up", send: "Send in Gmail ↗", draft: "Draft email", build: "Build site" };
async function loadPlan() {
  let P;
  try { P = await api("/api/plan"); } catch (err) { toast(err.message, true); return; }
  S.plan = P;
  $("#pipeline").innerHTML = P.pipeline.map(s => `<div class="stage${s.count ? "" : " zero"}"><b>${s.count}</b><small>${esc(s.label)}</small></div>`).join("");
  const fmt = w => new Date(w).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const upcoming = P.meetings.filter(m => !m.outcome);
  $("#meetings").innerHTML = upcoming.length ? upcoming.map((m, i) => `
    <div class="task${m.past ? " past" : ""}"><div class="ti">📅</div><div class="tb"><b>${esc(m.name)}</b><small>${fmt(m.when)} · ${m.minutes} min${(m.meet || m.zoom) ? " · Meet link set" : " · add your Google Meet link in Settings"}${m.notes ? " · " + esc(m.notes) : ""}</small></div>
      <div class="tbtns"><a class="btn-mini" href="/api/meeting.ics?scan_id=${encodeURIComponent(m.scan_id)}&slug=${encodeURIComponent(m.slug)}">Add to calendar</a>
      <a class="btn-mini" target="_blank" rel="noopener" href="/reports/${encodeURIComponent(m.scan_id)}/sites/${encodeURIComponent(m.slug)}/report.html">Prep notes ↗</a>
      <button class="btn-mini" data-out="${i}">Outcome</button></div></div>`).join("")
    : `<p class="tiny">No meetings booked yet. When a restaurant replies with a time, book it from their email box or the To-do list.</p>`;
  $("#tasks").innerHTML = P.tasks.length ? P.tasks.map((t, i) => `
    <div class="task"><div class="ti">${TASK_ICON[t.kind] || "•"}</div><div class="tb"><b>${esc(t.title)}</b>${t.marker ? ` <span class="no-email" title="${esc(t.why)}">${esc(t.marker)}</span>` : ""}<small>${esc(t.why)} · ${esc(t.scan)}</small>
      ${t.reply?.text ? `<blockquote class="their-reply">${esc(t.reply.text.slice(0, 600))}</blockquote>` : ""}
      ${t.reply?.suggested_reply ? `<label class="tiny">Your answer (edit if you like)</label><textarea class="answer" data-ans="${i}" rows="7">${esc(t.reply.suggested_reply)}</textarea>` : ""}</div>
      <div class="tbtns">${t.reply?.link ? `<button class="btn-mini main" data-answer="${i}">Copy answer &amp; open Gmail ↗</button>` : ""}
        ${t.reply?.link && t.kind === "reply" ? `<button class="btn-mini" data-task="${i}">Book call</button>` : `<button class="btn-mini${t.reply?.link ? "" : " main"}" data-task="${i}">${TASK_BTN[t.kind] || "Open"}</button>`}</div></div>`).join("")
    : `<p class="tiny">Nothing to do. Run a scan to find new leads.</p>`;
  $$("#tasks [data-task]").forEach(btn => btn.addEventListener("click", () => doTask(P.tasks[+btn.dataset.task])));
  // Replies: copy your answer, open their email in Gmail, then press Reply, paste and Send yourself
  $$("#tasks [data-answer]").forEach(btn => btn.addEventListener("click", async () => {
    const t = P.tasks[+btn.dataset.answer], txt = $(`#tasks [data-ans="${btn.dataset.answer}"]`)?.value || "";
    window.open(t.reply.link, "_blank");
    await navigator.clipboard.writeText(txt).catch(() => {});
    toast("Answer copied. In Gmail press Reply, paste (⌘V) and Send. The app notices once you've answered.");
  }));
  inboxBar();
  senderBanner($("#sender-banner"), P.sender_missing, P.blank_drafts);
  const drafts = P.tasks.filter(t => t.kind === "draft");
  const da = $("#draft-all");
  if (!S.draftingAll) { da.hidden = !drafts.length; da.disabled = false; da.textContent = `Draft all emails (${drafts.length})`; }
  da.onclick = () => draftAll(drafts, P);
  $$("#meetings [data-out]").forEach(btn => btn.addEventListener("click", () => recordOutcome(upcoming[+btn.dataset.out])));
}
// Planner: draft an email for every built site that has none. Drafts only; you still review and send each one.
// Sender details (name, business name, mailing address) must be in Settings before anything is drafted.
function senderBanner(el, missing, blanks) {
  if (!el) return;
  el.hidden = !missing?.length;
  if (!missing?.length) return;
  el.innerHTML = `<b>Add your name and mailing address in Settings, then draft.</b> Missing: ${esc(missing.join(", "))}.
    Every sales email needs them (CAN-SPAM), so nothing is drafted until they're set${blanks ? `, and ${blanks} existing draft${blanks === 1 ? " has" : "s have"} blanks to redraft` : ""}.
    A PO box or mailbox service works as the address. <a href="#" data-goto="settings">Open Settings</a>`;
  el.querySelector("[data-goto]").onclick = e => { e.preventDefault(); show("settings"); };
}
async function draftAll(list, P = {}) {
  if (!list.length || S.draftingAll) return;
  if (P.sender_missing?.length) {   // checked before drafting anything: no half-blank drafts
    senderBanner($("#sender-banner"), P.sender_missing, P.blank_drafts);
    $("#sender-banner").scrollIntoView({ behavior: "smooth", block: "center" });
    return toast("Add your name and mailing address in Settings, then draft", true);
  }
  const da = $("#draft-all"), note = $("#draft-all-note");
  S.draftingAll = true; da.disabled = true;
  let ok = 0; const failed = [];
  for (const [i, t] of list.entries()) {
    da.textContent = `Drafting ${i + 1} of ${list.length}…`;
    try { await api("/api/email", { scan_id: t.scan_id, slug: t.slug }); ok++; }
    catch (err) {
      if (/Settings, then draft/.test(err.message)) { failed.push(err.message); break; }   // same for every one: stop
      failed.push(`${t.name}: ${err.message}`);
    }
  }
  S.draftingAll = false;
  note.hidden = false;
  note.textContent = `${ok} email${ok === 1 ? "" : "s"} drafted. Nothing was sent: open each one to review it and send it yourself.`
    + (failed.length ? ` Couldn't draft: ${failed.join("; ")}` : "");
  toast(`${ok} email${ok === 1 ? "" : "s"} drafted`, !!failed.length && !ok);
  loadPlan();
}
function inboxBar() {
  const g = S.state?.google || {}, bar = $("#inbox-bar");
  if (!bar) return;
  if (!g.connected) { bar.innerHTML = `<p class="tiny">Connect your Google account in <a href="#" data-goto="settings">Settings</a> and the Planner watches Gmail for replies and books calls on your calendar.</p>`; }
  else {
    const last = g.last_check ? new Date(g.last_check).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "not yet";
    bar.innerHTML = `<p class="tiny inbox-row">📬 Watching Gmail for replies · last checked ${last}${g.check_error ? ` · <span class="err-text">${esc(g.check_error)}</span>` : ""}
      <button class="btn-mini" id="check-now">${g.checking ? "Checking…" : "Check replies now"}</button></p>`;
    $("#check-now").onclick = async () => {
      $("#check-now").textContent = "Checking…";
      try { const r = await api("/api/inbox/check", {}); toast(r.error || (r.notes?.length ? r.notes[0] : `Checked ${r.checked || 0} restaurants: nothing new`), !!r.error); }
      catch (err) { toast(err.message, true); }
      await loadState(); loadPlan();
    };
  }
  $$("#inbox-bar [data-goto]").forEach(a => a.addEventListener("click", e => { e.preventDefault(); show(a.dataset.goto); }));
}
async function openLead(t) {
  if (S.scanId !== t.scan_id) await openScan(t.scan_id);
  show("leads"); selectLead(t.key, true);
  setTimeout(() => ($("#email-sec") || $("#build-sec"))?.scrollIntoView({ behavior: "smooth", block: "start" }), 300);
}
async function doTask(t) {
  if (t.kind === "settings") return show("settings");
  if (t.kind === "follow_up") {
    await navigator.clipboard.writeText(`Subject: ${t.follow_up.subject}\n\n${t.follow_up.body}`).catch(() => {});
    if (confirm(`Follow-up for ${t.name} copied. Send it as a reply in the same email thread.\n\nMark it as followed up?`)) {
      await api("/api/followed_up", { scan_id: t.scan_id, slug: t.slug }); loadPlan();
    }
    return;
  }
  if (t.kind === "send" && t.email?.to) {
    window.open(gmailUrl(t.email.to, t.email.subject, t.email.body), "_blank");
    setTimeout(async () => {
      if (confirm(`Sent the email to ${t.name} from Gmail?\n\nOK marks it as sent (the Planner reminds you to follow up in 5 days).`)) {
        await api("/api/email/save", { scan_id: t.scan_id, slug: t.slug, subject: t.email.subject, body: t.email.body, status: "sent" });
        loadPlan();
      }
    }, 800);
    return;
  }
  if (t.kind === "reply") return bookMeeting(t);
  if (t.kind === "confirm" || t.kind === "bounce") return openLead(t);
  if (t.kind === "outcome") return recordOutcome(t);
  if (t.kind === "build") { if (S.scanId !== t.scan_id) await openScan(t.scan_id); S.scanId = t.scan_id; return queueBuilds([t.key]); }
  return openLead(t);
}
async function bookMeeting(t) {
  const when = prompt(`When is the call with ${t.name}? (e.g. 2026-12-10 15:30)`);
  if (!when) return;
  const iso = when.trim().replace(" ", "T");
  const minutes = +(prompt("How long, in minutes?", "20") || 20);
  const notes = prompt("Any notes for the call? (optional)") || "";
  const g = S.state?.google?.connected;
  const send_invite = g && !!S.builds[t.key]?.email?.to &&
    confirm("It goes on your Google Calendar with a Meet link.\n\nAlso email the calendar invite to the restaurant? (OK = send invite, Cancel = just my calendar)");
  try {
    await api("/api/meeting", { scan_id: t.scan_id, slug: t.slug, when: iso, minutes, notes, send_invite });
    toast(g ? `Booked and added to your Google Calendar${send_invite ? "; invite sent to them" : ""}.` : "Meeting booked. Click 'Add to calendar' for the invite.");
    if (S.builds[t.key]?.email) S.builds[t.key].email.status = "meeting";
    loadPlan();
  } catch (err) { toast(err.message, true); }
}
async function recordOutcome(t) {
  const won = confirm(`Did ${t.name} say yes?\n\nOK = Won · Cancel = Not interested`);
  try { await api("/api/outcome", { scan_id: t.scan_id, slug: t.slug, outcome: won ? "won" : "not_interested" }); toast(won ? "Nice! Marked as won." : "Marked as not interested."); loadPlan(); }
  catch (err) { toast(err.message, true); }
}

/* ------------------------------------------------------------ boot */
(async function boot() {
  drawArea();
  let st = {};
  try { st = await loadState(); } catch { }
  const scans = await loadHistory();
  if (st.running) {
    // A scan is already going (e.g. the window was reopened): rejoin it.
    beginLive();
    return;
  }
  const last = scans && scans.find(s => s.lat != null);
  if (last) { S.center = [last.lat, last.lng]; S.radiusMi = Math.min(10, (last.radius_m || MI) / MI); S.label = last.location; }
  $("#where-label").textContent = S.label;
  drawArea(); fitArea(); show(location.hash === "#settings" ? "settings" : "scan");   // /#settings: linked from Scout City
})();


/* ------------------------------------------------------------ site builder */
const siteBase = b => `/reports/${encodeURIComponent(S.scanId)}/sites/${encodeURIComponent(b.slug)}/`;
function buildTag(k) {
  if (S.bstate.current === k) return `<span class="tag blue">Building…</span>`;
  if (S.bstate.pending.includes(k)) return `<span class="tag gray">Queued</span>`;
  if (S.builds[k]) return `<span class="tag ok">Site ${S.builds[k].new.score}</span>`;
  return "";
}
const LAYOUTS = [["", "Auto (fits the kind of place)"], ["bold", "Bold: full photo hero, chunky cards"],
  ["editorial", "Editorial: refined, serif, split hero"], ["cozy", "Cozy: soft, rounded, photo collage"],
  ["market", "Market: menu-first, order-focused"]];
function layoutPick(k, current) {
  const cur = (S.status[k] && S.status[k].layout) || "";
  return `<label class="layout-pick"><b>Layout</b>${current ? `<small>now: ${esc(current)}</small>` : ""}
    <select id="layout-in">${LAYOUTS.map(([v, l]) => `<option value="${v}"${v === cur ? " selected" : ""}>${l}</option>`).join("")}</select></label>`;
}
function linksBox(k) {
  const links = (S.status[k] && S.status[k].links) || [];
  return `<div class="found-links">
      <label for="links-in"><b>Links you found</b> <small>Instagram bio link, Tock / Resy / OpenTable, menu, ordering, Linktree… one per line</small></label>
      <textarea id="links-in" rows="${Math.max(2, links.length + 1)}" placeholder="https://www.exploretock.com/…">${esc(links.join("\n"))}</textarea>
      <p class="tiny">The builder also follows every link it can open by itself. Instagram, Yelp and Tock pages need a login or block bots, so paste what you see there.</p>
    </div>`;
}
// Their logo and the small brand details you noticed: the builder features the logo and keeps your notes.
function brandBox(k) {
  const st = S.status[k] || {}, f = st.logo_file;
  return `<div class="found-links brand-box">
      <label><b>Their logo</b> <small>Upload it if the builder didn't find it (Instagram profile picture, menu, sign…). It's featured big on the site.</small></label>
      <div class="logo-row">${f ? `<img class="logo-prev" src="/reports/${encodeURIComponent(S.scanId)}/brand/${encodeURIComponent(f)}?v=${encodeURIComponent(st.updated || "")}" alt="Their logo">
        <button class="btn-mini" id="logo-remove">Remove</button>` : ""}
        <label class="btn-mini">${f ? "Replace logo" : "⬆ Upload their logo"}<input type="file" id="logo-in" accept="image/png,image/jpeg,image/webp,image/svg+xml" hidden></label></div>
      <label><b>Their menu</b> <small>No menu online? Upload a clear photo of their printed menu. It's shown in the menu section, so make sure the prices are readable.</small></label>
      <div class="logo-row">${st.menu_file ? `<img class="logo-prev" src="/reports/${encodeURIComponent(S.scanId)}/brand/${encodeURIComponent(st.menu_file)}?v=${encodeURIComponent(st.updated || "")}" alt="Their menu">
        <button class="btn-mini" id="menu-remove">Remove</button>` : ""}
        <label class="btn-mini">${st.menu_file ? "Replace menu photo" : "⬆ Upload their menu"}<input type="file" id="menu-in" accept="image/png,image/jpeg,image/webp" hidden></label></div>
      <label for="notes-in"><b>Brand notes</b> <small>Small details to get right, e.g. "the joined TT in NEST is their signature mark", "drinks first", "never say 'hungry'"</small></label>
      <textarea id="notes-in" rows="2" placeholder="Anything special about their logo, colors, style or words to avoid">${esc(st.brand_notes || "")}</textarea>
    </div>`;
}
function buildSection(k, a) {
  const b = S.builds[k], busy = S.bstate.current === k || S.bstate.pending.includes(k), err = S.bstate.errors[k];
  if (busy) {
    const log = (S.bstate.log[k] || []).map(l => `<li>${esc(l)}</li>`).join("");
    return `<h3>New website</h3><div class="building"><span class="spin"></span><ul>${log}</ul></div>`;
  }
  if (!b) {
    return `<h3>New website</h3>
      ${err ? `<div class="note warn">Build failed: ${esc(err)}</div>` : ""}
      ${linksBox(k)}
      ${brandBox(k)}
      ${layoutPick(k, "")}
      <button class="btn-build" id="build-one">✨ ${a.site_status === "has_site" ? "Build a redesign" : "Build their website"}</button>
      <p class="tiny">Uses their real Google details, photos and reviews${a.site_status === "has_site" ? ", plus their logo, colors, story and links from the current site" : ""}. About 8¢ of Google usage; rebuilding later is free.</p>`;
  }
  const base = siteBase(b), old = b.old.score, nw = b.new.score;
  const shots = Object.entries(b.new.screenshots || {}).map(([n, f]) =>
    `<figure class="${n}"><img loading="lazy" src="${base}${encodeURIComponent(f).replace("%2F", "/")}?v=${encodeURIComponent(b.built)}" alt="New ${esc(n)} design"><figcaption>New site · ${n === "phone" ? "phone" : "computer"}</figcaption></figure>`).join("");
  const changes = b.changes.map(c => `<li><b>${esc(c.change)}</b><span>${esc(c.why)}</span>${c.before ? `<small>Before: ${esc(c.before)}</small>` : ""}</li>`).join("");
  return `<h3>New website</h3>
    <div class="ba">
      <div><small>${b.old.status === "has_site" ? "Current site" : b.old.status === "directory_site" ? "Directory page" : "Today"}</small><b class="${old >= 70 ? "g" : old >= 50 ? "w" : "h"}">${GRADED.includes(b.old.status) ? old : "None"}</b></div>
      <div class="arrow">→</div>
      <div><small>New site</small><b class="g">${nw}</b></div>
      <div class="ba-btns"><a class="btn-mini main" href="${base}index.html" target="_blank" rel="noopener">Open preview ↗</a>
        <button class="btn-mini" id="rebuild">Rebuild</button></div>
    </div>
    ${shots ? `<div class="shots">${shots}</div>` : ""}
    <h3 style="margin-top:18px">${b.old.status === "has_site" ? "What we changed, and why" : "What the new site gives them"}</h3>
    <ul class="changes">${changes}</ul>
    ${b.kept.length ? `<h3 style="margin-top:18px">Kept from their current site</h3><div class="kept">${b.kept.map(x => `<span>${esc(x)}</span>`).join("")}</div>` : ""}
    ${b.todo.length ? `<h3 style="margin-top:18px">Still needed from the owner</h3><ul class="todo">${b.todo.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    <div style="margin-top:18px">${linksBox(k)}${brandBox(k)}${layoutPick(k, b.layout ? `${b.layout} (${b.layout_why || ""})` : "bold")}<button class="btn-mini" id="rebuild2">Rebuild with these settings</button></div>
    <p class="tiny" style="margin-top:10px"><a href="${base}report.html" target="_blank" rel="noopener">Full change report ↗</a> · colors from ${esc(b.theme.palette_from || "a cuisine palette")}</p>
    <div id="email-sec">${emailBox(b)}</div>`;
}
const EMAIL_STATUS = [["draft", "Draft"], ["sent", "Sent"], ["replied", "Replied"], ["meeting", "Meeting booked"], ["won", "Won"], ["not_interested", "Not interested"]];
// Gmail compose window, filled in: you review it and press Send yourself (we never send).
function gmailUrl(to, subject, body) {
  const q = new URLSearchParams({ view: "cm", fs: "1", to: to || "", su: subject || "", body: body || "" });
  const me = S.state?.profile?.from_email || "";
  if (/@/.test(me)) q.set("authuser", me);   // opens the right Gmail account if you have several
  return "https://mail.google.com/mail/?" + q.toString();
}
// Open the tab during the click (browsers block tabs opened later), then point it at Gmail once the email is ready.
function gmailTab() {
  const w = window.open("", "_blank");
  if (w) w.document.write("<p style='font:16px system-ui;padding:40px;color:#555'>Writing your email…</p>");
  return w;
}
function sendInGmail(w, e, name) {
  if (!e.to) { w?.close(); toast(`No email address found for ${name}: add one in the To box, or use their contact form`, true); return false; }
  const url = gmailUrl(e.to, e.subject, e.body);
  if (w) w.location.href = url; else window.open(url, "_blank");
  return true;
}
function emailBox(b) {
  const e = b.email;
  if (S.drafting === b.slug) return `<h3 style="margin-top:22px">Outreach email</h3><div class="building"><span class="spin"></span><ul><li>Writing an email for ${esc(b.name)}…</li></ul></div>`;
  const pf = S.state?.profile || {}, miss = [["from_name", "your name"], ["from_business", "your business name"], ["from_address", "your mailing address"]].filter(([k]) => !pf[k]).map(([, l]) => l);
  if (!e) return `<h3 style="margin-top:22px">Outreach email</h3>
    ${miss.length ? `<div class="note warn"><b>Add your name and mailing address in <a href="#" data-goto="settings">Settings</a>, then draft.</b> Missing: ${esc(miss.join(", "))}.</div>` : ""}
    <button class="btn-build" id="draft-email"${miss.length ? " disabled" : ""}>✉️ Draft an email for ${esc(b.name)} and open it in Gmail</button>
    <p class="tiny">Written for this restaurant from its reviews, story, style and the changes above, then opened in a Gmail window with their address filled in. Nothing is sent until you press Send in Gmail.</p>`;
  const warn = [e.note && `<div class="note warn">${esc(e.note)}</div>`,
    e.missing_profile?.length && `<div class="note warn">Add ${esc(e.missing_profile.join(", "))} in <a href="#" data-goto="settings">Settings</a>, then redraft.</div>`,
    !e.to && `<div class="note warn">${esc(e.contact_note || "No email address found for them yet.")} Press <b>Find their email</b> to search again, or paste the address once you have it.</div>`,
    e.to && e.to_confidence === "check" && `<div class="note warn">${esc(e.to)} came from ${esc(e.to_source || "a web search")} and isn't clearly theirs: double-check it before sending.</div>`].filter(Boolean).join("");
  return `<h3 style="margin-top:22px">Outreach email <span class="tag ${e.how === "Claude" ? "ok" : "gray"}">${e.how === "Claude" ? "written by Claude" : "template"}</span></h3>
    ${warn}
    <div class="email">
      <label>To ${e.contact_marker ? `<span class="no-email">${esc(e.contact_marker)}</span>` : ""}<input id="em-to" value="${esc(e.to || "")}" placeholder="their email"></label>
      <p class="tiny">${e.to && e.to_source ? `Address from ${esc(e.to_source)} · ` : ""}<a href="#" id="em-find">${e.to ? "Search for their email again" : "🔎 Find their email"}</a></p>
      <label>Subject <input id="em-subject" value="${esc(e.subject)}"></label>
      <textarea id="em-body" rows="16">${esc(e.body)}</textarea>
      ${e.tailoring?.length ? `<p class="tiny">Tailored with: ${e.tailoring.map(esc).join(" · ")}</p>` : ""}
      ${e.preview ? `<p class="tiny">🔗 Preview online: <a href="${esc(e.preview)}" target="_blank" rel="noopener">${esc(e.preview)}</a></p>` : ""}
      ${e.status === "draft" && S.gmailOpened === b.slug ? `<div class="note">Sent it from Gmail? <button class="btn-mini main" id="em-sent">Mark as sent</button></div>` : ""}
      <div class="email-btns">
        <button class="btn-mini main" id="em-gmail">Review &amp; send in Gmail ↗</button>
        <button class="btn-mini" id="em-save">Save edits</button>
        <button class="btn-mini" id="em-copy">Copy</button>
        <a class="btn-mini" id="em-open" href="#">Open in Mail ↗</a>
        <button class="btn-mini" id="em-redraft">Redraft</button>
        <button class="btn-mini" id="em-meet">${e.meeting ? "Change meeting" : "Book meeting"}</button>
        ${e.meeting ? `<a class="btn-mini" href="/api/meeting.ics?scan_id=${encodeURIComponent(S.scanId)}&slug=${encodeURIComponent(b.slug)}">📅 ${new Date(e.meeting.when).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</a>` : ""}
        <select id="em-status">${EMAIL_STATUS.map(([v, l]) => `<option value="${v}"${v === e.status ? " selected" : ""}>${l}</option>`).join("")}</select>
      </div>
    </div>`;
}
function wireEmail(k) {
  const b = S.builds[k]; if (!b) return;
  const draft = async (toGmail) => {
    const w = toGmail ? gmailTab() : null;
    S.drafting = b.slug; refreshEmail(k);
    try {
      b.email = await api("/api/email", { scan_id: S.scanId, slug: b.slug });
      if (!toGmail) toast("Email drafted");
      else if (sendInGmail(w, b.email, b.name)) { S.gmailOpened = b.slug; toast("Drafted and opened in Gmail: review it and press Send"); }
      else toast(`Drafted, but no email address was found for ${b.name}: add it in the To box, then Review & send in Gmail`, true);
    } catch (err) { w?.close(); toast(err.message, true); }
    S.drafting = null; refreshEmail(k);
  };
  const save = async (status, quiet) => {
    try { b.email = await api("/api/email/save", { scan_id: S.scanId, slug: b.slug, subject: $("#em-subject").value,
      body: $("#em-body").value, to: $("#em-to").value, status: status || $("#em-status").value }); if (!quiet) toast("Saved"); }
    catch (err) { toast(err.message, true); }
  };
  $("#draft-email")?.addEventListener("click", () => draft(true));
  $("#em-gmail")?.addEventListener("click", () => {
    const e = { to: $("#em-to").value.trim(), subject: $("#em-subject").value, body: $("#em-body").value };
    if (!sendInGmail(null, e, b.name)) return;
    S.gmailOpened = b.slug; save(null, true).then(() => refreshEmail(k));
  });
  $("#em-sent")?.addEventListener("click", async () => { await save("sent", true); S.gmailOpened = null; toast("Marked as sent. The Planner will remind you to follow up in 5 days"); refreshEmail(k); });
  $("#em-redraft")?.addEventListener("click", () => { if (confirm("Replace this draft with a new one? Your edits will be lost.")) draft(false); });
  $("#em-save")?.addEventListener("click", () => save());
  $("#em-find")?.addEventListener("click", async ev => {
    ev.preventDefault(); ev.target.textContent = "Searching their site, link pages and the web…";
    try {
      const c = await api("/api/email/find", { scan_id: S.scanId, slug: b.slug });
      toast(c.email ? `Found ${c.email} (${c.source})` : `No email found: ${c.note}`, !c.email);
      const d = await api(`/api/builds/${encodeURIComponent(S.scanId)}`); S.builds = d.builds; refreshEmail(k);
    } catch (err) { toast(err.message, true); ev.target.textContent = "🔎 Find their email"; }
  });
  $("#em-meet")?.addEventListener("click", async () => {
    await bookMeeting({ scan_id: S.scanId, slug: b.slug, key: k, name: b.name });
    const d = await api(`/api/builds/${encodeURIComponent(S.scanId)}`); S.builds = d.builds; refreshEmail(k);
  });
  $("#em-status")?.addEventListener("change", e => save(e.target.value));
  $("#em-copy")?.addEventListener("click", async () => { await navigator.clipboard.writeText(`Subject: ${$("#em-subject").value}\n\n${$("#em-body").value}`); toast("Copied"); });
  $("#em-open")?.addEventListener("click", e => { e.preventDefault();
    location.href = `mailto:${encodeURIComponent($("#em-to").value)}?subject=${encodeURIComponent($("#em-subject").value)}&body=${encodeURIComponent($("#em-body").value)}`; });
  $$("#email-sec [data-goto]").forEach(a => a.addEventListener("click", e => { e.preventDefault(); show(a.dataset.goto); }));
}
function refreshEmail(k) { const sec = $("#email-sec"); if (sec && S.builds[k]) { sec.innerHTML = emailBox(S.builds[k]); wireEmail(k); } }
function wireBuild(k) {
  const go = () => queueBuilds([k]);
  const one = $("#build-one"), re = $("#rebuild"), re2 = $("#rebuild2"), box = $("#links-in");
  const saveLinks = async () => {
    if (!box) return;
    const links = box.value.split(/\s+/).map(x => x.trim()).filter(x => /^https?:\/\//i.test(x));
    const bad = box.value.split(/\s+/).filter(x => x && !/^https?:\/\//i.test(x));
    if (bad.length) toast(`Skipped ${bad.length} line(s) that aren't links (start with https://)`, true);
    await saveLead(k, { links }, true);
  };
  if (box) box.addEventListener("change", saveLinks);
  const notes = $("#notes-in");
  if (notes) notes.addEventListener("change", () => saveLead(k, { brand_notes: notes.value }, true));
  // Their logo and a photo of their menu: same upload, saved per lead for the builder
  for (const [what, max, saved] of [["logo", 5e6, "Logo saved: press Rebuild to feature it on the site"],
                                    ["menu", 1e7, "Menu photo saved: press Rebuild to show it on the site"]]) {
    $(`#${what}-in`)?.addEventListener("change", async e => {
      const f = e.target.files[0]; if (!f) return;
      if (f.size > max) return toast(`Use a ${what} file under ${max / 1e6} MB`, true);
      const data = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });
      try {
        const r = await api(`/api/scans/${encodeURIComponent(S.scanId)}/lead`, { key: k, [`${what}_data`]: data });
        S.status[k] = { ...(S.status[k] || {}), [`${what}_file`]: r[`${what}_file`], updated: String(Date.now()) };
        toast(S.builds[k] ? saved : saved.replace(/press Rebuild.*/, "it'll be used when you build the site"));
        renderDetail(k);
      } catch (err) { toast(err.message, true); }
    });
    $(`#${what}-remove`)?.addEventListener("click", async () => {
      await api(`/api/scans/${encodeURIComponent(S.scanId)}/lead`, { key: k, [`${what}_remove`]: true });
      delete S.status[k][`${what}_file`]; toast(what === "logo" ? "Logo removed" : "Menu photo removed"); renderDetail(k);
    });
  }
  const lay = $("#layout-in");
  if (lay) lay.addEventListener("change", () => saveLead(k, { layout: lay.value }, true));
  const goSave = async () => { await saveLinks(); if (notes) await saveLead(k, { brand_notes: notes.value }, true); go(); };
  if (one) one.addEventListener("click", goSave);
  if (re) re.addEventListener("click", goSave);
  if (re2) re2.addEventListener("click", goSave);
  wireEmail(k);
  $$("#build-sec .shots img").forEach(img => img.addEventListener("click", () => {
    const lb = document.createElement("div"); lb.className = "lightbox"; lb.innerHTML = `<img src="${img.src}" alt="">`;
    lb.addEventListener("click", () => lb.remove()); document.body.appendChild(lb);
  }));
}
async function queueBuilds(keys) {
  if (!S.scanId || !keys.length) return;
  try {
    const r = await api("/api/build", { scan_id: S.scanId, keys });
    toast(r.queued ? `Building ${r.queued} site${r.queued > 1 ? "s" : ""}…` : "Already in the queue");
    S.bstate.pending.push(...keys.filter(k => !S.bstate.pending.includes(k)));
    refreshBuildUI(); pollBuilds();
  } catch (err) { toast(err.message, true); }
}
function refreshBuildUI() {
  if (S.sel && !$("#detail").hidden) {
    const a = S.results.get(S.sel), sec = $("#build-sec");
    if (a && sec) { sec.innerHTML = buildSection(S.sel, a); wireBuild(S.sel); }
  }
  if (S.view === "leads") renderLeads();
}
async function pollBuilds() {
  clearTimeout(S.poll);
  if (!S.scanId) return;
  try {
    const st = await api(`/api/builds/${encodeURIComponent(S.scanId)}`);
    const before = JSON.stringify([S.bstate.current, S.bstate.pending, Object.keys(S.builds).length, S.bstate.log[S.sel]]);
    const doneNow = Object.keys(st.builds).filter(k => !S.builds[k] || S.builds[k].built !== st.builds[k].built);
    S.builds = st.builds; S.bstate = st;
    const after = JSON.stringify([S.bstate.current, S.bstate.pending, Object.keys(S.builds).length, S.bstate.log[S.sel]]);
    if (before !== after || doneNow.length) refreshBuildUI();
    if (doneNow.length && Object.keys(st.builds).length && !st.current && !st.pending.length) toast("Site build finished ✓");
    if (st.current || st.pending.length) S.poll = setTimeout(pollBuilds, 1500);
  } catch { S.poll = setTimeout(pollBuilds, 4000); }
}

/* ------------------------------------------------------------ pick leads to build */
function togglePick(k) {
  S.picked.has(k) ? S.picked.delete(k) : S.picked.add(k);
  renderLeads();
}
function renderPickBar(list) {
  const bar = $("#pickbar"), n = S.picked.size;
  const pickable = list.filter(a => a.site_status !== "blocked");
  const allOn = pickable.length && pickable.every(a => S.picked.has(keyOf(a)));
  const busy = S.bstate.pending.length + (S.bstate.current ? 1 : 0);
  bar.classList.toggle("on", n > 0);
  bar.innerHTML = n
    ? `<div><b>${n} selected</b><small>${[...S.picked].filter(k => S.builds[k]).length ? "Already-built ones are rebuilt for free · " : ""}about ${[...S.picked].filter(k => !S.builds[k]).length * 8}¢ of Google usage</small></div>
       <button class="lnk" id="pick-clear">Clear</button>
       <button class="go" id="pick-build">✨ Build ${n} site${n > 1 ? "s" : ""}</button>`
    : `<div><b>Pick restaurants to build sites for</b><small>${busy ? `${busy} building now…` : "Tap the circle on each lead you want"}</small></div>
       ${pickable.length ? `<button class="lnk" id="pick-all">${allOn ? "Unselect" : "Select"} all ${pickable.length} in this list</button>` : ""}`;
  const on = (id, fn) => { const b = $(id); if (b) b.addEventListener("click", fn); };
  on("#pick-clear", () => { S.picked.clear(); renderLeads(); });
  on("#pick-all", () => { pickable.forEach(a => allOn ? S.picked.delete(keyOf(a)) : S.picked.add(keyOf(a))); renderLeads(); });
  on("#pick-build", async () => {
    const keys = [...S.picked];
    if (keys.length > 50) return toast("Pick 50 or fewer at a time", true);
    if (keys.length >= 5 && !confirm(`Build ${keys.length} websites? About ${keys.filter(k => !S.builds[k]).length * 8}¢ of Google usage.`)) return;
    S.picked.clear();
    await queueBuilds(keys);
  });
}
$("#open-sites").addEventListener("click", () => window.open("/reports/sites.html", "_blank"));
$("#open-city").addEventListener("click", () => window.open("/city", "_blank"));
