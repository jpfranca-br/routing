"use strict";

const COLORS = ["#d62728", "#1f77b4", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf",
                "#8c564b", "#e377c2", "#bcbd22", "#7f7f7f", "#393b79", "#637939"];
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => Number(n).toLocaleString("pt-BR", { maximumFractionDigits: 2 });
// "5521999998888" → "(21) 99999-8888"; números de fora do Brasil ficam "+DDI…"
const fmtPhone = (d) => {
  if (!d) return "";
  const m = /^55(\d{2})(\d{4,5})(\d{4})$/.exec(d);
  return m ? `(${m[1]}) ${m[2]}-${m[3]}` : `+${d}`;
};
const hhmm = (iso) => new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (_) { /* sem localStorage */ } },
};

let cfg = null;
let couriers = [];
let packages = [];
let map = null;
let overlays = [];
let mapsReady = null;
let lastPlan = null;

async function api(path, opts = {}) {
  const resp = await fetch(path, {
    ...opts, headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const d = data.detail;
    const msg = typeof d === "string" ? d
      : Array.isArray(d) ? d.map((e) => String(e.msg).replace(/^Value error, /, "")).join("; ")
      : `erro ${resp.status}`;
    throw new Error(msg);
  }
  return data;
}

// ---------------- navegação ----------------

function showView() {
  const view = (location.hash || "#roteirizar").slice(1);
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== `view-${view}`));
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === view));
}
window.addEventListener("hashchange", showView);

// ---------------- boot ----------------

async function boot() {
  showView();
  cfg = await api("/api/config");
  $("store").value = store.get("biffy.store") || cfg.store_address || "";
  $("deadline").value = cfg.default_deadline_minutes;
  $("service").value = cfg.service_minutes;
  $("departure").value = cfg.suggested_departure;
  $("mode-badge").textContent = `${cfg.solving_mode} · ${cfg.travel_mode}`;
  $("addresses").value = store.get("biffy.orders") || "";
  resetCourierForm();
  await Promise.all([loadCouriers(), loadPackages()]);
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
    const u = await api("/api/usage");
    $("usage").textContent =
      `Hoje: ${u.today_shipments} shipments · Mês (cobráveis): ${u.month_billable}/${u.monthly_cap}`;
  } catch (_) { /* ignora */ }
}

// ---------------- entregadores ----------------

async function loadCouriers() {
  couriers = await api("/api/couriers");
  renderCourierTable();
  renderTeam();
}

function renderCourierTable() {
  $("courier-empty").hidden = couriers.length > 0;
  $("courier-rows").innerHTML = couriers.map((c) => `
    <tr>
      <td>${esc(c.name)}</td>
      <td>${esc(c.plate) || '<span class="muted">—</span>'}</td>
      <td class="num">${esc(fmtPhone(c.whatsapp)) || '<span class="muted">—</span>'}</td>
      <td class="num">${fmt(c.capacity_l)} L</td>
      <td class="num">${Math.round(c.slack * 100)}%</td>
      <td><span class="pill ${c.kind}">${c.kind === "fixo" ? "Fixo" : "Extra"}</span></td>
      <td class="act">
        <button class="link" data-edit="${esc(c.id)}">Editar</button>
        <button class="link" data-del="${esc(c.id)}">Excluir</button>
      </td>
    </tr>`).join("");
}

function renderTeam() {
  const saved = JSON.parse(store.get("biffy.team") || "null"); // {id: bool}
  const item = (c, def) => {
    const checked = saved && c.id in saved ? saved[c.id] : def;
    return `<label><input type="checkbox" data-team="${esc(c.id)}" ${checked ? "checked" : ""}>
      ${esc(c.name)} <span class="meta">${[c.plate, `${fmt(c.capacity_l)} L`, `${Math.round(c.slack * 100)}%`]
        .filter(Boolean).map(esc).join(" · ")}</span></label>`;
  };
  const fixed = couriers.filter((c) => c.kind === "fixo");
  const extra = couriers.filter((c) => c.kind === "extra");
  $("team-fixed").innerHTML = fixed.map((c) => item(c, true)).join("")
    || '<p class="muted">Nenhum fixo cadastrado. <a href="#entregadores">Cadastrar</a></p>';
  $("team-extra").innerHTML = extra.map((c) => item(c, true)).join("")
    || '<p class="muted">Nenhum extra cadastrado: o sistema só dirá quantos chamar.</p>';
}

function teamSelection() {
  const sel = {};
  document.querySelectorAll("[data-team]").forEach((el) => (sel[el.dataset.team] = el.checked));
  store.set("biffy.team", JSON.stringify(sel));
  const kind = Object.fromEntries(couriers.map((c) => [c.id, c.kind]));
  const on = Object.keys(sel).filter((id) => sel[id]);
  return { courier_ids: on.filter((id) => kind[id] === "fixo"), extra_ids: on.filter((id) => kind[id] === "extra") };
}

function resetCourierForm() {
  $("c-id").value = "";
  $("c-name").value = "";
  $("c-plate").value = "";
  $("c-whatsapp").value = "";
  $("c-capacity").value = cfg.default_capacity_l;
  $("c-slack").value = Math.round(cfg.capacity_slack * 100);
  $("c-kind").value = "fixo";
  $("courier-form-title").textContent = "Novo entregador";
  $("c-cancel").hidden = true;
}

function editCourier(id) {
  const c = couriers.find((x) => x.id === id);
  if (!c) return;
  $("c-id").value = c.id;
  $("c-name").value = c.name;
  $("c-plate").value = c.plate;
  $("c-whatsapp").value = fmtPhone(c.whatsapp);
  $("c-capacity").value = c.capacity_l;
  $("c-slack").value = Math.round(c.slack * 100);
  $("c-kind").value = c.kind;
  $("courier-form-title").textContent = `Editar ${c.name}`;
  $("c-cancel").hidden = false;
  $("c-name").focus();
}

async function saveCourier(ev) {
  ev.preventDefault();
  const id = $("c-id").value;
  const body = {
    name: $("c-name").value, plate: $("c-plate").value, whatsapp: $("c-whatsapp").value,
    capacity_l: Number($("c-capacity").value), slack: Number($("c-slack").value) / 100,
    kind: $("c-kind").value,
  };
  try {
    await api(id ? `/api/couriers/${encodeURIComponent(id)}` : "/api/couriers",
      { method: id ? "PUT" : "POST", body: JSON.stringify(body) });
    $("courier-msg").textContent = `${body.name} salvo.`;
    resetCourierForm();
    await loadCouriers();
  } catch (e) {
    $("courier-msg").textContent = `Erro: ${e.message}`;
  }
}

async function deleteCourier(id) {
  const c = couriers.find((x) => x.id === id);
  if (!c || !confirm(`Excluir ${c.name}?`)) return;
  try {
    await api(`/api/couriers/${encodeURIComponent(id)}`, { method: "DELETE" });
    if ($("c-id").value === id) resetCourierForm();
    await loadCouriers();
  } catch (e) {
    $("courier-msg").textContent = `Erro: ${e.message}`;
  }
}

$("courier-rows").addEventListener("click", (ev) => {
  const t = ev.target;
  if (t.dataset.edit) editCourier(t.dataset.edit);
  if (t.dataset.del) deleteCourier(t.dataset.del);
});
$("courier-form").addEventListener("submit", saveCourier);
$("c-cancel").addEventListener("click", resetCourierForm);

// ---------------- embalagens ----------------

async function loadPackages() {
  packages = await api("/api/packages");
  $("package-rows").innerHTML = packages.map((p) => `
    <tr>
      <td><b>${esc(p.code)}</b></td>
      <td class="num">${fmt(p.volume_l)} L</td>
      <td class="act">
        <button class="link" data-pedit="${esc(p.code)}">Editar</button>
        <button class="link" data-pdel="${esc(p.code)}">Excluir</button>
      </td>
    </tr>`).join("") || '<tr><td colspan="3" class="muted">Nenhuma embalagem cadastrada.</td></tr>';
  $("types-hint").textContent = packages.length
    ? "Embalagens: " + packages.map((p) => `${p.code} = ${fmt(p.volume_l)} L`).join(" · ") + " (ex.: 2M+P)"
    : "Nenhuma embalagem cadastrada.";
}

$("package-rows").addEventListener("click", async (ev) => {
  const t = ev.target;
  if (t.dataset.pedit) {
    const p = packages.find((x) => x.code === t.dataset.pedit);
    $("p-code").value = p.code;
    $("p-volume").value = p.volume_l;
    $("p-volume").focus();
  }
  if (t.dataset.pdel && confirm(`Excluir a embalagem ${t.dataset.pdel}?`)) {
    try {
      await api(`/api/packages/${encodeURIComponent(t.dataset.pdel)}`, { method: "DELETE" });
      await loadPackages();
    } catch (e) { $("package-msg").textContent = `Erro: ${e.message}`; }
  }
});

$("package-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const p = await api("/api/packages", {
      method: "PUT", body: JSON.stringify({ code: $("p-code").value, volume_l: Number($("p-volume").value) }),
    });
    $("package-msg").textContent = `${p.code} = ${fmt(p.volume_l)} L salvo.`;
    $("p-code").value = "";
    $("p-volume").value = "";
    await loadPackages();
  } catch (e) { $("package-msg").textContent = `Erro: ${e.message}`; }
});

// ---------------- roteirizar ----------------

function orderLines() {
  return $("addresses").value.split("\n").map((l) => l.trim()).filter(Boolean);
}

function updateCount() {
  $("count").textContent = `${orderLines().length} entrega(s)`;
}

async function submitPlan(ev) {
  ev.preventDefault();
  const team = teamSelection();
  if (!team.courier_ids.length) {
    $("alerts").innerHTML = '<div class="alert err">Marque ao menos um entregador fixo trabalhando hoje.</div>';
    return;
  }
  const body = {
    store_address: $("store").value,
    addresses: orderLines(),
    departure: $("departure").value,
    deadline_minutes: Number($("deadline").value),
    service_minutes: $("service").value === "" ? null : Number($("service").value),
    ...team,
  };
  store.set("biffy.orders", $("addresses").value);
  store.set("biffy.store", $("store").value);

  $("submit").disabled = true;
  $("submit").textContent = "Roteirizando…";
  $("alerts").innerHTML = "";
  $("routes").innerHTML = "";
  try {
    render(await api("/api/plan", { method: "POST", body: JSON.stringify(body) }));
  } catch (e) {
    $("alerts").innerHTML = `<div class="alert err">${esc(e.message)}</div>`;
  } finally {
    $("submit").disabled = false;
    $("submit").textContent = "Roteirizar";
    refreshUsage();
  }
}

const pedido = (s) => (s.order_id ? `Pedido ${s.order_id}` : "Sem nº de pedido");
const issueList = (items, fn) => `<ul>${items.map((i) => `<li>${fn(i)}</li>`).join("")}</ul>`;

function render(data) {
  lastPlan = data;
  const sol = data.solution;
  const a = [];
  if (sol.validate_only) {
    a.push(`<div class="alert warn"><b>Modo VALIDATE_ONLY</b>: a requisição foi validada (grátis), mas não gera rotas.
      Para roteirizar de verdade, use <code>SOLVING_MODE=DEFAULT_SOLVE</code> no .env.</div>`);
    a.push(sol.validation_errors.length
      ? `<div class="alert err">Erros de validação:${issueList(sol.validation_errors, esc)}</div>`
      : `<div class="alert ok">Requisição válida: ${data.stops.length} entregas geocodificadas.</div>`);
  } else {
    const called = sol.routes.filter((r) => r.is_reserve);
    if (called.length) {
      const who = data.generic_extras
        ? `mais ${called.length} entregador(es) (caçamba de ${fmt(called[0].capacity_l)} L)`
        : called.map((r) => `${esc(r.name)}${r.plate ? ` (${esc(r.plate)})` : ""}`).join(", ");
      a.push(`<div class="alert err big">A equipe não dá conta. Chame: ${who}.</div>`);
    } else if (!sol.infeasible.length) {
      a.push(`<div class="alert ok big">A equipe dá conta de todas as entregas no prazo (até ${hhmm(data.deadline)}).</div>`);
    }
    if (sol.infeasible.length)
      a.push(`<div class="alert err">Inviáveis mesmo com os extras (${sol.infeasible.length}):${issueList(sol.infeasible,
        (s) => `${esc(pedido(s))}: ${esc(s.address)} (${esc(s.package)}): ${esc(sol.infeasible_reasons[s.id] || "")}`)}</div>`);
    if (sol.from_cache) a.push('<div class="alert ok">Resultado do cache (nenhuma cobrança nova).</div>');
    else if (sol.shipments_billed) a.push(`<div class="alert warn">Esta chamada usou ${sol.shipments_billed} shipments cobráveis.</div>`);
  }
  if (data.bad_lines.length)
    a.push(`<div class="alert err">Linhas ignoradas:${issueList(data.bad_lines,
      (b) => `${esc(b.order_id ? `Pedido ${b.order_id}: ` : "")}${esc(b.address)}: ${esc(b.error)}`)}</div>`);
  if (data.not_found.length)
    a.push(`<div class="alert err">Endereços não encontrados (fora da rota):${issueList(data.not_found,
      (i) => `${esc(pedido(i))}: ${esc(i.address)}`)}</div>`);
  if (data.imprecise.length)
    a.push(`<div class="alert warn">Localização aproximada, confira:${issueList(data.imprecise,
      (i) => `${esc(pedido(i))}: ${esc(i.address)} → ${esc(i.formatted_address)}`)}</div>`);
  $("alerts").innerHTML = a.join("");

  $("routes").innerHTML = sol.routes.map((r, idx) => {
    const c = COLORS[(r.courier - 1) % COLORS.length];
    const km = (r.distance_m / 1000).toFixed(1);
    const rows = r.stops.map((s) => `<tr>
      <td class="n">${s.sequence}</td><td class="eta">${hhmm(s.eta)}</td>
      <td class="ped">${esc(s.stop.order_id)}</td><td>${esc(s.stop.address)}</td>
      <td class="ord">${esc(s.stop.package)}</td></tr>`).join("");
    const load = r.capacity_l
      ? `${fmt(r.load_l)} de ${fmt(r.capacity_l)} L (${Math.round((100 * r.load_l) / r.capacity_l)}%)`
      : `${fmt(r.load_l)} L`;
    const links = r.maps_links.map((l, i) =>
      `<a href="${esc(l)}" target="_blank" rel="noopener">Abrir no Maps${r.maps_links.length > 1 ? ` (parte ${i + 1})` : ""}</a>`).join("");
    // com número cadastrado, abre a conversa do entregador; sem número, o WhatsApp pede o contato
    const wa = `https://wa.me/${r.whatsapp || ""}?text=${encodeURIComponent(routeMessage(r))}`;
    const waLabel = r.whatsapp ? `WhatsApp para ${esc(r.name)}` : "Enviar no WhatsApp (escolher contato)";
    return `<div class="route" style="--c:${c}">
      <h3>${esc(r.name)} ${r.plate ? `<span class="plate">${esc(r.plate)}</span>` : ""}
        ${r.is_reserve ? '<span class="tag">extra chamado</span>' : ""}
        <span class="muted">${r.stops.length} entregas · ${load} · ${km} km · última entrega ${hhmm(r.stops[r.stops.length - 1].eta)}</span>
        ${r.return_at ? `<span class="back">volta à loja ${hhmm(r.return_at)}</span>` : ""}</h3>
      <table>${rows}</table>
      <div class="links">${links}
        <a class="wa" href="${esc(wa)}" target="_blank" rel="noopener" title="${esc(fmtPhone(r.whatsapp))}">${waLabel}</a>
        <button type="button" class="copy" data-copy="${idx}">Copiar texto</button>
      </div>
    </div>`;
  }).join("");

  drawMap(data);
}

function routeMessage(r) {
  const lines = [
    `*Biffy: rota de ${r.name}*${r.plate ? ` (${r.plate})` : ""}`,
    `Saída: ${hhmm(lastPlan.departure)} · ${r.stops.length} entregas`,
    "",
    ...r.stops.map((s) =>
      `${s.sequence}. ${hhmm(s.eta)} · Pedido ${s.stop.order_id || "?"} · ${s.stop.address} (${s.stop.package})`),
    "",
    ...(r.return_at ? [`Volta à loja: ~${hhmm(r.return_at)}`] : []),
    "",
    ...r.maps_links.map((l, i) => `Maps${r.maps_links.length > 1 ? ` parte ${i + 1}` : ""}: ${l}`),
  ];
  return lines.join("\n");
}

$("routes").addEventListener("click", async (ev) => {
  const idx = ev.target.dataset.copy;
  if (idx === undefined || !lastPlan) return;
  const text = routeMessage(lastPlan.solution.routes[Number(idx)]);
  try {
    await navigator.clipboard.writeText(text);
    ev.target.textContent = "Copiado!";
  } catch (_) {
    prompt("Copie o texto:", text);
  }
  setTimeout(() => (ev.target.textContent = "Copiar texto"), 1500);
});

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
      mark(s.stop.location, s.sequence, c,
        `${r.name} #${s.sequence} · ${hhmm(s.eta)} · ${pedido(s.stop)} · ${s.stop.address}`);
    });
  });
  // paradas sem rota (VALIDATE_ONLY ou inviáveis) em cinza
  data.stops.filter((s) => !routed.has(s.id)).forEach((s) => mark(s.location, "•", "#888", `${pedido(s)} · ${s.address}`));
  map.fitBounds(bounds);
}

$("plan-form").addEventListener("submit", submitPlan);
$("addresses").addEventListener("input", updateCount);
boot();
