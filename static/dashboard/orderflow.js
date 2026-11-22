// TM - #BOOKMAP - Order flow Bookmap
// Lop order flow tren chart nen: heatmap thanh khoan (duoi nen), bong bong lenh lon, CVD (pane phu, dong bo truc
// thoi gian), volume profile + COB (cot 120px ben phai). dashboard.js goi BamcpOrderflow.create(ctx) va cac hook
// onChart / query / key; file nay khong sua state cua dashboard.js.
// Tat mot lop: khong goi API cua lop do, ngung nhan qua SSE / polling, giai phong du lieu va canvas.
(function () {
  "use strict";

  // TM - #LIQ-WALLS - Tường thanh khoản: lop "walls" dung dau nhom; hmw = heatmap chi to o >= nguong tuong;
  // vpbars = cot volume profile (tach khoi duong POC/VAH/VAL de preset Gon chi giu duong)
  const TOP = ["walls", "heatmap", "bubbles", "cvd", "vp", "cob"];
  const WALL_KEYS = ["wbid", "wask", "wact", "wpul", "wcon", "wfad", "wunk", "wlbl"];
  const ALL = ["walls", ...WALL_KEYS, "heatmap", "hmw", "bbo", "gaps", "bubbles", "buy", "sell", "cvd", "vp", "vpbars", "vplines", "cob"];
  const PARENT = { bbo: "heatmap", gaps: "heatmap", hmw: "heatmap", buy: "bubbles", sell: "bubbles", vplines: "vp", vpbars: "vp" };
  WALL_KEYS.forEach((k) => { PARENT[k] = "walls"; });
  const LABEL = {
    heatmap: "Heatmap thanh khoản", bbo: "Đường best bid/ask", gaps: "Tô vùng không có dữ liệu",
    bubbles: "Bong bóng", buy: "Mua (BUY)", sell: "Bán (SELL)", cvd: "CVD", vp: "Volume Profile",
    vplines: "Đường POC / VAH / VAL", cob: "COB (sổ lệnh hiện tại)",
    // TM - #LIQ-WALLS
    walls: "Tường thanh khoản", wbid: "Bid", wask: "Ask", wact: "ACTIVE", wpul: "PULLED (nghi spoof)",
    wcon: "CONSUMED", wfad: "FADED", wunk: "UNKNOWN", wlbl: "Nhãn trên trục giá", vpbars: "Cột volume profile",
    hmw: "Chỉ ô ≥ ngưỡng tường",
  };
  const WALL_STATUS = { wact: "ACTIVE", wpul: "PULLED", wcon: "CONSUMED", wfad: "FADED", wunk: "UNKNOWN" };
  const SHORTCUT = { h: "heatmap", b: "bubbles", c: "cvd", v: "vp", o: "cob", w: "walls" };
  // TM - #LIQ-WALLS - Preset hien thi. scn = che do nhan kich ban (dashboard.js). Order flow them heatmap che do chi
  // tuong de full page mac dinh van bat heatmap chi tuong nhu muc 5.3.
  const WALLS_ON = { walls: true, wbid: true, wask: true, wact: true, wpul: true, wcon: true, wfad: false, wunk: false, wlbl: true };
  const PRESETS = {
    compact: { label: "Gọn", scn: "main", bubbleAuto: true,
      layers: { ...WALLS_ON, heatmap: false, hmw: false, bbo: false, gaps: true, bubbles: false, buy: true, sell: true, cvd: false, vp: true, vpbars: false, vplines: true, cob: false } },
    orderflow: { label: "Order flow", scn: "main", bubbleAuto: true,
      layers: { ...WALLS_ON, heatmap: true, hmw: true, bbo: false, gaps: true, bubbles: true, buy: true, sell: true, cvd: true, vp: true, vpbars: true, vplines: true, cob: false } },
    full: { label: "Bookmap đầy đủ", scn: "all", bubbleAuto: true,
      layers: { ...WALLS_ON, heatmap: true, hmw: false, bbo: true, gaps: true, bubbles: true, buy: true, sell: true, cvd: true, vp: true, vpbars: true, vplines: true, cob: true } },
  };
  const PRESET_KEYS = ["compact", "orderflow", "full", "custom"];
  const DEFAULT_PRESET = { main: "compact", full: "orderflow" };
  const DEFAULTS = { main: PRESETS.compact.layers, full: PRESETS.orderflow.layers };
  const WALL_COLOR = { BID: "#26a69a", ASK: "#ef5350" };
  const WALL_POLL_MS = 10000;
  const TIP_NOT_ENABLED = "Symbol chưa bật Order Flow trên trang admin";
  const TIP_NO_DATA = "Collector chưa có dữ liệu cho symbol này";
  const TIP_NO_BOOK = "Chưa có dữ liệu sổ lệnh";
  const SIDE_W = 120;
  const POLL_MS = 5000;

  // Bang mau heatmap (dung chung bid / ask): xanh dam -> xanh duong -> cyan -> vang -> cam -> do -> trang
  const STOPS = [[0, [8, 18, 64]], [0.18, [20, 70, 200]], [0.36, [0, 200, 230]], [0.55, [250, 230, 40]],
                 [0.72, [255, 150, 20]], [0.88, [235, 40, 30]], [1, [255, 255, 255]]];
  const LUT = (() => {
    const out = new Uint8ClampedArray(256 * 3);
    for (let i = 0; i < 256; i += 1) {
      const t = i / 255;
      let k = 0;
      while (k < STOPS.length - 2 && t > STOPS[k + 1][0]) k += 1;
      const [t0, c0] = STOPS[k];
      const [t1, c1] = STOPS[k + 1];
      const f = (t - t0) / (t1 - t0 || 1);
      for (let j = 0; j < 3; j += 1) out[i * 3 + j] = c0[j] + (c1[j] - c0[j]) * f;
    }
    return out;
  })();

  function b64floats(text) {
    if (!text) return new Float32Array(0);
    const bin = atob(text);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
    return new Float32Array(bytes.buffer, 0, Math.floor(bytes.length / 4));
  }

  function create(ctx) {
    const { chart, series, el } = ctx;
    const FULL = ctx.full;
    const STORE_KEY = "bamcp.orderflow.layers." + (FULL ? "full" : "main");
    const root = ctx.root;
    const grid = document.getElementById("chartGrid");
    const side = document.getElementById("ofSide");
    const cvdBox = document.getElementById("cvdPane");
    const cvdVal = document.getElementById("cvdVal");
    const tip = document.getElementById("ofTip");

    // ------------------------------------------------------------ trang thai, luu tru
    const st = loadState();
    let info = null;                 // /api/orderflow/status cho symbol dang xem
    let infoSymbol = null;
    const data = { heatmap: null, bubbles: null, cvd: null, vp: null, cob: null };
    const keys = {};
    const inflight = {};
    let sse = null;
    let sseLayers = "";
    let sseRetryAt = 0;
    let pollTimer = null;
    let reloadTimer = null;
    let cvdChart = null;
    let cvdSeries = null;
    let syncing = false;
    let sideFrame = 0;
    let hidden = document.hidden;

    function loadState() {
      const def = DEFAULTS[FULL ? "full" : "main"];
      let saved = null;
      try { saved = JSON.parse(localStorage.getItem(STORE_KEY) || "null"); } catch (e) { saved = null; }
      // TM - #LIQ-WALLS - preset, bo loc tuong (k = null: lay wall_k cua cap), bong bong tu dong p95
      const out = { master: true, layers: { ...def }, contrast: 1, minQty: {}, anchor: "from",
                    preset: DEFAULT_PRESET[FULL ? "full" : "main"], bubbleAuto: true,
                    walls: { max: 3, k: null, pm: 15, dist: 3 } };
      if (saved && typeof saved === "object") {
        if (typeof saved.master === "boolean") out.master = saved.master;
        ALL.forEach((k) => { if (saved.layers && typeof saved.layers[k] === "boolean") out.layers[k] = saved.layers[k]; });
        if (Number(saved.contrast) > 0) out.contrast = Number(saved.contrast);
        if (saved.minQty && typeof saved.minQty === "object") out.minQty = saved.minQty;
        if (saved.anchor === "day_utc" || saved.anchor === "from") out.anchor = saved.anchor;
        if (PRESET_KEYS.includes(saved.preset)) out.preset = saved.preset;
        if (typeof saved.bubbleAuto === "boolean") out.bubbleAuto = saved.bubbleAuto;
        if (saved.walls && typeof saved.walls === "object") Object.assign(out.walls, cleanWalls(saved.walls));
        // Trang thai luu truoc #LIQ-WALLS chua co lop tuong: bat mac dinh nhu trang moi
        if (!saved.layers || typeof saved.layers.walls !== "boolean") WALL_KEYS.concat("walls").forEach((k) => { out.layers[k] = def[k]; });
      }
      // Trang full page: ?of= thang localStorage. of= rong = tat ca nhom
      const asked = FULL ? ctx.params.get("of") : null;
      const preset = FULL ? ctx.params.get("preset") : null;
      if (asked !== null) {
        const on = new Set(asked.split(",").map((s) => s.trim()).filter(Boolean));
        ALL.forEach((k) => { out.layers[k] = on.has(k); });
        out.master = TOP.some((k) => on.has(k));
        out.preset = PRESET_KEYS.includes(preset) ? preset : "custom";
      } else if (PRESETS[preset]) {
        out.preset = preset;
        out.layers = { ...out.layers, ...PRESETS[preset].layers };
        out.master = true;
      }
      if (FULL) {
        const w = cleanWalls({ max: ctx.params.get("wmax"), k: ctx.params.get("wk"), pm: ctx.params.get("wpm"), dist: ctx.params.get("wdist") });
        Object.assign(out.walls, w);
      }
      return out;
    }
    // TM - #LIQ-WALLS - Bo loc tuong: chi nhan so hop le, sai thi giu gia tri cu
    function cleanWalls(raw) {
      const out = {};
      const num = (v) => (v === null || v === undefined || v === "" ? NaN : Number(v));
      const max = num(raw.max);
      if (Number.isInteger(max) && max >= 0 && max <= 50) out.max = max;
      const k = num(raw.k);
      if (raw.k === null || raw.k === "auto") { if (raw.k === "auto") out.k = null; } else if (k >= 1 && k <= 100) out.k = k;
      const pm = num(raw.pm);
      if (pm >= 0 && pm <= 1440) out.pm = pm;
      const dist = num(raw.dist);
      if (dist > 0 && dist <= 50) out.dist = dist;
      return out;
    }
    function saveState() {
      try { localStorage.setItem(STORE_KEY, JSON.stringify(st)); } catch (e) { /* trinh duyet chan */ }
    }

    // Lop co hieu luc: nhom bat, lop me bat, chinh no bat, va symbol co du lieu cho lop do
    function available(key) {
      const top = PARENT[key] || key;
      if (!info || !info.enabled || !info.has_trades) return false;
      // TM - #LIQ-WALLS - tuong lay tu so lenh: chua co so lenh thi khong co
      if ((top === "heatmap" || top === "cob" || top === "walls") && !info.has_book) return false;
      return true;
    }
    function on(key) {
      const top = PARENT[key] || key;
      return st.master && st.layers[top] && (top === key || st.layers[key]) && available(key);
    }
    // TM - #LIQ-WALLS - cot phai chi hien khi co cot volume profile hoac COB (preset Gon chi giu duong POC/VAH/VAL)
    const sideOn = () => (on("vp") && on("vpbars")) || on("cob");
    const live = () => ctx.state().mode === "live" && !hidden;

    // ------------------------------------------------------------ menu checkbox
    let menuBox = null;
    const inputs = {};
    let allBox = null;
    const ctl = {};
    // TM - #LIQ-WALLS - checkbox con hien tren mot hang (Bid / Ask, cac trang thai)
    const INLINE = { walls: [["wbid", "wask"], ["wact", "wpul", "wcon", "wfad", "wunk"], ["wlbl"]] };

    function mount(menu) {
      menuBox = el("div", { class: "of-group", role: "group", "aria-label": "Order Flow" });
      allBox = el("input", { type: "checkbox", id: "of-all" });
      allBox.addEventListener("change", () => setMaster(!st.master || !TOP.some((k) => st.layers[k])));
      menuBox.append(el("label", { class: "check of-parent", id: "of-allLabel" }, allBox, " Order Flow"));
      const tree = [["walls", []], ["heatmap", ["bbo", "gaps"]], ["bubbles", ["buy", "sell"]], ["cvd", []],
                    ["vp", ["vpbars", "vplines"]], ["cob", []]];
      const kids = el("div", { class: "of-kids" });
      tree.forEach(([top, subs]) => {
        const row = el("div", { class: "of-item" }, checkRow(top, true));
        const subBox = el("div", { class: "of-sub" }, subs.map((k) => checkRow(k, false)));
        if (top === "walls") {
          // TM - #LIQ-WALLS - Tường thanh khoản
          INLINE.walls.forEach((group) => subBox.append(el("div", { class: "of-inline" }, group.map((k) => checkRow(k, false)))));
          const field = (key, label, attrs, unit) => {
            const input = el("input", { type: "number", "aria-label": label, ...attrs });
            input.addEventListener("input", () => {
              const next = cleanWalls({ [key]: input.value === "" && key === "k" ? "auto" : input.value });
              if (!(key in next)) return;
              st.walls[key] = next[key];
              saveState();
              scheduleWalls();
            });
            ctl["w_" + key] = input;
            return el("label", { class: "of-ctl" }, label, input, unit || "");
          };
          ctl.wallRows = [
            field("max", "Số tường mỗi phía", { min: "0", max: "50", step: "1" }),
            field("k", "Hệ số × median", { min: "1", max: "100", step: "0.5" }),
            field("pm", "Tồn tại tối thiểu", { min: "0", max: "1440", step: "1" }, "phút"),
            field("dist", "Khoảng cách tối đa", { min: "0.1", max: "50", step: "0.1" }, "%"),
          ];
          subBox.append(...ctl.wallRows);
        }
        if (top === "heatmap") {
          // TM - #LIQ-WALLS - che do heatmap: to moi o, hoac chi o >= wall_k x median cot cung phia (tinh tai cho)
          ctl.hmw = el("select", { "aria-label": "Chế độ heatmap" },
            el("option", { value: "full" }, "Đầy đủ"), el("option", { value: "walls" }, "Chỉ ô ≥ ngưỡng tường"));
          ctl.hmw.addEventListener("change", () => setLayer("hmw", ctl.hmw.value === "walls"));
          ctl.hmwRow = el("label", { class: "of-ctl" }, "Chế độ", ctl.hmw);
          subBox.prepend(ctl.hmwRow);
          ctl.contrast = el("input", { type: "range", min: "0.3", max: "3", step: "0.1", value: String(st.contrast), "aria-label": "Độ tương phản heatmap" });
          ctl.contrast.addEventListener("input", () => { st.contrast = Number(ctl.contrast.value); saveState(); paintHeatmap(); requestDraw(); });
          ctl.contrastRow = el("label", { class: "of-ctl" }, "Độ tương phản", ctl.contrast);
          subBox.append(ctl.contrastRow);
        }
        if (top === "bubbles") {
          // TM - #LIQ-WALLS - min_qty: Tu dong (p95 cua bong bong trong vung dang xem, tinh tai cho) hoac co dinh
          ctl.bubbleMode = el("select", { "aria-label": "Ngưỡng bong bóng" },
            el("option", { value: "auto" }, "Tự động (p95)"), el("option", { value: "fixed" }, "Cố định"));
          ctl.bubbleMode.addEventListener("change", () => {
            st.bubbleAuto = ctl.bubbleMode.value === "auto";
            st.preset = "custom";
            saveState();
            renderMenu();
            renderPresets();
            requestDraw();
          });
          ctl.minQty = el("input", { type: "number", min: "0", step: "any", inputMode: "decimal", "aria-label": "min_qty bong bóng" });
          ctl.minQty.addEventListener("change", () => {
            const value = Number(ctl.minQty.value);
            const sym = ctx.state().symbol;
            if (ctl.minQty.value === "" || !(value >= 0)) delete st.minQty[sym]; else st.minQty[sym] = value;
            saveState();
            reload(["bubbles"], true);
            restartStream();
          });
          ctl.minQtyRow = el("label", { class: "of-ctl" }, "min_qty", ctl.bubbleMode, ctl.minQty);
          subBox.append(ctl.minQtyRow);
        }
        if (top === "cvd") {
          ctl.anchor = el("select", { "aria-label": "Neo CVD" },
            el("option", { value: "from" }, "Vùng đang xem"), el("option", { value: "day_utc" }, "Ngày UTC"));
          ctl.anchor.value = st.anchor;
          ctl.anchor.addEventListener("change", () => { st.anchor = ctl.anchor.value; saveState(); reload(["cvd"], true); });
          ctl.anchorRow = el("label", { class: "of-ctl" }, "Neo", ctl.anchor);
          subBox.append(ctl.anchorRow);
        }
        row.append(subBox);
        kids.append(row);
      });
      menuBox.append(kids);
      ctx.menuNote = el("p", { class: "of-note", id: "ofNote" });
      menuBox.append(ctx.menuNote);
      menu.append(menuBox);
      mountPresets();
      renderMenu();
    }

    function checkRow(key, top) {
      const box = el("input", { type: "checkbox", "data-of": key });
      box.addEventListener("change", () => setLayer(key, box.checked));
      inputs[key] = box;
      const label = el("label", { class: "check" + (top ? " of-top" : "") }, box, " " + LABEL[key]);
      inputs[key + "Label"] = label;
      return label;
    }

    function renderMenu() {
      if (!menuBox) return;
      const groupOk = !!(info && info.enabled && info.has_trades);
      const groupTip = !info || !info.enabled ? TIP_NOT_ENABLED : !info.has_trades ? TIP_NO_DATA : "";
      const shown = TOP.filter((k) => st.layers[k]);
      allBox.checked = st.master && shown.length === TOP.length;
      allBox.indeterminate = st.master && shown.length > 0 && shown.length < TOP.length;
      allBox.disabled = !groupOk;
      document.getElementById("of-allLabel").title = groupTip;
      menuBox.classList.toggle("off", !groupOk);
      ALL.forEach((key) => {
        const top = PARENT[key] || key;
        const box = inputs[key];
        const label = inputs[key + "Label"];
        if (!box) return;                     // hmw la o chon che do, khong phai checkbox
        const bookMissing = (top === "heatmap" || top === "cob" || top === "walls") && groupOk && !info.has_book;
        // Con mo khi me tat; bat lai thi con tro ve trang thai cu (gia tri checked khong doi)
        const disabled = !groupOk || bookMissing || !st.master || (PARENT[key] && !st.layers[top]);
        box.checked = st.layers[key];
        box.disabled = disabled;
        label.classList.toggle("dim", disabled);
        label.title = !groupOk ? groupTip : bookMissing ? TIP_NO_BOOK : "";
      });
      // TM - #LIQ-WALLS - dieu khien con mo khi lop tuong tat (giong checkbox con cua nhom)
      const wallsOn = on("walls");
      ctl.wallRows.forEach((row) => row.classList.toggle("dim", !wallsOn));
      ["max", "k", "pm", "dist"].forEach((k) => { ctl["w_" + k].disabled = !wallsOn; });
      ctl.w_max.value = String(st.walls.max);
      ctl.w_k.value = st.walls.k === null ? "" : String(st.walls.k);
      ctl.w_k.placeholder = info && info.wall_k !== undefined ? String(info.wall_k) : "5";
      ctl.w_pm.value = String(st.walls.pm);
      ctl.w_dist.value = String(st.walls.dist);
      ctl.hmw.value = st.layers.hmw ? "walls" : "full";
      ctl.hmwRow.hidden = !on("heatmap");
      ctl.contrastRow.hidden = !on("heatmap");
      ctl.minQtyRow.hidden = !on("bubbles");
      ctl.anchorRow.hidden = !on("cvd");
      ctl.bubbleMode.value = st.bubbleAuto ? "auto" : "fixed";
      ctl.minQty.disabled = st.bubbleAuto;
      if (info && info.big_trade_min_qty !== undefined) {
        ctl.minQty.placeholder = String(info.big_trade_min_qty);
        const mine = st.minQty[ctx.state().symbol];
        ctl.minQty.value = mine === undefined ? "" : String(mine);
      }
      ctx.menuNote.textContent = info && info.enabled && info.stale && info.has_trades
        ? `Collector không có event ${info.no_event_sec ? info.no_event_sec + " giây" : "mới"} – đang hiện dữ liệu cũ.` : "";
    }

    // Doi bat ky checkbox / che do nao cua nhom thi preset thanh Tuy chinh
    function setMaster(value) {
      st.master = value;
      if (value && !TOP.some((k) => st.layers[k])) TOP.forEach((k) => { st.layers[k] = true; });
      st.preset = "custom";
      changed();
    }
    function setLayer(key, value) {
      st.layers[key] = value;
      if (value && TOP.includes(key)) st.master = true;
      st.preset = "custom";
      changed();
    }
    function toggleTop(key) {
      if (!available(key)) return false;
      if (!st.master) { st.master = true; st.layers[key] = true; } else st.layers[key] = !st.layers[key];
      st.preset = "custom";
      changed();
      return true;
    }

    function changed() {
      saveState();
      renderMenu();
      renderPresets();
      applyLayout();
      // Lop vua tat: bo du lieu, huy request; lop vua bat: tai ngay cho vung dang xem
      TOP.forEach((k) => { if (!on(k)) drop(k); });
      reload(TOP.filter(on), false);
      restartStream();
      paintHeatmap();
      requestDraw();
      ctx.onChange();
    }

    function drop(key) {
      if (inflight[key]) { inflight[key].abort(); delete inflight[key]; }
      data[key] = null;
      keys[key] = null;
      if (key === "heatmap") { heat.canvas.width = 0; heat.canvas.height = 0; heat.values = null; heat.bids = null; heat.asks = null; }
    }

    // ------------------------------------------------------------ preset hien thi
    // TM - #LIQ-WALLS - Thanh preset ngay tren chart: Gon / Order flow / Bookmap day du / Tuy chinh
    let presetBar = null;
    function mountPresets() {
      presetBar = document.getElementById("ofPresets");
      if (!presetBar) return;
      presetBar.replaceChildren(...PRESET_KEYS.map((key) => {
        const b = el("button", { type: "button", "data-preset": key, "aria-pressed": "false",
                                 title: key === "custom" ? "Trạng thái checkbox bạn tự chỉnh" : "Áp dụng preset " + (PRESETS[key] || {}).label },
                     key === "custom" ? "Tuỳ chỉnh" : PRESETS[key].label);
        b.addEventListener("click", () => applyPreset(key));
        return b;
      }));
      presetBar.hidden = false;
      renderPresets();
    }
    function renderPresets() {
      if (!presetBar) return;
      presetBar.querySelectorAll("button[data-preset]").forEach((b) => {
        const onNow = b.dataset.preset === st.preset;
        b.classList.toggle("on", onNow);
        b.setAttribute("aria-pressed", onNow ? "true" : "false");
      });
    }
    function applyPreset(key) {
      if (key === "custom") { st.preset = "custom"; saveState(); renderPresets(); ctx.onChange(); return; }
      const p = PRESETS[key];
      if (!p) return;
      st.layers = { ...st.layers, ...p.layers };
      st.master = true;
      st.bubbleAuto = p.bubbleAuto;
      st.preset = key;
      if (ctx.setScnLabels) ctx.setScnLabels(p.scn);
      changed();
    }
    // dashboard.js bao: nguoi dung doi dropdown nhan kich ban -> Tuy chinh
    function markCustom() {
      if (st.preset === "custom") return;
      st.preset = "custom";
      saveState();
      renderPresets();
      ctx.onChange();
    }

    // of= cho link full page / URL full page: danh sach khoa dang bat (nhom tat = rong)
    function query() {
      if (!st.master) return "";
      return ALL.filter((k) => st.layers[k] && (!PARENT[k] || st.layers[PARENT[k]])).join(",");
    }
    // TM - #LIQ-WALLS - Them preset= va bo loc tuong cho link full page
    function extraQuery() {
      return { preset: st.preset, wmax: String(st.walls.max), wk: st.walls.k === null ? null : String(st.walls.k),
               wpm: String(st.walls.pm), wdist: String(st.walls.dist) };
    }

    // ------------------------------------------------------------ bo cuc: pane CVD, cot phai
    function applyLayout() {
      const wantCvd = on("cvd");
      grid.classList.toggle("cvd-on", wantCvd);
      cvdBox.hidden = !wantCvd;
      grid.classList.toggle("side-on", sideOn());
      side.hidden = !sideOn();
      if (wantCvd && !cvdChart) makeCvd();
      if (!wantCvd && cvdChart) {
        cvdChart.remove();
        cvdChart = null;
        cvdSeries = null;
        cvdVal.textContent = "";
        chart.applyOptions({ rightPriceScale: { minimumWidth: 0 } });
      }
      // Luoi cua chart ve de len lop duoi (heatmap): an luoi khi heatmap bat, nhu Bookmap
      chart.applyOptions({ timeScale: { visible: !wantCvd },
                           grid: { vertLines: { visible: !on("heatmap") }, horzLines: { visible: !on("heatmap") } } });
      if (!sideOn()) clearSide();
    }

    function makeCvd() {
      const C = ctx.colors();
      cvdChart = ctx.LW.createChart(cvdBox, {
        width: Math.max(1, cvdBox.clientWidth), height: Math.max(1, cvdBox.clientHeight),
        layout: { background: { type: "solid", color: "transparent" }, textColor: C.muted, fontSize: 11 },
        grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
        rightPriceScale: { borderColor: C.line, scaleMargins: { top: 0.12, bottom: 0.08 } },
        timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false, rightOffset: 4,
                     tickMarkFormatter: ctx.tickFormatter },
        localization: ctx.localization,
        crosshair: { mode: ctx.LW.CrosshairMode.Normal },
        handleScale: true, handleScroll: true,
      });
      cvdSeries = cvdChart.addLineSeries({ color: C.entry, lineWidth: 2, priceLineVisible: false, lastValueVisible: true,
                                           priceFormat: { type: "volume" } });
      cvdSeries.createPriceLine({ price: 0, color: ctx.alpha(C.neutral, 0.5), lineWidth: 1, lineStyle: ctx.LW.LineStyle.Dotted, axisLabelVisible: false });
      cvdChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
        if (syncing || !range) return;
        syncing = true;
        chart.timeScale().setVisibleLogicalRange(range);
        syncing = false;
      });
      new ResizeObserver(() => {
        if (!cvdChart) return;
        cvdChart.resize(Math.max(1, cvdBox.clientWidth), Math.max(1, cvdBox.clientHeight));
        syncScales();
      }).observe(cvdBox);
      renderCvd();
    }

    // Hai chart phai co cung do rong thang gia thi truc thoi gian moi thang hang
    function syncScales() {
      if (!cvdChart) return;
      const a = chart.priceScale("right").width();
      const b = cvdChart.priceScale("right").width();
      const w = Math.max(a, b, 60);
      chart.applyOptions({ rightPriceScale: { minimumWidth: w } });
      cvdChart.applyOptions({ rightPriceScale: { minimumWidth: w } });
      const range = chart.timeScale().getVisibleLogicalRange();
      if (range) { syncing = true; cvdChart.timeScale().setVisibleLogicalRange(range); syncing = false; }
    }

    chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (cvdChart && range && !syncing) {
        syncing = true;
        cvdChart.timeScale().setVisibleLogicalRange(range);
        syncing = false;
      }
      scheduleReload();
    });

    // ------------------------------------------------------------ toa do
    const timeline = () => (ctx.data() ? ctx.data().data.candles : []);
    function spanMs() { const d = ctx.data(); return d ? ctx.span[d.data.timeframe] : 3600e3; }
    // x lien tuc cua mot moc ms: nen [T, T+span) chiem tu tam - spacing/2 toi tam + spacing/2
    function xAt(ms) {
      const candles = timeline();
      if (!candles.length) return null;
      const logical = (ms - candles[0][0]) / spanMs() - 0.5;
      // logicalToCoordinate chi nhan chi so nguyen (so le tra 0): noi suy giua hai chi so nguyen ke nhau
      const scale = chart.timeScale();
      const i = Math.floor(logical);
      const a = scale.logicalToCoordinate(i);
      const b = scale.logicalToCoordinate(i + 1);
      if (a === null || b === null) return null;
      return a + (logical - i) * (b - a);
    }
    const yAt = (price) => series.priceToCoordinate(price);
    function plotSize() {
      const w = ctx.box.clientWidth - chart.priceScale("right").width();
      const h = ctx.box.clientHeight - (chart.options().timeScale.visible === false ? 0 : chart.timeScale().height());
      return { w: Math.max(1, w), h: Math.max(1, h) };
    }
    function view() {
      const candles = timeline();
      const range = chart.timeScale().getVisibleLogicalRange();
      if (!candles.length || !range) return null;
      const span = spanMs();
      const first = candles[0][0];
      const now = Date.now();
      const from = first + Math.floor(Math.max(0, range.from + 0.5)) * span;
      // edge: mep phai cua vung dang xem (khong cat theo gio hien tai) - chi phu thuoc zoom / pan, dung de tinh
      // buoc cot; neu tinh theo gio hien tai thi khoa yeu cau troi lien tuc va tai lai khi khong ai dong vao
      const edge = Math.max(from + span, first + Math.ceil(range.to + 0.5) * span);
      const size = plotSize();
      const top = series.coordinateToPrice(0);
      const bottom = series.coordinateToPrice(size.h);
      if (top === null || bottom === null) return null;
      return { from, edge, to: Math.max(from + span, Math.min(edge, now)), span, size,
               priceMin: Math.min(top, bottom), priceMax: Math.max(top, bottom) };
    }

    // ------------------------------------------------------------ tai du lieu
    function scheduleReload() {
      clearTimeout(reloadTimer);
      // TM - #LIQ-WALLS - bo loc tuong cua SSE theo vung dang xem: doi vung thi mo lai stream (chi khi khoa doi)
      reloadTimer = setTimeout(() => { reload(TOP.filter(on), false); restartStream(); }, 100);
    }

    // Lam tron theo pixel / bucket de pan nho khong goi lai: chi goi khi khoa doi. Khoa giong nhau = khong goi trung
    function paramsFor(layer, v) {
      const symbol = ctx.state().symbol;
      const step = Math.max(1, Math.round((v.edge - v.from) / v.size.w));
      const from = Math.floor(v.from / step) * step;
      // Lam tron mep phai len 30 cot: thoi gian troi khong doi khoa lien tuc, cot tuong lai de SSE lap vao
      const to = Math.ceil(v.to / (step * 30)) * step * 30;
      if (layer === "heatmap") {
        const pad = (v.priceMax - v.priceMin) * 0.15;
        const unit = Math.max(info.bucket_size, (v.priceMax - v.priceMin) / 40);
        return { symbol, from, to, price_min: Math.floor((v.priceMin - pad) / unit) * unit, price_max: Math.ceil((v.priceMax + pad) / unit) * unit,
                 max_cols: Math.min(4000, Math.max(50, Math.round(v.size.w))), max_rows: Math.min(400, Math.max(50, Math.round(v.size.h / 1.5))) };
      }
      if (layer === "walls") {
        // TM - #LIQ-WALLS - Tường thanh khoản: loc trang thai / so tuong / he so / ton tai / khoang cach o server
        const pad = (v.priceMax - v.priceMin) * 0.15;
        const unit = Math.max(info.bucket_size, (v.priceMax - v.priceMin) / 40);
        return { symbol, from, to, tf: ctx.state().tf, statuses: wallStatuses().join(","),
                 price_min: Math.floor((v.priceMin - pad) / unit) * unit, price_max: Math.ceil((v.priceMax + pad) / unit) * unit,
                 max_per_side: st.walls.max, min_ratio: st.walls.k === null ? "" : st.walls.k,
                 min_persist_min: st.walls.pm, max_distance_pct: st.walls.dist };
      }
      if (layer === "bubbles") {
        const mine = st.minQty[symbol];
        return { symbol, from, to, min_qty: mine === undefined ? "" : mine };
      }
      if (layer === "cvd") {
        return { symbol, from: Math.floor(v.from / v.span) * v.span, to: Math.ceil(v.to / v.span) * v.span,
                 res: Math.round(v.span / 1000), anchor: st.anchor };
      }
      if (layer === "vp") {
        const size = info.bucket_size;
        const bucket = size * Math.max(1, Math.ceil((v.priceMax - v.priceMin) / (v.size.h / 3) / size));
        return { symbol, from, to, bucket };
      }
      if (layer === "cob") {
        const mid = (v.priceMax + v.priceMin) / 2;
        const pct = Math.min(info.depth_range_pct, Math.max(0.001, (v.priceMax - v.priceMin) / 2 / mid * 1.2));
        return { symbol, range_pct: Number(pct.toFixed(4)) };
      }
      return null;
    }

    const PATH = { heatmap: "/orderflow/heatmap", bubbles: "/orderflow/bubbles", cvd: "/orderflow/cvd",
                   vp: "/orderflow/volume-profile", cob: "/orderflow/orderbook",
                   walls: "/orderflow/walls" };  // TM - #LIQ-WALLS
    const wallStatuses = () => Object.keys(WALL_STATUS).filter((k) => st.layers[k]).map((k) => WALL_STATUS[k]);
    // TM - #LIQ-WALLS - doi bo loc tuong: goi lai API sau 300ms yen lang, mo lai SSE voi bo loc moi
    let wallTimer = null;
    function scheduleWalls() {
      clearTimeout(wallTimer);
      wallTimer = setTimeout(() => { reload(["walls"], false); restartStream(); }, 300);
    }

    function reload(layers, force) {
      const v = view();
      if (!v || !info) return;
      layers.forEach((layer) => {
        if (!on(layer)) return;
        const params = paramsFor(layer, v);
        const key = JSON.stringify(params);
        if (!force && key === keys[layer]) return;
        // TM - #LIQ-WALLS - khong chon trang thai nao: khong goi API
        if (layer === "walls" && !params.statuses) { keys[layer] = key; data.walls = { walls: [] }; requestDraw(); return; }
        if (inflight[layer]) inflight[layer].abort();
        const controller = new AbortController();
        inflight[layer] = controller;
        keys[layer] = key;
        ctx.api(PATH[layer], params, { signal: controller.signal }).then((out) => {
          if (controller.signal.aborted || !on(layer)) return;
          delete inflight[layer];
          accept(layer, out, params);
        }).catch((err) => {
          if (controller.signal.aborted) return;
          delete inflight[layer];
          keys[layer] = null;
          ctx.menuNote && (ctx.menuNote.textContent = `Không tải được ${LABEL[layer]}: ${err.message}`);
        });
      });
    }

    function accept(layer, out, params) {
      if (layer === "heatmap") setHeatmap(out);
      else if (layer === "bubbles") data.bubbles = { rows: out, max: Math.max(1e-9, ...out.map((b) => b.qty)) };
      else if (layer === "cvd") { data.cvd = { points: out, anchor: params.anchor }; renderCvd(); }
      else if (layer === "vp") data.vp = out;
      else if (layer === "cob") data.cob = out;
      else if (layer === "walls") data.walls = out;  // TM - #LIQ-WALLS
      requestDraw();
    }

    // ------------------------------------------------------------ heatmap
    const heat = { canvas: document.createElement("canvas"), values: null, meta: null, p99: 1 };

    function setHeatmap(out) {
      if (!out.t || !out.t.length || !out.n_rows) { data.heatmap = { ...out, empty: true }; heat.values = null; return; }
      const bids = b64floats(out.bids);
      const asks = b64floats(out.asks);
      const n = out.n_cols * out.n_rows;
      const values = new Float32Array(n);
      for (let i = 0; i < n; i += 1) values[i] = (bids[i] || 0) + (asks[i] || 0);
      heat.values = values;
      // TM - #LIQ-WALLS - giu rieng hai phia: che do "chi o >= nguong tuong" tinh median tung cot tung phia tai cho
      heat.bids = Float32Array.from(bids.subarray(0, n));
      heat.asks = Float32Array.from(asks.subarray(0, n));
      // counts = so snapshot trong tung cot: snapshot moi qua SSE cong vao dung trong so trung binh
      heat.meta = { t0: out.t[0], step: out.step, nCols: out.n_cols, nRows: out.n_rows, base: out.base_price,
                    size: out.bucket_size, filled: Uint8Array.from(out.filled || []), bbo: out.bbo || [],
                    counts: Uint32Array.from(out.counts || out.filled || []) };
      data.heatmap = { gaps: out.gaps || [], coverage: out.coverage_start, empty: false };
      [heat.ref, heat.p99] = percentiles(values, [0.5, 0.99]);
      paintHeatmap();
    }

    function percentiles(values, qs) {
      const nz = [];
      for (let i = 0; i < values.length; i += 1) if (values[i] > 0) nz.push(values[i]);
      if (!nz.length) return qs.map(() => 1);
      nz.sort((a, b) => a - b);
      return qs.map((q) => nz[Math.min(nz.length - 1, Math.floor(q * nz.length))] || 1);
    }

    // Chuan hoa log theo percentile 99 cua vung dang xem, tinh tu muc trung vi: lenh co do lon thuong gap ra
    // xanh, chi lenh lon moi nong len. Do tuong phan doi mau ngay, khong goi lai API.
    // TM - #LIQ-WALLS - Nguong tuong cua tung cot, tung phia: wall_k x median cac o > 0 (giong dieu kien collector)
    function columnThreshold(arr, base, nRows, k) {
      const vals = [];
      for (let r = 0; r < nRows; r += 1) { const x = arr[base + r]; if (x > 0) vals.push(x); }
      if (vals.length < 3) return Infinity;
      vals.sort((a, b) => a - b);
      const mid = vals.length >> 1;
      return k * (vals.length % 2 ? vals[mid] : (vals[mid - 1] + vals[mid]) / 2);
    }

    function paintHeatmap() {
      const m = heat.meta;
      if (!heat.values || !m) return;
      const { nCols, nRows } = m;
      const wallsOnly = on("hmw") && heat.bids && heat.asks;
      const k = (info && info.wall_k) || 5;
      heat.canvas.width = nCols;
      heat.canvas.height = nRows;
      const c2 = heat.canvas.getContext("2d");
      const img = c2.createImageData(nCols, nRows);
      const px = img.data;
      const ref = Math.max(1e-12, heat.ref);
      const scale = 1 / Math.log1p(Math.max(heat.p99 / ref, 1.0001));
      const gamma = 1 / Math.max(0.1, st.contrast);
      for (let col = 0; col < nCols; col += 1) {
        if (!m.filled[col]) continue;
        const base = col * nRows;
        const tb = wallsOnly ? columnThreshold(heat.bids, base, nRows, k) : 0;
        const ta = wallsOnly ? columnThreshold(heat.asks, base, nRows, k) : 0;
        for (let row = 0; row < nRows; row += 1) {
          const v = heat.values[base + row];
          if (!(v > 0)) continue;
          if (wallsOnly && !(heat.bids[base + row] >= tb || heat.asks[base + row] >= ta)) continue;
          let t = Math.min(1, Math.log1p(v / ref) * scale);
          t = Math.pow(t, gamma);
          const li = Math.round(t * 255) * 3;
          const o = ((nRows - 1 - row) * nCols + col) * 4;
          px[o] = LUT[li]; px[o + 1] = LUT[li + 1]; px[o + 2] = LUT[li + 2];
          px[o + 3] = Math.round(255 * Math.min(0.92, 0.25 + t));
        }
      }
      c2.putImageData(img, 0, 0);
    }

    // Snapshot moi qua SSE: cong vao cot cua luoi hien tai (trung binh), qua mep phai thi noi them cot
    function liveHeatmap(snaps) {
      const m = heat.meta;
      if (!m || !heat.values) return;
      let grew = false;
      snaps.forEach((s) => {
        const col = Math.floor((s.ts - m.t0) / m.step);
        if (col < 0) return;
        if (col >= m.nCols) {
          const extra = col - m.nCols + 1;
          if (extra > 400) return;
          const values = new Float32Array((m.nCols + extra) * m.nRows);
          values.set(heat.values);
          heat.values = values;
          // TM - #LIQ-WALLS
          ["bids", "asks"].forEach((side) => {
            if (!heat[side]) return;
            const grown = new Float32Array((m.nCols + extra) * m.nRows);
            grown.set(heat[side]);
            heat[side] = grown;
          });
          const filled = new Uint8Array(m.nCols + extra); filled.set(m.filled); m.filled = filled;
          const counts = new Uint32Array(m.nCols + extra); counts.set(m.counts); m.counts = counts;
          for (let i = 0; i < extra; i += 1) m.bbo.push(null);
          m.nCols += extra;
          grew = true;
        }
        const bids = b64floats(s.bids);
        const asks = b64floats(s.asks);
        const k = Math.max(1, Math.round(m.size / s.bucket_size));
        const offset = Math.round((s.base_price - m.base) / s.bucket_size);
        const n = m.counts[col];
        const base = col * m.nRows;
        const fresh = new Float32Array(m.nRows);
        const freshB = new Float32Array(m.nRows);
        const freshA = new Float32Array(m.nRows);
        for (let i = 0; i < s.n; i += 1) {
          const row = Math.floor((offset + i) / k);
          if (row >= 0 && row < m.nRows) {
            fresh[row] += (bids[i] || 0) + (asks[i] || 0);
            freshB[row] += bids[i] || 0;
            freshA[row] += asks[i] || 0;
          }
        }
        for (let r = 0; r < m.nRows; r += 1) heat.values[base + r] = (heat.values[base + r] * n + fresh[r]) / (n + 1);
        // TM - #LIQ-WALLS
        if (heat.bids && heat.asks) {
          for (let r = 0; r < m.nRows; r += 1) {
            heat.bids[base + r] = (heat.bids[base + r] * n + freshB[r]) / (n + 1);
            heat.asks[base + r] = (heat.asks[base + r] * n + freshA[r]) / (n + 1);
          }
        }
        const prev = m.bbo[col];
        m.bbo[col] = prev && n ? [(prev[0] * n + s.best_bid) / (n + 1), (prev[1] * n + s.best_ask) / (n + 1)] : [s.best_bid, s.best_ask];
        m.counts[col] = n + 1;
        m.filled[col] = 1;
      });
      if (grew || snaps.length) paintHeatmap();
    }

    let stripe = null;
    function stripePattern(c) {
      if (stripe) return stripe;
      const tile = document.createElement("canvas");
      tile.width = 8; tile.height = 8;
      const t = tile.getContext("2d");
      t.strokeStyle = "rgba(128,128,128,0.35)";
      t.lineWidth = 2;
      t.beginPath(); t.moveTo(0, 8); t.lineTo(8, 0); t.stroke();
      stripe = c.createPattern(tile, "repeat");
      return stripe;
    }

    function noDataSpans(width) {
      const d = data.heatmap;
      if (!d || !on("gaps")) return [];
      const spans = [];
      const v = view();
      if (!v) return spans;
      if (d.coverage === null || d.coverage === undefined) spans.push([v.from, v.to]);
      else if (d.coverage > v.from) spans.push([v.from, d.coverage]);
      (d.gaps || []).forEach((g) => spans.push(g));
      return spans.map(([s, e]) => [xAt(s), xAt(e)]).filter(([a, b]) => a !== null && b !== null && b > 0 && a < width)
        .map(([a, b]) => [Math.max(0, a), Math.min(width, b)]);
    }

    function drawBottom(c, size) {
      if (on("heatmap") && heat.values && heat.meta) {
        const m = heat.meta;
        const x0 = xAt(m.t0);
        const x1 = xAt(m.t0 + m.nCols * m.step);
        const yTop = yAt(m.base + m.nRows * m.size);
        const yBottom = yAt(m.base);
        if (x0 !== null && x1 !== null && yTop !== null && yBottom !== null && x1 > x0) {
          c.save();
          c.imageSmoothingEnabled = false;
          c.drawImage(heat.canvas, x0, yTop, x1 - x0, yBottom - yTop);
          c.restore();
        }
      }
      if (on("heatmap") && on("gaps")) {
        c.save();
        c.fillStyle = stripePattern(c);
        noDataSpans(size.width).forEach(([a, b]) => c.fillRect(a, 0, b - a, size.height));
        c.restore();
      }
      drawWalls(c, size);  // TM - #LIQ-WALLS - tren heatmap, duoi nen
    }

    // ------------------------------------------------------------ tuong thanh khoan
    // TM - #LIQ-WALLS - Tường thanh khoản: thanh ngang tu first_seen toi ended_at (ACTIVE keo toi mep phai), ve tren
    // heatmap duoi nen. Day 2-6px theo ratio_max trong [min_ratio, 3 x min_ratio]; dam 0.35-0.9 theo thoi gian ton tai.
    let wallShapes = [];
    const clamp01 = (x) => Math.max(0, Math.min(1, x));
    const shownWalls = () => (on("walls") && data.walls && data.walls.walls ? data.walls.walls : [])
      .filter((w) => (w.side === "BID" ? on("wbid") : on("wask")));

    function drawWalls(c, size) {
      wallShapes = [];
      const rows = shownWalls();
      if (!rows.length) return;
      const minRatio = Number(data.walls.min_ratio) || (info && info.wall_k) || 5;
      const pm = Math.max(1, Number(st.walls.pm) || 15);
      rows.forEach((w) => {
        const x0 = xAt(w.first_seen);
        const open = w.ended_at === null || w.ended_at === undefined;
        const x1 = open ? size.width : xAt(w.ended_at);
        const y = yAt(w.price);
        if (x0 === null || x1 === null || y === null) return;
        const left = Math.max(0, x0);
        const right = Math.min(size.width, Math.max(x1, x0 + 2));
        if (right <= 0 || left >= size.width) return;
        const yHi = yAt(w.price_high);
        const yLo = yAt(w.price_low);
        const band = yHi !== null && yLo !== null && Math.abs(yLo - yHi) > 6;
        const width = 2 + 4 * clamp01((w.ratio_max - minRatio) / (2 * minRatio));
        let strength = 0.35 + 0.55 * clamp01((w.persisted_min - pm) / Math.max(pm * 3, 45));
        let color = WALL_COLOR[w.side] || WALL_COLOR.BID;
        let dash = [];
        if (w.status === "PULLED") dash = [6, 4];
        else if (w.status === "FADED") { dash = [2, 3]; strength = 0.25; }
        else if (w.status === "UNKNOWN") { dash = [2, 3]; color = "#9e9e9e"; }
        c.save();
        if (band) {
          c.fillStyle = ctx.alpha(color, 0.25);
          c.fillRect(left, Math.min(yHi, yLo), right - left, Math.abs(yLo - yHi));
        }
        c.strokeStyle = ctx.alpha(color, strength);
        c.lineWidth = width;
        c.setLineDash(dash);
        c.beginPath(); c.moveTo(left, y); c.lineTo(right, y); c.stroke();
        c.setLineDash([]);
        if (!open && x1 >= 0 && x1 <= size.width) {
          c.strokeStyle = ctx.alpha(color, Math.max(strength, 0.8));
          c.fillStyle = ctx.alpha(color, Math.max(strength, 0.8));
          if (w.status === "PULLED") {           // diem ket thuc la ✕
            c.lineWidth = 1.6;
            c.beginPath(); c.moveTo(x1 - 4, y - 4); c.lineTo(x1 + 4, y + 4); c.moveTo(x1 - 4, y + 4); c.lineTo(x1 + 4, y - 4); c.stroke();
          } else if (w.status === "CONSUMED") {  // diem ket thuc la ● dac
            c.beginPath(); c.arc(x1, y, 3.5, 0, Math.PI * 2); c.fill();
          }
        }
        if (w.had_gap && x0 >= 0) {              // dot co lo du lieu ngan
          c.font = "600 11px system-ui, sans-serif";
          c.fillStyle = ctx.alpha(color, 0.95);
          c.textBaseline = "bottom";
          c.fillText("≈", x0 + 2, y - width / 2 - 1);
        }
        c.restore();
        const pad = Math.max(4, width / 2 + 2);
        wallShapes.push({ w, left, right, top: band ? Math.min(yHi, yLo) - 2 : y - pad, bottom: band ? Math.max(yHi, yLo) + 2 : y + pad });
      });
    }

    // Nhan tren truc gia: chi tuong ACTIVE, "BID 61,000 · 280 · 32'", nen theo phia (dashboard.js chong de)
    function wallLabels() {
      if (!on("wlbl")) return [];
      return shownWalls().filter((w) => w.status === "ACTIVE").map((w) => ({
        price: w.price, name: w.side, value: `${ctx.num(w.price)} · ${Math.round(w.qty_last || w.qty_avg || 0)} · ${Math.round(w.persisted_min)}'`,
        color: "#ffffff", bg: WALL_COLOR[w.side], side: "right" }));
    }

    function wallTip(w) {
      const local = (ms) => (ms === null || ms === undefined ? "đang tồn tại"
        : new Date(ms).toLocaleString(undefined, { hour12: false, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }));
      const range = w.price_low === w.price_high ? ctx.num(w.price) : `${ctx.num(w.price_low)} – ${ctx.num(w.price_high)}`;
      return [`Tường ${w.side === "BID" ? "mua (BID)" : "bán (ASK)"} · ${range}` + (w.members > 1 ? ` · ${w.members} mức` : ""),
              `Trạng thái ${w.status}${w.status === "PULLED" ? " (nghi spoof)" : ""}`,
              `${local(w.first_seen)} → ${local(w.ended_at)} · ${Math.round(w.persisted_min)} phút`,
              `Qty max ${ctx.num(w.qty_max, 2)} · TB ${ctx.num(w.qty_avg, 2)} · hiện tại ${ctx.num(w.qty_last, 2)}`,
              `× median ${ctx.num(w.ratio_max, 2)} · khớp tại mức ${ctx.num(w.traded_at_level, 2)} · chạm ${w.touches || 0} lần`,
              w.had_gap ? "Có gap dữ liệu ngắn trong đợt" : null].filter(Boolean).join("\n");
    }

    // ------------------------------------------------------------ lop tren: bong bong, bbo, POC/VAH/VAL
    // TM - #LIQ-WALLS - Bong bong: "Tu dong (p95)" chi giu bong bong >= percentile 95 trong vung dang xem (tinh tai
    // cho); ban kinh toi da 10px trang chinh / 16px full page, mo 0.55, vien 1px
    const BUBBLE_R = FULL ? 16 : 10;
    let bubbleCut = { key: "", min: 0 };
    function bubbleShapes() {
      const d = data.bubbles;
      if (!on("bubbles") || !d) return [];
      const C = ctx.colors();
      const v = view();
      const seen = [];
      d.rows.forEach((b) => {
        if ((b.side === "BUY" && !on("buy")) || (b.side === "SELL" && !on("sell"))) return;
        if (v && (b.ts < v.from || b.ts > v.edge || b.price < v.priceMin || b.price > v.priceMax)) return;
        seen.push(b);
      });
      let min = 0;
      if (st.bubbleAuto && seen.length) {
        const key = `${seen.length}|${v ? v.from : 0}|${v ? v.edge : 0}|${v ? Math.round(v.priceMin) : 0}|${v ? Math.round(v.priceMax) : 0}`;
        if (key !== bubbleCut.key) {
          const q = seen.map((b) => b.qty).sort((a, b) => a - b);
          bubbleCut = { key, min: q[Math.min(q.length - 1, Math.floor(0.95 * q.length))] };
        }
        min = bubbleCut.min;
      }
      const kept = seen.filter((b) => b.qty >= min);
      const max = Math.max(1e-9, ...kept.map((b) => b.qty));
      const out = [];
      kept.forEach((b) => {
        const x = xAt(b.ts);
        const y = yAt(b.price);
        if (x === null || y === null) return;
        out.push({ x, y, r: Math.max(2, BUBBLE_R * Math.sqrt(b.qty / max)), color: b.side === "BUY" ? C.long : C.short, b });
      });
      return out;
    }

    function drawTop(c, size) {
      const C = ctx.colors();
      if (on("heatmap") && on("bbo") && heat.meta) {
        const v = view();
        const deep = (v && v.to - v.from <= 6 * 3600e3) || ["5m", "1m", "3m"].includes(ctx.state().tf);
        if (deep) {
          const m = heat.meta;
          [[0, C.long], [1, C.short]].forEach(([idx, color]) => {
            c.strokeStyle = color;
            c.lineWidth = 1;
            c.beginPath();
            let pen = false;
            for (let col = 0; col < m.nCols; col += 1) {
              const pair = m.bbo[col];
              if (!pair) { pen = false; continue; }
              const x = xAt(m.t0 + (col + 0.5) * m.step);
              const y = yAt(pair[idx]);
              if (x === null || y === null) { pen = false; continue; }
              if (pen) c.lineTo(x, y); else c.moveTo(x, y);
              pen = true;
            }
            c.stroke();
          });
        }
      }
      const vpLabels = [];
      if (on("vp") && on("vplines") && data.vp && data.vp.poc !== null) {
        [["POC", data.vp.poc, [], 2], ["VAH", data.vp.vah, [6, 4], 1], ["VAL", data.vp.val, [6, 4], 1]].forEach(([name, price, dash, width]) => {
          const y = yAt(price);
          if (y === null || y < 0 || y > size.height) return;
          c.strokeStyle = ctx.alpha(C.tr, name === "POC" ? 0.95 : 0.8);
          c.lineWidth = width;
          c.setLineDash(dash);
          c.beginPath(); c.moveTo(0, y); c.lineTo(size.width, y); c.stroke();
          c.setLineDash([]);
          // TM - #LIQ-WALLS - co bang nhan chung thi gui nhan sang do (chong de voi creek / ice / tuong)
          if (ctx.labels) {
            vpLabels.push({ price, name, value: ctx.num(price), color: ctx.alpha(C.tr, 0.95), side: "right" });
            return;
          }
          c.font = "600 10px system-ui, sans-serif";
          c.fillStyle = ctx.alpha(C.tr, 0.95);
          c.textBaseline = "bottom";
          const text = `${name} ${ctx.num(price)}`;
          c.fillText(text, size.width - c.measureText(text).width - 6, y - 2);
        });
      }
      lastBubbles = bubbleShapes();
      lastBubbles.forEach((s) => {
        c.beginPath();
        c.arc(s.x, s.y, s.r, 0, Math.PI * 2);
        c.fillStyle = ctx.alpha(s.color, 0.55);
        c.fill();
        // Tren nen heatmap (vang / cam) bong bong de chim: vien toi cho tach khoi nen
        c.strokeStyle = on("heatmap") ? "rgba(0,0,0,0.75)" : ctx.alpha(s.color, 0.95);
        c.lineWidth = 1;
        c.stroke();
      });
      // TM - #LIQ-WALLS - nhan muc gia (POC / VAH / VAL, tuong ACTIVE) gui sang bang nhan chung de chong de
      if (ctx.labels) {
        ctx.labels.set("vp", vpLabels);
        ctx.labels.set("walls", wallLabels());
      }
      if (sideOn()) queueSide();
      // Thang gia doi (keo truc gia, autoscale) cung doi vung gia dang xem: kiem lai khoa sau 250ms yen lang
      clearTimeout(softTimer);
      softTimer = setTimeout(() => { reload(["heatmap", "vp", "cob", "walls"].filter(on), false); restartStream(); }, 250);
    }
    let softTimer = null;
    let lastBubbles = [];  // TM - #LIQ-WALLS - hinh bong bong da ve (tooltip dung lai, khong tinh lai p95)

    const primitive = {
      paneViews() { return [bottomView, topView]; },
      updateAllViews() {},
      attached(args) { this.requestUpdate = args.requestUpdate; },
      detached() { this.requestUpdate = null; },
    };
    const bottomView = {
      zOrder() { return "bottom"; },
      renderer() { return { draw(target) { target.useMediaCoordinateSpace((s) => drawBottom(s.context, s.mediaSize)); } }; },
    };
    const topView = {
      zOrder() { return "top"; },
      renderer() { return { draw(target) { target.useMediaCoordinateSpace((s) => drawTop(s.context, s.mediaSize)); } }; },
    };
    series.attachPrimitive(primitive);
    function requestDraw() { if (primitive.requestUpdate) primitive.requestUpdate(); }

    // ------------------------------------------------------------ cot phai: volume profile + COB
    function clearSide() {
      const c = side.getContext("2d");
      c.clearRect(0, 0, side.width, side.height);
    }
    function queueSide() {
      if (sideFrame) return;
      sideFrame = requestAnimationFrame(() => { sideFrame = 0; drawSide(); });
    }
    function drawSide() {
      if (!sideOn()) return;
      const dpr = window.devicePixelRatio || 1;
      const h = side.clientHeight;
      if (side.width !== Math.round(SIDE_W * dpr) || side.height !== Math.round(h * dpr)) {
        side.width = Math.round(SIDE_W * dpr);
        side.height = Math.round(h * dpr);
      }
      const c = side.getContext("2d");
      c.setTransform(dpr, 0, 0, dpr, 0, 0);
      c.clearRect(0, 0, SIDE_W, h);
      const C = ctx.colors();
      const plotH = plotSize().h;
      const both = on("vp") && on("cob");
      const vpW = both ? SIDE_W / 2 : SIDE_W;
      c.save();
      c.beginPath(); c.rect(0, 0, SIDE_W, plotH); c.clip();
      if (on("vp") && data.vp) {
        const rows = data.vp.rows || [];
        const bucket = data.vp.bucket;
        const inView = rows.filter((r) => { const y = yAt(r.price); return y !== null && y > -50 && y < plotH + 50; });
        const max = Math.max(1e-9, ...inView.map((r) => r.total));
        inView.forEach((r) => {
          const y0 = yAt(r.price + bucket);
          const y1 = yAt(r.price);
          if (y0 === null || y1 === null) return;
          const hgt = Math.max(1, Math.abs(y1 - y0) - 0.5);
          const top = Math.min(y0, y1);
          const len = (r.total / max) * (vpW - 4);
          const buyLen = r.total ? len * (r.buy / r.total) : 0;
          c.fillStyle = ctx.alpha(C.long, 0.55);
          c.fillRect(2, top, buyLen, hgt);
          c.fillStyle = ctx.alpha(C.short, 0.55);
          c.fillRect(2 + buyLen, top, len - buyLen, hgt);
        });
        if (data.vp.poc !== null) {
          const y = yAt(data.vp.poc);
          if (y !== null) { c.fillStyle = C.tr; c.fillRect(0, y - 1, vpW, 2); }
        }
      }
      if (on("cob") && data.cob && data.cob.bids) {
        const left = both ? vpW : 0;
        const width = SIDE_W - left;
        const size = data.cob.bucket_size;
        const levels = [...data.cob.bids.map((r) => [r[0], r[1], C.long]), ...data.cob.asks.map((r) => [r[0], r[1], C.short])]
          .filter(([p]) => { const y = yAt(p); return y !== null && y > -20 && y < plotH + 20; });
        const max = Math.max(1e-9, ...levels.map((l) => l[1]));
        levels.forEach(([price, qty, color]) => {
          const y0 = yAt(price + size);
          const y1 = yAt(price);
          if (y0 === null || y1 === null) return;
          const len = (qty / max) * (width - 4);
          c.fillStyle = ctx.alpha(color, 0.6);
          c.fillRect(left + width - 2 - len, Math.min(y0, y1), len, Math.max(1, Math.abs(y1 - y0) - 0.5));
        });
        if (both) { c.fillStyle = ctx.alpha(C.neutral, 0.3); c.fillRect(vpW, 0, 1, plotH); }
      }
      c.restore();
      c.font = "10px system-ui, sans-serif";
      c.fillStyle = C.muted;
      c.textBaseline = "top";
      if (on("vp")) c.fillText("VP", 4, 4);
      if (on("cob")) c.fillText("COB", (both ? vpW : 0) + 4, 4);
    }

    // ------------------------------------------------------------ CVD
    function renderCvd() {
      if (!cvdChart || !cvdSeries) return;
      const st0 = ctx.data();
      if (!st0) return;
      const times = ctx.times();
      const byTime = new Map(((data.cvd && data.cvd.points) || []).map((p) => [p.t / 1000, p.cvd]));
      cvdSeries.setData(times.map((time) => (byTime.has(time) ? { time, value: byTime.get(time) } : { time })));
      const pts = (data.cvd && data.cvd.points) || [];
      const last = pts[pts.length - 1];
      cvdVal.textContent = last ? `CVD ${last.cvd >= 0 ? "+" : ""}${ctx.num(last.cvd, 2)}` : "CVD —";
      cvdVal.className = "cvd-val " + (last ? (last.cvd >= 0 ? "long" : "short") : "");
      requestAnimationFrame(syncScales);
    }

    // SSE / polling tra delta cac bucket moi nhat: thay / noi diem roi tinh lai cong don tu moc neo
    function liveCvd(rows) {
      const d = data.cvd;
      if (!d || !d.points) return;
      const pts = d.points;
      const base0 = pts.length ? pts[0].cvd - pts[0].delta : 0;
      rows.forEach((r) => {
        const i = pts.findIndex((p) => p.t === r.t);
        if (i >= 0) Object.assign(pts[i], { buy: r.buy, sell: r.sell, delta: r.delta });
        else if (!pts.length || r.t > pts[pts.length - 1].t) pts.push({ ...r, cvd: 0 });
      });
      let cvd = base0;
      let day = null;
      pts.forEach((p, i) => {
        const pd = p.t - (p.t % 864e5);
        if (d.anchor === "day_utc" && i > 0 && pd !== day) cvd = 0;
        day = pd;
        cvd += p.delta;
        p.cvd = cvd;
      });
      renderCvd();
    }

    // ------------------------------------------------------------ SSE, polling
    function streamLayers() {
      return ["heatmap", "bubbles", "cvd", "cob", "walls"].filter(on).join(",");  // TM - #LIQ-WALLS
    }
    // TM - #LIQ-WALLS - bo loc tuong di kem SSE (tien to w_): doi bo loc thi mo lai stream
    function wallStreamParams() {
      if (!on("walls")) return null;
      const v = view();
      if (!v || !info) return null;
      const p = paramsFor("walls", v);
      const out = {};
      ["from", "to", "tf", "statuses", "price_min", "price_max", "max_per_side", "min_ratio", "min_persist_min", "max_distance_pct"]
        .forEach((k) => { if (p[k] !== "" && p[k] !== null && p[k] !== undefined) out["w_" + k] = String(p[k]); });
      return out;
    }
    function stopStream() {
      if (sse) { sse.close(); sse = null; }
      sseLayers = "";
      clearInterval(pollTimer);
      pollTimer = null;
    }
    function restartStream() {
      const layers = live() ? streamLayers() : "";
      const wp = layers ? wallStreamParams() : null;
      // TM - #LIQ-WALLS - khoa stream gom ca bo loc tuong (khong co trang thai nao thi bo lop walls)
      const streamLayersNow = wp && !wp.w_statuses ? layers.split(",").filter((x) => x !== "walls").join(",") : layers;
      const key = streamLayersNow + (wp && wp.w_statuses ? "|" + JSON.stringify(wp) : "");
      if (key === sseLayers && (sse || pollTimer)) return;
      stopStream();
      if (!streamLayersNow) return;
      sseLayers = key;
      if (!window.EventSource || Date.now() < sseRetryAt) { startPolling(); return; }
      const symbol = ctx.state().symbol;
      const mine = st.minQty[symbol];
      const q = new URLSearchParams({ symbol, layers: streamLayersNow, res: String(Math.round(spanMs() / 1000)) });
      if (mine !== undefined) q.set("min_qty", String(mine));
      const v = view();
      if (v && on("cob")) q.set("range_pct", paramsFor("cob", v).range_pct);
      if (wp && wp.w_statuses) Object.entries(wp).forEach(([k, val]) => q.set(k, val));
      sse = new EventSource(`${ctx.apiBase}/orderflow/stream?${q}`);
      sse.addEventListener("tick", (e) => {
        let msg;
        try { msg = JSON.parse(e.data); } catch (err) { return; }
        if (msg.heatmap && on("heatmap")) liveHeatmap(msg.heatmap);
        if (msg.bubbles && on("bubbles") && data.bubbles) {
          data.bubbles.rows.push(...msg.bubbles);
          data.bubbles.max = Math.max(data.bubbles.max, ...msg.bubbles.map((b) => b.qty));
        }
        if (msg.cvd && on("cvd")) liveCvd(msg.cvd);
        if (msg.cob && on("cob") && data.cob) mergeCob(msg.cob);
        if (msg.walls && on("walls")) data.walls = msg.walls;  // TM - #LIQ-WALLS - ban da gop / xep hang moi
        requestDraw();
      });
      const fail = () => {
        // Loi SSE (proxy chan, mat mang): chuyen sang polling 5 giay, 2 phut sau thu lai SSE
        if (!sse) return;
        sse.close();
        sse = null;
        sseRetryAt = Date.now() + 120e3;
        startPolling();
      };
      sse.addEventListener("error", fail);
      sse.addEventListener("end", fail);
    }
    let lastWallPoll = 0;
    function startPolling() {
      clearInterval(pollTimer);
      pollTimer = setInterval(() => {
        if (!live()) return;
        if (Date.now() >= sseRetryAt && window.EventSource) { sseLayers = ""; restartStream(); return; }
        reload(["heatmap", "bubbles", "cvd", "cob"].filter(on), true);
        // TM - #LIQ-WALLS - du phong khi khong co SSE: tuong moi 10 giay
        if (on("walls") && Date.now() - lastWallPoll >= WALL_POLL_MS) { lastWallPoll = Date.now(); reload(["walls"], true); }
      }, POLL_MS);
    }
    function mergeCob(tick) {
      const keep = (rows, lo, hi) => rows.filter(([p]) => p < lo || p > hi);
      const span = (rows) => rows.length ? [Math.min(...rows.map((r) => r[0])), Math.max(...rows.map((r) => r[0]))] : null;
      const b = span(tick.bids);
      const a = span(tick.asks);
      data.cob = { ...data.cob, ts: tick.ts, mid: tick.mid, best_bid: tick.best_bid, best_ask: tick.best_ask,
        bids: [...(b ? keep(data.cob.bids, b[0], b[1]) : data.cob.bids), ...tick.bids].filter(([p]) => p <= tick.best_bid),
        asks: [...(a ? keep(data.cob.asks, a[0], a[1]) : data.cob.asks), ...tick.asks].filter(([p]) => p >= tick.best_ask - data.cob.bucket_size) };
    }

    // ------------------------------------------------------------ tooltip
    chart.subscribeCrosshairMove((param) => {
      if (!param.point) { tip.hidden = true; return; }
      const { x, y } = param.point;
      const hit = lastBubbles.slice().reverse().find((s) => (s.x - x) ** 2 + (s.y - y) ** 2 <= Math.max(16, s.r * s.r));
      // TM - #LIQ-WALLS - re chuot len thanh tuong
      const wall = !hit && wallShapes.slice().reverse().find((s) => x >= s.left && x <= s.right && y >= s.top && y <= s.bottom);
      let text = "";
      if (wall) {
        text = wallTip(wall.w);
      } else if (hit) {
        const b = hit.b;
        text = `${ctx.fmtTime(b.ts)} · ${b.side === "BUY" ? "Mua chủ động" : "Bán chủ động"}\nGiá ${ctx.num(b.price)} · KL ${ctx.num(b.qty, 4)}`;
      } else if (on("heatmap") && on("gaps") && noDataSpans(ctx.box.clientWidth).some(([a, b]) => x >= a && x <= b)) {
        text = "Không có dữ liệu sổ lệnh";
      }
      if (!text) { tip.hidden = true; return; }
      tip.textContent = text;
      tip.hidden = false;
      const w = tip.offsetWidth;
      tip.style.left = `${Math.max(4, Math.min(x + 14, ctx.box.clientWidth - w - 4))}px`;
      tip.style.top = `${Math.max(4, y - tip.offsetHeight - 10)}px`;
    });

    // ------------------------------------------------------------ hook cho dashboard.js
    let lastChartKey = "";
    function refreshInfo(force) {
      const symbol = ctx.state().symbol;
      if (!force && infoSymbol === symbol && info) return Promise.resolve();
      return ctx.api("/orderflow/status", { symbol }).then((out) => {
        if (symbol !== ctx.state().symbol) return;
        info = out.symbol || null;
        infoSymbol = symbol;
        renderMenu();
        applyLayout();
      }).catch(() => { /* order flow la phu: loi thi nhom mo */ });
    }

    // Moi lan dashboard ve lai chart (doi cap, khung, ngay, lam moi dinh ky)
    function onChart() {
      const s = ctx.state();
      const chartKey = `${s.symbol}|${s.tf}|${s.mode}|${s.date}`;
      const fresh = chartKey !== lastChartKey;
      if (fresh) {
        TOP.forEach(drop);
        stopStream();
        lastChartKey = chartKey;
      }
      refreshInfo(fresh || s.mode === "live").then(() => {
        TOP.forEach((k) => { if (!on(k)) drop(k); });
        applyLayout();
        if (cvdChart) renderCvd();
        // SSE dang chay thi khong can tai lai; khong co SSE thi lam moi theo nhip lam moi cua dashboard
        reload(TOP.filter(on), !fresh && !sse);
        restartStream();
        requestDraw();
      });
    }

    function key(k) {
      const layer = SHORTCUT[k];
      return layer ? toggleTop(layer) : false;
    }

    function visibility(isHidden) {
      hidden = isHidden;
      if (hidden) stopStream(); else restartStream();
    }

    function repaint() {
      stripe = null;
      if (cvdChart) {
        const C = ctx.colors();
        cvdChart.applyOptions({ layout: { textColor: C.muted }, grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } } });
        cvdSeries.applyOptions({ color: C.entry });
      }
      requestDraw();
    }

    applyLayout();
    // TM - #LIQ-WALLS - extraQuery: preset= va bo loc tuong cho link full page; markCustom: dashboard bao doi nhan kich ban
    return { mount, onChart, query, extraQuery, markCustom, key, visibility, repaint, state: st,
             scnLabels: () => (PRESETS[st.preset] ? PRESETS[st.preset].scn : null) };
  }

  window.BamcpOrderflow = { create };
})();
