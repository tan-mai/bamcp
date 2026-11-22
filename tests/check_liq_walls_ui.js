// TM - #LIQ-WALLS - Tường thanh khoản
// Smoke test phia trinh duyet cho orderflow.js va bang nhan cua dashboard.js, chay bang node (khong can trinh duyet):
//   node tests/check_liq_walls_ui.js
// DOM / Lightweight Charts gia lap toi thieu. Kiem: dung menu (nhom Tuong dung dau), preset dung bang 5.4, doi checkbox
// -> Tuy chinh, tat lop Tuong -> khong goi /orderflow/walls, doi "So tuong moi phia" -> goi lai API (debounce 300ms),
// ve thanh tuong / nhan / bong bong p95 tren canvas gia khong loi, link full page mang preset= va of=.
"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");

// ---------------------------------------------------------------- DOM gia
class ClassList {
  constructor() { this.set = new Set(); }
  add(...c) { c.forEach((x) => this.set.add(x)); }
  remove(...c) { c.forEach((x) => this.set.delete(x)); }
  toggle(c, on) { const want = on === undefined ? !this.set.has(c) : on; if (want) this.set.add(c); else this.set.delete(c); return want; }
  contains(c) { return this.set.has(c); }
}
class Elem {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attrs = {}; this.style = {}; this.dataset = {};
    this.classList = new ClassList(); this.listeners = {}; this.hidden = false; this.value = ""; this.checked = false;
    this.disabled = false; this.textContent = ""; this.title = ""; this.clientWidth = 800; this.clientHeight = 400;
    this.width = 0; this.height = 0; this.parentElement = null;
  }
  set className(v) { this.classList = new ClassList(); String(v).split(/\s+/).filter(Boolean).forEach((c) => this.classList.add(c)); }
  get className() { return [...this.classList.set].join(" "); }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k.startsWith("data-")) this.dataset[k.slice(5).replace(/-(\w)/g, (_, c) => c.toUpperCase())] = String(v); if (k === "id") this.id = v; }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  dispatch(t) { (this.listeners[t] || []).forEach((fn) => fn({ target: this, preventDefault() {}, stopPropagation() {} })); }
  append(...kids) { kids.flat().forEach((k) => { if (k === null || k === undefined || k === false) return; if (typeof k === "string") k = Object.assign(new Elem("#text"), { textContent: k }); k.parentElement = this; this.children.push(k); }); }
  prepend(...kids) { const old = this.children; this.children = []; this.append(...kids); this.children.push(...old); }
  replaceChildren(...kids) { this.children = []; this.append(...kids); }
  remove() { if (this.parentElement) this.parentElement.children = this.parentElement.children.filter((c) => c !== this); }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  querySelectorAll(sel) {
    const m = sel.match(/^(\w+)?\[([\w-]+)\]$/);
    return this.all().filter((e) => m && (!m[1] || e.tagName === m[1].toUpperCase()) && e.attrs[m[2]] !== undefined);
  }
  getContext() { return ctx2d; }
}
const calls = { fillRect: 0, stroke: 0, arc: 0, fillText: [], drawImage: 0 };
const ctx2d = new Proxy({}, {
  get(target, prop) {
    if (prop in target) return target[prop];
    if (prop === "measureText") return (t) => ({ width: String(t).length * 6 });
    if (prop === "createImageData") return (w, h) => ({ data: new Uint8ClampedArray(Math.max(1, w * h * 4)) });
    if (prop === "createPattern") return () => ({});
    if (prop === "fillText") return (t) => calls.fillText.push(String(t));
    if (prop in calls) return () => { calls[prop] += 1; };
    return () => {};
  },
  set(target, prop, value) { target[prop] = value; return true; },
});
const byId = {};
const document = {
  hidden: false,
  createElement: (tag) => new Elem(tag),
  getElementById: (id) => (byId[id] = byId[id] || Object.assign(new Elem("div"), { id })),
};
const storage = {};
global.window = { devicePixelRatio: 1, EventSource: undefined };
global.document = document;
global.localStorage = { getItem: (k) => (k in storage ? storage[k] : null), setItem: (k, v) => { storage[k] = String(v); } };
global.requestAnimationFrame = (fn) => setTimeout(fn, 0);
global.ResizeObserver = class { observe() {} };
global.atob = (s) => Buffer.from(s, "base64").toString("binary");

function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (v === null || v === undefined || v === false) return;
    if (k === "class") n.className = v; else if (k === "on") Object.entries(v).forEach(([t, fn]) => n.addEventListener(t, fn));
    else if (["type", "value", "checked", "selected", "disabled", "title", "htmlFor", "min", "max", "step", "inputMode", "textContent"].includes(k)) n[k] = v;
    else n.setAttribute(k, v);
  });
  n.append(...kids);
  return n;
}

// ---------------------------------------------------------------- chart gia
const now = Date.now();
const span = 300e3;
const candles = Array.from({ length: 288 }, (_, i) => [now - (288 - i) * span, 70000, 70100, 69900, 70050, 10, 1]);
let primitive = null;
let crosshair = null;
const chart = {
  timeScale: () => ({ subscribeVisibleLogicalRangeChange() {}, logicalToCoordinate: (i) => i * 2.5, getVisibleLogicalRange: () => ({ from: 0, to: 288 }),
                      height: () => 20, setVisibleLogicalRange() {} }),
  priceScale: () => ({ width: () => 60 }), applyOptions() {}, options: () => ({ timeScale: { visible: true } }),
  subscribeCrosshairMove: (fn) => { crosshair = fn; }, remove() {},
};
const series = { priceToCoordinate: (p) => (70500 - p) / 2.5, coordinateToPrice: (y) => 70500 - y * 2.5, attachPrimitive: (p) => { primitive = p; } };
// Pane CVD (preset Order flow bat CVD): chart phu toi thieu
const LW = {
  CrosshairMode: { Normal: 0 }, LineStyle: { Dotted: 1 },
  createChart: () => ({
    addLineSeries: () => ({ createPriceLine() {}, setData() {}, applyOptions() {} }),
    timeScale: () => ({ subscribeVisibleLogicalRangeChange() {}, setVisibleLogicalRange() {} }),
    priceScale: () => ({ width: () => 60 }), applyOptions() {}, resize() {}, remove() {},
  }),
};

// ---------------------------------------------------------------- API gia
const requests = [];
const bubbles = Array.from({ length: 400 }, (_, i) => ({ ts: candles[i % 288][0] + 1000, price: 69950 + (i % 20) * 10, qty: 5 + (i % 100), side: i % 2 ? "BUY" : "SELL" }));
function api(p, query) {
  requests.push({ path: p, query });
  if (p === "/orderflow/status") return Promise.resolve({ symbol: { enabled: true, has_trades: true, has_book: true, bucket_size: 10, wall_k: 5, big_trade_min_qty: 5, depth_range_pct: 0.03 } });
  if (p === "/orderflow/walls") {
    return Promise.resolve({ min_ratio: 5, walls: [
      { id: "a", side: "BID", price: 69900, price_low: 69890, price_high: 69910, first_seen: now - 6 * 3600e3, ended_at: null, status: "ACTIVE", qty_max: 389.6, qty_avg: 285.8, qty_last: 279.9, ratio_max: 7.4, persisted_min: 360, traded_at_level: 0, touches: 1, had_gap: true, members: 2, distance_pct: -0.2, score: 20 },
      { id: "b", side: "ASK", price: 70200, price_low: 70200, price_high: 70200, first_seen: now - 5 * 3600e3, ended_at: now - 4 * 3600e3, status: "PULLED", qty_max: 100, qty_avg: 90, qty_last: 0, ratio_max: 6, persisted_min: 60, traded_at_level: 0, touches: 2, had_gap: false, members: 1, distance_pct: 0.2, score: 8 },
      { id: "c", side: "ASK", price: 70300, price_low: 70300, price_high: 70300, first_seen: now - 3 * 3600e3, ended_at: now - 2 * 3600e3, status: "CONSUMED", qty_max: 100, qty_avg: 90, qty_last: 0, ratio_max: 6, persisted_min: 60, traded_at_level: 80, touches: 3, had_gap: false, members: 1, distance_pct: 0.3, score: 8 }] });
  }
  if (p === "/orderflow/bubbles") return Promise.resolve(bubbles);
  if (p === "/orderflow/volume-profile") return Promise.resolve({ rows: [{ price: 70000, buy: 5, sell: 5, total: 10 }], poc: 70005, vah: 70100, val: 69900, bucket: 10 });
  if (p === "/orderflow/cvd") return Promise.resolve([]);
  if (p === "/orderflow/heatmap") return Promise.resolve({ t: [], n_rows: 0 });
  return Promise.resolve({});
}
const tick = () => new Promise((r) => setTimeout(r, 10));

// ---------------------------------------------------------------- chay
const labels = { lists: {}, set(source, items) { this.lists[source] = items; } };
let scnLabels = null;
let changes = 0;
const src = fs.readFileSync(path.join(__dirname, "..", "static", "dashboard", "orderflow.js"), "utf8");
new Function(src)();
function make(full, params) {
  primitive = null;
  Object.keys(byId).forEach((k) => delete byId[k]);
  return window.BamcpOrderflow.create({
    LW, chart, series, box: Object.assign(new Elem("div"), { clientWidth: 860, clientHeight: 420 }), root: new Elem("div"),
    full, params: new URLSearchParams(params || ""), el, alpha: (c, a) => `${c}/${a}`, num: (v) => Number(v).toLocaleString("en-US"),
    api, apiBase: "/api", fmtTime: (ms) => new Date(ms).toISOString(), span: { "5m": span },
    colors: () => ({ long: "#26a69a", short: "#ef5350", tr: "#123456", neutral: "#888888", muted: "#999999", entry: "#0000ff", grid: "#eeeeee", line: "#dddddd" }),
    state: () => ({ symbol: "BTCUSDT", tf: "5m", mode: "live", date: "2026-11-21" }),
    data: () => ({ data: { candles, timeframe: "5m" } }), times: () => candles.map((c) => c[0] / 1000),
    labels, setScnLabels: (m) => { scnLabels = m; }, onChange: () => { changes += 1; },
  });
}
function draw() {
  const size = { width: 800, height: 400 };
  primitive.paneViews().forEach((v) => v.renderer().draw({ useMediaCoordinateSpace: (fn) => fn({ context: ctx2d, mediaSize: size }) }));
}

(async () => {
  // Trang chinh mac dinh: preset Gon
  const of = make(false);
  const menu = new Elem("div");
  of.mount(menu);
  of.onChart();
  await tick(); await tick();
  const labelsInMenu = menu.all().filter((e) => e.tagName === "LABEL").map((e) => e.children.map((c) => c.textContent).join("").trim());
  const firstLayer = labelsInMenu.find((t) => t && t !== "Order Flow");
  assert.strictEqual(firstLayer, "Tường thanh khoản", "nhom Tuong dung dau nhom Order Flow");
  assert.strictEqual(of.state.preset, "compact");
  assert.ok(requests.some((r) => r.path === "/orderflow/walls"), "Gon bat tuong: co goi API tuong");
  const wallReq = requests.filter((r) => r.path === "/orderflow/walls").pop().query;
  assert.strictEqual(wallReq.statuses, "ACTIVE,PULLED,CONSUMED");
  assert.strictEqual(wallReq.max_per_side, 3);
  assert.ok(!requests.some((r) => r.path === "/orderflow/bubbles"), "Gon khong bat bong bong");
  assert.ok(requests.some((r) => r.path === "/orderflow/volume-profile"), "Gon giu duong POC/VAH/VAL");
  draw();
  assert.ok(calls.stroke > 0, "co ve thanh tuong");
  assert.ok(labels.lists.walls.some((l) => l.name === "BID" && /· 280 · 360'/.test(l.value)), "nhan truc gia cho tuong ACTIVE");
  assert.strictEqual(labels.lists.walls.length, 1, "chi tuong ACTIVE co nhan");
  assert.ok(labels.lists.vp.some((l) => l.name === "POC"), "POC qua bang nhan chung");
  // Tooltip tren thanh tuong
  const tip = byId.ofTip;
  crosshair({ point: { x: 700, y: (70500 - 69900) / 2.5 } });   // tuong ACTIVE tu 6 gio truoc (x ~ 540) toi mep phai
  assert.ok(!tip.hidden && /Tường mua \(BID\)/.test(tip.textContent) && /Có gap/.test(tip.textContent), tip.textContent);

  // Doi checkbox -> Tuy chinh; tat lop Tuong -> khong goi API tuong nua
  const box = (key) => menu.all().find((e) => e.attrs["data-of"] === key);
  box("wpul").checked = false; box("wpul").dispatch("change");
  assert.strictEqual(of.state.preset, "custom");
  await tick();
  assert.strictEqual(requests.filter((r) => r.path === "/orderflow/walls").pop().query.statuses, "ACTIVE,CONSUMED");
  box("walls").checked = false; box("walls").dispatch("change");
  const before = requests.filter((r) => r.path === "/orderflow/walls").length;
  of.onChart(); await tick(); await tick();
  assert.strictEqual(requests.filter((r) => r.path === "/orderflow/walls").length, before, "lop tat: khong goi /orderflow/walls");
  draw();
  assert.strictEqual(labels.lists.walls.length, 0);

  // Preset Order flow: them bong bong p95, CVD, cot VP, heatmap che do chi tuong
  menu.all().length;
  byId.ofPresets.children.find((b) => b.dataset.preset === "orderflow").dispatch("click");
  assert.strictEqual(of.state.preset, "orderflow");
  assert.strictEqual(scnLabels, "main");
  ["walls", "bubbles", "cvd", "vp", "vpbars", "heatmap", "hmw"].forEach((k) => assert.ok(of.state.layers[k], k));
  assert.ok(!of.state.layers.cob);
  await tick(); await tick();
  calls.arc = 0; draw();
  assert.ok(calls.arc > 0 && calls.arc <= Math.ceil(bubbles.length * 0.05) + 5, `p95: ${calls.arc} bong bong / ${bubbles.length}`);
  byId.ofPresets.children.find((b) => b.dataset.preset === "full").dispatch("click");
  assert.strictEqual(scnLabels, "all");
  assert.ok(of.state.layers.cob && of.state.layers.bbo && !of.state.layers.hmw);

  // Doi "So tuong moi phia" -> goi lai API sau 300ms
  byId.ofPresets.children.find((b) => b.dataset.preset === "compact").dispatch("click");
  await tick();
  const input = menu.all().find((e) => e.attrs["aria-label"] === "Số tường mỗi phía");
  input.value = "1"; input.dispatch("input");
  await new Promise((r) => setTimeout(r, 350));
  assert.strictEqual(requests.filter((r) => r.path === "/orderflow/walls").pop().query.max_per_side, 1);
  const q = of.extraQuery();
  assert.deepStrictEqual([q.preset, q.wmax], ["compact", "1"]);
  assert.ok(/walls,wbid,wask,wact,wpul,wcon,wlbl/.test(of.query()), of.query());

  // Luu localStorage: tai lai van giu
  const again = make(false);
  assert.strictEqual(again.state.preset, "compact");
  assert.strictEqual(again.state.walls.max, 1);
  // Full page: preset= va of= tu URL
  const full = make(true, "preset=custom&of=walls,wbid,wact,hmw,heatmap&wmax=2&wpm=30");
  assert.strictEqual(full.state.preset, "custom");
  assert.ok(full.state.layers.walls && !full.state.layers.wask && full.state.layers.hmw);
  assert.deepStrictEqual([full.state.walls.max, full.state.walls.pm], [2, 30]);
  const viaPreset = make(true, "preset=orderflow");
  assert.ok(viaPreset.state.layers.cvd && viaPreset.state.layers.hmw);
  assert.ok(viaPreset.key("w") === false, "chua co info cap thi phim W khong doi lop");

  // Bang nhan chung cua dashboard.js: gop < 2px, cach >= 14px, khong ra ngoai vung plot
  const dash = fs.readFileSync(path.join(__dirname, "..", "static", "dashboard", "dashboard.js"), "utf8");
  const start = dash.indexOf("  const LABEL_GAP = 14;");
  const stop = dash.indexOf("  if (typeof window !== \"undefined\") window.BamcpLabels");
  const layoutLabels = new Function(dash.slice(start, stop) + "; return layoutLabels;")();
  let lay = layoutLabels([{ y: 100, name: "VAL", value: "57,750" }, { y: 100.8, name: "Ice", value: "57,750" }], 400);
  assert.deepStrictEqual(lay.map((m) => m.text), ["VAL / Ice 57,750"], "hai muc cach < 2px gop mot nhan");
  lay = layoutLabels([0, 3, 6, 9, 12].map((d, i) => ({ y: 200 + d, name: "K" + i, value: "" })), 400);
  assert.strictEqual(lay.length, 5, "khong nhan nao bi bo");
  lay.slice(1).forEach((m, i) => assert.ok(m.y - lay[i].y >= 14 - 1e-9, "cach nhau toi thieu 14px"));
  lay = layoutLabels([395, 397, 399].map((y, i) => ({ y, name: "B" + i, value: "1" })), 400);
  assert.ok(lay[lay.length - 1].y <= 393 + 1e-9 && lay.every((m) => m.y >= 7), "khong tran khoi vung plot");
  lay = layoutLabels([{ y: 50, name: "Creek", value: "61,000" }, { y: 51, name: "BID", value: "61,000 · 280 · 32'", bg: "#26a69a" }], 400);
  assert.strictEqual(lay[0].text, "Creek / BID 61,000 · 280 · 32'");
  console.log("check_liq_walls_ui: OK");
  process.exit(0);   // vong polling (khong co EventSource) giu node song
})().catch((e) => { console.error(e); process.exit(1); });
