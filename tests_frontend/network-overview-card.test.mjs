import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";

globalThis.HTMLElement = class {
  attachShadow() { this.shadowRoot = {replaceChildren() {}, querySelector() {}}; }
};
globalThis.customElements = {get() {}, define() {}};
globalThis.window = {};
const path = "../custom_components/service_route_sync/frontend/network-overview-card.js";
const js = await readFile(new URL(path, import.meta.url), "utf8");
const {NetworkOverviewCard, COPY} = await import(
  "data:text/javascript;base64," + Buffer.from(js + "\nexport { COPY };").toString("base64")
);

const request = {type: "service_route_sync/network_overview"};
const admin = {id: "test", is_admin: true};
function snapshot() {
  const api = {state: "disabled", last_success: null};
  return {
    title: "Test", time: 12345, api: {devices: api, clients: api},
    network: {state: "stale"}, clients: {state: "pending"}, wifi: {state: "disabled"},
    routes: {state: "error", mode: "review_required"}, history: [], current: [],
    indication: {area: "unknown", evidence: ["incomplete"]},
  };
}

function card(t, callWS, config = {entry_id: "one"}, user = admin) {
  const value = new NetworkOverviewCard();
  value.render = () => {};
  value.setConfig(config);
  value.hass = {user, callWS};
  value.isConnected = true;
  t.after(() => value.disconnectedCallback());
  return value;
}

test("all strings including indication evidence have a German counterpart", () => {
  for (const group of [COPY, {en: COPY.en.areas, de: COPY.de.areas},
      {en: COPY.en.evidence, de: COPY.de.evidence}]) {
    assert.deepEqual(Object.keys(group.en).sort(), Object.keys(group.de).sort());
    for (const [key, text] of Object.entries(group.en)) {
      if (typeof text === "string") {
        assert.deepEqual(group.de[key].match(/\{\w+\}/g), text.match(/\{\w+\}/g));
      }
    }
  }
  assert.equal(window.customCards[0].type, "service-route-sync-network-overview");
  assert.ok(window.customCards[0].description.includes("Service Route Sync for UniFi"));
});

test("nonadmins cannot list entries or request details, even via refresh", async t => {
  let calls = 0;
  const value = card(t, () => { calls++; }, {}, {is_admin: false});
  value.connectedCallback();
  await value.load();
  assert.equal(calls, 0);
  assert.throws(() => value.setConfig({entry_id: " "}));
});

test("unconfigured card lists entries and autoselects only one", async t => {
  const requests = [];
  const entries = [{entry_id: "one", title: "First"}, {entry_id: "two", title: "Second"}];
  const value = card(t, async req => {
    requests.push(req);
    return req.entry_id ? snapshot() : {entries: [...entries]};
  }, {});
  await value.load();
  assert.deepEqual(requests, [request]);
  assert.deepEqual(value.entries, entries);
  entries.shift();
  await value.load();
  assert.deepEqual(requests, [request, request, {...request, entry_id: "two"}]);
  assert.deepEqual(value.data, snapshot());
  value.hass = {...value._hass, language: "de-AT"};
  assert.equal(requests.length, 3);
});

test("source changes wait for earlier requests, then discard their responses", async t => {
  const calls = [];
  const old = Promise.withResolvers();
  const next = Promise.withResolvers();
  const value = card(t, req => {
    calls.push(req);
    return req.entry_id === "one" ? old.promise : next.promise;
  });
  const first = value.load();
  value.setConfig({entry_id: "two"});
  await value.load();
  assert.equal(calls.length, 1);
  old.resolve(snapshot());
  await first;
  assert.equal(value.data, null);
  assert.deepEqual(calls, [{...request, entry_id: "one"}, {...request, entry_id: "two"}]);
  next.resolve({...snapshot(), title: "Second"});
  await Promise.resolve();
  assert.equal(value.data.title, "Second");
});

test("revoked admin and disconnection discard data and prevent delayed private reads", async t => {
  const listing = Promise.withResolvers();
  let calls = 0;
  const value = card(t, () => { calls++; return listing.promise; }, {});
  const pending = value.load();
  value.hass = {...value._hass, user: {is_admin: false}};
  listing.resolve({entries: [{entry_id: "one", title: "Private"}]});
  await pending;
  assert.equal(calls, 1);
  assert.deepEqual(value.entries, []);
  value.setConfig({entry_id: "one"});
  value.hass = {user: admin, callWS: async () => snapshot()};
  await Promise.resolve();
  assert.equal(value.data.title, "Test");
  value.hass = {...value._hass, connected: false};
  assert.equal(value.data, null);
  assert.equal(value.entry, "one");
});

test("30-second polling ends on detach, and a pending response cannot restart it", async t => {
  t.mock.timers.enable({apis: ["setTimeout"]});
  let calls = 0;
  const pending = Promise.withResolvers();
  const value = card(t, async () => ++calls === 1 ? snapshot() : pending.promise);
  await value.load();
  t.mock.timers.tick(29999);
  assert.equal(calls, 1);
  t.mock.timers.tick(1);
  assert.equal(calls, 2);
  value.isConnected = false;
  value.disconnectedCallback();
  pending.resolve(snapshot());
  await new Promise(resolve => setImmediate(resolve));
  t.mock.timers.tick(60000);
  assert.equal(calls, 2);
  assert.equal(value.data, null);
});

test("unauthorized server response clears private entries and stops polling", async t => {
  t.mock.timers.enable({apis: ["setTimeout"]});
  let calls = 0;
  const value = card(t, async () => {
    if (++calls === 1) return snapshot();
    throw {code: "unauthorized", message: "private details"};
  });
  await value.load();
  value.entries = [{entry_id: "one", title: "Private"}];
  await value.load();
  assert.equal(value.data, null);
  assert.deepEqual(value.entries, []);
  assert.equal(value.error, "admin");
  t.mock.timers.tick(60000);
  assert.equal(calls, 2);
});

test("invalid responses, oversized arrays and untrusted error details fail closed", async t => {
  let response = snapshot();
  const value = card(t, async () => response);
  await value.load();
  const point = {source: "primary", time: 12345, latency_ms: 0, loss_pct: null, link_up: false};
  for (const bad of [
    {history: Array(1801).fill(point)}, {current: [{...point, link_up: 1}]},
    {history: [{...point, time: 12346}]}, {history: [{...point, latency_ms: NaN}]},
    {indication: {area: "toString", evidence: []}},
    {routes: {state: "ok", mode: "preview", observed_at: 12345, services: [
      {service: "x", added: Array(51).fill("x"), added_count: 51, removed: [], removed_count: 0},
    ]}},
  ]) {
    response = {...snapshot(), ...bad};
    await value.load();
    assert.equal(value.data, null);
    assert.equal(value.error, "failed");
  }
  value._hass.callWS = async () => { throw new Error("private message"); };
  await value.load();
  assert.equal(value.error, "failed");
});
