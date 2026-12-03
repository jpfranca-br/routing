"use strict";

const COLORS = ["#d62728", "#1f77b4", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf",
                "#8c564b", "#e377c2", "#bcbd22", "#7f7f7f", "#393b79", "#637939"];
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => Number(n).toLocaleString("pt-BR", { maximumFractionDigits: 1 });
const hhmm = (iso) => new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });

let cfg = null;
let map = null;
let overlays = [];
let mapsReady = null;

async function boot() {
  cfg = await (await fetch("/api/config")).json();
  $("store").value = cfg.store_address || "";
  $("deadline").value = cfg.default_deadline_minutes;
  $("service").value = cfg.service_minutes;
  $("departure").value = cfg.suggested_departure;
  $("slack").value = Math.round(cfg.capacity_slack * 100);
  $("types-hint").textContent = "Tipos: " +
    Object.entries(cfg.order_types).map(([k, v]) => `${k} = ${v} L`).join(" · ") + " (ex.: ; 2M+P)";
  try { $("couriers").value = localStorage.getItem("biffy.couriers") || cfg.default_couriers; }
  catch (_) { $("couriers").value = cfg.default_couriers; }
  $("mode-badge").textContent = `${cfg.solving_mode} · ${cfg.travel_mode}`;
  try {
    const saved = localStorage.getItem("biffy.addresses");
    if (saved) $("addresses").value = saved;
  } catch (_) { /* sem localStorage */ }
  updateCount();
  refreshUsage();
  mapsReady = loadMaps();
}

function loadMaps() {
  if (!cfg.maps_js_api_key) {
    $("map").innerHTML = '<p class="muted center">MAPS_JS_API_KEY não configurada no .env.</p>';
    return Promise.resolve(false);
  }
  return new Promise((resolve) => {
    window.__mapsLoaded = () => resolve(true);
    const s = document.createElement("script");
    s.src = "https://maps.googleapis.com/maps/api/js?" + new URLSearchParams({
      key: cfg.maps_js_api_key, v: "weekly", libraries: "geometry,marker",
      language: "pt-BR", region: "BR", callback: "__mapsLoaded", loading: "async",
    });
    s.async = true;
    s.onerror = () => resolve(false);
    document.head.appendChild(s);
  });
}

async function refreshUsage() {
  try {
    const u = await (await fetch("/api/usage")).json();
    $("usage").textContent =
      `Hoje: ${u.today_shipments} shipments · Mês (cobráveis): ${u.month_billable}/${u.monthly_cap}`;
  } catch (_) { /* ignora */ }
}

function addresses() {
  return $("addresses").value.split("\n").map((l) => l.trim()).filter(Boolean);
}

function updateCount() {
  $("count").textContent = `${addresses().length} endereço(s)`;
}

async function submit(ev) {
  ev.preventDefault();
  const body = {
    store_address: $("store").value,
    addresses: addresses(),
    departure: $("departure").value,
    deadline_minutes: Number($("deadline").value),
    couriers: $("couriers").value,
    capacity_slack: $("slack").value === "" ? null : Number($("slack").value) / 100,
    service_minutes: $("service").value === "" ? null : Number($("service").value),
  };
  try {
    localStorage.setItem("biffy.addresses", $("addresses").value);
    localStorage.setItem("biffy.couriers", $("couriers").value);
  } catch (_) { /* ok */ }

  $("submit").disabled = true;
  $("submit").textContent = "Roteirizando…";
  $("alerts").innerHTML = "";
  $("routes").innerHTML = "";
  try {
    const resp = await fetch("/api/plan", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (!resp.ok) {
      const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      $("alerts").innerHTML = `<div class="alert err">${esc(msg)}</div>`;
      return;
    }
    render(data);
  } catch (e) {
    $("alerts").innerHTML = `<div class="alert err">Erro de rede: ${esc(e.message)}</div>`;
  } finally {
    $("submit").disabled = false;
    $("submit").textContent = "Roteirizar";
    refreshUsage();
  }
}

function render(data) {
  const sol = data.solution;
  const a = [];
  if (sol.validate_only) {
    a.push(`<div class="alert warn"><b>Modo VALIDATE_ONLY</b>: a requisição foi validada (grátis), mas não gera rotas.
      Para roteirizar de verdade, use <code>SOLVING_MODE=DEFAULT_SOLVE</code> no .env.</div>`);
    if (sol.validation_errors.length)
      a.push(`<div class="alert err">Erros de validação:<ul>${sol.validation_errors.map((e) => `<li>${esc(e)}</li>`).join("")}</ul></div>`);
    else
      a.push(`<div class="alert ok">Requisição válida: ${data.stops.length} entregas geocodificadas.</div>`);
  } else {
    if (sol.extra_couriers_needed > 0) {
      const cap = data.reserve_capacity_l ? ` com caçamba de ${data.reserve_capacity_l} L` : "";
      a.push(`<div class="alert err big">A equipe não dá conta: chame mais ${sol.extra_couriers_needed} entregador(es)${cap}.</div>`);
    } else if (!sol.infeasible.length)
      a.push(`<div class="alert ok big">A equipe dá conta de todas as entregas no prazo (até ${hhmm(data.deadline)}).</div>`);
    if (sol.infeasible.length)
      a.push(`<div class="alert err">Inviáveis mesmo com reforço (${sol.infeasible.length}):
        <ul>${sol.infeasible.map((s) => `<li>${esc(s.address)} (${esc(s.order)}) — ${esc(sol.infeasible_reasons[s.id] || "")}</li>`).join("")}</ul></div>`);
    if (sol.from_cache) a.push(`<div class="alert ok">Resultado do cache (nenhuma cobrança nova).</div>`);
    else if (sol.shipments_billed) a.push(`<div class="alert warn">Esta chamada usou ${sol.shipments_billed} shipments cobráveis.</div>`);
  }
  if (data.bad_lines.length)
    a.push(`<div class="alert err">Linhas ignoradas por tipo de pedido inválido:
      <ul>${data.bad_lines.map((b) => `<li>${esc(b.address)}: ${esc(b.error)}</li>`).join("")}</ul></div>`);
  if (data.not_found.length)
    a.push(`<div class="alert err">Endereços não encontrados (fora da rota):
      <ul>${data.not_found.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></div>`);
  if (data.imprecise.length)
    a.push(`<div class="alert warn">Localização aproximada; confira:
      <ul>${data.imprecise.map((i) => `<li>${esc(i.address)} → ${esc(i.formatted_address || "")}</li>`).join("")}</ul></div>`);
  $("alerts").innerHTML = a.join("");

  $("routes").innerHTML = sol.routes.map((r) => {
    const c = COLORS[(r.courier - 1) % COLORS.length];
    const km = (r.distance_m / 1000).toFixed(1);
    const rows = r.stops.map((s) =>
      `<tr><td class="n">${s.sequence}</td><td class="eta">${hhmm(s.eta)}</td><td>${esc(s.stop.address)}</td><td class="ord">${esc(s.stop.order)}</td></tr>`).join("");
    const load = r.capacity_l
      ? `${fmt(r.load_l)} de ${fmt(r.capacity_l)} L (${Math.round((100 * r.load_l) / r.capacity_l)}%)`
      : `${fmt(r.load_l)} L`;
    const links = r.maps_links.map((l, i) =>
      `<a href="${esc(l)}" target="_blank" rel="noopener">Abrir no Maps${r.maps_links.length > 1 ? ` (parte ${i + 1})` : ""}</a>`).join("");
    return `<div class="route" style="--c:${c}">
      <h3>${esc(r.name || `Entregador ${r.courier}`)} ${r.is_reserve ? '<span class="tag">reforço</span>' : ""}
        <span class="muted">${r.stops.length} entregas · ${load} · ${km} km · última às ${hhmm(r.stops[r.stops.length - 1].eta)}</span></h3>
      <table>${rows}</table>
      <div class="links">${links}</div>
    </div>`;
  }).join("");

  drawMap(data);
}

async function drawMap(data) {
  if (!(await mapsReady)) return;
  if (!map) {
    $("map").innerHTML = "";
    map = new google.maps.Map($("map"), { mapId: cfg.maps_map_id, gestureHandling: "greedy" });
  }
  overlays.forEach((o) => (o.setMap ? o.setMap(null) : (o.map = null)));
  overlays = [];
  const bounds = new google.maps.LatLngBounds();
  const { AdvancedMarkerElement, PinElement } = google.maps.marker;

  const mark = (loc, glyph, color, title) => {
    const pin = new PinElement({ glyph: String(glyph), background: color, borderColor: "#fff", glyphColor: "#fff" });
    const m = new AdvancedMarkerElement({ map, position: { lat: loc.lat, lng: loc.lng }, content: pin.element, title });
    overlays.push(m);
    bounds.extend(m.position);
  };

  mark(data.depot.location, "L", "#000", "Loja");
  const routed = new Set();
  data.solution.routes.forEach((r) => {
    const c = COLORS[(r.courier - 1) % COLORS.length];
    if (r.polyline) {
      const path = google.maps.geometry.encoding.decodePath(r.polyline);
      overlays.push(new google.maps.Polyline({ map, path, strokeColor: c, strokeOpacity: 0.85, strokeWeight: 4 }));
    }
    r.stops.forEach((s) => {
      routed.add(s.stop.id);
      mark(s.stop.location, s.sequence, c, `${r.courier}.${s.sequence} ${hhmm(s.eta)} — ${s.stop.address}`);
    });
  });
  // paradas sem rota (VALIDATE_ONLY ou inviáveis) em cinza
  data.stops.filter((s) => !routed.has(s.id)).forEach((s) => mark(s.location, "•", "#888", s.address));
  map.fitBounds(bounds);
}

$("plan-form").addEventListener("submit", submit);
$("addresses").addEventListener("input", updateCount);
boot();
