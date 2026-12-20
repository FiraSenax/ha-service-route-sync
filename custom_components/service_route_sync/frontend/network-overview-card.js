/* Read-only overview. Only the authenticated HA websocket supplies private data. */
const TYPE = "service-route-sync-network-overview";
const DISPLAY_NAME = "Service Route Sync for UniFi";
const SOURCES = {primary: "WAN 1", secondary: "WAN 2", wan_cf: "Cloudflare", wan_google: "Google"};
const COPY = {
  en: {
    title: "Network overview", description: `WAN, clients, Wi-Fi and routes from ${DISPLAY_NAME}`,
    admin: "Only administrators can view network details.", source: "Configuration entry",
    choose: "Select a network", empty: "No entries available.", refresh: "Refresh overview",
    loading: "Loading…", failed: "Unable to load the overview. Try refreshing.",
    ok: "OK", disabled: "Disabled", pending: "Pending", error: "Unavailable", stale: "Stale",
    up: "Up", down: "Down", unknown: "Unknown", download: "Download", upload: "Upload",
    latency: "Latency", availability: "Availability", loss: "Packet loss", link: "Link",
    quality: "Quality · 24 h", series: "Measurement source", now: "Now", start: "24 h ago",
    history: "Sample history", noData: "No samples in the last 24 hours.",
    downSamples: "Link-down samples", peak: "Sample peak", missing: "Gaps indicate missing data.",
    clients: "Monitored clients", online: "online", wifi: "Wi-Fi", devices: "Devices",
    station: "client", stations: "clients", api: "UniFi API", clientApi: "Clients", routeApi: "Routes",
    success: "Last successful fetch", routes: "Destination networks", checked: "Last check",
    preview: "Preview", current: "Applied", review_required: "Review required",
    added: "Added", removed: "Removed", more: "more", unchanged: "No changes",
    areas: {
      router: "Check the router", upstream: "Check the upstream connection", dns: "Check DNS",
      client: "Check the client", unknown: "Cause unclear", none: "No issue detected in current readings",
    },
    evidence: {
      primary_down: "{primary} link down", secondary_down: "{secondary} link down",
      wan_loss: "Packet loss to both ping targets", wan_latency: "Both pings above 80 ms",
      dns_failed: "DNS check failed", client_loss: "Packet loss to the client",
      conflict: "Conflicting readings", incomplete: "Insufficient data",
      endpoint_failure: "Public endpoint check failed",
    },
  },
  de: {
    title: "Netzwerkübersicht", description: `WAN, Clients, WLAN und Routing von ${DISPLAY_NAME}`,
    admin: "Nur Administratoren können Netzwerkdetails sehen.", source: "Konfigurationseintrag",
    choose: "Netzwerk auswählen", empty: "Keine Einträge verfügbar.", refresh: "Übersicht aktualisieren",
    loading: "Wird geladen …", failed: "Übersicht konnte nicht geladen werden. Bitte erneut versuchen.",
    ok: "OK", disabled: "Deaktiviert", pending: "Ausstehend", error: "Nicht verfügbar", stale: "Veraltet",
    up: "Verbunden", down: "Getrennt", unknown: "Unbekannt", download: "Download", upload: "Upload",
    latency: "Latenz", availability: "Verfügbarkeit", loss: "Paketverlust", link: "Verbindung",
    quality: "Qualität · 24 h", series: "Messquelle", now: "Jetzt", start: "Vor 24 h",
    history: "Messverlauf", noData: "Keine Messwerte in den letzten 24 Stunden.",
    downSamples: "Messungen ohne Link", peak: "Höchster Messwert", missing: "Lücken zeigen fehlende Daten.",
    clients: "Überwachte Clients", online: "online", wifi: "WLAN", devices: "Geräte",
    station: "Client", stations: "Clients", api: "UniFi-API", clientApi: "Clients", routeApi: "Routen",
    success: "Letzter erfolgreicher Abruf", routes: "Zielnetze", checked: "Letzte Prüfung",
    preview: "Vorschau", current: "Angewendet", review_required: "Prüfung erforderlich",
    added: "Hinzugefügt", removed: "Entfernt", more: "weitere", unchanged: "Keine Änderungen",
    areas: {
      router: "Router prüfen", upstream: "Internetanbindung prüfen", dns: "DNS prüfen",
      client: "Client prüfen", unknown: "Ursache unklar", none: "Aktuelle Messwerte unauffällig",
    },
    evidence: {
      primary_down: "{primary} getrennt", secondary_down: "{secondary} getrennt",
      wan_loss: "Paketverlust zu beiden Ping-Zielen", wan_latency: "Beide Pings über 80 ms",
      dns_failed: "DNS-Test fehlgeschlagen", client_loss: "Paketverlust zum Client",
      conflict: "Widersprüchliche Messwerte", incomplete: "Zu wenige Messwerte",
      endpoint_failure: "Öffentlicher Endpunkttest fehlgeschlagen",
    },
  },
};

function locale(language) {
  return /^de([-_]|$)/i.test(language) ? "de" : "en";
}

const bounded = (items, max) => Array.isArray(items) && items.length <= max;
const label = value => typeof value === "string" && value.length <= 512;
const number = (value, max = Infinity) => Number.isFinite(value) && value >= 0 && value <= max;
const count = value => Number.isSafeInteger(value) && value >= 0;
const metric = (value, max) => value === null || number(value, max);
const link = value => value === null || typeof value === "boolean";

function check(valid) {
  if (!valid) throw new Error("Invalid network overview");
}

// Check collection sizes and discriminants before building DOM or SVG paths.
function validate(data) {
  check(label(data.title) && number(data.time, 253402300799));
  const {network, clients, wifi, routes, history, current, indication} = data;
  const endpoints = [data.api.devices, data.api.clients];
  if (data.api.routes) endpoints.push(data.api.routes);
  for (const section of [network, clients, wifi, routes, ...endpoints]) {
    check(["disabled", "pending", "error", "stale", "ok"].includes(section.state));
  }
  for (const section of endpoints) {
    check(metric(section.last_success, 253402300799));
  }
  if (network.state === "ok") {
    check(network.primary || network.secondary);
    for (const wan of [network.primary, network.secondary]) {
      if (wan !== null) check((wan.label == null || label(wan.label)) && link(wan.link_up) && metric(wan.latency_ms)
        && metric(wan.availability_pct, 100) && metric(wan.download_mbit_s) && metric(wan.upload_mbit_s));
    }
  }
  if (clients.state === "ok") check(count(clients.total) && count(clients.online) && clients.online <= clients.total);
  if (wifi.state === "ok") check(count(wifi.total) && (wifi.access_points === null || count(wifi.access_points)));
  if (routes.state === "ok") {
    check(["preview", "current", "review_required"].includes(routes.mode)
      && number(routes.observed_at, data.time) && bounded(routes.services, 128));
    for (const route of routes.services) {
      check(label(route.service));
      for (const side of ["added", "removed"]) {
        const total = route[side + "_count"];
        check(bounded(route[side], 50) && count(total) && total >= route[side].length
          && route[side].every(cidr => typeof cidr === "string" && cidr.length <= 64));
      }
    }
  }
  check(bounded(history, 1800) && bounded(current, 4));
  for (const point of [...history, ...current]) {
    check(typeof point.source === "string" && Object.hasOwn(SOURCES, point.source)
      && number(point.time, data.time) && link(point.link_up)
      && metric(point.latency_ms) && metric(point.loss_pct, 100));
  }
  check(typeof indication.area === "string" && Object.hasOwn(COPY.en.areas, indication.area)
    && bounded(indication.evidence, 16)
    && indication.evidence.every(code => typeof code === "string" && Object.hasOwn(COPY.en.evidence, code)));
  return data;
}

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function group(className, ...children) {
  const row = el("div", undefined, className);
  row.append(...children);
  return row;
}

function select(name, options, value, change) {
  const control = el("select");
  control.setAttribute("aria-label", name);
  for (const [id, title] of options) control.add(new Option(title, id));
  control.value = value;
  control.onchange = () => change(control.value);
  return control;
}

function status(state, text) {
  return el("span", text[state], "state " + state);
}

function svg(tag, attributes) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

function graphic(points, key, x, max) {
  const track = svg("svg", {viewBox: "0 0 1000 100", preserveAspectRatio: "none", "aria-hidden": true});
  const draw = (d, color, width) => track.append(svg("path", {
    d, fill: "none", stroke: color, "stroke-width": width, "stroke-linecap": "round",
    "vector-effect": "non-scaling-stroke",
  }));
  if (key === "link_up") {
    // Points indicate observations only. Never extrapolate duration between them.
    for (const state of [true, false]) {
      draw(points.filter(p => p.link_up === state).map(p => `M${x(p)} 10V90`).join(""),
        state ? "var(--good)" : "var(--bad)", state ? 2 : 4);
    }
    return track;
  }
  let path = "";
  let previous;
  for (const p of points) {
    if (p[key] === null) {
      previous = undefined;
      continue;
    }
    const start = previous === undefined || p.time - previous > 600;
    const point = `${x(p)} ${(94 - 88 * (p[key] / (max || 1))).toFixed(2)}`;
    // A round, zero-length stroke keeps isolated measurements visible.
    path += start ? `M${point}l0 0` : `L${point}`;
    previous = p.time;
  }
  draw(path, key === "loss_pct" ? "var(--warn)" : "var(--accent)", 2);
  return track;
}

function qualityView(data, source, chooseSource, text, format, date) {
  const section = el("section");
  const available = Object.keys(SOURCES).filter(id =>
    data.current.some(p => p.source === id) || data.history.some(p => p.source === id));
  const title = el("h3", text.quality);
  if (!available.length) {
    section.append(title, el("p", text.noData));
    return section;
  }
  if (!available.includes(source)) source = available[0];
  const options = available.map(id => [id, id.startsWith("wan_") ? "Ping · " + SOURCES[id] :
    data.network[id]?.label || SOURCES[id]]);
  const picker = select(text.series, options, source, chooseSource);
  picker.dataset.key = "source";
  section.append(group("row", title, picker));

  const probe = source.startsWith("wan_");
  const now = data.current.find(p => p.source === source);
  const start = data.time - 86400;
  const points = data.history.filter(p => p.source === source && p.time >= start);
  const x = p => Math.round((p.time - start) / 86400 * 1000);
  const latency = el("strong");
  const second = el("strong");
  const peak = key => Math.max(-1, ...points.map(p => p[key] ?? -1));
  const latencyPeak = peak("latency_ms");
  const lossPeak = peak("loss_pct");
  const maximum = (value, unit) => value < 0 ? "" : text.peak + " " + format(value, unit);
  const caption = el("span", maximum(latencyPeak, "ms"));
  const firstRow = group("row readings", latency, caption);
  const secondRow = group("row readings", second,
    el("span", probe ? maximum(lossPeak, "%") : text.missing));
  const down = points.filter(p => p.link_up === false).length;
  function show(p, historical) {
    latency.textContent = text.latency + " " + format(p?.latency_ms, "ms");
    if (probe) second.textContent = text.loss + " " + format(p?.loss_pct, "%");
    else if (historical) second.textContent = text.link + " " + text[p.link_up === null ? "unknown" : p.link_up ? "up" : "down"];
    else second.textContent = text.downSamples + " " + (points.some(p => p.link_up !== null) ? down : "—");
  }
  show(now, false);
  if (!points.length) {
    section.append(group("row readings", latency, second), el("p", text.noData));
    return section;
  }

  const plot = group("plot", firstRow, graphic(points, "latency_ms", x, latencyPeak), secondRow,
    graphic(points, probe ? "loss_pct" : "link_up", x, lossPeak));
  const cursors = [...plot.querySelectorAll("svg")].map(track => {
    const cursor = svg("line", {y1: 0, y2: 100, stroke: "currentColor", "vector-effect": "non-scaling-stroke"});
    track.append(cursor);
    return cursor;
  });
  if (probe) plot.classList.add("probe");
  const clock = new Intl.DateTimeFormat("en-GB", {hour: "2-digit", minute: "2-digit"});
  const ticks = [6, 12, 18].map(hour => el("span", clock.format((start + 3600 * hour) * 1000)));
  section.append(plot, group("axis", el("span", text.start), ...ticks, el("span", text.now)));

  // Explore real samples with the pointer or arrow keys, without interpolating gaps.
  let index = points.length - 1;
  plot.setAttribute("role", "slider");
  plot.tabIndex = 0;
  plot.dataset.key = "history";
  plot.setAttribute("aria-label", text.history + " · " + SOURCES[source] + ". " + text.missing);
  plot.setAttribute("aria-valuemin", "0");
  plot.setAttribute("aria-valuemax", String(index));
  function inspect(i) {
    index = Math.max(0, Math.min(points.length - 1, i));
    const point = points[index];
    show(point, true);
    caption.textContent = date(point.time);
    for (const cursor of cursors) {
      cursor.setAttribute("x1", x(point));
      cursor.setAttribute("x2", x(point));
      cursor.style.display = "";
    }
    plot.setAttribute("aria-valuenow", String(index));
    plot.setAttribute("aria-valuetext", [caption.textContent, latency.textContent, second.textContent].join(", "));
  }
  function reset() {
    show(now, false);
    for (const cursor of cursors) cursor.style.display = "none";
    caption.textContent = maximum(latencyPeak, "ms");
  }
  inspect(index);
  reset();
  plot.onfocus = () => inspect(index);
  plot.onblur = reset;
  plot.onpointerleave = () => { if (!plot.matches(":focus")) reset(); };
  plot.onpointermove = plot.onpointerdown = event => {
    const rect = plot.getBoundingClientRect();
    const position = 1000 * (event.clientX - rect.left) / rect.width;
    const distance = p => Math.abs(x(p) - position);
    inspect(points.reduce((best, p, i) => distance(p) < distance(points[best]) ? i : best, 0));
  };
  plot.onkeydown = event => {
    if (event.key === "Escape") return plot.blur();
    const keys = {Home: 0, End: points.length - 1, ArrowLeft: index - 1,
      ArrowRight: index + 1, ArrowDown: index - 1, ArrowUp: index + 1};
    if (!Object.hasOwn(keys, event.key)) return;
    event.preventDefault();
    inspect(keys[event.key]);
  };
  return section;
}

function wanView(network, text, format) {
  const section = el("section");
  if (network.state !== "ok") {
    section.append(group("row", el("h3", "WAN"), status(network.state, text)));
    return section;
  }
  const keys = ["primary", "secondary"].filter(key => network[key]);
  const table = el("table");
  const header = el("tr");
  header.append(el("th", "WAN"));
  for (const key of keys) {
    const {link_up} = network[key];
    const head = el("th", network[key].label || SOURCES[key]);
    head.append(status(link_up === null ? "unknown" : link_up ? "up" : "down", text));
    header.append(head);
  }
  table.append(header);
  for (const [field, name, unit] of [
    ["download_mbit_s", text.download, "Mbit/s"], ["upload_mbit_s", text.upload, "Mbit/s"],
    ["latency_ms", text.latency, "ms"], ["availability_pct", text.availability, "%"],
  ]) {
    const row = el("tr");
    row.append(el("th", name));
    for (const key of keys) row.append(el("td", format(network[key][field], unit)));
    table.append(row);
  }
  section.append(table);
  return section;
}

function routeView(routes, text, date) {
  const section = el("section");
  const header = group("row", el("h3", text.routes));
  section.append(header);
  if (routes.mode === "review_required" || routes.state === "ok") header.append(status(routes.mode, text));
  if (routes.state !== "ok") {
    section.append(status(routes.state, text));
    return section;
  }
  const changes = routes.services.filter(r => r.added_count || r.removed_count);
  section.append(el("p", text.checked + " · " + date(routes.observed_at)));
  if (!changes.length) section.append(el("p", text.unchanged));
  for (const route of changes) {
    const details = el("details");
    const summary = el("summary", route.service);
    summary.dataset.key = "route-" + route.service;
    const lists = group("lists");
    for (const key of ["added", "removed"]) {
      const total = route[key + "_count"];
      const count = el("span", (key === "added" ? "+" : "−") + total, key);
      count.setAttribute("aria-label", text[key] + " " + total);
      summary.append(" ", count);
      const column = group("", el("strong", text[key] + " · " + total));
      for (const cidr of route[key]) column.append(el("code", cidr));
      if (total > route[key].length) column.append(el("p", "+" + (total - route[key].length) + " " + text.more));
      lists.append(column);
    }
    details.append(summary, lists);
    section.append(details);
  }
  return section;
}

function localView({clients, wifi}, text) {
  const section = el("section");
  section.className = "local";
  const profiles = group("", el("h3", text.clients));
  const wireless = group("", el("h3", text.wifi));
  profiles.append(clients.state === "ok"
    ? el("div", `${clients.online} / ${clients.total} ${text.online}`) : status(clients.state, text));
  wireless.append(wifi.state === "ok"
    ? el("div", `${wifi.total} ${wifi.total === 1 ? text.station : text.stations} · ${wifi.access_points ?? "—"} ${wifi.access_points === 1 ? "AP" : "APs"}`)
    : status(wifi.state, text));
  section.append(profiles, wireless);
  return section;
}

function apiView(api, text, date) {
  const section = el("section");
  section.append(group("row", el("h3", text.api), el("span", text.success, "muted")));
  for (const [name, endpoint] of [[text.devices, api.devices], [text.clientApi, api.clients], [text.routeApi, api.routes]]) {
    if (!endpoint) continue;
    section.append(group("row api", el("span", name), status(endpoint.state, text),
      el("span", date(endpoint.last_success))));
  }
  return section;
}

const STYLES = `
:host{display:block;--ink:var(--primary-text-color,#202124);--surface:var(--card-background-color,#fff);
 --muted:var(--secondary-text-color,#606770);--line:var(--divider-color,#dce0e5);
 --accent:var(--primary-color,#039be5);--soft:color-mix(in srgb,var(--ink) 5%,transparent);
 --good:color-mix(in srgb,#00b390 60%,var(--ink));--bad:color-mix(in srgb,#ed3947 70%,var(--ink));
 --warn:color-mix(in srgb,#e28a00 62%,var(--ink))}
*{box-sizing:border-box;min-width:0}
ha-card{display:block;container-type:inline-size;color:var(--ink);background:var(--surface);
 font:inherit;font-size:14px;line-height:1.45;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
header,section,.note{padding:12px 16px}
section{border-top:1px solid var(--line)}
.row{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap}
h2,h3,p{margin:0}h2{font-size:20px;font-weight:500;line-height:1.3}
h3{font-size:15px;font-weight:600}p,.muted,.axis{color:var(--muted);font-size:13px}
button,select{cursor:pointer;color:inherit;font:inherit;border:0;border-radius:8px;
 background:var(--soft);max-width:100%;padding:5px 8px;min-height:36px}
option{background:var(--surface)}button{display:grid;place-items:center;width:40px;height:40px;border-radius:50%}
button:disabled{opacity:.55;cursor:default}summary{cursor:pointer;padding:9px 0}
summary:hover,select:hover,button:enabled:hover{color:var(--accent)}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
header .row:first-child{flex-wrap:nowrap}
table{width:100%;table-layout:fixed;border-spacing:0;text-align:right;font-size:14px;color:inherit}
th,td{font-weight:500;padding:2px 0 2px 4px;vertical-align:bottom}
th:first-child{text-align:left;padding-left:0}tr:not(:first-child) th{font-weight:400;color:var(--muted)}
tr:first-child th{padding-bottom:6px;font-size:15px;font-weight:600}
.state{display:inline-flex;align-items:center;gap:5px;color:var(--muted);font-size:13px;font-weight:500}
th .state{margin-left:7px}.state::before,.signal strong::before{content:"";display:inline-block;width:7px;
 height:7px;border-radius:50%;background:currentColor;flex:none}
.ok,.up,.added,.none strong{color:var(--good)}.down,.error,.removed{color:var(--bad)}
.review_required,.stale,.signal:not(.unknown,.none) strong{color:var(--warn)}
.signal{padding:9px 16px;background:var(--soft);font-size:13px}
.signal strong{font-weight:600}.signal strong::before{margin-right:7px}.signal span{margin-left:6px}
.readings{margin:6px 0;font-size:13px}.readings strong{font-weight:500}
.readings span{color:var(--muted);font-size:12px}
.plot{position:relative;cursor:crosshair;touch-action:pan-y}
.plot svg{display:block;width:100%;height:66px;border-radius:3px;
 background:repeating-linear-gradient(90deg,var(--line),var(--line) 1px,transparent 1px,transparent 25%),var(--soft)}
.plot svg:last-of-type{height:12px}.probe svg:last-of-type{height:36px}
.axis{margin-top:4px;font-size:12px;display:grid;grid-template-columns:1fr 2fr 2fr 2fr 1fr;text-align:center}
.axis span:first-child{text-align:left;white-space:nowrap}.axis span:last-child{text-align:right}
.local,.lists{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.local > div + div{padding-left:12px;border-left:1px solid var(--line)}
.lists{font-size:13px;background:var(--soft);padding:10px;border-radius:8px}
code{display:block;font-size:12px;margin:3px 0}.added,.removed{font-weight:600;white-space:nowrap;margin-left:4px}
.api{margin-top:6px;font-size:13px}.api .state{margin-right:auto}.api>span:first-child{min-width:55px}
@container(max-width:390px){header,section,.note,.signal{padding-inline:12px}
 th .state{display:flex;justify-content:flex-end;margin-left:0}
 .local{font-size:13px}.lists{grid-template-columns:1fr}}
@container(max-width:300px){table{font-size:12px}h2{font-size:18px}
 .local{grid-template-columns:1fr;gap:6px}.local>div+div{padding-left:0;border-left:none}}
`;

export class NetworkOverviewCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.generation = 0;
    this.locale = "en";
    this.entries = [];
  }

  static getStubConfig() { return {}; }
  getCardSize() { return 12; }

  setConfig(config) {
    if (config.entry_id !== undefined &&
        (typeof config.entry_id !== "string" || !config.entry_id.trim() || config.entry_id.length > 128)) {
      this.config = null;
      this.clear();
      throw new Error(`${DISPLAY_NAME} requires a valid entry_id when provided`);
    }
    this.config = {entry_id: config.entry_id?.trim()};
    this.reset();
  }

  set hass(value) {
    const lang = locale(value?.language);
    const admin = value?.user?.is_admin === true;
    const connected = value?.connected !== false && value?.connection?.connected !== false;
    const changed = this.admin !== admin || this.user !== value?.user?.id || this.connected !== connected;
    const translate = this.locale !== lang;
    this._hass = value;
    this.locale = lang;
    this.admin = admin;
    this.user = value?.user?.id;
    this.connected = connected;
    if (changed) this.reset();
    else if (translate) this.render();
  }

  connectedCallback() { this.reset(); }
  disconnectedCallback() { this.clear(); }

  clear() {
    clearTimeout(this.timer);
    this.generation++;
    this.data = null;
    this.error = "";
    this.loading = false;
    this.entries = [];
    this.entry = null;
    this.series = null;
    this.shadowRoot.replaceChildren();
  }

  reset(entry, entries = []) {
    this.clear();
    this.entry = this.config?.entry_id ?? entry;
    this.entries = entries;
    this.loading = this.admin && this.connected;
    this.render();
    this.load();
  }

  async load() {
    if (!this.isConnected || !this.admin || !this.connected || !this.config || this.inFlight) return;
    clearTimeout(this.timer);
    const generation = this.generation;
    this.inFlight = this.loading = true;
    this.shadowRoot.querySelector("ha-card")?.setAttribute("aria-busy", "true");
    this.error = "";
    const request = {type: "service_route_sync/network_overview"};
    try {
      if (!this.entry) {
        const {entries} = await this._hass.callWS(request);
        if (generation !== this.generation) return;
        check(bounded(entries, 256) && entries.every(e => label(e.title) && label(e.entry_id)
          && e.entry_id.trim() && e.entry_id.length <= 128));
        this.entries = entries;
        if (entries.length !== 1) return;
        this.entry = entries[0].entry_id;
      }
      const data = await this._hass.callWS({...request, entry_id: this.entry});
      if (generation === this.generation) this.data = validate(data);
    } catch (error) {
      if (generation !== this.generation) return;
      this.data = null;
      this.error = error?.code === "unauthorized" ? "admin" : "failed";
      if (this.error === "admin" || error?.code === "not_available") {
        this.entries = [];
        this.entry = this.config.entry_id;
      }
    } finally {
      this.inFlight = false;
      if (generation === this.generation) {
        this.loading = false;
        this.render();
        if (this.error !== "admin") this.timer = setTimeout(() => this.load(), 30000);
      } else {
        this.load();
      }
    }
  }

  render() {
    if (!this.isConnected) return;
    const text = COPY[this.locale];
    const root = this.shadowRoot;
    const focus = root.activeElement?.dataset.key;
    const open = new Set([...root.querySelectorAll("details[open] summary")].map(s => s.dataset.key));
    const card = el("ha-card");
    card.lang = this.locale;
    const header = el("header");
    const top = group("row", el("h2", text.title));
    header.append(top);
    card.append(header);
    if (!this.admin || this.error === "admin") {
      card.append(el("p", text.admin, "note"));
    } else {
      const refresh = el("button");
      refresh.dataset.key = "refresh";
      refresh.setAttribute("aria-label", text.refresh);
      refresh.title = text.refresh;
      refresh.disabled = !this.connected;
      refresh.onclick = () => this.load();
      const icon = svg("svg", {width: 21, height: 21, viewBox: "0 0 24 24", "aria-hidden": true});
      icon.append(svg("path", {d: "M20 5v6h-6 M20 11a8 8 0 1 0-1.6 6", stroke: "currentColor",
        fill: "none", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round"}));
      refresh.append(icon);
      top.append(refresh);
      if (this.entries.length > 1) {
        const options = this.entries.map(e => [e.entry_id, e.title]);
        if (!this.entry) options.unshift(["", text.choose]);
        const picker = select(text.source, options, this.entry || "", id => {
          if (id) this.reset(id, this.entries);
        });
        picker.dataset.key = "entry";
        header.append(picker);
      } else if (this.data) header.append(el("p", this.data.title));
      if (this.data) {
        const numbers = new Intl.NumberFormat(this.locale, {maximumFractionDigits: 2});
        const times = new Intl.DateTimeFormat(this.locale, {dateStyle: "short", timeStyle: "medium", hourCycle: "h23"});
        const format = (v, unit) => {
          if (v == null) return "—";
          if (v > 0 && v < 0.01) return "<" + numbers.format(0.01) + " " + unit;
          if (unit === "%" && v > 99.99 && v < 100) return ">" + numbers.format(99.99) + " %";
          return (v > 1e9 ? v.toExponential(2) : numbers.format(v)) + " " + unit;
        };
        const date = epoch => epoch == null || epoch > this.data.time ? "—" : times.format(epoch * 1000);
        const {network, routes, indication, api} = this.data;
        const signal = group("signal " + indication.area, el("strong", text.areas[indication.area]));
        const evidence = indication.evidence.map(code => text.evidence[code].replace(
          /\{(primary|secondary)\}/, (_, role) => network[role]?.label || SOURCES[role]));
        if (evidence.length) signal.append(el("span", evidence.join(" · ")));
        card.append(wanView(network, text, format), signal,
          qualityView(this.data, this.series, id => { this.series = id; this.render(); }, text, format, date),
          localView(this.data, text), routeView(routes, text, date), apiView(api, text, date));
      } else if (!this.connected || this.error || this.loading || this.entries.length < 2) {
        const note = el("p", !this.connected ? text.error : this.error ? text[this.error] :
          this.loading ? text.loading : text.empty, "note");
        note.setAttribute("role", "status");
        card.append(note);
      }
    }
    for (const summary of card.querySelectorAll("summary")) {
      if (open.has(summary.dataset.key)) summary.parentElement.open = true;
    }
    root.replaceChildren(el("style", STYLES), card);
    if (focus) [...card.querySelectorAll("[data-key]")].find(node => node.dataset.key === focus)
      ?.focus({preventScroll: true});
  }
}

if (!customElements.get(TYPE)) customElements.define(TYPE, NetworkOverviewCard);
window.customCards = window.customCards || [];
if (!window.customCards.some(card => card.type === TYPE)) {
  const text = COPY[locale(globalThis.navigator?.language)];
  window.customCards.push({type: TYPE, name: text.title, description: text.description});
}
