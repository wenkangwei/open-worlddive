'use strict';

/* ============================================================ 基础工具 */
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

async function jfetch(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let msg = 'HTTP ' + r.status;
    try { const j = await r.json(); if (j.detail) msg = j.detail; } catch (_) { /* ignore */ }
    throw new Error(msg);
  }
  return r.json();
}
function postJSON(url, body) {
  return jfetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
}
function toast(msg, isError) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.toggle('error', !!isError);
  el.classList.remove('hidden');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add('hidden'), 2600);
}
function copyText(text, label) {
  if (!text) return;
  navigator.clipboard.writeText(text).then(
    () => toast(label ? `已复制：${label}` : '已复制'),
    () => toast('复制失败，请手动选择文本', true));
}
function keepScroll(el, fn) {
  const top = el.scrollTop;
  fn();
  el.scrollTop = top;
}
function reportClientLog(level, message, extra) {
  fetch('/api/clientlog', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ level, message: String(message || ''), extra: String(extra || '') }),
  }).catch(() => {});
}
window.addEventListener('error', (ev) =>
  reportClientLog('error', ev.message, `${ev.filename}:${ev.lineno}`));
window.addEventListener('unhandledrejection', (ev) =>
  reportClientLog('error', String(ev.reason && (ev.reason.stack || ev.reason.message) || ev.reason), ''));

/* ============================================================ 全局状态 */
const CODE = { GRASS: 0, PATH: 1, PLAZA: 2, WATER: 3, TREE: 4, BUILDING: 5, FLOWER: 6, GATE: 7, FENCE: 8 };
const STATE_ICON = {
  idle: '', walking: '🚶', working: '💻', reading: '📖', crafting: '🛠️',
  banking: '🏦', comms: '📡', social: '💬', resting: '💤', calling: '📞',
  traveling: '🧳',
};

const S = {
  maps: new Map(),
  bakes: new Map(),
  live: null,
  net: null,
  district: 'hq_town',
  agents: new Map(),   // id -> { x, y, tx, ty, snap, meta }
  selected: null,
  follow: true,
  cam: { x: 23, y: 13, zoom: 22 },
  clockHour: 9,
  connected: false,
  drag: null,
  time: 0,
};

const EMBED = (() => {
  try { return new URLSearchParams(location.search).get('embed') === '1'; } catch (_) { return false; }
})();

const UI_PREF = {
  netCollapsed: localStorage.getItem('a2a_net_collapsed') === '1',
  myAgent: localStorage.getItem('a2a_my_agent') || '',
  pipeView: localStorage.getItem('a2a_pipe_view') === 'board' ? 'board' : 'dag',
  leftHidden: localStorage.getItem('a2a_left_hidden') === '1',
};

/* 左侧栏：宽屏可折叠，窄屏（含 DeepSeek 内置浏览器）改为抽屉 */
const isNarrow = () => window.matchMedia('(max-width: 1020px)').matches;
let drawerOpen = false;

function applyLeftPane() {
  const narrow = isNarrow();
  if (!narrow) drawerOpen = false;
  document.body.classList.toggle('left-hidden', !narrow && UI_PREF.leftHidden);
  document.body.classList.toggle('left-open', narrow && drawerOpen);
  const btn = $('#paneToggle');
  if (btn) {
    btn.classList.toggle('on', narrow ? drawerOpen : !UI_PREF.leftHidden);
    btn.title = narrow
      ? (drawerOpen ? '收起左侧栏' : '展开左侧栏')
      : (UI_PREF.leftHidden ? '展开左侧栏' : '折叠左侧栏');
  }
  applyTopbarLayout();
}

function toggleLeftPane() {
  if (isNarrow()) {
    drawerOpen = !drawerOpen;
    if (drawerOpen && S.live) updatePanels(S.live);
  } else {
    UI_PREF.leftHidden = !UI_PREF.leftHidden;
    try { localStorage.setItem('a2a_left_hidden', UI_PREF.leftHidden ? '1' : '0'); } catch (_) { /* ignore */ }
  }
  applyLeftPane();
}

/* 顶栏放不下城镇标签时，把标签 / 介绍 / 状态徽章收进左侧栏（≤1020px 时左侧栏即抽屉） */
const tabsDockedInLeft = () => window.matchMedia('(max-width: 1160px)').matches;
let topbarInDrawer = null;

function applyTopbarLayout() {
  const narrow = tabsDockedInLeft();
  if (narrow === topbarInDrawer) return;
  topbarInDrawer = narrow;
  const topbar = $('#topbar');
  const clock = $('.clockbox');
  const tabs = $('#districtTabs');
  const about = $('.top-about');
  const badges = $('.badges');
  const nav = $('#drawerNav');
  if (narrow) {
    $('#drawerNavTabs').append(tabs);
    $('#drawerNavMeta').append(about, badges);
    nav.hidden = false;
  } else {
    topbar.insertBefore(tabs, clock);
    topbar.insertBefore(about, clock);
    topbar.append(badges);
    nav.hidden = true;
  }
}

function closeDrawer() {
  if (!isNarrow() || !drawerOpen) return;
  drawerOpen = false;
  applyLeftPane();
}

const canvas = $('#world');
const ctx = canvas.getContext('2d');

/* ============================================================ 地图烘焙 */
const TILE = 32;

/* 像素素材（来源：generative_agents 的 Cute RPG VX Ace 素材，见 README） */
const ASSET_SRC = {
  grass: 'assets/tiles/grass.png',
  path: 'assets/tiles/path.png',
  water: 'assets/tiles/water.png',
  cobbles: 'assets/tiles/cobbles.png',
  treeA: 'assets/sprites/tree_a.png',
  treeB: 'assets/sprites/tree_b.png',
  rock: 'assets/sprites/rock.png',
  flowerPink: 'assets/sprites/flower_pink.png',
  flowerPurple: 'assets/sprites/flower_purple.png',
  flowerYellow: 'assets/sprites/flower_yellow.png',
  houseOrangeBig: 'assets/sprites/house_orange_big.png',
  houseGreenBig: 'assets/sprites/house_green_big.png',
  houseGrayBig: 'assets/sprites/house_gray_big.png',
  houseShop: 'assets/sprites/house_shop.png',
  houseOrangeMed: 'assets/sprites/house_orange_med.png',
  houseOrangeSmall: 'assets/sprites/house_orange_small.png',
  warehouseA: 'assets/sprites/warehouse_a.png',
  warehouseB: 'assets/sprites/warehouse_b.png',
};
const CHAR_IDS = ['alice', 'bob', 'admin', 'tangke', 'hanshu', 'ami', 'kai', 'roy', 'vera', 'noah',
  'luxing', 'qiyao', 'abao', 'deepseek', 'claude', 'codex', 'gemini', 'kimi', 'qwen'];
const FACE_IDS = ['abao'];
const IMG = {};
let assetsReady = false;

(function loadAssets() {
  const entries = Object.entries(ASSET_SRC);
  for (const id of CHAR_IDS) entries.push([`char_${id}`, `assets/chars/${id}.png`]);
  for (const id of FACE_IDS) entries.push([`faces_${id}`, `assets/chars/${id}-faces.png`]);
  let left = entries.length;
  for (const [key, src] of entries) {
    const im = new Image();
    im.onload = im.onerror = () => {
      if (--left === 0) { assetsReady = true; S.bakes.clear(); }
    };
    im.src = src;
    IMG[key] = im;
  }
})();

const BUILDING_SPRITE = {
  library: 'houseGreenBig',
  tower: 'houseGrayBig',
  factory: 'warehouseA',
  workshop: 'houseOrangeMed',
  comms: 'houseShop',
  bank: 'houseOrangeBig',
  archive: 'houseGreenBig',
  coop_factory: 'warehouseB',
  partner_bank: 'houseGrayBig',
  lab: 'warehouseB',
  observatory: 'houseGreenBig',
};

/* 草地贴图（v3 grassland 5x5 图集）：普通格 + 稀疏草丛格 */
const GRASS_PLAIN = [[1, 1], [2, 1], [1, 3], [2, 3], [2, 4], [3, 4]];
const GRASS_TUFT = [[0, 0], [0, 1], [3, 1], [0, 2], [4, 4]];

function hash2(x, y) {
  let n = (x * 374761393 + y * 668265263) ^ 0x5bf03635;
  n = (n ^ (n >>> 13)) * 1274126177;
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}

function shade(hex, amt) {
  const c = String(hex || '#888888').replace('#', '');
  const h = c.length === 3 ? c.split('').map((ch) => ch + ch).join('') : c;
  const n = parseInt(h, 16);
  const clamp = (v) => Math.max(0, Math.min(255, Math.round(v)));
  const r = clamp((n >> 16) + 255 * amt / 100);
  const g = clamp(((n >> 8) & 255) + 255 * amt / 100);
  const b = clamp((n & 255) + 255 * amt / 100);
  return `rgb(${r},${g},${b})`;
}

function roundRect(g, x, y, w, h, r) {
  g.beginPath();
  g.moveTo(x + r, y);
  g.arcTo(x + w, y, x + w, y + h, r);
  g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r);
  g.arcTo(x, y, x + w, y, r);
  g.closePath();
}

function bakeDistrict(d) {
  const T = TILE;
  const cv = document.createElement('canvas');
  cv.width = d.w * T;
  cv.height = d.h * T;
  const g = cv.getContext('2d');
  const water = [];
  const at = (x, y) => (d.tiles[y] && d.tiles[y][x] !== undefined ? d.tiles[y][x] : -1);
  const isWater = (x, y) => at(x, y) === CODE.WATER;
  const isHard = (x, y) => {
    const c = at(x, y);
    return c === CODE.PATH || c === CODE.GATE || c === CODE.PLAZA || c === CODE.BUILDING;
  };

  // 草地底层
  for (let y = 0; y < d.h; y++) {
    for (let x = 0; x < d.w; x++) {
      if (at(x, y) === CODE.WATER) continue;
      const h = hash2(x, y);
      const pool = h > 0.8 ? GRASS_TUFT : GRASS_PLAIN;
      const [c, r] = pool[Math.floor(h * 997) % pool.length];
      g.drawImage(IMG.grass, c * T, r * T, T, T, x * T, y * T, T, T);
    }
  }

  // 水面：3x3 池塘图块按邻接自动选边
  for (let y = 0; y < d.h; y++) {
    for (let x = 0; x < d.w; x++) {
      if (!isWater(x, y)) continue;
      const u = isWater(x, y - 1), dn = isWater(x, y + 1);
      const l = isWater(x - 1, y), r = isWater(x + 1, y);
      let cx = 1, cy = 1;
      if (!u && !l) { cx = 0; cy = 0; }
      else if (!u && !r) { cx = 2; cy = 0; }
      else if (!dn && !l) { cx = 0; cy = 2; }
      else if (!dn && !r) { cx = 2; cy = 2; }
      else if (!u) { cy = 0; }
      else if (!dn) { cy = 2; }
      else if (!l) { cx = 0; }
      else if (!r) { cx = 2; }
      g.drawImage(IMG.water, cx * T, cy * T, T, T, x * T, y * T, T, T);
      if (u && dn && l && r) water.push({ x, y });
    }
  }

  // 道路 / 广场 / 植被 / 栅栏
  for (let y = 0; y < d.h; y++) {
    for (let x = 0; x < d.w; x++) {
      const code = at(x, y);
      if (code === CODE.WATER) continue;
      const px = x * T, py = y * T;
      const h = hash2(x, y);

      if (code === CODE.PATH || code === CODE.GATE || code === CODE.PLAZA || code === CODE.BUILDING) {
        g.drawImage(IMG.path, 8, 104, T, T, px, py, T, T);
        if (h > 0.7) {
          g.fillStyle = 'rgba(140,112,76,.5)';
          g.fillRect(px + 5 + h * 18, py + 7 + hash2(y, x) * 16, 2, 2);
          g.fillRect(px + 4 + hash2(x, y * 2) * 21, py + 19 + h * 8, 2, 2);
        }
        if (code === CODE.PLAZA) {
          const cc = Math.floor(hash2(x * 13, y * 7) * 6) % 6;
          g.drawImage(IMG.cobbles, (cc % 3) * T, Math.floor(cc / 3) * T, T, T, px, py, T, T);
          g.fillStyle = 'rgba(122,108,88,.22)';
          g.fillRect(px, py, T, T);
        } else if (code === CODE.PATH || code === CODE.GATE) {
          g.fillStyle = 'rgba(118,94,60,.25)';
          if (!isHard(x, y - 1)) g.fillRect(px, py, T, 2);
          if (!isHard(x, y + 1)) g.fillRect(px, py + T - 2, T, 2);
          if (!isHard(x - 1, y)) g.fillRect(px, py, 2, T);
          if (!isHard(x + 1, y)) g.fillRect(px + T - 2, py, 2, T);
        }
      } else if (code === CODE.TREE) {
        const img = h > 0.45 ? IMG.treeB : IMG.treeA;
        if (img && img.naturalWidth) {
          const sc = 0.92 + hash2(x + 9, y + 4) * 0.22;
          const dw = img.naturalWidth * sc, dh = img.naturalHeight * sc;
          g.drawImage(img, px + T / 2 - dw / 2, py + T - 3 - dh, dw, dh);
        }
      } else if (code === CODE.FLOWER) {
        const pool = [IMG.flowerPink, IMG.flowerPurple, IMG.flowerYellow];
        for (let i = 0; i < 3; i++) {
          const fh = hash2(x * 3 + i, y * 7 + i * 2);
          if (i > 0 && fh < 0.4) continue;
          const f = pool[Math.floor(fh * 9) % 3];
          if (!f || !f.naturalWidth) continue;
          g.drawImage(f, px + 3 + fh * 17, py + 6 + hash2(y + i, x * 2) * 15,
            f.naturalWidth * 1.15, f.naturalHeight * 1.15);
        }
        if (h > 0.85 && IMG.rock.naturalWidth) {
          g.drawImage(IMG.rock, px + T - 13, py + T - 13, 12, 10);
        }
      } else if (code === CODE.FENCE) {
        const horiz = at(x - 1, y) === CODE.FENCE || at(x + 1, y) === CODE.FENCE;
        g.fillStyle = 'rgba(30,40,25,.22)';
        if (horiz) g.fillRect(px + 1, py + 26, T - 2, 3);
        else g.fillRect(px + 26, py + 1, 3, T - 2);
        g.fillStyle = '#a97c46';
        if (horiz) {
          g.fillRect(px, py + 8, T, 4);
          g.fillRect(px, py + 17, T, 4);
          g.fillStyle = '#7d5730';
          g.fillRect(px, py + 12, T, 2);
          g.fillStyle = '#8a6136';
          g.fillRect(px + 2, py + 3, 6, 25);
          g.fillRect(px + 24, py + 3, 6, 25);
          g.fillStyle = '#b98a52';
          g.fillRect(px + 3, py + 4, 3, 23);
          g.fillRect(px + 25, py + 4, 3, 23);
        } else {
          g.fillRect(px + 8, py, 4, T);
          g.fillRect(px + 17, py, 4, T);
          g.fillStyle = '#7d5730';
          g.fillRect(px + 12, py, 2, T);
          g.fillStyle = '#8a6136';
          g.fillRect(px + 3, py + 2, 25, 6);
          g.fillRect(px + 3, py + 24, 25, 6);
          g.fillStyle = '#b98a52';
          g.fillRect(px + 4, py + 3, 23, 3);
          g.fillRect(px + 4, py + 25, 23, 3);
        }
      }
    }
  }

  // 建筑
  for (const b of d.buildings) {
    const bx = b.x * T, by = b.y * T, bw = b.w * T, bh = b.h * T;
    if (b.kind === 'portal') {
      const cx = bx + bw / 2, cy = by + bh / 2;
      g.fillStyle = '#7b848f';
      g.beginPath();
      g.ellipse(cx, by + bh * 0.76, bw * 0.44, bh * 0.2, 0, 0, Math.PI * 2);
      g.fill();
      g.strokeStyle = '#4c545e';
      g.lineWidth = 2;
      g.stroke();
      const grad = g.createRadialGradient(cx, cy, 2, cx, cy, bw * 0.62);
      grad.addColorStop(0, '#78f7d1dd');
      grad.addColorStop(0.5, '#4fd1c566');
      grad.addColorStop(1, '#00000000');
      g.fillStyle = grad;
      g.beginPath();
      g.arc(cx, cy, bw * 0.62, 0, Math.PI * 2);
      g.fill();
      g.strokeStyle = '#78f7d1';
      g.lineWidth = 3;
      g.beginPath();
      g.arc(cx, cy, bw * 0.34, 0.4, Math.PI * 1.7);
      g.stroke();
      g.beginPath();
      g.arc(cx, cy, bw * 0.22, Math.PI * 0.9, Math.PI * 2.35);
      g.stroke();
      continue;
    }
    if (b.kind === 'bounty') {
      const cx = bx + bw / 2, bot = by + bh - 5;
      g.fillStyle = 'rgba(20,30,20,.25)';
      g.beginPath();
      g.ellipse(cx, bot + 1, bw * 0.44, 7, 0, 0, Math.PI * 2);
      g.fill();
      const postW = 7, postTop = by + 14;
      for (const px of [bx + bw * 0.15, bx + bw * 0.85]) {
        g.fillStyle = '#6d4a2a';
        g.fillRect(px - postW / 2, postTop, postW, bot - postTop);
        g.fillStyle = '#8a6136';
        g.fillRect(px - postW / 2 + 2, postTop, 2, bot - postTop);
      }
      const fx = bx + 9, fy = by + 8, fw = bw - 18, fh = bh * 0.54;
      g.fillStyle = '#3a2a1a';
      roundRect(g, fx - 4, fy - 4, fw + 8, fh + 8, 4);
      g.fill();
      g.fillStyle = '#c98f55';
      roundRect(g, fx, fy, fw, fh, 3);
      g.fill();
      g.fillStyle = '#f0d9a8';
      g.fillRect(fx + 4, fy + 4, fw - 8, fh - 8);
      g.fillStyle = '#ffcf5b';
      g.fillRect(fx + 4, fy + 4, fw - 8, 12);
      g.fillStyle = '#3a2a1a';
      g.font = '700 9px "PingFang SC", sans-serif';
      g.textAlign = 'center';
      g.textBaseline = 'middle';
      g.fillText('悬 赏', cx, fy + 10);
      const notes = [
        [0.08, 0.30, 0.38, 0.30], [0.54, 0.34, 0.38, 0.26],
        [0.20, 0.66, 0.60, 0.24],
      ];
      for (const [nx, ny, nw, nh] of notes) {
        const wx = fx + 7 + (fw - 14) * nx, wy = fy + 20 + (fh - 24) * ny;
        const ww = (fw - 14) * nw, wh = (fh - 24) * nh;
        g.fillStyle = '#fffdf2';
        g.fillRect(wx, wy, ww, wh);
        g.fillStyle = '#d8c7a4';
        for (let i = 1; i < 3; i++) g.fillRect(wx + 3, wy + (wh / 4) * i + 1, ww - 6, 1);
        g.fillStyle = '#e2554d';
        g.beginPath();
        g.arc(wx + ww / 2, wy + 2, 1.8, 0, Math.PI * 2);
        g.fill();
      }
      const label = `${b.icon || ''} ${b.name}`.trim();
      g.font = `600 ${Math.round(T * 0.42)}px -apple-system, "PingFang SC", sans-serif`;
      g.textAlign = 'center';
      g.textBaseline = 'middle';
      const ly = Math.max(10, by - 1);
      g.lineWidth = 4;
      g.strokeStyle = 'rgba(6,12,18,.8)';
      g.strokeText(label, cx, ly);
      g.fillStyle = '#f2f7fb';
      g.fillText(label, cx, ly);
      continue;
    }
    const img = IMG[BUILDING_SPRITE[b.id] || BUILDING_SPRITE[b.kind]];
    if (!img || !img.naturalWidth) {
      g.fillStyle = shade(b.color, 18);
      g.fillRect(bx + 3, by + 9, bw - 6, bh - 12);
      g.fillStyle = shade(b.color, -36);
      g.fillRect(bx + 1, by + 1, bw - 2, bh * 0.36);
      continue;
    }
    const sc = Math.min((bw * 0.92) / img.naturalWidth, (bh * 0.94) / img.naturalHeight);
    const dw = img.naturalWidth * sc, dh = img.naturalHeight * sc;
    const dx = bx + (bw - dw) / 2, dy = by + bh - dh - 2;
    g.fillStyle = 'rgba(20,30,20,.25)';
    g.beginPath();
    g.ellipse(bx + bw / 2, by + bh - 5, dw * 0.44, 7, 0, 0, Math.PI * 2);
    g.fill();
    g.drawImage(img, 0, 0, img.naturalWidth, img.naturalHeight, dx, dy, dw, dh);
    const label = `${b.icon || ''} ${b.name}`.trim();
    g.font = `600 ${Math.round(T * 0.42)}px -apple-system, "PingFang SC", sans-serif`;
    g.textAlign = 'center';
    g.textBaseline = 'middle';
    const ly = Math.max(11, dy - 8);
    g.lineWidth = 4;
    g.strokeStyle = 'rgba(6,12,18,.8)';
    g.strokeText(label, bx + bw / 2, ly);
    g.fillStyle = '#f2f7fb';
    g.fillText(label, bx + bw / 2, ly);
  }

  // 路灯 / 长椅
  for (const p of d.props || []) {
    const px = p.x * T, py = p.y * T;
    if (p.kind === 'lamp') {
      g.fillStyle = 'rgba(20,30,20,.2)';
      g.fillRect(px + 12, py + 27, 9, 3);
      g.fillStyle = '#3d4650';
      g.fillRect(px + 14, py + 8, 4, 20);
      g.fillStyle = '#2b333b';
      g.fillRect(px + 11, py + 2, 10, 7);
      g.fillStyle = '#ffe6a3';
      g.fillRect(px + 12, py + 3, 8, 5);
    } else if (p.kind === 'bench') {
      g.fillStyle = 'rgba(20,30,20,.2)';
      g.fillRect(px + 3, py + 24, 26, 3);
      g.fillStyle = '#b07a44';
      g.fillRect(px + 3, py + 14, 26, 5);
      g.fillStyle = '#8a5c30';
      g.fillRect(px + 3, py + 19, 26, 2);
      g.fillRect(px + 6, py + 21, 3, 5);
      g.fillRect(px + 23, py + 21, 3, 5);
    }
  }

  return { canvas: cv, water };
}

function ensureBake(id) {
  if (!assetsReady) return null;
  if (!S.bakes.has(id) && S.maps.has(id)) S.bakes.set(id, bakeDistrict(S.maps.get(id)));
  return S.bakes.get(id);
}

/* ============================================================ 相机 */
function clampCam() {
  const d = S.maps.get(S.district);
  if (!d) return;
  const m = 2;
  S.cam.x = Math.max(-m, Math.min(d.w + m, S.cam.x));
  S.cam.y = Math.max(-m, Math.min(d.h + m, S.cam.y));
}

function fitToDistrict(id) {
  const d = S.maps.get(id);
  if (!d) return;
  const W = canvas.clientWidth || 800;
  const H = canvas.clientHeight || 600;
  const zoom = Math.max(6, Math.min(30, Math.min((W - 70) / d.w, (H - 80) / d.h)));
  S.cam.zoom = zoom;
  S.cam.x = d.w / 2;
  S.cam.y = d.h / 2;
}

function screenToWorld(sx, sy) {
  const r = canvas.getBoundingClientRect();
  return {
    x: (sx - r.left - r.width / 2) / S.cam.zoom + S.cam.x,
    y: (sy - r.top - r.height / 2) / S.cam.zoom + S.cam.y,
  };
}

function updateCamera(dt) {
  if (!S.follow || !S.selected) return;
  const r = S.agents.get(S.selected);
  if (!r || r.meta.district !== S.district || r.meta.state === 'traveling') return;
  const k = Math.min(1, dt * 4.5);
  S.cam.x += (r.x - S.cam.x) * k;
  S.cam.y += (r.y - S.cam.y) * k;
}

/* ============================================================ 渲染 */
function nightAlpha(hour) {
  if (hour >= 7 && hour < 17) return 0;
  if (hour >= 17 && hour < 20) return ((hour - 17) / 3) * 0.36;
  if (hour >= 20 || hour < 5) return 0.42;
  return 0.42 * (1 - (hour - 5) / 2);
}

function drawWater(time, water) {
  for (const t of water) {
    const a = Math.sin(time * 1.4 + t.x * 0.9 + t.y * 0.7);
    ctx.fillStyle = `rgba(208,236,255,${0.09 + 0.06 * a})`;
    ctx.fillRect(t.x + 0.16, t.y + 0.32 + a * 0.07, 0.44, 0.045);
    ctx.fillRect(t.x + 0.34, t.y + 0.62 - a * 0.07, 0.32, 0.04);
  }
}

function drawLamps(d, night) {
  if (night <= 0.05) return;
  ctx.save();
  for (const p of d.props || []) {
    if (p.kind !== 'lamp') continue;
    const cx = p.x + 0.5, cy = p.y + 0.18;
    const grad = ctx.createRadialGradient(cx, cy, 0.05, cx, cy, 1.9);
    grad.addColorStop(0, `rgba(255,225,150,${0.38 * night})`);
    grad.addColorStop(1, 'rgba(255,225,150,0)');
    ctx.fillStyle = grad;
    ctx.fillRect(cx - 2, cy - 2, 4, 4);
  }
  ctx.restore();
}

function drawOrderMarkers(d, time) {
  const orders = (S.live && S.live.orders) || [];
  for (const o of orders) {
    if (o.district !== S.district || (o.status !== 'working' && o.status !== 'claimed')) continue;
    const b = d.buildings.find((x) => x.id === o.building);
    if (!b) continue;
    const pulse = 0.5 + 0.5 * Math.sin(time * 3 + b.x);
    ctx.strokeStyle = `rgba(255,209,102,${0.25 + 0.45 * pulse})`;
    ctx.lineWidth = 0.09;
    ctx.strokeRect(b.x - 0.14, b.y - 0.14, b.w + 0.28, b.h + 0.28);
  }
}

function drawNameTag(x, y, text, zoom, color) {
  const fs = 10.5 / zoom;
  ctx.font = `600 ${fs}px -apple-system, "PingFang SC", sans-serif`;
  const tw = ctx.measureText(text).width;
  const padX = 4 / zoom, h = fs + 5 / zoom;
  ctx.fillStyle = 'rgba(8,14,20,.62)';
  roundRect(ctx, x - tw / 2 - padX, y - h + 2 / zoom, tw + padX * 2, h, 4 / zoom);
  ctx.fill();
  ctx.fillStyle = color || '#e8f1f8';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, x, y - h / 2 + 2.5 / zoom);
}

function wrapBubble(text) {
  const chars = Array.from(text);
  const lines = [];
  let cur = '';
  for (const ch of chars) {
    cur += ch;
    if (cur.length >= 15) { lines.push(cur); cur = ''; }
    if (lines.length === 2) break;
  }
  if (cur) {
    if (lines.length === 2) lines[1] = lines[1].slice(0, 14) + '…';
    else lines.push(cur);
  }
  return lines;
}

function drawBubble(x, y, text, zoom) {
  const fs = 11.5 / zoom;
  ctx.font = `${fs}px -apple-system, "PingFang SC", sans-serif`;
  const lines = wrapBubble(text);
  const tw = Math.max(...lines.map((l) => ctx.measureText(l).width));
  const pad = 5 / zoom;
  const lh = fs * 1.3;
  const w = tw + pad * 2;
  const h = lines.length * lh + pad * 1.6;
  const bx = x - w / 2, by = y - h;
  ctx.fillStyle = 'rgba(250,252,255,.95)';
  roundRect(ctx, bx, by, w, h, 5 / zoom);
  ctx.fill();
  ctx.beginPath();
  ctx.moveTo(x - 4 / zoom, by + h);
  ctx.lineTo(x, by + h + 4 / zoom);
  ctx.lineTo(x + 4 / zoom, by + h);
  ctx.fillStyle = 'rgba(250,252,255,.95)';
  ctx.fill();
  ctx.fillStyle = '#16212c';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  lines.forEach((l, i) => ctx.fillText(l, x, by + pad * 0.8 + lh * (i + 0.5)));
}

function drawAgentBody(a, x, y, walking, time) {
  const lo = walking ? Math.sin(time * 10) * 0.05 : 0;
  ctx.fillStyle = shade(a.color, -38);
  ctx.fillRect(x - 0.17, y + 0.03 + lo, 0.13, 0.25);
  ctx.fillRect(x + 0.04, y + 0.03 - lo, 0.13, 0.25);

  ctx.fillStyle = a.color;
  roundRect(ctx, x - 0.21, y - 0.4, 0.42, 0.47, 0.11);
  ctx.fill();
  ctx.strokeStyle = 'rgba(0,0,0,.32)';
  ctx.lineWidth = 0.028;
  ctx.stroke();

  ctx.beginPath();
  ctx.arc(x, y - 0.56, 0.195, 0, Math.PI * 2);
  ctx.fillStyle = a.skin || '#f2c7a5';
  ctx.fill();
  ctx.beginPath();
  ctx.arc(x, y - 0.6, 0.2, Math.PI * 1.03, Math.PI * 1.97);
  ctx.fillStyle = a.hair || '#2b1d14';
  ctx.fill();

  const ex = a.dir === 'left' ? -0.05 : a.dir === 'right' ? 0.05 : 0;
  ctx.fillStyle = '#1c2430';
  ctx.fillRect(x - 0.085 + ex, y - 0.585, 0.032, 0.05);
  ctx.fillRect(x + 0.053 + ex, y - 0.585, 0.032, 0.05);
}

function drawAgent(r, zoom, time) {
  const a = r.meta;
  const walking = a.state === 'walking';
  const bob = walking
    ? Math.sin(time * 9 + a.id.length * 1.7) * 0.035
    : 0;
  const x = r.x, y = r.y + bob;

  ctx.fillStyle = 'rgba(0,0,0,.28)';
  ctx.beginPath();
  ctx.ellipse(x, y + 0.3, 0.3, 0.12, 0, 0, Math.PI * 2);
  ctx.fill();

  const img = IMG['char_' + a.id];
  if (img && img.complete && img.naturalWidth) {
    const fw = img.naturalWidth / 3, fh = img.naturalHeight / 4;
    const row = a.dir === 'left' ? 1 : a.dir === 'right' ? 2 : a.dir === 'up' ? 3 : 0;
    const seed = a.id.length * 7 + a.id.charCodeAt(0);
    const col = walking ? [0, 1, 2, 1][Math.floor(time * 7 + seed) % 4] : 1;
    const SZ = 1.55;
    ctx.drawImage(img, col * fw, row * fh, fw, fh, x - SZ / 2, y + 0.3 - SZ, SZ, SZ);
  } else {
    drawAgentBody(a, x, y, walking, time);
  }

  if (S.selected === a.id) {
    const pulse = 0.5 + 0.5 * Math.sin(time * 4);
    ctx.strokeStyle = `rgba(79,209,197,${0.55 + 0.35 * pulse})`;
    ctx.lineWidth = 0.055;
    ctx.setLineDash([0.16, 0.12]);
    ctx.beginPath();
    ctx.arc(x, y + 0.02, 0.62, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);
  }

  drawNameTag(x, y - 1.24, a.name, zoom, '#eef6fb');

  const icon = STATE_ICON[a.state];
  if (icon && a.state !== 'walking') {
    ctx.font = `${13 / zoom}px serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(icon, x + 0.62, y - 0.95);
  }

  if (a.bubble) drawBubble(x, y - 2.0, a.bubble, zoom);
}

function drawWorld(time) {
  const W = canvas.clientWidth, H = canvas.clientHeight;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  const dpr = canvas.width / Math.max(1, W);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = '#080d13';
  ctx.fillRect(0, 0, W, H);

  const d = S.maps.get(S.district);
  if (!d) return;
  const baked = ensureBake(S.district);
  if (!baked) {
    ctx.fillStyle = 'rgba(226,242,255,.5)';
    ctx.font = '13px ui-monospace, Menlo, monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('载入像素素材…', W / 2, H / 2);
    return;
  }

  ctx.save();
  ctx.translate(W / 2, H / 2);
  ctx.scale(S.cam.zoom, S.cam.zoom);
  ctx.translate(-S.cam.x, -S.cam.y);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(baked.canvas, 0, 0, d.w, d.h);
  drawWater(time, baked.water);
  drawOrderMarkers(d, time);
  ctx.restore();

  const night = nightAlpha(S.clockHour);
  if (night > 0.01) {
    ctx.fillStyle = `rgba(8,16,42,${night})`;
    ctx.fillRect(0, 0, W, H);
  }

  ctx.save();
  ctx.translate(W / 2, H / 2);
  ctx.scale(S.cam.zoom, S.cam.zoom);
  ctx.translate(-S.cam.x, -S.cam.y);
  ctx.imageSmoothingEnabled = false;
  drawLamps(d, night);
  const list = [];
  for (const r of S.agents.values()) {
    if (r.meta.district === S.district && r.meta.state !== 'traveling') list.push(r);
  }
  list.sort((p, q) => p.y - q.y);
  for (const r of list) drawAgent(r, S.cam.zoom, time);
  ctx.restore();
}

/* ============================================================ 主循环 */
let prevFrame = performance.now();
const PERF = { t0: 0, frames: 0, drawMs: 0, reportAt: performance.now(), pollMs: 0, pollN: 0 };
function frame(t) {
  requestAnimationFrame(frame);
  // 内嵌模式限制到 ~30fps 省电：阈值比 2 个 60Hz 刷新间隔略低，避免抖动把帧率误压到 20fps
  if (EMBED && prevFrame && t - prevFrame < 1000 / 30 - 5) return;
  const dt = Math.min(EMBED ? 0.1 : 0.06, (t - prevFrame) / 1000);
  prevFrame = t;
  S.time = t / 1000;
  for (const r of S.agents.values()) {
    if (r.snap) { r.x = r.tx; r.y = r.ty; r.snap = false; }
    const k = Math.min(1, dt * 9);
    r.x += (r.tx - r.x) * k;
    r.y += (r.ty - r.y) * k;
  }
  updateCamera(dt);
  const d0 = performance.now();
  drawWorld(S.time);
  if (EMBED) {
    PERF.frames++;
    PERF.drawMs += performance.now() - d0;
    const now = performance.now();
    if (now - PERF.reportAt >= 5000) {
      const secs = (now - PERF.reportAt) / 1000;
      console.log(`[perf] mode=${_polling ? 'poll' : 'sse'} fps=${(PERF.frames / secs).toFixed(1)} draw=${(PERF.drawMs / Math.max(1, PERF.frames)).toFixed(1)}ms poll=${(PERF.pollN ? PERF.pollMs / PERF.pollN : 0).toFixed(0)}ms n=${PERF.pollN}`);
      PERF.frames = 0; PERF.drawMs = 0; PERF.pollN = 0; PERF.pollMs = 0; PERF.reportAt = now;
    }
  }
}

/* ============================================================ 状态同步 */
function syncAgents(live) {
  const seen = new Set();
  for (const a of live.agents) {
    seen.add(a.id);
    let r = S.agents.get(a.id);
    if (!r) {
      r = { x: a.x, y: a.y, tx: a.x, ty: a.y, meta: a };
      S.agents.set(a.id, r);
    } else {
      if (r.meta.district !== a.district) {
        r.x = a.x; r.y = a.y; r.snap = true;
      }
      r.tx = a.x; r.ty = a.y;
      r.meta = a;
    }
  }
  for (const id of Array.from(S.agents.keys())) {
    if (!seen.has(id)) S.agents.delete(id);
  }
}

function selectedAgent() {
  if (!S.live || !S.selected) return null;
  return S.live.agents.find((a) => a.id === S.selected) || null;
}

function dayPhase(hour) {
  if (hour < 5) return '深夜';
  if (hour < 7) return '清晨';
  if (hour < 11) return '上午';
  if (hour < 13) return '中午';
  if (hour < 17) return '下午';
  if (hour < 19) return '傍晚';
  if (hour < 23) return '夜晚';
  return '深夜';
}

function updateHeader(live) {
  $('#worldClock').textContent = live.clock;
  const [hh] = live.clock.split(':').map(Number);
  S.clockHour = hh + (Number(live.clock.split(':')[1]) || 0) / 60;
  $('#dayPhase').textContent = dayPhase(S.clockHour);

  const btn = $('#btnPause');
  btn.textContent = live.paused ? '▶' : '⏸';
  btn.classList.toggle('active', live.paused);

  $$('.spd').forEach((b) => b.classList.toggle('active', Number(b.dataset.speed) === live.speed));

  const tcs = live.tcs.status;
  const bTcs = $('#badgeTcs');
  bTcs.textContent = tcs.available ? `🛰️ TCS 只读 · ${tcs.tasks} 任务` : '🛰️ TCS 模拟';
  bTcs.classList.toggle('on', !!tcs.available);
  bTcs.classList.toggle('off', !tcs.available);

  const wb = live.workbench || {};
  const bWb = $('#badgeWb');
  bWb.textContent = wb.available ? `🧪 Workbench · ${wb.runs} 运行` : '🧪 Workbench 离线';
  bWb.classList.toggle('on', !!wb.available);
  bWb.classList.toggle('off', !wb.available);

  const f = live.feishu;
  const bF = $('#badgeFeishu');
  bF.textContent = f.enabled ? '💬 飞书已接通' : '💬 飞书关闭';
  bF.classList.toggle('on', f.enabled);
  bF.classList.toggle('off', !f.enabled);

  $('#badgeToken').textContent = `🪙 ${Math.round(live.ledger.treasury).toLocaleString()}`;
}

function companyPopHtml(d) {
  const c = d.company || {};
  const web = c.website
    ? `<a href="${esc(c.website)}" target="_blank" rel="noopener">${esc(c.website.replace(/^https?:\/\//, ''))}</a>`
    : '—';
  return `
    <div class="cp-h">${esc(c.company || d.name)} <span class="cp-role">${esc(c.role || '合作组织')}</span></div>
    <div class="cp-line"><span>业务</span><b>${esc(c.business || '—')}</b></div>
    <div class="cp-line"><span>地址</span><b>${esc(c.address || '—')}</b></div>
    <div class="cp-line"><span>官网</span><b>${web}</b></div>
    <div class="cp-line"><span>城镇</span><b>${esc(c.town || d.name)}</b></div>
    ${c.intro ? `<div class="cp-intro">${esc(c.intro)}</div>` : ''}
    <div class="cp-note">官网为演示占位链接 · 点击标签进入该镇</div>`;
}

function renderTabs(live) {
  const el = $('#districtTabs');
  const counts = {};
  for (const a of live.agents) counts[a.district] = (counts[a.district] || 0) + 1;
  const data = live.districts;
  const sig = data.map((d) => `${d.id}:${d.name}:${(d.company || {}).company || ''}`).join('|');
  if (el.dataset.sig !== sig) {
    el.dataset.sig = sig;
    el.innerHTML = data.map((d) => `
      <div class="tab-wrap ${d.id === S.district ? 'active' : ''}" data-wrap="${esc(d.id)}">
        <button data-district="${esc(d.id)}" title="${esc(d.name)}"><span style="color:${d.accent}">●</span> ${esc((d.company || {}).company || d.name)}
          <span class="cnt" data-cnt="${esc(d.id)}"></span></button>
        <span class="tab-info" tabindex="0" data-company="${esc(d.id)}" title="公司详情">ⓘ</span>
        <div class="company-pop">${companyPopHtml(d)}</div>
      </div>`).join('');
  }
  for (const wrap of $$('#districtTabs .tab-wrap')) {
    wrap.classList.toggle('active', wrap.dataset.wrap === S.district);
    const c = wrap.querySelector('.cnt');
    if (c) c.textContent = counts[wrap.dataset.wrap] || 0;
  }
}

function openCompany(districtId) {
  const d = S.live && S.live.districts.find((x) => x.id === districtId);
  if (!d) return;
  const c = d.company || {};
  const rows = [
    ['公司名', c.company || d.name],
    ['角色', c.role || '—'],
    ['业务', c.business || '—'],
    ['地址', c.address || '—'],
    ['虚拟城镇', c.town || d.name],
  ];
  openModal(`🏢 ${c.company || d.name}`,
    `<div class="kvline">${esc(c.intro || '')}</div>
     ${rows.map(([k, v]) => `<div class="kvline">${esc(k)} · <b>${esc(v)}</b></div>`).join('')}
     <div class="kvline">官网 · <b>${c.website ? `<a href="${esc(c.website)}" target="_blank" rel="noopener">${esc(c.website)}</a>` : '—'}</b></div>
     <p class="dim">官网为演示占位链接；镇与镇之间由“企业合作通路”相连，路上的小人是出差中的 agent。</p>
     <div class="row" style="margin-top:12px"><button class="primary" data-act="visit">进入 ${esc(d.name)}</button></div>`);
  const btn = $('#modalBody [data-act="visit"]');
  if (btn) btn.onclick = () => { closeModal(); switchDistrict(d.id); };
}

/* ------------------------------------------------------------ 企业合作路网 HUD */
const NET_POS = { hq_town: [74, 44], star_town: [248, 40], ally_town: [90, 102], beta_town: [236, 102] };
const NET_FALLBACK = [[40, 66], [160, 30], [280, 66], [160, 112], [60, 112], [260, 20]];

function netNodePos(live) {
  const pos = {};
  (live.districts || []).forEach((d, i) => {
    pos[d.id] = NET_POS[d.id] || NET_FALLBACK[i % NET_FALLBACK.length];
  });
  return pos;
}
function netBend(a, b, links) {
  const i = links.findIndex((l) => (l.a === a && l.b === b) || (l.a === b && l.b === a));
  return i < 0 ? 0 : (i % 2 ? -13 : 13);
}
function bezPoint(p, q, bend, t) {
  const mx = (p[0] + q[0]) / 2, my = (p[1] + q[1]) / 2;
  const dx = q[0] - p[0], dy = q[1] - p[1], len = Math.hypot(dx, dy) || 1;
  const cx = mx - (dy / len) * bend, cy = my + (dx / len) * bend;
  const it = 1 - t;
  return [it * it * p[0] + 2 * it * t * cx + t * t * q[0],
    it * it * p[1] + 2 * it * t * cy + t * t * q[1]];
}

function pairKey(a, b) { return [a, b].sort().join('~'); }
function districtName(id) {
  return ((S.live && S.live.districts.find((d) => d.id === id)) || {}).name || id;
}
function tripLeg(t) {
  const legs = (t.legs && t.legs.length > 1) ? t.legs : [t.from, t.to];
  const segs = Math.max(1, legs.length - 1);
  const seg = Math.min(segs - 1, Math.max(0, Math.floor(t.progress * segs)));
  const lt = Math.max(0, Math.min(1, t.progress * segs - seg));
  return { legs, seg, lt, segs };
}
function applyNetCollapsed() {
  const box = $('#netmap');
  if (!box) return;
  box.classList.toggle('collapsed', UI_PREF.netCollapsed);
  const btn = $('#netToggle');
  if (btn) {
    btn.textContent = UI_PREF.netCollapsed ? '⌄' : '⌃';
    btn.title = UI_PREF.netCollapsed ? '展开路网' : '折叠路网';
  }
}

function renderNetmap(live) {
  const svg = $('#netSvg');
  if (!svg) return;
  const links = live.company_links || [];
  const pos = netNodePos(live);
  const out = [];
  const traveling = (live.agents || []).filter((a) => a.state === 'traveling' && a.trip);
  const hotSeg = new Set();
  for (const a of traveling) {
    const { legs, seg } = tripLeg(a.trip);
    hotSeg.add(pairKey(legs[seg], legs[seg + 1]));
  }
  const seen = new Set();
  for (const l of links) {
    if (l.a === l.b) continue;
    const key = pairKey(l.a, l.b);
    if (seen.has(key)) continue;
    seen.add(key);
    const p = pos[l.a], q = pos[l.b];
    if (!p || !q) continue;
    const bend = netBend(l.a, l.b, links);
    const mx = (p[0] + q[0]) / 2, my = (p[1] + q[1]) / 2;
    const dx = q[0] - p[0], dy = q[1] - p[1], len = Math.hypot(dx, dy) || 1;
    const cx = mx - (dy / len) * bend, cy = my + (dx / len) * bend;
    const mid = bezPoint(p, q, bend, 0.5);
    const d = `M${p[0]} ${p[1]} Q${cx} ${cy} ${q[0]} ${q[1]}`;
    out.push(`<g class="road-group ${hotSeg.has(key) ? 'hot' : ''}" data-a="${esc(l.a)}" data-b="${esc(l.b)}" data-label="${esc(l.label || '')}">
      <path class="road-hit" d="${d}"/>
      <path class="road" fill="none" d="${d}"/>
      ${l.label ? `<text class="road-label" x="${mid[0]}" y="${mid[1] - 3}" text-anchor="middle">${esc(l.label)}</text>` : ''}
    </g>`);
  }
  for (const d of live.districts || []) {
    const p = pos[d.id];
    if (!p) continue;
    const c = d.company || {};
    out.push(`
      <g class="node-group ${d.id === S.district ? 'active' : ''}" data-nid="${esc(d.id)}">
        <title>${esc(c.company || d.name)} · ${esc(c.business || '')}</title>
        <circle class="node-ring" cx="${p[0]}" cy="${p[1]}" r="6.5" stroke="${esc(d.accent)}"/>
        <circle class="node-core" cx="${p[0]}" cy="${p[1]}" r="3.2" fill="${esc(d.accent)}"/>
        <text class="node-name" x="${p[0]}" y="${p[1] - 12}" text-anchor="middle">${esc(c.company || d.name)}</text>
        <text class="node-sub" x="${p[0]}" y="${p[1] - 5}" text-anchor="middle">${esc(c.role || '合作组织')}</text>
      </g>`);
  }
  traveling.forEach((a, idx) => {
    const t = a.trip;
    const { legs, seg, lt } = tripLeg(t);
    const A = pos[legs[seg]], B = pos[legs[seg + 1]];
    if (!A || !B) return;
    const [x, y] = bezPoint(A, B, netBend(legs[seg], legs[seg + 1], links), lt);
    out.push(`<g class="traveler" data-agent="${esc(a.id)}" style="color:${esc(a.color)}">
      <title>${esc(a.name)} · ${esc(a.state_label)} · ${Math.round(t.progress * 100)}%</title>
      <circle cx="${x}" cy="${y}" r="2.8" fill="${esc(a.color)}" stroke="#eef6fb" stroke-width=".8"/>
      ${idx < 4 ? `<text class="traveler-label" x="${x}" y="${y - 5}" text-anchor="middle">${esc(a.name)}</text>` : ''}
    </g>`);
  });
  const html = out.join('');
  if (svg._lastHtml !== html) {
    svg._lastHtml = html;
    svg.innerHTML = html;
  }
  applyNetCollapsed();
  const dim = $('#netmap header .dim');
  if (dim) dim.textContent = traveling.length ? `🛣️ ${traveling.length} 名 agent 正在出差` : '路上移动的是出差中的 agent';
}

function openRoadModal(aId, bId, label) {
  if (!S.live) return;
  const travelers = (S.live.agents || []).filter((x) => x.state === 'traveling' && x.trip);
  const rows = [];
  for (const a of travelers) {
    const { legs, seg } = tripLeg(a.trip);
    let onNow = false, via = false;
    for (let i = 0; i < legs.length - 1; i++) {
      if (pairKey(legs[i], legs[i + 1]) !== pairKey(aId, bId)) continue;
      via = true;
      if (i === seg) onNow = true;
    }
    if (via) rows.push({ a, onNow });
  }
  const link = (S.live.company_links || []).find((l) => pairKey(l.a, l.b) === pairKey(aId, bId));
  const title = label || (link && link.label) || '企业合作通路';
  const head = `<div class="kvline">${esc(districtName(aId))} ⇄ <b>${esc(districtName(bId))}</b> · <span class="dim">${esc(title)}</span></div>
    <div class="kvline">当前路段在途 <b>${rows.filter((r) => r.onNow).length}</b> 人 · 途经本路段 <b>${rows.length}</b> 人</div>`;
  const cards = rows.length ? rows.map(({ a, onNow }) => {
    const t = a.trip;
    const { legs, seg, lt } = tripLeg(t);
    const pct = Math.round(t.progress * 100);
    return `<div class="road-agent" data-meet="${esc(a.id)}">
      <span class="pipe-sprite" style="background-image:url(assets/chars/${encodeURIComponent(a.id)}.png)"></span>
      <div class="ra-main">
        <div class="ra-name">${esc(a.name)} <span class="chip org">${esc(a.org)}</span>
          <span class="ra-tag ${onNow ? '' : 'pass'}">${onNow ? `本路段 ${Math.round(lt * 100)}%` : '稍后途经'}</span></div>
        <div class="ra-sub">${esc(a.state_label)} · ${esc(districtName(legs[seg]))} → ${esc(t.to_label || districtName(legs[legs.length - 1]))} · 全程 ${pct}%</div>
        <div class="bar"><i style="width:${pct}%"></i></div>
      </div>
      <button class="mini">🎧 对话</button>
    </div>`;
  }).join('') : `<div class="road-empty">这条路现在没有在途 agent。<br>去任意 agent 的会议窗口输入「去流光城镇出差」，就能看到有人上路。</div>`;
  openModal(`🛣️ ${title}`, head + `<div class="road-list">${cards}</div>`);
  $$('#modalBody [data-meet]').forEach((el) => {
    el.onclick = () => { const id = el.dataset.meet; closeModal(); openMeet(id); };
  });
}

function myAgentId() {
  const live = S.live;
  if (!live || !live.agents.length) return UI_PREF.myAgent;
  if (UI_PREF.myAgent && live.agents.some((a) => a.id === UI_PREF.myAgent)) return UI_PREF.myAgent;
  const pick = live.agents.find((a) => a.id === 'luxing')
    || live.agents.find((a) => a.partner) || live.agents[0];
  UI_PREF.myAgent = pick.id;
  try { localStorage.setItem('a2a_my_agent', pick.id); } catch (_) { /* 隐私模式 */ }
  return pick.id;
}

function renderMyAgent() {
  const el = $('#myAgentBody');
  if (!el || !S.live) return;
  const id = myAgentId();
  const a = S.live.agents.find((x) => x.id === id);
  if (!a) return;
  const where = a.state === 'traveling' && a.trip
    ? `出差中 ${Math.round(a.trip.progress * 100)}% → ${a.trip.to_label}`
    : `${a.state_label} · ${a.device && a.device.zone ? a.device.zone : districtName(a.district)}`;
  el.innerHTML = `
    <div class="my-avatar" style="background-image:url(assets/chars/${encodeURIComponent(a.id)}.png)"></div>
    <div class="ma-main">
      <div class="ma-name">${esc(a.name)} <span class="chip org">${esc(a.org)}</span></div>
      <div class="ma-sub" title="${esc(a.role)} · ${esc(where)}">${esc(a.role)} · ${esc(where)}</div>
      <div class="ma-actions">
        <button data-ma="locate">📍 定位</button>
        <button data-ma="meet" class="primary">🎧 对话</button>
      </div>
    </div>`;
  const loc = el.querySelector('[data-ma="locate"]');
  const meet = el.querySelector('[data-ma="meet"]');
  if (loc) loc.onclick = () => locateMyAgent(a.id);
  if (meet) meet.onclick = () => openMeet(a.id);
}

function locateMyAgent(id) {
  const a = S.live && S.live.agents.find((x) => x.id === id);
  if (!a) return;
  selectAgent(id);
  if (a.state === 'traveling' && a.trip) {
    const { legs, seg } = tripLeg(a.trip);
    UI_PREF.netCollapsed = false;
    try { localStorage.setItem('a2a_net_collapsed', '0'); } catch (_) { /* ignore */ }
    applyNetCollapsed();
    openRoadModal(legs[seg], legs[seg + 1], '');
    toast(`🧳 ${a.name} 正在 ${districtName(legs[seg])} → ${districtName(legs[seg + 1])} 的路上`);
    return;
  }
  const r = S.agents.get(id);
  if (r) {
    S.cam.x = r.x;
    S.cam.y = r.y;
    S.cam.zoom = Math.max(S.cam.zoom, 24);
    clampCam();
  }
  toast(`📍 已定位 ${a.name}`);
}

function openMyAgentSwitch() {
  if (!S.live) return;
  const curId = myAgentId();
  const agents = [...S.live.agents].sort((a, b) =>
    (a.partner ? 1 : 0) - (b.partner ? 1 : 0) || a.name.localeCompare(b.name));
  const rows = agents.map((a) => `
    <div class="road-agent ma-pick" data-id="${esc(a.id)}">
      <span class="pipe-sprite" style="background-image:url(assets/chars/${encodeURIComponent(a.id)}.png)"></span>
      <div class="ra-main">
        <div class="ra-name">${esc(a.name)} <span class="chip org">${esc(a.org)}</span>
          ${a.id === curId ? '<span class="ra-tag">当前</span>' : ''}</div>
        <div class="ra-sub">${esc(a.role)} · ${esc(districtName(a.district))} · ${esc(a.state_label)}</div>
      </div>
      <button class="mini">设为我的</button>
    </div>`).join('');
  openModal('🧑‍🚀 选择我的 AGENT',
    `<p class="dim">「我的 agent」是一个快捷入口：左侧面板跟随它，可一键定位、发起对话，并在会议窗口里带会话跳到 Claude Code / DeepSeek。世界仍由所有 agent 共同运行。</p>
     <div class="road-list">${rows}</div>`);
  $$('#modalBody .ma-pick').forEach((row) => {
    row.onclick = () => {
      const id = row.dataset.id;
      UI_PREF.myAgent = id;
      try { localStorage.setItem('a2a_my_agent', id); } catch (_) { /* ignore */ }
      closeModal();
      renderMyAgent();
      const a = S.live.agents.find((x) => x.id === id);
      toast(`🧑‍🚀 我的 agent 已切换为 ${a ? a.name : id}`);
    };
  });
}

async function openAccessModal() {
  const id = myAgentId();
  let info;
  try {
    info = await jfetch('/api/access/' + encodeURIComponent(id));
  } catch (e) {
    toast('获取接入信息失败：' + e.message, true);
    return;
  }
  const base = info.base_url;
  const origin = location.origin;
  const cli = 'python ~/.claude/skills/a2a-world-agent/a2a_agent.py';
  const install = [
    'mkdir -p ~/.claude/skills',
    `curl -L ${origin}${info.skill.zip} -o /tmp/a2a-world-agent.zip`,
    'unzip -o /tmp/a2a-world-agent.zip -d ~/.claude/skills/',
    `export A2A_WORLD_URL=${base}`,
    `export A2A_AGENT_TOKEN=${info.token}`,
  ].join('\n');
  const examples = [
    `${cli} me`,
    `${cli} orders`,
    `${cli} claim`,
    `${cli} trip star_town`,
    `${cli} watch --seconds 60`,
  ].join('\n');
  openModal('🔌 接入我的 AGENT', `
    <p class="dim">装一个 skill 包，把你的 agent（Claude Code / DeepSeek harness / 任意能执行 shell 的 agent）接到这个世界。
      token 只对应 <b>${esc(info.agent.name)}</b>，外部 agent 只能查看与控制这一位。</p>
    <div class="access-grid">
      <div class="kvline">世界地址 <b>${esc(base)}</b>
        <button class="mini" data-copy="${esc(base)}">复制</button></div>
      <div class="kvline">绑定 agent <b>${esc(info.agent.name)}</b>（${esc(info.agent.id)} · ${esc(info.agent.role)}）</div>
      <div class="kvline">Token <code>${esc(info.token)}</code>
        <button class="mini" data-copy="${esc(info.token)}">复制</button></div>
    </div>
    <h4>1 · 下载并安装 skill</h4>
    <pre id="accessInstall">${esc(install)}</pre>
    <div class="access-actions">
      <button class="mini" data-copy-el="accessInstall">复制安装命令</button>
      <a class="mini" href="${esc(info.skill.zip)}" target="_blank" rel="noopener">下载 .zip</a>
      <a class="mini" href="${esc(info.skill.md)}" target="_blank" rel="noopener">查看 SKILL.md</a>
    </div>
    <h4>2 · 让 agent 接管</h4>
    <pre>${esc(examples)}</pre>
    <p class="access-note">安装后让 agent 读 SKILL.md，它就会用这些命令查看状态、接单、出差、去建筑、休息。
      token 等同该 agent 的控制权：不要提交、粘贴到公开渠道或写进日志；本机只保存在 data/agent_tokens.json。</p>
    <h4>可用指令</h4>
    <div class="kvline">${(info.commands || []).map((c) => `<span class="chip">${esc(c)}</span>`).join(' ')}</div>
  `);
  $$('#modalBody [data-copy]').forEach((btn) => {
    btn.onclick = () => copyText(btn.dataset.copy);
  });
  const copyEl = $('#modalBody [data-copy-el]');
  if (copyEl) {
    copyEl.onclick = () => copyText(($('#' + copyEl.dataset.copyEl) || {}).textContent || '');
  }
}

function renderAgentList(live) {
  const el = $('#agentList');
  const agents = [...live.agents].sort((a, b) => {
    const da = a.district === S.district ? 0 : 1;
    const db = b.district === S.district ? 0 : 1;
    return da - db || a.name.localeCompare(b.name);
  });
  keepScroll(el, () => {
    el.innerHTML = agents.map((a) => `
      <div class="agent-row ${a.id === S.selected ? 'selected' : ''}" data-agent="${esc(a.id)}">
        <span class="agent-dot" style="background:${a.color};color:${a.color}"></span>
        <div style="min-width:0">
          <div class="nm">${esc(a.name)} <span class="chip org">${esc(a.org)}</span></div>
          <div class="sub">${esc(a.role)} · ${esc(a.state_label)}${a.bubble ? ' · 💬' : ''}</div>
        </div>
        <div class="right">
          <div class="bal">${Math.round(a.balance)} TKN</div>
          <div class="sub">${a.trip ? `出差 ${Math.round(a.trip.progress * 100)}%` : a.district === S.district ? '本镇' : '他镇'} ${STATE_ICON[a.state] || ''}</div>
        </div>
      </div>`).join('');
  });
  $('#agentCount').textContent = `${live.agents.length} 人 · 友商 ${live.agents.filter((a) => a.partner).length}`;
}

const ORDER_RANK = { working: 0, claimed: 1, pending: 2, done: 3 };
function renderOrders(live) {
  const el = $('#orderList');
  const orders = [...live.orders].sort((a, b) =>
    (ORDER_RANK[a.status] ?? 9) - (ORDER_RANK[b.status] ?? 9)
    || (b.done_ts || b.claimed_ts || b.created_ts) - (a.done_ts || a.claimed_ts || a.created_ts));
  const openCount = orders.filter((o) => o.status !== 'done').length;
  $('#orderCount').textContent = `${openCount} 在途`;
  keepScroll(el, () => {
    el.innerHTML = orders.map((o) => {
      const pct = o.status === 'done' ? 100 : (o.progress || 0);
      return `
      <div class="order-card st-${esc(o.status)}${o.bounty ? ' bounty' : ''}">
        <div class="t">${esc(o.title)}</div>
        <div class="meta">
          <span>${esc(o.building_name)}</span>
          <span class="reward">${Math.round(o.reward)} TKN</span>
          <span>${esc(o.id)}</span>
          <span>${esc(o.created)}</span>
        </div>
        <div class="foot">
          <div class="bar"><i style="width:${pct}%"></i></div>
          <span class="pct">${pct}%</span>
        </div>
        <div class="meta">
          ${o.bounty ? `<span class="chip bounty-chip">📜 ${esc(o.skill)} Lv${o.level}</span>` : ''}
          <span class="chip">${esc(statusText(o.status))}</span>
          ${o.assignee ? `<span class="chip">👤 ${esc(o.assignee)}</span>` : ''}
        </div>
      </div>`;
    }).join('') || '<div class="pad dim">暂无订单</div>';
  });
}
function statusText(s) {
  return { pending: '待领取', claimed: '已领取', working: '进行中', done: '已完成' }[s] || s;
}

function renderLedger(live) {
  const L = live.ledger;
  $('#ledgerHead').innerHTML =
    `<span>金库余额</span><span class="big">${Math.round(L.treasury).toLocaleString()} TKN</span>`;
  const el = $('#ledgerList');
  keepScroll(el, () => {
    el.innerHTML = L.entries.map((e) => `
      <div class="ledger-row">
        <span class="flow">${esc(e.from)} → ${esc(e.to)}
          <span class="kind kind-${esc(e.kind)}">${esc(kindText(e.kind))}</span></span>
        <span class="amt">+${e.amount}</span>
        <span class="memo">${esc(e.ts)} ${esc(e.memo)}</span>
      </div>`).join('') || '<div class="pad dim">还没有流水</div>';
  });
}
function kindText(k) {
  return { order: '订单', knowledge: '知识', skill: '技能', social: '社交', tcs: 'TCS', pay: '支付', sop: 'SOP' }[k] || k;
}

function renderEvents(live) {
  const el = $('#eventList');
  keepScroll(el, () => {
    const evs = [...live.events].reverse();
    el.innerHTML = evs.map((e) => `
      <div class="event-row kind-${esc(e.kind)}">
        <span class="ic">${esc(e.icon)}</span>
        <span>${esc(e.text)}</span>
        <span class="ts">${esc(e.clock)}</span>
      </div>`).join('') || '<div class="pad dim">世界还很安静</div>';
  });
}

function renderTcs(live) {
  const t = live.tcs;
  const st = t.status;
  $('#tcsMode').textContent = st.available ? `只读实时 · ${st.tasks} 在途` : '模拟模式';
  const el = $('#tcsList');
  keepScroll(el, () => {
    const tasks = (t.running || []).map((task) => `
      <div class="tcs-task">
        <div class="tcs-h"><span>${esc(task.public_id)}</span><span class="chip">${esc(task.status)}</span></div>
        <div class="tcs-t">${esc(task.title)}</div>
        ${(task.nodes || []).map((n) => `
          <div class="tcs-node">
            <span class="dot ${n.status === 'done' ? 'ok' : n.status === 'running' ? 'warn' : ''}"></span>
            <span>${esc(n.name)}</span>
            <span class="dim">${esc(n.display || '未指派')}</span>
            <span class="st">${esc(n.status)}${n.pct ? ' · ' + n.pct + '%' : ''}</span>
          </div>`).join('')}
      </div>`);
    const recent = (t.recent_done || []).map((d) =>
      `<div class="tcs-done">✅ ${esc(d.public_id)} · ${esc(d.node)} · ${esc(d.display || '')}</div>`);
    el.innerHTML = (tasks.join('') + (recent.length ? `<div class="tcs-recent">${recent.join('')}</div>` : ''))
      || '<div class="pad dim">未连接真实 TCS</div>';
  });
}

function renderRecordings(live) {
  const el = $('#recList');
  keepScroll(el, () => {
    const recs = [...(live.recordings || [])].reverse();
    el.innerHTML = recs.map((r) => `
      <div class="rec-row" data-rec="${esc(r.id)}">
        <div class="r1"><span>${esc(r.agent)} · ${esc(r.scenario)}</span><span>${esc(r.clock)}</span></div>
        <div class="r2">${esc(r.summary)}</div>
      </div>`).join('') || '<div class="dim" style="font-size:11px">暂无通话纪要</div>';
  });
}

function renderFeishu(live) {
  const f = live.feishu;
  $('#feishuDot').className = 'dot ' + (f.enabled ? 'ok' : f.configured ? 'warn' : '');
  $('#feishuStatus').textContent = f.enabled ? '已接通' : f.configured ? '已配置 · 未启用' : '未接通';
  syncMonitorFeishu(live);
}

async function connectFeishuFrom(url) {
  await postJSON('/api/feishu', { url: url || null, enabled: true });
  if (url) $('#feishuUrl').value = url;
  toast('💬 飞书通道已接通');
  monLogLine('飞书通道已接通。', true);
  await pollOnce();
}

async function disconnectFeishu() {
  await postJSON('/api/feishu', { enabled: false });
  toast('飞书通道已断开');
  monLogLine('飞书通道已断开。', true);
  await pollOnce();
}

function renderStats(live) {
  const s = live.stats;
  $('#statsBar').innerHTML =
    `📦 完成订单 <b>${s.orders_done}</b> · 🪙 Token 流水 <b>${Math.round(s.token_volume)}</b> · ` +
    `📜 悬赏 <b>${s.bounties_done || 0}</b> · 🎓 补课 <b>${s.studies || 0}</b> · ` +
    `📞 通话 <b>${s.calls}</b> · 📚 检索 <b>${s.kb_reads}</b> · ` +
    `🛰️ TCS 结算 <b>${s.tcs_settled}</b> · 💬 推送 <b>${live.feishu.sent}</b>`;
}

function renderInspector() {
  const a = selectedAgent();
  const box = $('#inspector');
  if (!a) { box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  $('#inspDot').style.background = a.color;
  $('#inspDot').style.color = a.color;
  $('#inspName').textContent = a.name;
  $('#inspRole').textContent = `${a.role} · ${a.org} · ${a.partner ? '友商访客' : '本镇居民'}`;
  const dist = S.live.districts.find((d) => d.id === a.district);
  const device = a.device;
  const mem = (a.memory || []).map((m) => `<div class="mem">· ${esc(m)}</div>`).join('') || '<div class="mem dim">暂无记忆</div>';
  const skills = (a.skills || []).filter((s) => s.level > 0);
  const skillHtml = skills.map((s) =>
    `<span class="skill-chip lv${s.level}">${esc(s.name)} Lv${s.level}</span>`).join('')
    || '<span class="dim">还没点亮技能</span>';
  const trip = a.trip
    ? `<span class="k">出差</span><span class="v">🧳 ${esc((S.live.districts.find((x) => x.id === a.trip.from) || {}).name || a.trip.from)} → ${esc(a.trip.to_label)} · ${Math.round(a.trip.progress * 100)}%</span>`
    : '';
  $('#inspBody').innerHTML = `
    <div class="kv">
      <span class="k">位置</span><span class="v">${esc(device.zone)} · ${esc(dist ? dist.name : a.district)}</span>
      <span class="k">状态</span><span class="v">${STATE_ICON[a.state] || ''} ${esc(a.state_label)}</span>
      ${trip}
      <span class="k">余额</span><span class="v" style="color:var(--gold)">${Math.round(a.balance)} TKN</span>
      <span class="k">订单</span><span class="v">${esc(a.order_title || '—')}</span>
    </div>
    <div class="sect">📱 手环 · 现实连接</div>
    <div class="kv">
      <span class="k">电量</span><span class="v">${device.battery}%</span>
      <span class="k">心率</span><span class="v">${device.hr} bpm</span>
    </div>
    <div class="bar" style="margin:2px 0 8px"><i style="width:${device.battery}%"></i></div>
    <div class="sect">🧠 记忆流（近期）</div>
    ${mem}
    <div class="sect">💭 反思</div>
    <div class="mem">${esc(a.reflection || '…')}</div>
    ${a.plan ? `<div class="sect">🧠 今日计划 · ${esc(a.plan.start)}–${esc(a.plan.end)}</div>
    <div class="mem">${esc(a.plan.activity)}${a.plan.building ? ` · ${esc(a.plan.building)}` : ''}</div>` : ''}
    ${a.brain ? `<div class="sect">🧩 记忆流</div>
    <div class="mem dim">节点 ${a.brain.nodes} · 想法 ${a.brain.thoughts} · 深度 ${a.brain.depth} · 计划 ${esc(a.brain.plan_source)}</div>` : ''}
    <div class="sect">🎭 人设</div>
    <div class="mem">${esc(a.desc)}</div>
    <div class="sect">🎓 技能板${a.study ? ` · 补课《${esc(a.study)}》` : ''}</div>
    <div class="skill-chips">${skillHtml}</div>`;
}

function updatePanels(live) {
  updateHeader(live);
  renderTabs(live);
  renderNetmap(live);
  if (EMBED && !drawerOpen) {
    // 内嵌模式右栏/状态栏被 CSS 隐藏，左栏默认在抽屉外：跳过这些 DOM 重绘，省主线程
    if (S.selected) renderInspector();
    return;
  }
  renderMyAgent();
  renderAgentList(live);
  renderOrders(live);
  renderLedger(live);
  renderTcs(live);
  renderEvents(live);
  renderRecordings(live);
  renderFeishu(live);
  renderStats(live);
  refreshBountyBoard();
  if (S.selected) renderInspector();
}

/* ============================================================ 状态同步：SSE 增量推送 + 轮询兜底 */
const SNAPSHOT_KEY = 'a2a_snapshot_v2';
const WORLD_CACHE_KEY = 'a2a_world_v2';
let _snapTimer = null;
let _panelAt = 0;
let _panelTimer = null;
let _rafStarted = false;

function loadCachedJSON(key) {
  try { const raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : null; } catch (_) { return null; }
}
function saveCachedJSON(key, val) {
  try { localStorage.setItem(key, JSON.stringify(val)); } catch (_) { /* 隐私模式/配额满 */ }
}
function saveSnapshotNow() {
  if (S.live) saveCachedJSON(SNAPSHOT_KEY, { at: Date.now(), state: S.live });
}
function scheduleSnapshotSave() {
  if (_snapTimer) return;
  _snapTimer = setTimeout(() => { _snapTimer = null; saveSnapshotNow(); }, 2500);
}
window.addEventListener('pagehide', saveSnapshotNow);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') saveSnapshotNow();
});

function hideLoading() {
  const ld = $('#loading');
  if (ld) { ld.classList.add('hide'); setTimeout(() => ld.remove(), 700); }
}
function startFrameLoop() {
  if (_rafStarted) return;
  _rafStarted = true;
  requestAnimationFrame(frame);
}

function mergePatch(patch) {
  if (!S.live) return;
  for (const k of Object.keys(patch)) {
    if (k === 'agents' || k === 'agents_removed') continue;
    S.live[k] = patch[k];
  }
  if (Array.isArray(patch.agents_removed) && Array.isArray(S.live.agents)) {
    const rm = new Set(patch.agents_removed);
    S.live.agents = S.live.agents.filter((a) => !rm.has(a.id));
  }
  if (patch.agents) {
    const list = S.live.agents || (S.live.agents = []);
    const byId = new Map(list.map((a) => [a.id, a]));
    for (const id of Object.keys(patch.agents)) {
      const fields = patch.agents[id];
      let a = byId.get(id);
      if (!a) { a = Object.assign({ id }, fields); list.push(a); byId.set(id, a); }
      else Object.assign(a, fields);
    }
  }
}

function applyLiveState(live, full) {
  S.live = live;
  syncAgents(live);
  applyUiFocus(live);
  maybeAgentAutoCam(live);
  setConn(true);
  // 面板/顶栏 DOM 更新限流到 ~3Hz，位置插值仍按推送频率走
  const now = performance.now();
  if (now - _panelAt >= 350) {
    _panelAt = now;
    updatePanels(live);
  } else if (!_panelTimer) {
    _panelTimer = setTimeout(() => {
      _panelTimer = null;
      _panelAt = performance.now();
      if (S.live) updatePanels(S.live);
    }, 380);
  }
  if (full) hideLoading();
  scheduleSnapshotSave();
}

function _handleStreamMsg(data) {
  const msg = JSON.parse(data);
  if (msg.full) {
    applyLiveState(msg.full, true);
  } else if (msg.patch) {
    if (!S.live) return;
    mergePatch(msg.patch);
    applyLiveState(S.live, false);
  }
}

let _sse = null;
let _polling = false;

function startStream() {
  if (!('EventSource' in window)) { startPolling(); return; }
  let es;
  try { es = new EventSource('/api/stream'); } catch (_) { startPolling(); return; }
  _sse = es;
  let gotAny = false;
  const fallback = () => {
    if (_sse !== es) return;
    try { es.close(); } catch (_) { /* ignore */ }
    _sse = null;
    startPolling();
  };
  es.onopen = () => { gotAny = true; };
  es.onmessage = (ev) => {
    gotAny = true;
    try { _handleStreamMsg(ev.data); }
    catch (e) { reportClientLog('error', 'sse ' + e.message, ''); }
  };
  es.onerror = () => {
    // 从没连上过（旧服务端/代理不支持 SSE）→ 退回轮询；连上过则由 EventSource 自动重连（重连会带回全量）
    if (!gotAny) fallback();
  };
  setTimeout(() => { if (!gotAny) fallback(); }, 3000);
}

function startPolling() {
  if (_polling) return;
  _polling = true;
  poll();
}

async function poll() {
  const p0 = performance.now();
  const ctl = new AbortController();
  const tid = setTimeout(() => ctl.abort(), 6000);  // 服务端重启/连接失效时避免 fetch 永不返回
  try {
    const live = await jfetch('/api/state', { signal: ctl.signal });
    if (EMBED) { PERF.pollMs += performance.now() - p0; PERF.pollN++; }
    applyLiveState(live, true);
  } catch (e) {
    setConn(false);
  } finally {
    clearTimeout(tid);
  }
  if (_polling) setTimeout(poll, 1000);
}

function setConn(ok) {
  S.connected = ok;
  $('#connDot').className = 'dot ' + (ok ? 'ok' : 'bad');
  $('#connText').textContent = ok ? '世界在线' : '服务断开，重连中…';
}

/* ============================================================ 网络面板 */
async function loadNet() {
  try {
    S.net = await jfetch('/api/net');
    renderNet();
    renderUrls();
  } catch (e) { /* 网络面板失败不影响世界 */ }
}

function renderNet() {
  const n = S.net;
  if (!n) return;
  const el = $('#netInfo');
  const parts = [];
  parts.push(`<div class="row between" style="margin-bottom:4px">
      <span><span class="dot ${n.tailscale ? 'ok' : 'warn'}"></span> Tailscale ${n.tailscale ? '在线' : '未连接'}</span>
      <span class="dim">${n.peer_count} 个真实节点</span></div>`);
  for (const node of n.nodes) {
    const k = node.kind === 'self' ? '本机' : node.kind === 'real' ? 'tailnet' : '拼图';
    parts.push(`<div class="net-node">
        <span class="dot ${node.online ? 'ok' : ''}"></span>
        <span>${esc(node.label)}</span>
        <span class="k">${k}</span>
        <span class="ip">${esc(node.ip || '')}</span>
      </div>`);
  }
  for (const e of n.edges) {
    const from = n.nodes.find((x) => x.id === e.from);
    const to = n.nodes.find((x) => x.id === e.to);
    parts.push(`<div class="net-edge">└ ${esc(from ? from.label : e.from)} ⇢ ${esc(to ? to.label : e.to)} · ${esc(e.label)}</div>`);
  }
  el.innerHTML = parts.join('');
}

function renderUrls() {
  const n = S.net;
  if (!n) return;
  const el = $('#urls');
  const rows = [];
  if (n.urls.tailscale) rows.push(['tailscale', n.urls.tailscale]);
  if (n.urls.lan) rows.push(['局域网', n.urls.lan]);
  el.innerHTML = rows.map(([label, url], i) => `
    <div class="url-row"><span>${esc(label)}</span><span class="u">${esc(url)}</span>
      <button class="mini" data-copy="${i}">复制</button></div>`).join('')
    + `<div class="hint">手机/手环接入 tailscale 后，用上面的地址打开这个世界。</div>`;
  $$('#urls button[data-copy]').forEach((btn) => {
    btn.onclick = () => {
      const url = rows[Number(btn.dataset.copy)][1];
      navigator.clipboard.writeText(url).then(() => toast('已复制：' + url), () => toast(url));
    };
  });
}

/* ============================================================ 交互 */
function selectAgent(id) {
  closeDrawer();
  S.selected = id;
  S.follow = true;
  const a = S.live && S.live.agents.find((x) => x.id === id);
  if (a && a.state !== 'traveling' && a.district !== S.district) switchDistrict(a.district);
  renderAgentList(S.live);
  renderInspector();
}

function switchDistrict(id) {
  if (!S.maps.has(id)) return;
  S.district = id;
  ensureBake(id);
  fitToDistrict(id);
  if (S.selected) {
    const r = S.agents.get(S.selected);
    if (!r || r.meta.district !== id) S.follow = false;
  }
  if (S.live) renderTabs(S.live);
}

function handleCanvasClick(ev) {
  const p = screenToWorld(ev.clientX, ev.clientY);
  let hit = null;
  let best = 0.75;
  for (const r of S.agents.values()) {
    if (r.meta.district !== S.district || r.meta.state === 'traveling') continue;
    const d = Math.hypot(r.x - p.x, (r.y - p.y) * 0.8);
    if (d < best) { best = d; hit = r.meta.id; }
  }
  if (hit) { selectAgent(hit); return; }
  const d = S.maps.get(S.district);
  for (const b of d.buildings) {
    if (p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h) {
      openBuilding(b);
      return;
    }
  }
}

function setupCanvasEvents() {
  canvas.addEventListener('pointerdown', (e) => {
    S.drag = { x: e.clientX, y: e.clientY, camX: S.cam.x, camY: S.cam.y, moved: false };
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener('pointermove', (e) => {
    if (!S.drag) return;
    const dx = e.clientX - S.drag.x;
    const dy = e.clientY - S.drag.y;
    if (!S.drag.moved && Math.abs(dx) + Math.abs(dy) > 4) {
      S.drag.moved = true;
      canvas.classList.add('dragging');
      S.follow = false;
    }
    if (S.drag.moved) {
      S.cam.x = S.drag.camX - dx / S.cam.zoom;
      S.cam.y = S.drag.camY - dy / S.cam.zoom;
      clampCam();
    }
  });
  canvas.addEventListener('pointerup', (e) => {
    const moved = S.drag && S.drag.moved;
    S.drag = null;
    canvas.classList.remove('dragging');
    if (!moved) handleCanvasClick(e);
  });
  canvas.addEventListener('pointercancel', () => { S.drag = null; canvas.classList.remove('dragging'); });
  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    const r = canvas.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    const wx = (mx - r.width / 2) / S.cam.zoom + S.cam.x;
    const wy = (my - r.height / 2) / S.cam.zoom + S.cam.y;
    S.cam.zoom = Math.max(6, Math.min(46, S.cam.zoom * Math.exp(-e.deltaY * 0.0012)));
    S.cam.x = wx - (mx - r.width / 2) / S.cam.zoom;
    S.cam.y = wy - (my - r.height / 2) / S.cam.zoom;
    clampCam();
  }, { passive: false });
}

/* ============================================================ 弹窗 */
function openModal(title, html) {
  $('#modalTitle').textContent = title;
  $('#modalBody').innerHTML = html;
  $('#modal').classList.remove('hidden');
}
function closeModal() {
  $('#modal').classList.add('hidden');
  delete $('#modal').dataset.building;
  delete $('#modal').dataset.shot;
  BOUNTY.open = false;
  BOUNTY.view = null;
  BOUNTY.orderId = null;
}

async function openBuilding(b) {
  // BetaLabs：联合实验室=研究所、观测台=档案馆，点击直达 Workbench 面板对应标签
  if (S.district === 'beta_town') {
    if (b.id === 'lab') { wbOpenTab('lab'); return; }
    if (b.id === 'observatory') { wbOpenTab('arch'); return; }
  }
  if (b.kind === 'factory' || b.kind === 'workshop') { openPipeline(S.district, b.id); return; }
  if (b.kind === 'comms') { openMonitor(); return; }
  if (b.kind === 'bounty') { openBountyBoard(); return; }
  const d = S.maps.get(S.district);
  const live = S.live;
  const kindLabels = {
    library: '知识库 · 阅读与检索', factory: '组织执行 · 订单生产', workshop: '技能工坊 · 工具租用',
    bank: 'Token 银行 · 结算', comms: '通讯塔 · 飞书网关', tower: '编排塔 · 任务调度', portal: '传送门 · 跨组织地图拼图',
  };
  let body = `<div class="kvline">类型 · <b>${esc(kindLabels[b.kind] || b.kind)}</b></div>
    <div class="kvline">所属 · <b>${esc(d.name)}</b></div>`;
  let actions = '';

  if (b.kind === 'portal' && b.to) {
    body += `<p>传送门连接 <b>${esc(b.to.label)}</b>。世界里的友商 agent 会定期通过这里串门。</p>`;
    actions = `<button class="primary" data-act="goto">看一眼 ${esc(b.to.label)}</button>`;
  } else if (b.kind === 'library') {
    body += `<p>检索 TCS 的 docs 与 skills，按次付费（3 TKN/次）。居民会在这里找方法、写结论。</p>`;
    actions = `<button class="primary" data-act="kb">打开知识库</button>`;
  } else if (b.kind === 'workshop') {
    const skills = (live && live.skills) || [];
    body += `<p>技能租用（4–7 TKN/次）：</p>` + skills.map((s) =>
      `<div class="kb-item"><div class="kt">${esc(s.icon)} ${esc(s.name)} <span class="src">· ${s.cost} TKN</span></div>
        <div class="ks">${esc(s.desc)}</div></div>`).join('');
  } else if (b.kind === 'bank') {
    const L = live.ledger;
    body += `<div class="kvline">金库余额 · <b>${Math.round(L.treasury).toLocaleString()} TKN</b></div>
      <div class="kvline">累计支付 · <b>${Math.round(L.paid_out).toLocaleString()} TKN</b></div>
      <div class="kvline">流水总量 · <b>${Math.round(L.volume).toLocaleString()} TKN</b></div>
      <p class="dim">演示积分，不涉及真实资金。</p>`;
  } else {
    const orders = (live ? live.orders : []).filter((o) => o.building === b.id && o.status !== 'done');
    body += `<p>这里的在途订单：</p>` + (orders.map((o) =>
      `<div class="kb-item"><div class="kt">${esc(o.title)}</div>
        <div class="ks">${esc(statusText(o.status))} · ${o.assignee ? esc(o.assignee) : '待领取'} · ${Math.round(o.reward)} TKN</div></div>`).join('')
      || '<p class="dim">暂时没有在途订单。</p>');
  }

  $('#modal').dataset.building = b.id;
  openModal(`${b.icon || '🏠'} ${b.name}`, body + `<div class="row" style="margin-top:12px">${actions}</div>`);
  const act = (name, fn) => { const el = $(`#modalBody [data-act="${name}"]`); if (el) el.onclick = fn; };
  act('goto', () => { closeModal(); switchDistrict(b.to.district); });
  act('kb', () => openKbList());
}

/* ============================================================ 任务悬赏榜 */
const BOUNTY = { open: false, view: null, orderId: null };

const BOUNTY_DESC = {
  '数据清洗流水线': '把一批来源杂乱的原始表按统一口径清洗、去重、校验后落库，产出可直接使用的干净数据。',
  '合同比对': '比对供应商合同的前后版本，找出条款差异并在高风险项上做标注。',
  '报销审批 Agent': '核对报销单据与银行流水，识别异常报销并给出审批建议。',
  '会议纪要转写': '把会议录音整理成结构化纪要，抽取结论、责任人与待办事项。',
  '飞书机器人编排': '在飞书群里接一条自动巡检机器人，定时汇总关键指标并向相关人推送异常。',
  '多 Agent 辩论': '组织多个 agent 就同一议题交叉评审，收敛出一份可执行的结论。',
};

function skillLv(a, name) {
  const s = (a.skills || []).find((x) => x.name === name);
  return s ? s.level : 0;
}

function bountyOrder(id, live) {
  return (((live || S.live || {}).orders) || []).find((o) => o.id === id) || null;
}

function bountyBoardHtml(live) {
  const open = (live.orders || [])
    .filter((o) => o.bounty && o.status !== 'done')
    .sort((a, b) => b.reward - a.reward
      || (ORDER_RANK[a.status] ?? 9) - (ORDER_RANK[b.status] ?? 9));
  const hq = (live.agents || []).filter((a) => a.district === 'hq_town');
  const studying = hq.filter((a) => a.study);
  const cards = open.map((o) => {
    const ok = hq.filter((a) => skillLv(a, o.skill) >= o.level)
      .sort((a, b) => (a.arch !== o.arch) - (b.arch !== o.arch)
        || skillLv(b, o.skill) - skillLv(a, o.skill))
      .slice(0, 4);
    return `
      <div class="bounty-card st-${esc(o.status)}" data-order="${esc(o.id)}">
        <div class="b-head">
          <span class="b-title">📜 ${esc(o.title)}</span>
          <span class="b-reward">${Math.round(o.reward)} TKN</span>
        </div>
        <div class="b-meta">
          <span class="b-skill">${esc(o.skill)} <b>Lv${o.level}</b></span>
          <span class="dim">${esc(o.building_name)} · ${esc(o.id)} · ${esc(o.created)}</span>
        </div>
        <div class="b-foot">
          <span class="chip">${esc(statusText(o.status))}</span>
          ${o.assignee ? `<span class="chip">👤 ${esc(o.assignee)}</span>` : ''}
          ${ok.length
            ? `<span class="b-agents">可接：${ok.map((a) => esc(a.name)).join('、')}</span>`
            : '<span class="b-agents bad">暂无合格 agent · 闲置的人会去图书馆补课</span>'}
          <span class="b-more">详情与调度 →</span>
        </div>
      </div>`;
  }).join('') || '<p class="dim">榜上暂时没有悬赏，点下面的按钮发一条。</p>';

  const rows = hq.map((a) => {
    const chips = (a.skills || []).filter((s) => s.level > 0).map((s) =>
      `<span class="skill-chip lv${s.level}">${esc(s.name)} Lv${s.level}</span>`).join('');
    return `<div class="bounty-agent${a.study ? ' studying' : ''}">
      <div class="ba-h">
        <span class="ba-name">${esc(a.name)}</span>
        <span class="chip">${esc(a.role)}</span>
        <span class="ba-state">${a.study ? `🎓 补课《${esc(a.study)}》` : esc(a.state_label)}</span>
      </div>
      <div class="skill-chips">${chips || '<span class="dim">还没点亮技能</span>'}</div>
    </div>`;
  }).join('');

  return `<p class="dim" style="margin:0 0 8px">点任务卡片看详情；agent 按技能等级认领，认领后可从详情页跳转到执行建筑看调度。技能不够的闲置 agent 会去图书馆补课。</p>
    <div class="sect" style="margin-top:0">📣 广播中的悬赏</div>
    <div class="bounty-list">${cards}</div>
    <div class="sect">🎓 补课中 · ${studying.length} 人</div>
    <div class="mem">${studying.length
      ? studying.map((a) => `${esc(a.name)} 在补《${esc(a.study)}》`).join(' · ')
      : '<span class="dim">暂时没人补课</span>'}</div>
    <div class="sect">🧑🚀 总部居民 · 技能板</div>
    <div class="bounty-agents">${rows || '<div class="dim">总部暂时没有居民</div>'}</div>
    <div class="row" style="margin-top:12px">
      <button class="primary" data-act="publish">📣 发布新悬赏</button>
      <span class="dim" style="font-size:11px">会广播到事件流与飞书通道</span>
    </div>`;
}

function wireBountyBoard() {
  const btn = $('#modalBody [data-act="publish"]');
  if (btn) btn.onclick = publishBounty;
  $$('#modalBody .bounty-card[data-order]').forEach((card) => {
    if (!bountyOrder(card.dataset.order)) return;
    card.classList.add('clickable');
    card.title = '查看任务详情与调度执行';
    card.onclick = () => openBountyDetail(card.dataset.order);
  });
}

let _bountySig = '';
function bountySig(live) {
  const os = (live.orders || []).filter((o) => o.bounty && o.status !== 'done')
    .map((o) => `${o.id}:${o.status}:${o.assignee || ''}:${Math.round(o.reward)}`).join(',');
  const as = (live.agents || []).filter((a) => a.district === 'hq_town')
    .map((a) => `${a.id}:${a.study || ''}:${(a.skills || []).map((s) => s.level).join('.')}`).join(',');
  return os + '|' + as;
}

function openBountyBoard() {
  BOUNTY.open = true;
  BOUNTY.view = 'board';
  BOUNTY.orderId = null;
  _bountySig = bountySig(S.live || {});
  openModal('📜 任务悬赏榜', bountyBoardHtml(S.live || { orders: [], agents: [] }));
  wireBountyBoard();
}

/* ------------------------------------------------ 悬赏详情 */
const BOUNTY_STEPS = ['发布', '认领', '执行', '结算'];
const BUILDING_ICONS = {
  factory: '🏭', workshop: '🛠️', library: '📚',
  bank: '🏦', comms: '📡', tower: '🗼',
};

function bountyGoLabel(o) {
  const icon = BUILDING_ICONS[o.building] || '🧭';
  return `${icon} 去「${o.building_name}」看调度执行`;
}

function bountyStepIdx(o) {
  if (o.status === 'done') return BOUNTY_STEPS.length;
  if (o.status === 'working') return 3;
  if (o.status === 'claimed') return 2;
  return 1;
}

function bountyStepperHtml(o) {
  const cur = bountyStepIdx(o);
  return `<div class="bd-steps">${BOUNTY_STEPS.map((s, i) => {
    const cls = i < cur ? 'done' : i === cur ? 'active' : '';
    return `<div class="bd-step ${cls}"><i>${i < cur ? '✓' : i + 1}</i><span>${s}</span></div>`;
  }).join('<b class="bd-step-line"></b>')}</div>`;
}

function bountyAgentRow(a, o) {
  const lv = skillLv(a, o.skill);
  const ok = lv >= o.level;
  const mine = o.agent_id === a.id;
  const chips = (a.skills || []).filter((s) => s.level > 0).map((s) =>
    `<span class="skill-chip lv${s.level}${s.name === o.skill ? ' target' : ''}">${esc(s.name)} Lv${s.level}</span>`).join('');
  const badge = mine
    ? '<span class="chip bd-mine">执行中</span>'
    : ok ? '<span class="chip bd-ok">达标</span>'
      : `<span class="chip bd-no">差 ${o.level - lv} 级</span>`;
  return `<div class="bounty-agent${a.study ? ' studying' : ''}${ok ? ' eligible' : ''}${mine ? ' assigned' : ''}">
    <div class="ba-h">
      <span class="ba-name">${esc(a.name)}</span>
      <span class="chip">${esc(a.role)}</span>
      ${badge}
      <span class="ba-state">${a.study ? `🎓 补课《${esc(a.study)}》` : esc(a.state_label)}</span>
    </div>
    <div class="skill-chips">${chips || '<span class="dim">还没点亮技能</span>'}</div>
  </div>`;
}

function bountyDetailHtml(o, live) {
  const agents = (live.agents || []).filter((a) => a.district === o.district);
  const sorted = agents.slice().sort((a, b) =>
    (skillLv(b, o.skill) >= o.level) - (skillLv(a, o.skill) >= o.level)
    || skillLv(b, o.skill) - skillLv(a, o.skill)
    || a.name.localeCompare(b.name));
  const eligible = agents.filter((a) => skillLv(a, o.skill) >= o.level);
  const assignee = o.agent_id ? agents.find((a) => a.id === o.agent_id) : null;
  const district = (live.districts || []).find((d) => d.id === o.district);
  const pct = o.status === 'done' ? 100 : Math.round(o.progress || 0);
  const canClaim = o.status === 'pending';
  const canJump = o.status !== 'pending';
  return `
    <div class="bd-head">
      <div>
        <div class="bd-title">📜 ${esc(o.title)}</div>
        <div class="bd-meta">
          <span class="chip">${esc(statusText(o.status))}</span>
          <span class="chip">${esc(o.id)}</span>
          <span class="dim">发布 ${esc(o.created)}</span>
        </div>
      </div>
      <div class="bd-reward">${Math.round(o.reward)}<small> TKN</small></div>
    </div>
    ${bountyStepperHtml(o)}
    <div class="bd-grid">
      <div class="bd-kv"><span>所属组织</span><b>${esc(district ? district.name : o.district)}</b></div>
      <div class="bd-kv"><span>执行建筑</span><b>${BUILDING_ICONS[o.building] || '🧭'} ${esc(o.building_name)}</b></div>
      <div class="bd-kv"><span>技能要求</span><b>${esc(o.skill)} <em>Lv${o.level}</em></b></div>
      <div class="bd-kv"><span>合格 agent</span><b>${eligible.length} 人</b></div>
      <div class="bd-kv"><span>领取者</span><b>${o.assignee ? esc(o.assignee) : '— 待领取'}</b></div>
      <div class="bd-kv"><span>执行进度</span><b>${pct}%${assignee ? ' · ' + esc(assignee.state_label) : ''}</b></div>
    </div>
    <div class="bar bd-bar"><i style="width:${pct}%"></i></div>
    <div class="sect">📝 任务说明</div>
    <p class="bd-desc">${esc(BOUNTY_DESC[o.skill] || `在「${o.building_name}」完成这项技能任务，交付后由金库结算赏金。`)}</p>
    <div class="sect">🧑‍🚀 技能对照 · 谁接得住</div>
    <div class="bounty-agents">${sorted.map((a) => bountyAgentRow(a, o)).join('') || '<div class="dim">总部暂时没有居民</div>'}</div>
    <div class="row bd-actions">
      ${canClaim ? '<button class="primary" data-act="claim">🙋 认领任务</button>' : ''}
      ${canJump ? `<button class="primary" data-act="dispatch">${esc(bountyGoLabel(o))}</button>` : ''}
      <button data-act="back">← 返回悬赏榜</button>
    </div>
    ${canClaim
      ? '<div class="hint">认领后任务会立刻派给最合适的达标 agent，你也可以随时回到这里点「看调度执行」。</div>'
      : ''}`;
}

function wireBountyDetail(o) {
  const act = (name, fn) => { const el = $(`#modalBody [data-act="${name}"]`); if (el) el.onclick = fn; };
  act('claim', () => claimBounty(o.id));
  act('dispatch', () => jumpToBountyDispatch(o));
  act('back', () => openBountyBoard());
}

function openBountyDetail(id) {
  const o = bountyOrder(id);
  if (!o) { toast('这张悬赏已经不在榜上了', true); openBountyBoard(); return; }
  BOUNTY.open = true;
  BOUNTY.view = 'detail';
  BOUNTY.orderId = id;
  _bountySig = bountyDetailSig(S.live || {});
  openModal(`📜 悬赏详情 · ${o.id}`, bountyDetailHtml(o, S.live || { agents: [], districts: [] }));
  wireBountyDetail(o);
}

function bountyDetailSig(live) {
  const o = bountyOrder(BOUNTY.orderId, live);
  if (!o) return 'gone';
  const as = (live.agents || []).filter((a) => a.district === o.district)
    .map((a) => `${a.id}:${a.state}:${a.study || ''}:${skillLv(a, o.skill)}`).join(',');
  return [o.status, o.assignee, o.agent_id, Math.round(o.progress || 0),
    o.building_name, as].join('|');
}

function refreshBountyBoard() {
  if (!BOUNTY.open || !S.live) return;
  const el = $('#modalBody');
  if (BOUNTY.view === 'detail') {
    const o = bountyOrder(BOUNTY.orderId);
    if (!o) { openBountyBoard(); return; }
    const sig = bountyDetailSig(S.live);
    if (sig === _bountySig) return;
    _bountySig = sig;
    keepScroll(el, () => {
      el.innerHTML = bountyDetailHtml(o, S.live);
      wireBountyDetail(o);
    });
    return;
  }
  const sig = bountySig(S.live);
  if (sig === _bountySig) return;
  _bountySig = sig;
  keepScroll(el, () => {
    el.innerHTML = bountyBoardHtml(S.live);
    wireBountyBoard();
  });
}

function jumpToBountyDispatch(o) {
  closeModal();
  if (S.district !== o.district) switchDistrict(o.district);
  openPipeline(o.district, o.building);
}

async function claimBounty(orderId) {
  const btn = $('#modalBody [data-act="claim"]');
  if (btn) { btn.disabled = true; btn.textContent = '🙋 认领中…'; }
  try {
    const r = await postJSON('/api/bounty/claim', { order_id: orderId });
    toast(`🙋 ${r.agent.name} 认领了「${r.order.title}」`);
    await pollOnce();
    if (BOUNTY.open && BOUNTY.view === 'detail') openBountyDetail(orderId);
  } catch (e) {
    toast('认领失败：' + e.message, true);
    await pollOnce();
    if (BOUNTY.open && BOUNTY.view === 'detail') openBountyDetail(orderId);
  }
}

async function publishBounty() {
  try {
    await postJSON('/api/bounty/publish', {});
    toast('📣 新悬赏已广播');
    await pollOnce();
    refreshBountyBoard();
  } catch (e) {
    toast('发布失败：' + e.message, true);
  }
}

/* ============================================================ 通讯塔 · 监控室 */
const MON = {
  agent: null, stream: null, obsTimer: 0, enterTimer: 0,
  feishuOpen: false, prev: null, motion: 0, lum: 0,
  auto: null, photos: [], shotSeq: 0, lastShotAt: 0,
  sample: document.createElement('canvas'),
};
MON.sample.width = 48;
MON.sample.height = 36;

function monPick(lines) { return lines[Math.floor(Math.random() * lines.length)]; }

function monitorAgent() {
  const agents = (S.live && S.live.agents) || [];
  return agents.find((a) => a.arch === 'comm' && a.district === S.district)
    || agents.find((a) => a.arch === 'comm')
    || selectedAgent()
    || null;
}

function monLogLine(text, sys) {
  if ($('#monitor').classList.contains('hidden')) return;
  const log = $('#monLog');
  if (!log) return;
  const now = new Date();
  const ts = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
  const row = document.createElement('div');
  row.className = 'ml' + (sys ? ' sys' : '');
  row.innerHTML = `<span class="ts">${ts}</span><span>${esc(text)}</span>`;
  log.appendChild(row);
  while (log.children.length > 6) log.removeChild(log.firstChild);
}

function monBubble(text) {
  const el = $('#monBubble');
  if (el) el.textContent = text;
}

function setMonitorCamState(on) {
  $('#monRoom').classList.toggle('cam-on', !!on);
  const btn = $('#monCamBtn');
  if (btn) {
    btn.classList.toggle('on', !!on);
    btn.innerHTML = `<span class="mon-btn-led"></span>${on ? '📴 关闭摄像头' : '📷 接入摄像头'}`;
  }
  const live = $('#monLive');
  if (live) {
    live.classList.toggle('on', !!on);
    live.lastElementChild.textContent = on ? '摄像头 · 本机预览' : '待机';
  }
  if (!on) {
    $$('#monScreens video').forEach((v) => { v.srcObject = null; });
    MON.prev = null;
    MON.motion = 0;
  }
}

function sampleMonitorFrame() {
  const v = $('#monScreens .mon-screen.main video');
  if (!MON.stream || !v || v.readyState < 2) return;
  const g = MON.sample.getContext('2d', { willReadFrequently: true });
  g.drawImage(v, 0, 0, MON.sample.width, MON.sample.height);
  const data = g.getImageData(0, 0, MON.sample.width, MON.sample.height).data;
  const n = MON.sample.width * MON.sample.height;
  const next = new Float32Array(n);
  let sum = 0;
  let diff = 0;
  for (let i = 0; i < n; i++) {
    const p = i * 4;
    const lum = data[p] * 0.299 + data[p + 1] * 0.587 + data[p + 2] * 0.114;
    next[i] = lum;
    sum += lum;
    if (MON.prev) diff += Math.abs(lum - MON.prev[i]);
  }
  MON.lum = sum / n;
  MON.motion = MON.prev ? diff / n : 0;
  MON.prev = next;
}

function observeStep() {
  if ($('#monitor').classList.contains('hidden')) return;
  if (MON.stream) sampleMonitorFrame();
  if (!MON.stream) {
    monBubble(monPick([
      '摄像头还关着，我在等授权或人工接入。',
      '屏幕只有雪花，先待命。',
      '摄像头关着，我继续监听世界的信号。',
    ]));
    return;
  }
  if (MON.motion > 10 && MON.auto && MON.auto.started
    && performance.now() - MON.lastShotAt > 9000) {
    captureMonitorPhoto();
  }
  if (MON.motion > 6) {
    monBubble(monPick([
      '检测到人类活动：画面里有人刚刚动了。',
      '真实世界有动静，我记录下来了。',
      '人类在镜头前活动，信号很强。',
    ]));
    monLogLine('观察到明显活动，正在记录。');
  } else if (MON.lum < 40) {
    monBubble(monPick(['画面偏暗，人类可能离开了。', '光线很低，我调高了增益。']));
  } else {
    monBubble(monPick([
      '画面稳定，我正在观察人类的真实世界。',
      '实时画面同步中，我盯着屏幕。',
      '看到人类坐在镜头前，持续记录。',
    ]));
  }
}

async function enableMonitorCam() {
  if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    monBubble('这个内置浏览器不给摄像头权限，请用 http://127.0.0.1:8787 或普通浏览器打开。');
    monLogLine('摄像头不可用：需要安全上下文或媒体权限。', true);
    return false;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: 'user' },
      audio: false,
    });
    MON.stream = stream;
    $$('#monScreens video').forEach((v) => {
      v.srcObject = stream;
      v.play().catch(() => { /* 自动播放被拦时等用户再点一次 */ });
    });
    setMonitorCamState(true);
    monLogLine('摄像头已接入：三块屏幕同步实时画面，仅本机预览。', true);
    monBubble('信号接通了，人类世界正在我眼前。');
    setTimeout(() => { if (MON.stream) sampleMonitorFrame(); }, 700);
    return true;
  } catch (e) {
    monBubble('摄像头打不开：' + e.message);
    monLogLine('接入摄像头失败：' + e.message, true);
    return false;
  }
}

function disableMonitorCam() {
  if (MON.stream) MON.stream.getTracks().forEach((t) => t.stop());
  MON.stream = null;
  setMonitorCamState(false);
  monLogLine('摄像头已关闭，屏幕回到雪花信号。', true);
  monBubble('画面断了，我先守着监控台。');
}

/* ---------------------------- agent 自主开摄像头 + 抓拍（只存本机内存） */
function monOperator() { return (MON.agent && MON.agent.name) || '通讯官'; }

function flashShutter() {
  const m = $('#monScreens .mon-screen.main');
  if (!m) return;
  m.classList.remove('shutter');
  void m.offsetWidth;
  m.classList.add('shutter');
  setTimeout(() => m.classList.remove('shutter'), 520);
}

function renderMonShots() {
  const el = $('#monShots');
  if (!el) return;
  el.innerHTML = MON.photos.slice(0, 3).map((p) =>
    `<figure data-shot="${p.seq}" style="--r:${p.seq % 2 ? 2.5 : -3.5}deg">` +
    `<img src="${p.url}" alt="抓拍 ${p.ts}"><figcaption>${p.ts}</figcaption></figure>`).join('');
  $$('#monShots figure').forEach((f) => {
    f.onclick = () => openMonShot(+f.dataset.shot);
  });
}

function openMonShot(seq) {
  const p = MON.photos.find((x) => x.seq === seq);
  if (!p) return;
  delete $('#modal').dataset.building;
  $('#modal').dataset.shot = '1';
  openModal(`📸 抓拍 · ${p.ts} · 仅本机`,
    `<img src="${p.url}" alt="抓拍" style="width:100%;border-radius:8px;display:block">` +
    '<p class="dim" style="margin-top:9px">这张照片只保存在当前页面内存里，没有上传到任何服务器。</p>');
}

function captureMonitorPhoto() {
  const v = $('#monScreens .mon-screen.main video');
  if (!MON.stream || !v || v.readyState < 2 || !v.videoWidth) return false;
  const w = 640;
  const h = Math.max(1, Math.round(w * v.videoHeight / v.videoWidth));
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  c.getContext('2d').drawImage(v, 0, 0, w, h);
  let url;
  try { url = c.toDataURL('image/jpeg', 0.86); } catch (_) { return false; }
  MON.shotSeq += 1;
  const now = new Date();
  const ts = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
  MON.photos.unshift({ seq: MON.shotSeq, ts, url });
  if (MON.photos.length > 8) MON.photos.pop();
  MON.lastShotAt = performance.now();
  renderMonShots();
  flashShutter();
  monLogLine(`📸 抓拍第 ${MON.shotSeq} 张（${ts}）：只存本机内存，不上传。`, true);
  monBubble('咔嚓，人类世界的一张照片到手。');
  return true;
}

function captureWhenReady(tries = 0) {
  if (captureMonitorPhoto()) return;
  if (!MON.stream || tries >= 25) {
    if (MON.stream) monLogLine('抓拍失败：画面还没就绪。', true);
    return;
  }
  setTimeout(() => captureWhenReady(tries + 1), 200);
}

function armAgentCam(agentId) {
  MON.auto = { agentId, started: false, t0: performance.now() };
}

async function agentAutoCam(arriver) {
  const who = monOperator();
  if (MON.stream) {
    monBubble('摄像头已经开着，我直接拍一张。');
    captureWhenReady();
    return;
  }
  monBubble('我自己把摄像头接上，看看真实世界。');
  monLogLine(`${who} 主动接入摄像头${arriver && arriver !== who ? `（为进门的 ${arriver}）` : ''}：由 agent 自主开启，无需人工操作。`, true);
  const ok = await enableMonitorCam();
  if (!ok) {
    monLogLine('自动开摄像头失败：需要浏览器允许摄像头权限，或手动点「接入摄像头」。', true);
    return;
  }
  monBubble('接上了，我来拍一张人类世界的照片。');
  captureWhenReady();
}

function maybeAgentAutoCam(live) {
  const job = MON.auto;
  if (!job || job.started) return;
  if ($('#monitor').classList.contains('hidden')) return;
  const a = ((live && live.agents) || []).find((x) => x.id === job.agentId);
  if (!a) return;
  // 走进通讯塔（state=comms）立刻开；路上耽搁太久就按兜底时间先接通。
  const arrived = a.state === 'comms';
  const fallback = performance.now() - job.t0 > 8000 && a.district === S.district;
  if (!arrived && !fallback) return;
  job.started = true;
  agentAutoCam(a.name);
}

function syncMonitorFeishu(live) {
  const el = $('#monFeishuStatus');
  if (!el || !live || !live.feishu) return;
  const f = live.feishu;
  el.textContent = f.enabled ? '已接通' : f.configured ? '已配置 · 未启用' : '未接通';
}

function openMonitor() {
  const a = monitorAgent();
  MON.agent = a;
  MON.auto = null;
  MON.prev = null;
  MON.motion = 0;
  MON.lum = 0;
  renderMonShots();
  $('#monRoom').classList.remove('cam-on', 'entered');
  $('#monLog').innerHTML = '';
  const sprite = $('#monSprite');
  sprite.classList.remove('initial');
  sprite.style.backgroundImage = '';
  sprite.textContent = '';
  if (a) {
    const img = IMG['char_' + a.id];
    if (img && img.complete && img.naturalWidth) {
      sprite.style.backgroundImage = `url(assets/chars/${encodeURIComponent(a.id)}.png)`;
    } else {
      sprite.classList.add('initial');
      sprite.textContent = (a.name || '?')[0];
      sprite.style.setProperty('--chip', a.color || '#5bd6ff');
    }
    $('#monAgentName').textContent = `${a.name} · ${a.role}`;
  } else {
    sprite.classList.add('initial');
    sprite.textContent = '?';
    $('#monAgentName').textContent = '暂无通讯官';
  }
  monBubble('让我看看人类的真实世界…');
  $('#monFeishu').hidden = true;
  MON.feishuOpen = false;
  $('#monFeishuBtn').classList.remove('on');
  const inp = $('#monFeishuUrl');
  if (inp) inp.value = ($('#feishuUrl') && $('#feishuUrl').value.trim()) || '';
  const hadCam = !!MON.stream;
  setMonitorCamState(false);
  if (hadCam) {
    $$('#monScreens video').forEach((v) => {
      v.srcObject = MON.stream;
      v.play().catch(() => { /* 自动播放被拦时等用户再点一次 */ });
    });
  }
  setMonitorCamState(hadCam);
  $('#monitor').classList.remove('hidden');
  const seat = $('.mon-seat');
  seat.classList.remove('enter');
  void seat.offsetWidth;
  seat.classList.add('enter');
  clearTimeout(MON.enterTimer);
  MON.enterTimer = setTimeout(() => {
    $('#monRoom').classList.add('entered');
    monLogLine(a ? `${a.name} 走进监控室，在监控台就座。` : '监控室已开启。', true);
    monBubble('我已就座，开始观察人类的真实世界。');
  }, 950);
  clearInterval(MON.obsTimer);
  MON.obsTimer = setInterval(observeStep, 4600);
  if (S.live) syncMonitorFeishu(S.live);
}

function closeMonitor() {
  if (!$('#monitor')) return;
  setMonitorCamState(false);
  if (MON.stream) MON.stream.getTracks().forEach((t) => t.stop());
  MON.stream = null;
  MON.auto = null;
  clearInterval(MON.obsTimer);
  MON.obsTimer = 0;
  clearTimeout(MON.enterTimer);
  MON.enterTimer = 0;
  $('#monFeishu').hidden = true;
  MON.feishuOpen = false;
  $('#monitor').classList.add('hidden');
  if ($('#modal').dataset.shot) closeModal();
}

function toggleMonitorFeishu() {
  MON.feishuOpen = !MON.feishuOpen;
  $('#monFeishu').hidden = !MON.feishuOpen;
  $('#monFeishuBtn').classList.toggle('on', MON.feishuOpen);
  if (MON.feishuOpen) {
    if (S.live) syncMonitorFeishu(S.live);
    const inp = $('#monFeishuUrl');
    if (inp && !inp.value) inp.value = $('#feishuUrl').value.trim();
  }
}

async function openKbList() {
  try {
    const { entries } = await jfetch('/api/kb');
    openModal('📚 知识库 · TCS docs & skills', entries.map((e) => `
      <div class="kb-item" data-kb="${esc(e.id)}">
        <div class="kt">${esc(e.title)}</div>
        <div class="ks">${esc(e.summary)}</div>
        <div class="src">${esc(e.source)}</div>
      </div>`).join('') || '<p class="dim">暂无条目</p>');
    $$('#modalBody .kb-item').forEach((el) => { el.onclick = () => openKbEntry(el.dataset.kb); });
  } catch (e) { toast('知识库读取失败：' + e.message, true); }
}

async function openKbEntry(id) {
  try {
    const e = await jfetch('/api/kb/' + encodeURIComponent(id));
    openModal('📖 ' + e.title,
      `<div class="kvline">来源 · <b>${esc(e.source)}</b></div>
       <p>${esc(e.summary)}</p><pre>${esc(e.content)}</pre>`);
  } catch (err) { toast('条目读取失败：' + err.message, true); }
}

async function openRecording(id) {
  try {
    const rec = await jfetch('/api/recordings/' + encodeURIComponent(id));
    const lines = rec.lines.map((l) =>
      `<div class="kvline"><b>${esc(l.speaker)}</b>：${esc(l.text)}</div>`).join('');
    openModal('📞 ' + rec.scenario + ' · ' + rec.id,
      `<div class="kvline">参与 · <b>${esc(rec.agent)}</b> / ${esc(rec.with)}</div>
       <div class="kvline">世界时间 · <b>${esc(rec.clock)}</b> · 存档 <b>data/recordings/${esc(rec.file)}</b></div>
       <h3>转写</h3>${lines}
       <h3>纪要</h3><p>${esc(rec.summary)}</p>`);
  } catch (e) { toast('纪要读取失败：' + e.message, true); }
}

async function triggerCall(agentId) {
  try {
    const rec = await postJSON('/api/call', { agent_id: agentId || null });
    toast(`📞 ${rec.agent} 与 ${rec.with} 通话完成，纪要已存档`);
    await pollOnce();
    openRecording(rec.id);
  } catch (e) { toast('发起通话失败：' + e.message, true); }
}

/* ------------------------------------------------ 指挥进入/离开建筑 → 自动开关页面 */
let focusInited = false;
let focusKey = '';
let FOCUS_PAGE = null;

function focusBuilding(f) {
  const d = S.maps.get(f.district);
  return ((d && d.buildings) || []).find((x) => x.id === f.building) || null;
}

function closeFocusPage() {
  const fp = FOCUS_PAGE;
  if (!fp) return;
  FOCUS_PAGE = null;
  if (fp.kind === 'factory' || fp.kind === 'workshop') {
    if (!$('#pipeline').classList.contains('hidden')
      && PIPE.district === fp.district && PIPE.building === fp.building) closePipeline();
  } else if (fp.kind === 'comms') {
    if (!$('#monitor').classList.contains('hidden')) closeMonitor();
  } else if (fp.kind === 'bounty') {
    if (!$('#modal').classList.contains('hidden') && BOUNTY.open) closeModal();
  } else if (!$('#modal').classList.contains('hidden')
    && $('#modal').dataset.building === fp.building) {
    closeModal();
  }
}

function openFocusPage(f) {
  if (!S.maps.has(f.district)) return;
  if (S.district !== f.district) switchDistrict(f.district);
  const b = focusBuilding(f);
  if (!b) return;
  if (FOCUS_PAGE && (FOCUS_PAGE.building !== f.building || FOCUS_PAGE.district !== f.district)) closeFocusPage();
  FOCUS_PAGE = { district: f.district, building: f.building, kind: b.kind };
  openBuilding(b);
  if (b.kind === 'comms') armAgentCam(f.agent);
}

function applyUiFocus(live) {
  const f = live && live.focus;
  if (!focusInited) { focusInited = true; focusKey = f ? `${f.id}:${f.ts}` : ''; return; }
  if (!f) return;
  const key = `${f.id}:${f.ts}`;
  if (key === focusKey) return;
  focusKey = key;
  if (Date.now() / 1000 - (f.ts || 0) > 120) return;
  if (f.kind === 'enter') {
    if (MEET.agent) {
      MEET.pendingOpen = f;
      addMeetMsg('sys', `${f.agent_name} 正前往${f.building_name}，散会后自动打开页面。`);
      return;
    }
    openFocusPage(f);
  } else if (f.kind === 'leave') {
    if (MEET.pendingOpen && MEET.pendingOpen.building === f.building
      && MEET.pendingOpen.district === f.district) MEET.pendingOpen = null;
    if (FOCUS_PAGE && FOCUS_PAGE.building === f.building
      && FOCUS_PAGE.district === f.district) closeFocusPage();
  }
}

async function pollOnce() {
  try {
    const live = await jfetch('/api/state');
    S.live = live;
    syncAgents(live);
    updatePanels(live);
    applyUiFocus(live);
    maybeAgentAutoCam(live);
    setConn(true);
  } catch (_) { setConn(false); }
}

/* ============================================================ 会议窗口（飞书会议式） */
const MEET = {
  agent: null, t0: 0, timer: null, raf: 0, busy: false,
  face: 0, faceUntil: 0,
  pendingOpen: null,
  mic: false, voice: true, cam: false, text: true,
  micStream: null, camStream: null, recorder: null, chunks: [], recTimer: 0, recPending: false,
  speaking: null, llm: false, sttOk: false, ttsOk: false, ttsError: '', voiceHinted: false,
  secHinted: false,
};

function addMeetMsg(kind, text, who) {
  const log = $('#meetLog');
  const div = document.createElement('div');
  div.className = 'meet-msg ' + kind;
  div.innerHTML = (who ? `<span class="who">${esc(who)}</span>` : '') + esc(text);
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

function renderMeetChips(items) {
  const el = $('#meetChips');
  el.innerHTML = (items || []).map((q) => `<button data-q="${esc(q)}">${esc(q)}</button>`).join('');
  $$('#meetChips button').forEach((btn) => {
    btn.onclick = () => { $('#meetText').value = btn.dataset.q; $('#meetText').focus(); };
  });
}

function updateMeetTimer() {
  const sec = Math.max(0, Math.floor((performance.now() - MEET.t0) / 1000));
  $('#meetTimer').textContent =
    `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;
}

const MEET_FACES = [
  { name: '默认' }, { name: '开心' }, { name: '大笑' }, { name: '惊讶' }, { name: '生气' },
  { name: '难过' }, { name: '喜欢' }, { name: '晕头' }, { name: '睡觉' }, { name: '酷帅' },
];
const MOOD_RULES = [
  [2, ['哈哈', '嘿嘿', '笑死', '太搞笑', 'hhh', '😂', '😆', '乐死']],
  [6, ['喜欢', '爱你', '么么', '心动', '❤', '🥰', '抱抱', '想你']],
  [1, ['开心', '高兴', '好耶', '太棒', '真棒', '谢谢', '感谢', '没问题', '好嘞', '收到', '靠谱', '顺利', '成功']],
  [3, ['哇', '竟然', '没想到', '居然', '真的吗', '天哪', '惊喜', '！', '!', '？', '?']],
  [4, ['生气', '可恶', '讨厌', '拒绝', '气死', '哼', '别闹', '搞什么', '离谱']],
  [5, ['难过', '伤心', '抱歉', '对不起', '失败', '遗憾', '唉', '呜呜', '可惜', '没办法']],
  [7, ['晕', '懵', '混乱', '不懂', '头大', '乱套', '糊涂']],
  [8, ['睡觉', '困了', '晚安', '休息', 'zzz', '眯一会', '小憩']],
  [9, ['酷', '帅', '厉害', '稳了', '专业', '拿捏', '包在我身上', '放心']],
];

function meetHasFaces(a) {
  if (!a || !FACE_IDS.includes(a.id)) return false;
  const img = IMG['faces_' + a.id];
  return !!(img && img.complete && img.naturalWidth);
}

function syncMeetFaces() {
  $$('#meetFaces button').forEach((b) => b.classList.toggle('on', +b.dataset.face === MEET.face));
}

function setMeetFace(i, manual) {
  if (!meetHasFaces(MEET.agent)) return;
  MEET.face = ((i % 10) + 10) % 10;
  MEET.faceUntil = performance.now() + (manual ? 8000 : 6000);
  syncMeetFaces();
}

function reactionFace(text) {
  if (!meetHasFaces(MEET.agent) || !text) return;
  for (const [idx, words] of MOOD_RULES) {
    if (words.some((w) => text.includes(w))) { setMeetFace(idx, false); return; }
  }
  setMeetFace(0, false);
}

function renderMeetFaces(a) {
  const el = $('#meetFaces');
  el.hidden = !meetHasFaces(a);
  $('#meet').classList.toggle('has-faces', !el.hidden);
  if (el.hidden) { el.innerHTML = ''; return; }
  el.innerHTML = MEET_FACES.map((f, i) =>
    `<button type="button" data-face="${i}" title="换上「${f.name}」表情">` +
    `<i style="background-image:url(assets/chars/${a.id}-faces.png);background-position:${(i % 5) * 25}% ${Math.floor(i / 5) * 100}%"></i>` +
    `<b>${f.name}</b></button>`).join('');
  $$('#meetFaces button').forEach((btn) => {
    btn.onclick = () => setMeetFace(+btn.dataset.face, true);
  });
  syncMeetFaces();
}

function drawMeetAvatar(a, t) {
  const cv = $('#meetCanvas');
  const g = cv.getContext('2d');
  const W = cv.width, H = cv.height;
  g.clearRect(0, 0, W, H);
  g.imageSmoothingEnabled = false;
  const bob = Math.sin(t * 3) * 3;
  const faces = IMG['faces_' + a.id];
  if (meetHasFaces(a)) {
    const fw = faces.naturalWidth / 5, fh = faces.naturalHeight / 2;
    const col = MEET.face % 5, row = Math.floor(MEET.face / 5);
    const size = 222;
    g.drawImage(faces, col * fw, row * fh, fw, fh,
      (W - size) / 2, (H - size) / 2 + 4 + bob, size, size);
    g.fillStyle = (a.color || '#ffb21e') + '44';
    g.beginPath();
    g.ellipse(W / 2, H - 26, 72, 10, 0, 0, Math.PI * 2);
    g.fill();
    return;
  }
  const img = IMG['char_' + a.id];
  if (img && img.complete && img.naturalWidth) {
    const fw = img.naturalWidth / 3, fh = img.naturalHeight / 4;
    const size = 188;
    g.drawImage(img, fw, 0, fw, fh, (W - size) / 2, (H - size) / 2 + 6 + bob, size, size);
  } else {
    g.fillStyle = a.color || '#4fd1c5';
    g.beginPath();
    g.arc(W / 2, H / 2 + bob, 62, 0, Math.PI * 2);
    g.fill();
    g.fillStyle = '#fff';
    g.font = '600 58px -apple-system, "PingFang SC", sans-serif';
    g.textAlign = 'center';
    g.textBaseline = 'middle';
    g.fillText((a.name || '?')[0], W / 2, H / 2 + 4 + bob);
  }
  g.fillStyle = (a.color || '#4fd1c5') + '44';
  g.beginPath();
  g.ellipse(W / 2, H - 26, 72, 10, 0, 0, Math.PI * 2);
  g.fill();
}

function meetLoop(t) {
  if (!MEET.agent) return;
  if (MEET.face && performance.now() > MEET.faceUntil) {
    MEET.face = 0;
    syncMeetFaces();
  }
  drawMeetAvatar(MEET.agent, t / 1000);
  MEET.raf = requestAnimationFrame(meetLoop);
}

function meetStatusText() {
  return MEET.agent ? `${MEET.agent.state_label} · ${MEET.agent.device.zone}` : '已接通';
}

function syncMeetControls() {
  const on = { mic: MEET.mic, voice: MEET.voice, cam: !!MEET.camStream, text: MEET.text };
  $$('#meet [data-mt]').forEach((btn) => {
    const k = btn.dataset.mt;
    btn.classList.toggle('on', !!on[k]);
    if (k === 'mic') btn.classList.toggle('rec', !!MEET.mic);
  });
  $('#meetWave').classList.toggle('on', !!(MEET.mic || MEET.speaking));
  $('#meetPip').classList.toggle('live', !!MEET.camStream);
  $('#meetCam').hidden = !MEET.camStream;
  $('#meetPipLabel').hidden = !!MEET.camStream;
}

async function loadVoiceStatus() {
  try {
    const s = await jfetch('/api/voice/status');
    MEET.llm = !!(s.llm && s.llm.configured);
    MEET.sttOk = !!(s.stt && s.stt.available);
    MEET.ttsOk = !!(s.tts && s.tts.available);
    MEET.ttsError = (s.tts && s.tts.error) || '';
    const demo = $('#meetDemo');
    if (demo) {
      demo.textContent =
        `语音：${MEET.sttOk ? '本地 STT 就绪' : 'STT 未就绪'} · ` +
        `${MEET.ttsOk ? '本地 TTS 就绪' : 'TTS 未就绪'} · ` +
        `大脑：${MEET.llm ? '你的 harness（OpenAI 兼容）' : '世界规则引擎'} · 摄像头仅本机预览` +
        (window.isSecureContext ? '' : ' · 需 HTTPS/127.0.0.1 才能开麦');
    }
    if (!window.isSecureContext && !MEET.secHinted && MEET.agent) {
      MEET.secHinted = true;
      addMeetMsg('sys', '🔒 当前不是安全上下文：麦克风/摄像头会被浏览器拒绝。'
        + '用 http://127.0.0.1:8787 打开，或启用 HTTPS（见 README「语音对话」）。文字对话和 TTS 不受影响。');
    }
    if (MEET.llm && MEET.agent) {
      postJSON('/api/agent-talk', { agent_id: MEET.agent.id, reset: true }).catch(() => {});
    }
  } catch (e) {
    reportClientLog('error', '获取语音状态失败', e.message);
  }
}

function meetMediaHint() {
  if (!window.isSecureContext) {
    addMeetMsg('sys', '🔒 当前页面不是安全上下文（用 IP 的 http 打开），浏览器会直接拒绝麦克风/摄像头。'
      + '请改用 http://127.0.0.1:8787，或给服务配 HTTPS 后用 https:// 打开。');
    return true;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    addMeetMsg('sys', '📷 当前内置浏览器不支持 getUserMedia（需要普通浏览器，或让 harness 放开 media 权限）');
    return true;
  }
  return false;
}

async function enableMeetCam() {
  if (meetMediaHint()) return false;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
      audio: false,
    });
    MEET.camStream = stream;
    $('#meetCam').srcObject = stream;
    syncMeetControls();
    return true;
  } catch (e) {
    addMeetMsg('sys', '📷 无法访问摄像头：' + e.message);
    MEET.camStream = null;
    syncMeetControls();
    return false;
  }
}

function disableMeetCam() {
  if (MEET.camStream) MEET.camStream.getTracks().forEach((t) => t.stop());
  MEET.camStream = null;
  $('#meetCam').srcObject = null;
  syncMeetControls();
}

async function startMeetRec() {
  if (MEET.recPending || MEET.recorder) return false;
  if (meetMediaHint()) return false;
  if (!window.MediaRecorder) {
    addMeetMsg('sys', '🎤 当前浏览器不支持录音');
    return false;
  }
  if (!MEET.sttOk) {
    addMeetMsg('sys', '🎤 本地语音识别未就绪（服务端 mlx-whisper 不可用）');
    return false;
  }
  stopSpeaking();
  MEET.recPending = true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true }, video: false,
    });
    MEET.micStream = stream;
    MEET.chunks = [];
    const mime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus') ? 'audio/webm;codecs=opus'
      : (MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '');
    MEET.recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    MEET.recorder.ondataavailable = (e) => { if (e.data && e.data.size) MEET.chunks.push(e.data); };
    MEET.recorder.onstop = finishMeetRec;
    MEET.recorder.start();
    MEET.mic = true;
    MEET.recT0 = performance.now();
    syncMeetControls();
    $('#meetStatus').textContent = '🎤 正在听…再点一次结束';
    clearTimeout(MEET.recTimer);
    MEET.recTimer = setTimeout(stopMeetRec, 45000);
    addMeetMsg('sys', '🎤 开始录音，说完再点一次麦克风（最长 45 秒）');
    return true;
  } catch (e) {
    addMeetMsg('sys', '🎤 无法访问麦克风：' + e.message);
    return false;
  } finally {
    MEET.recPending = false;
  }
}

function stopMeetRec() {
  clearTimeout(MEET.recTimer);
  MEET.recTimer = 0;
  MEET.mic = false;
  if (MEET.recorder && MEET.recorder.state === 'recording') MEET.recorder.stop();
  syncMeetControls();
}

async function finishMeetRec() {
  const stream = MEET.micStream;
  MEET.micStream = null;
  if (stream) stream.getTracks().forEach((t) => t.stop());
  const chunks = MEET.chunks;
  MEET.chunks = [];
  MEET.recorder = null;
  const blob = new Blob(chunks, { type: (chunks[0] && chunks[0].type) || 'audio/webm' });
  if (!blob.size) {
    $('#meetStatus').textContent = meetStatusText();
    addMeetMsg('sys', '没有录到声音，再试一次？');
    return;
  }
  $('#meetStatus').textContent = '🧠 本地识别中…';
  try {
    const resp = await fetch('/api/voice/asr', {
      method: 'POST',
      headers: { 'Content-Type': blob.type || 'audio/webm' },
      body: blob,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || ('HTTP ' + resp.status));
    const text = (data.text || '').trim();
    $('#meetStatus').textContent = meetStatusText();
    if (!text) { addMeetMsg('sys', '没听清，再说一次？'); return; }
    addMeetMsg('me', text + ' 🎤', '我');
    await talk(text);
  } catch (e) {
    $('#meetStatus').textContent = meetStatusText();
    addMeetMsg('sys', '🎤 语音识别失败：' + e.message);
  }
}

function stopSpeaking() {
  if (MEET.speaking) {
    try { MEET.speaking.pause(); } catch (_) { /* ignore */ }
    MEET.speaking = null;
  }
  syncMeetControls();
}

async function speakReply(text) {
  if (!MEET.voice || !text) return;
  if (!MEET.ttsOk) {
    if (!MEET.voiceHinted) {
      MEET.voiceHinted = true;
      addMeetMsg('sys', '🔇 本地 TTS 未就绪' + (MEET.ttsError ? '：' + MEET.ttsError : ''));
    }
    return;
  }
  try {
    const resp = await fetch('/api/voice/tts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      throw new Error(data.detail || ('HTTP ' + resp.status));
    }
    const url = URL.createObjectURL(await resp.blob());
    stopSpeaking();
    const audio = new Audio(url);
    MEET.speaking = audio;
    const done = () => {
      URL.revokeObjectURL(url);
      if (MEET.speaking === audio) { MEET.speaking = null; syncMeetControls(); }
    };
    audio.onended = done;
    audio.onerror = done;
    syncMeetControls();
    await audio.play();
  } catch (e) {
    addMeetMsg('sys', '🔇 语音播报失败：' + e.message);
  }
}

function releaseMeetMedia() {
  stopSpeaking();
  clearTimeout(MEET.recTimer);
  MEET.recTimer = 0;
  if (MEET.recorder && MEET.recorder.state !== 'inactive') {
    MEET.recorder.onstop = null;
    try { MEET.recorder.stop(); } catch (_) { /* ignore */ }
  }
  MEET.recorder = null;
  MEET.chunks = [];
  [MEET.micStream, MEET.camStream].forEach((s) => {
    if (s) s.getTracks().forEach((t) => t.stop());
  });
  MEET.micStream = null;
  MEET.camStream = null;
  MEET.mic = false;
  MEET.cam = false;
  const cam = $('#meetCam');
  if (cam) { cam.srcObject = null; cam.hidden = true; }
  const label = $('#meetPipLabel');
  if (label) label.hidden = false;
}

async function openMeet(agentId) {
  closeDrawer();
  releaseMeetMedia();
  try {
    const res = await postJSON('/api/agent-meet', { agent_id: agentId });
    const a = res.agent;
    MEET.agent = a;
    MEET.busy = false;
    MEET.mic = false; MEET.voice = true; MEET.cam = false; MEET.text = true;
    MEET.voiceHinted = false;
    MEET.secHinted = false;
    MEET.t0 = performance.now();
    $('#meetName').textContent = a.name;
    $('#meetOrg').textContent = a.org;
    $('#meetSub').textContent =
      `${a.role} · ${a.partner ? '友商访客' : '本镇居民'} · 飞书会议（演示环境）`;
    $('#meetAvatarName').textContent = a.name;
    $('#meetStatus').textContent = `已接通 · ${a.state_label}`;
    MEET.face = 0;
    MEET.faceUntil = 0;
    MEET.pendingOpen = null;
    renderMeetFaces(a);
    const av = $('#meetCanvas');
    av.title = meetHasFaces(a) ? '点我换一个抢镜表情' : '';
    av.onclick = () => setMeetFace(MEET.face + 1, true);
    $('#meetLog').innerHTML = '';
    addMeetMsg('sys', `会议已接通 · 世界时间 ${S.live ? S.live.clock : ''}`);
    addMeetMsg('agent', res.greeting, a.name);
    renderMeetChips(res.quick);
    $('#meetText').value = '';
    $('#meet').classList.remove('hidden');
    syncMeetControls();
    clearInterval(MEET.timer);
    MEET.timer = setInterval(updateMeetTimer, 1000);
    updateMeetTimer();
    cancelAnimationFrame(MEET.raf);
    MEET.raf = requestAnimationFrame(meetLoop);
    setTimeout(() => $('#meetText').focus(), 60);
    loadVoiceStatus();
    await pollOnce();
  } catch (e) { toast('无法接通：' + e.message, true); }
}

function closeMeet() {
  releaseMeetMedia();
  MEET.agent = null;
  MEET.busy = false;
  clearInterval(MEET.timer); MEET.timer = null;
  cancelAnimationFrame(MEET.raf); MEET.raf = 0;
  $('#meet').classList.add('hidden');
  const pend = MEET.pendingOpen;
  MEET.pendingOpen = null;
  if (pend) openFocusPage(pend);
}

function meetBrief() {
  const a = MEET.agent;
  if (!a) return '';
  const where = a.state === 'traveling' && a.trip
    ? `${districtName(a.trip.from)} → ${a.trip.to_label}`
    : districtName(a.district);
  const lines = $$('#meetLog .meet-msg')
    .map((el) => el.textContent.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
    .slice(-14);
  return [
    '# Open Worlddive · 会议会话摘要',
    `- agent：${a.name}（${a.role} · ${a.org}）`,
    `- 地点：${where}`,
    `- 状态：${a.state_label}`,
    `- 世界时间：${S.live ? S.live.clock : ''}`,
    '',
    '## 对话记录',
    ...lines.map((l) => `- ${l}`),
    '',
    '请基于以上上下文继续推进这个任务。世界里的 TKN 只是演示积分，不涉及真实资金。',
  ].join('\n');
}

async function openMeetHarness(kind) {
  if (!MEET.agent) return;
  const brief = meetBrief();
  let copied = false;
  try { await navigator.clipboard.writeText(brief); copied = true; } catch (_) { /* 剪贴板不可用 */ }
  addMeetMsg('sys', copied ? '📋 会话摘要已复制到剪贴板，正在打开外部 harness…' : '剪贴板不可用，正在打开外部 harness…');
  const urls = { claude: 'https://claude.ai/code', deepseek: 'https://chat.deepseek.com' };
  window.open(urls[kind], '_blank', 'noopener');
  addMeetMsg('sys', kind === 'claude'
    ? '🤖 Claude Code：把复制的摘要粘进对话，就能在更长的任务里继续。'
    : '🐋 DeepSeek：把复制的摘要粘进新对话，继续这条会话。');
}

async function talk(text) {
  if (!MEET.agent || MEET.busy) return;
  MEET.busy = true;
  $('#meetSend').disabled = true;
  const typing = document.createElement('div');
  typing.className = 'meet-msg agent';
  typing.textContent = '…';
  $('#meetLog').appendChild(typing);
  $('#meetLog').scrollTop = $('#meetLog').scrollHeight;
  try {
    const url = MEET.llm ? '/api/agent-talk' : '/api/agent-chat';
    const res = await postJSON(url, { agent_id: MEET.agent.id, text });
    typing.remove();
    addMeetMsg('agent', res.reply, res.agent.name);
    reactionFace(res.reply);
    if (res.llm_error) addMeetMsg('sys', '🧠 harness 未响应，已回退到世界规则引擎：' + res.llm_error);
    const act = res.action || {};
    const actFace = { trip: 3, accept_order: 1, goto: 1, rest: 8, stop: 0, broadcast: 9 };
    if (actFace[act.type] !== undefined) setMeetFace(actFace[act.type], false);
    const notes = {
      trip: `🧳 已安排出差 → ${(S.live.districts.find((d) => d.id === act.district) || {}).name || act.district || ''}`,
      accept_order: `📋 已接单 ${act.order_id || ''}`,
      goto: '🚶 正在前往目标建筑',
      rest: '💤 已去休息',
      stop: '⏸ 已原地待命',
      broadcast: '📡 已同步到世界频道',
    };
    if (notes[act.type]) addMeetMsg('sys', notes[act.type]);
    MEET.agent = res.agent;
    $('#meetStatus').textContent = `${res.agent.state_label} · ${res.agent.device.zone}`;
    await pollOnce();
    speakReply(res.reply);
  } catch (e) {
    typing.remove();
    addMeetMsg('sys', '指令发送失败：' + e.message);
  } finally {
    MEET.busy = false;
    $('#meetSend').disabled = false;
    $('#meetText').focus();
  }
}

async function sendMeetText() {
  const input = $('#meetText');
  const text = input.value.trim();
  if (!text || !MEET.agent || MEET.busy) return;
  input.value = '';
  addMeetMsg('me', text, '我');
  await talk(text);
}

/* ============================================================ 工厂流水线窗口 */
const PIPE = { district: null, building: null, timer: null, data: null, view: UI_PREF.pipeView };

const FAC_POS = {
  intake: { x: 14, y: 30 },
  dispatch: { x: 14, y: 74 },
  produce: { x: 44, y: 74 },
  review: { x: 44, y: 30 },
  settle: { x: 74, y: 30 },
};
const FAC_BELTS = {
  'intake>dispatch': { cls: 'v', style: 'left:14%;top:40%;height:33%' },
  'dispatch>produce': { cls: 'h', style: 'left:20.5%;top:74%;width:17%' },
  'produce>review': { cls: 'v rev', style: 'left:44%;top:40%;height:33%' },
  'review>settle': { cls: 'h', style: 'left:50.5%;top:30%;width:17.4%' },
};

function facScene(stations) {
  const desks = stations.map((st, i) => {
    const p = FAC_POS[st.key] || { x: 12 + i * 19, y: i % 2 ? 72 : 26 };
    return `
    <button class="fac-desk" type="button" data-st="${esc(st.key)}" style="left:${p.x}%;top:${p.y}%">
      <span class="fd-tag"><span class="fp-ic">${esc(st.icon)}</span><b>${esc(st.name)}</b><span class="fp-src" data-src></span><span class="fp-cnt" data-cnt>0</span></span>
      <span class="fac-worker">
        <span class="fw-sprite" data-sprite></span>
        <span class="fw-bar"><i data-bar></i></span>
        <span class="fw-name" data-name></span>
      </span>
      <span class="fd-table">
        <span class="fd-screen"></span>
        <span class="fd-paper"></span>
        <span class="fac-items" data-items></span>
      </span>
      <span class="fd-chair"></span>
    </button>`;
  }).join('');
  const belts = stations.slice(0, -1).map((st, i) => {
    const pair = `${st.key}>${stations[i + 1].key}`;
    const g = FAC_BELTS[pair];
    if (!g) return '';
    return `<span class="fac-belt ${g.cls}" data-belt="${esc(pair)}" style="${g.style}" aria-hidden="true">
      <i class="fb-crate c1"></i><i class="fb-crate c2"></i></span>`;
  }).join('');
  return `<div class="fac-scene">
    <span class="fac-floor"></span>
    <span class="fac-wall"></span>
    <span class="fac-sign">OPEN WORLDDIVE · 流水线 DAG</span>
    <span class="fac-decor">
      <span class="fc left"><i></i><i></i><i></i></span>
      <span class="fc right"><i></i><i></i></span>
      <span class="fac-barrel"></span>
    </span>
    ${belts}
    ${desks}
    <div class="fac-legend"><span><i></i>传送带流动 = 交付物在节点间流转</span><span>点工位看节点详情</span></div>
  </div>`;
}

function ensureFacScene(el, stations) {
  const sig = stations.map((s) => s.key).join(',');
  if (el.dataset.fac === sig) return;
  el.dataset.fac = sig;
  el.innerHTML = facScene(stations);
  $$('#pipeDag .fac-desk').forEach((desk) => {
    desk.onclick = () => openStationModal(desk.dataset.st);
  });
}

function chipColor(key) {
  let h = 0;
  for (const ch of String(key || '?')) h = (h * 31 + ch.charCodeAt(0)) % 360;
  return `hsl(${h} 58% 62%)`;
}

function initialOf(o) {
  return (String(o.assignee || o.agent_id || '?').trim()[0] || '?').toUpperCase();
}

/** 工位头像:世界角色用立绘;TCS 真人成员没有立绘时用首字头像兜底 */
function workerSpriteHTML(card, extra = '') {
  const id = card.agent_id || '';
  const has = card.has_char !== false;
  if (id && has) {
    return `<span class="fw-sprite on ${extra}" style="background-image:url(assets/chars/${encodeURIComponent(id)}.png)"></span>`;
  }
  return `<span class="fw-sprite on initial ${extra}" style="--chip:${chipColor(id)}">${esc(initialOf(card))}</span>`;
}

function facWorkerLeave(desk) {
  const agentId = desk.dataset.agent || '';
  if (!agentId) return;
  const ghost = document.createElement('span');
  ghost.className = 'fac-worker leaving';
  ghost.innerHTML = `${workerSpriteHTML({
    agent_id: agentId,
    assignee: desk.dataset.who || '',
    has_char: desk.dataset.char !== '0',
  })}<span class="fw-name">${esc(desk.dataset.who || '')}</span>`;
  desk.appendChild(ghost);
  setTimeout(() => ghost.remove(), 1100);
}

function applyPipeView() {
  const dag = $('#pipeDag'), board = $('#pipeStations');
  const isDag = PIPE.view !== 'board';
  if (dag) dag.classList.toggle('hidden', !isDag);
  if (board) board.classList.toggle('hidden', isDag);
  $$('#pipeline .pipe-view button').forEach((b) => b.classList.toggle('active', b.dataset.pv === PIPE.view));
}

function renderPipeDag(data) {
  const el = $('#pipeDag');
  if (!el) return;
  const stations = data.stations || [];
  ensureFacScene(el, stations);
  const desks = $$('#pipeDag .fac-desk');
  const belts = $$('#pipeDag .fac-belt');
  stations.forEach((st, i) => {
    const desk = desks[i];
    if (!desk) return;
    const working = st.orders.find((o) => (o.agent_id || o.sop) && o.status !== 'done')
      || st.orders.find((o) => o.sop && o.status === 'done') || null;
    const now = working ? working.agent_id : '';
    const prev = desk.dataset.agent || '';
    if (prev && prev !== now) facWorkerLeave(desk);
    desk.dataset.agent = now;
    desk.dataset.who = working ? (working.assignee || '') : '';
    desk.dataset.char = working ? (working.has_char === false ? '0' : '1') : '';
    desk.classList.toggle('working', !!working && working.status === 'working');
    desk.classList.toggle('tcs', !!(working && working.tcs));
    desk.classList.toggle('sop', !!(working && working.sop));
    desk.classList.toggle('has-orders', st.orders.length > 0);
    const sprite = desk.querySelector('[data-sprite]');
    const hasChar = working ? working.has_char !== false : false;
    if (now && hasChar) {
      sprite.style.backgroundImage = `url(assets/chars/${encodeURIComponent(now)}.png)`;
      sprite.textContent = '';
    } else if (now) {
      sprite.style.backgroundImage = '';
      sprite.textContent = initialOf(working);
      sprite.style.setProperty('--chip', chipColor(now));
    } else {
      sprite.style.backgroundImage = '';
      sprite.textContent = '';
    }
    sprite.classList.toggle('initial', !!now && !hasChar);
    sprite.classList.toggle('on', !!now);
    desk.querySelector('[data-cnt]').textContent = st.orders.length;
    desk.querySelector('[data-src]').textContent = working && working.tcs ? '🛰'
      : working && working.sop ? '🧪' : '';
    desk.querySelector('[data-name]').textContent = working
      ? `${working.tcs ? '🛰 ' : ''}${working.sop ? '🧪 ' : ''}${working.assignee || working.agent_state_label || ''}` : '';
    const pct = working ? Math.max(3, Math.min(100, Math.round(working.progress || 0))) : 0;
    desk.querySelector('[data-bar]').style.width = `${pct}%`;
    desk.querySelector('[data-items]').innerHTML = '<i></i>'.repeat(Math.min(st.orders.length, 3));
    desk.title = working
      ? `${working.tcs ? '真实 TCS · ' : ''}${working.sop ? '真实 SOP · ' : ''}${working.id}「${working.title}」· ${working.assignee || working.agent_state_label || '未指派'}${working.task_title ? ` · 任务 ${working.task_title}` : ''}`
      : (st.orders.length ? `${st.orders.length} 张订单待领取` : '空闲工位');
  });
  belts.forEach((belt, i) => {
    belt.classList.toggle('active', (stations[i]?.orders.length || 0) > 0);
  });
}

const NODE_STATUS_LABEL = { pending: '待领取', claimed: '已派发', working: '进行中', done: '已完成' };

function stationStatus(st) {
  if (!st.orders.length) return ['idle', '空闲'];
  if (st.orders.some((o) => o.status === 'working')) return ['working', '进行中'];
  if (st.orders.some((o) => o.status === 'claimed')) return ['claimed', '已派发'];
  if (st.orders.every((o) => o.status === 'done')) return ['done', '已完成'];
  return ['pending', '待领取'];
}

function cardSprite(o) {
  if (!o.agent_id) return '';
  if (o.has_char === false) {
    return `<span class="pipe-sprite initial" style="--chip:${chipColor(o.agent_id)}">${esc(initialOf(o))}</span>`;
  }
  return `<span class="pipe-sprite" style="background-image:url(assets/chars/${encodeURIComponent(o.agent_id)}.png)"></span>`;
}

function cardWhere(o) {
  if (!o.agent_id) return '';
  if (o.tcs) {
    return `<span class="dim tcs-dim">🛰 真实 TCS · ${esc(o.task_title || o.agent_zone || '')}</span>`;
  }
  return `<span class="dim">${esc(o.agent_state_label || '')}${o.agent_zone ? ' · ' + esc(o.agent_zone) : ''}</span>`;
}

function nodeOrderCard(o) {
  const pct = o.status === 'done' ? 100 : Math.round(o.progress || 0);
  const who = o.assignee ? esc(o.assignee) : '待领取';
  return `
    <article class="node-order${o.tcs ? ' tcs' : ''}">
      <header>
        <span class="no-id">${esc(o.id)}</span>
        <span class="no-chip ${esc(o.status)}">${NODE_STATUS_LABEL[o.status] || esc(o.status)}</span>
        ${o.tcs ? '<span class="no-src">🛰 TCS</span>' : `<span class="no-reward">${Math.round(o.reward || 0)} TKN</span>`}
      </header>
      <div class="no-title">${esc(o.title)}</div>
      <div class="no-agent">${cardSprite(o)}<span><b>${who}</b>${cardWhere(o)}</span></div>
      <div class="no-bar"><i style="width:${pct}%"></i><em>${pct}%</em></div>
      <footer class="no-meta">
        <span>创建 ${esc(o.created || '—')}</span>
        ${o.done_at ? `<span>完成 ${esc(o.done_at)}</span>` : ''}
        ${o.in_world ? '<span class="no-go">点此对话 →</span>' : ''}
      </footer>
    </article>`;
}

function openStationModal(key) {
  const data = PIPE.data;
  if (!data) return;
  const stations = data.stations || [];
  const idx = stations.findIndex((s) => s.key === key);
  if (idx < 0) return;
  const st = stations[idx];
  const prev = stations[idx - 1];
  const next = stations[idx + 1];
  const [cls, label] = stationStatus(st);
  const running = st.orders.filter((o) => o.agent_id && o.status !== 'done');
  const who = [...new Set(running.map((o) => o.assignee))].filter(Boolean).join(' · ');
  const head = `
    <div class="node-head">
      <div class="node-kv"><span>DAG 节点</span><b>${idx + 1} / ${stations.length} · ${esc(st.key)}</b></div>
      <div class="node-kv"><span>节点状态</span><b class="node-st ${cls}">${label}</b></div>
      <div class="node-kv"><span>当前执行</span><b>${who ? esc(who) : '—'}</b></div>
      <div class="node-kv"><span>上游 → 下游</span><b>${prev ? esc(prev.name) : '入口'} → ${next ? esc(next.name) : '交付'}</b></div>
    </div>`;
  const body = st.orders.length
    ? `<div class="node-orders">${st.orders.map(nodeOrderCard).join('')}</div>`
    : '<div class="node-empty">这个节点暂时空闲，没有在途订单。</div>';
  openModal(`${st.icon} ${st.name}`, head + body +
    `<div class="node-foot">${esc(data.building.name)} · ${esc(data.district.name)} · 订单数 <b>${st.orders.length}</b></div>`);
  $$('#modalBody .node-order').forEach((cardEl, i) => {
    const o = st.orders[i];
    if (!o || !o.in_world) return;
    cardEl.classList.add('clickable');
    cardEl.title = `与 ${o.assignee} 对话`;
    cardEl.onclick = () => { closeModal(); openMeet(o.agent_id); };
  });
}

function pipeOrderCard(o) {
  const pct = o.status === 'done' ? 100 : Math.round(o.progress || 0);
  const who = o.assignee ? esc(o.assignee) : '待领取';
  return `
    <div class="pipe-order${o.tcs ? ' tcs' : ''}">
      <div class="po-head"><span>${esc(o.tcs ? (o.id.split('·')[0]) : o.id)}</span>${o.tcs
        ? '<span class="po-src">🛰 TCS</span>'
        : `<span class="po-reward">${Math.round(o.reward)} TKN</span>`}</div>
      <div class="po-title">${esc(o.title)}</div>
      <div class="po-agent">${cardSprite(o)}<span>${who}</span>${cardWhere(o)}</div>
      <div class="bar"><i style="width:${pct}%"></i></div>
    </div>`;
}

function renderPipeline(data) {
  $('#pipeIcon').textContent = data.building.icon || '🏭';
  $('#pipeTitle').textContent = data.building.name;
  $('#pipeSub').textContent =
    [data.district.name, data.building.sub].filter(Boolean).join(' · ');
  $('#pipeClock').textContent = `${data.clock} · ${data.stats.live} 在途`;

  PIPE.data = data;
  $('#pipeStations').innerHTML = data.stations.map((st) => `
    <div class="pipe-station ${st.orders.length ? 'appear' : ''}">
      <header><span>${esc(st.icon)}</span>${esc(st.name)}<span class="cnt">${st.orders.length}</span></header>
      <div class="pipe-orders">${st.orders.map(pipeOrderCard).join('') || '<div class="pipe-empty">空位</div>'}</div>
    </div>`).join('');
  renderPipeDag(data);
  applyPipeView();

  const tcs = data.tcs_running || [];
  $('#pipeTcs').innerHTML = tcs.map((task) => `
    <div class="pt">
      <div class="pt-id">${esc(task.public_id)} · ${esc(task.status)}</div>
      <div class="pt-title">${esc(task.title)}</div>
      ${(task.nodes || []).slice(0, 3).map((n) =>
        `<div class="pt-node"><span>${n.status === 'done' ? '✅' : n.status === 'running' ? '🔄' : '⏳'}</span>
          <span>${esc(n.name)}</span><span>${esc(n.display || '未指派')}</span></div>`).join('')}
    </div>`).join('') || '<div class="dim">未连接真实 TCS（只读）</div>';

  const sop = data.sop_running || [];
  $('#pipeSop').innerHTML = sop.map((r) => {
    const icon = { done: '✅', running: '🔄', waiting_agent: '🙋', failed: '⚠️' }[r.status] || '⏳';
    return `<div class="pt">
      <div class="pt-id">${icon} ${esc(r.id.split('-').slice(-1)[0])} · ${esc(r.status)}</div>
      <div class="pt-title">${esc(r.sop)}</div>
    </div>`;
  }).join('') || '<div class="dim">未连接 workbench gateway（:8790）</div>';

  $('#pipeEvents').innerHTML = (data.events || []).map((e) => `
    <div class="pe"><span>${esc(e.icon)}</span><span>${esc(e.text)}</span><span class="ts">${esc(e.clock)}</span></div>`)
    .join('') || '<div class="dim">流水线还很安静，派一张演示订单试试。</div>';
}

async function loadPipeline() {
  if (!PIPE.district) return;
  try {
    let url = `/api/pipeline?district=${encodeURIComponent(PIPE.district)}`;
    if (PIPE.building) url += `&building=${encodeURIComponent(PIPE.building)}`;
    const data = await jfetch(url);
    if (!data.ok) { toast(data.error || '无法加载流水线', true); return; }
    renderPipeline(data);
  } catch (_) { /* 保持旧画面 */ }
}

async function openPipeline(districtId, buildingId) {
  PIPE.district = districtId || S.district;
  PIPE.building = buildingId || null;
  PIPE.data = null;
  $('#pipeStations').innerHTML = '<div class="pipe-empty">加载流水线…</div>';
  const dag = $('#pipeDag');
  delete dag.dataset.fac;
  dag.innerHTML = '<div class="pipe-empty" style="margin:24px">加载工厂…</div>';
  applyPipeView();
  $('#pipeline').classList.remove('hidden');
  await loadPipeline();
  clearInterval(PIPE.timer);
  PIPE.timer = setInterval(loadPipeline, 1600);
}

function closePipeline() {
  $('#pipeline').classList.add('hidden');
  clearInterval(PIPE.timer); PIPE.timer = null;
  PIPE.district = null; PIPE.building = null;
}

async function pipeDemoOrder() {
  if (!PIPE.district) return;
  try {
    const r = await postJSON('/api/demo-order', { building_id: PIPE.building, district: PIPE.district });
    toast(`📋 已派单 ${r.order.id}「${r.order.title}」`);
    await pollOnce();
    await loadPipeline();
  } catch (e) { toast(e.message, true); }
}

/* ============================================================ 绑定事件 */
function bindEvents() {
  $('#districtTabs').addEventListener('click', (e) => {
    const info = e.target.closest('.tab-info');
    if (info) { openCompany(info.dataset.company); return; }
    const btn = e.target.closest('button[data-district]');
    if (btn) { switchDistrict(btn.dataset.district); closeDrawer(); }
  });

  $('#netSvg').addEventListener('click', (e) => {
    const node = e.target.closest('.node-group');
    if (node) { switchDistrict(node.dataset.nid); return; }
    const traveler = e.target.closest('.traveler');
    if (traveler && traveler.dataset.agent) { selectAgent(traveler.dataset.agent); return; }
    const road = e.target.closest('.road-group');
    if (road) openRoadModal(road.dataset.a, road.dataset.b, road.dataset.label);
  });

  $('#netToggle').onclick = () => {
    UI_PREF.netCollapsed = !UI_PREF.netCollapsed;
    try { localStorage.setItem('a2a_net_collapsed', UI_PREF.netCollapsed ? '1' : '0'); } catch (_) { /* ignore */ }
    applyNetCollapsed();
  };

  $('#myAgentSwitch').onclick = openMyAgentSwitch;
  $('#myAgentAccess').onclick = openAccessModal;
  $('#paneToggle').onclick = toggleLeftPane;
  $('#drawerScrim').onclick = closeDrawer;
  window.addEventListener('resize', applyLeftPane);

  $('#agentList').addEventListener('click', (e) => {
    const row = e.target.closest('[data-agent]');
    if (row) selectAgent(row.dataset.agent);
  });

  $('#btnPause').onclick = async () => {
    const paused = !(S.live && S.live.paused);
    try {
      await postJSON('/api/control', { paused });
      await pollOnce();
    } catch (e) { toast(e.message, true); }
  };

  $$('.spd').forEach((btn) => {
    btn.onclick = async () => {
      try {
        await postJSON('/api/control', { speed: Number(btn.dataset.speed) });
        await pollOnce();
      } catch (e) { toast(e.message, true); }
    };
  });

  $('#btnZoomIn').onclick = () => { S.cam.zoom = Math.min(46, S.cam.zoom * 1.25); S.follow = false; };
  $('#btnZoomOut').onclick = () => { S.cam.zoom = Math.max(6, S.cam.zoom / 1.25); S.follow = false; };
  $('#btnFit').onclick = () => { S.follow = false; fitToDistrict(S.district); clampCam(); };

  $('#inspClose').onclick = () => { S.selected = null; S.follow = false; $('#inspector').classList.add('hidden'); renderAgentList(S.live); };
  $('#inspFollow').onclick = () => {
    const a = selectedAgent();
    if (!a) return;
    S.follow = true;
    if (a.district !== S.district) switchDistrict(a.district);
    toast(`视角跟随 ${a.name}`);
  };
  $('#inspCall').onclick = () => {
    const a = selectedAgent();
    if (a) openMeet(a.id);
  };

  $('#meetClose').onclick = closeMeet;
  $('#meetHangup').onclick = () => { closeMeet(); toast('📴 会议已挂断'); };
  $('#meetClaude').onclick = () => openMeetHarness('claude');
  $('#meetDeepseek').onclick = () => openMeetHarness('deepseek');
  $('#meetSend').onclick = sendMeetText;
  $('#meetText').addEventListener('keydown', (e) => { if (e.key === 'Enter') sendMeetText(); });
  $$('#meet [data-mt]').forEach((btn) => {
    btn.onclick = async () => {
      const k = btn.dataset.mt;
      if (k === 'text') { MEET.text = true; syncMeetControls(); $('#meetText').focus(); return; }
      if (k === 'cam') {
        if (MEET.camStream) {
          disableMeetCam();
          addMeetMsg('sys', '📷 摄像头已关闭');
        } else if (await enableMeetCam()) {
          addMeetMsg('sys', '📷 摄像头已接入：仅本机预览，不上传');
        }
        return;
      }
      if (k === 'mic') {
        if (MEET.mic) stopMeetRec();
        else await startMeetRec();
        return;
      }
      MEET[k] = !MEET[k];
      syncMeetControls();
      if (k === 'voice') {
        if (!MEET.voice) stopSpeaking();
        addMeetMsg('sys', MEET.voice
          ? (MEET.ttsOk ? '🔊 agent 语音播报已开启（本地 TTS）' : '🔊 语音已开启，但本地 TTS 未就绪')
          : '🔇 agent 语音播报已关闭');
      }
    };
  });

  $('#pipeClose').onclick = closePipeline;
  $('#pipeDemo').onclick = pipeDemoOrder;
  $$('#pipeline .pipe-view button').forEach((btn) => {
    btn.onclick = () => {
      PIPE.view = btn.dataset.pv === 'board' ? 'board' : 'dag';
      try { localStorage.setItem('a2a_pipe_view', PIPE.view); } catch (_) { /* ignore */ }
      applyPipeView();
    };
  });
  $('#pipeline').addEventListener('click', (e) => { if (e.target.id === 'pipeline') closePipeline(); });
  $('#meet').addEventListener('click', (e) => { if (e.target.id === 'meet') closeMeet(); });

  $('#btnCall').onclick = () => triggerCall(null);

  $('#recList').addEventListener('click', (e) => {
    const row = e.target.closest('[data-rec]');
    if (row) openRecording(row.dataset.rec);
  });

  $('#btnNetRefresh').onclick = () => { loadNet().then(() => toast('网络信息已刷新')); };

  $('#btnFeishuOn').onclick = async () => {
    try { await connectFeishuFrom($('#feishuUrl').value.trim()); } catch (e) { toast(e.message, true); }
  };
  $('#btnFeishuOff').onclick = async () => {
    try { await disconnectFeishu(); } catch (e) { toast(e.message, true); }
  };

  $('#monClose').onclick = closeMonitor;
  $('#monitor').addEventListener('click', (e) => { if (e.target.id === 'monitor') closeMonitor(); });
  $('#monCamBtn').onclick = async () => {
    if (MON.stream) disableMonitorCam();
    else await enableMonitorCam();
  };
  $('#monFeishuBtn').onclick = toggleMonitorFeishu;
  $('#monFeishuClose').onclick = toggleMonitorFeishu;
  $('#monFeishuOn').onclick = async () => {
    try { await connectFeishuFrom($('#monFeishuUrl').value.trim()); } catch (e) { toast(e.message, true); }
  };
  $('#monFeishuOff').onclick = async () => {
    try { await disconnectFeishu(); } catch (e) { toast(e.message, true); }
  };

  $('#btnBroadcast').onclick = sendBroadcast;
  $('#broadcastText').addEventListener('keydown', (e) => { if (e.key === 'Enter') sendBroadcast(); });

  $('#modalClose').onclick = closeModal;
  $('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (!$('#monitor').classList.contains('hidden')) { closeMonitor(); return; }
      if (!$('#meet').classList.contains('hidden')) { closeMeet(); return; }
      if (!$('#pipeline').classList.contains('hidden')) { closePipeline(); return; }
      if (!$('#modal').classList.contains('hidden')) { closeModal(); return; }
      if (isNarrow() && drawerOpen) { closeDrawer(); return; }
      $('#inspector').classList.add('hidden');
      S.selected = null;
    }
  });
}

async function sendBroadcast() {
  const input = $('#broadcastText');
  const text = input.value.trim();
  if (!text) return;
  try {
    const res = await postJSON('/api/broadcast', { text });
    input.value = '';
    toast(`📡 ${res.agent} 已向世界播报`);
    await pollOnce();
  } catch (e) { toast(e.message, true); }
}

/* ============================================================ 初始化 */
function setupCanvasSize() {
  const resize = () => {
    const r = canvas.getBoundingClientRect();
    // 上限 2x：1x 在老手机（3x 屏）上会被系统放大发糊；2x 兼顾清晰度与软件绘制性能
    const dprCap = 2;
    const dpr = Math.min(dprCap, window.devicePixelRatio || 1);
    canvas.width = Math.max(1, Math.round(r.width * dpr));
    canvas.height = Math.max(1, Math.round(r.height * dpr));
  };
  new ResizeObserver(resize).observe(canvas.parentElement);
  resize();
}

function syncViewportHeight() {
  // 部分 EMUI WebView 中 100vh / html,body height:100% 会解析为 0，改用 JS 同步的像素值
  document.documentElement.style.setProperty('--vh-px', window.innerHeight + 'px');
}

async function init() {
  syncViewportHeight();
  window.addEventListener('resize', syncViewportHeight);
  if (EMBED) document.body.classList.add('embed');
  setupCanvasSize();
  setupCanvasEvents();
  bindEvents();
  applyLeftPane();
  // 先用本地缓存的地图 + 上次快照秒开画面，再静默连实时流覆盖
  const cachedWorld = loadCachedJSON(WORLD_CACHE_KEY);
  if (cachedWorld && Array.isArray(cachedWorld.districts) && cachedWorld.districts.length) {
    for (const d of cachedWorld.districts) S.maps.set(d.id, d);
    const cachedSnap = loadCachedJSON(SNAPSHOT_KEY);
    const cachedState = cachedSnap && cachedSnap.state;
    if (cachedState && Array.isArray(cachedState.agents)) {
      S.live = cachedState;
      syncAgents(cachedState);
      updatePanels(cachedState);
      applyUiFocus(cachedState);
      maybeAgentAutoCam(cachedState);
      setConn(false);
    }
    ensureBake(S.district);
    fitToDistrict(S.district);
    startFrameLoop();
    hideLoading();
  }
  try {
    const world = await jfetch('/api/world');
    for (const d of world.districts) S.maps.set(d.id, d);
    saveCachedJSON(WORLD_CACHE_KEY, world);
    ensureBake(S.district);
    if (!S.live) fitToDistrict(S.district);
    await loadNet();
    const qs = new URLSearchParams(location.search);
    const dlPipe = qs.get('pipe');
    if (qs.get('view') === 'board') PIPE.view = 'board';
    if (dlPipe && S.maps.has(dlPipe)) openPipeline(dlPipe);
    startFrameLoop();
    startStream();
    hideLoading();
  } catch (e) {
    const ld = $('#loading');
    if (ld) ld.textContent = '世界加载失败：' + e.message;
    else toast('世界加载失败：' + e.message, true);
    reportClientLog('fatal', e.message);
    setTimeout(init, 3000);
  }
}

init();

/* ============ Workbench 面板：研究所（记分板曲线）/ 档案馆（EV 图证）/ 悬赏卡（领卡-交付） ============ */
const WB_GW = `${location.protocol}//${location.hostname}:8790`;
const WB = { open: false, tab: 'lab', who: localStorage.getItem('wbWho') || '' };

async function wbFetch(path, opts) {
  const r = await fetch(WB_GW + path, opts);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
  return r.json();
}

function wbSetTab(tab) {
  WB.tab = tab;
  $$('#wbPanel .wb-tabs button').forEach((x) => x.classList.toggle('active', x.dataset.wt === tab));
  $('#wbLab').classList.toggle('hidden', tab !== 'lab');
  $('#wbArch').classList.toggle('hidden', tab !== 'arch');
  $('#wbCards').classList.toggle('hidden', tab !== 'cards');
  $('#wbDevices').classList.toggle('hidden', tab !== 'devices');
}

function wbToggle(show) {
  WB.open = show ?? !WB.open;
  $('#wbPanel').classList.toggle('hidden', !WB.open);
  if (WB.open) wbLoad();
}

function wbOpenTab(tab) {
  wbSetTab(tab);
  wbToggle(true);
}

async function wbLoad() {
  try {
    if (WB.tab === 'lab') await wbLoadLab();
    else if (WB.tab === 'arch') await wbLoadArch();
    else if (WB.tab === 'devices') await wbLoadDevices();
    else await wbLoadCards();
  } catch (e) {
    const el = $('#wbLab'); // 任意 section 报错都给出可见提示
    $$('#wbPanel .wb-section').forEach((s) => { if (!s.classList.contains('hidden')) s.innerHTML += `<div class="dim">⚠️ ${esc(e.message)}</div>`; });
  }
}

/* ---- 研究所：eval_run 曲线 + 版本史 ---- */
async function wbLoadLab() {
  const sb = await wbFetch('/api/scoreboard?limit=60');
  const bySkill = {};
  (sb.eval_runs || []).slice().reverse().forEach((r) => {
    (bySkill[r.skill] = bySkill[r.skill] || []).push(r);
  });
  const curves = Object.entries(bySkill).map(([skill, runs]) => {
    const scores = runs.map((r) => (r.score == null ? 0 : r.score));
    const w = 240, h = 44, max = Math.max(1, ...scores);
    const pts = scores.map((s, i) =>
      `${(i / Math.max(1, scores.length - 1)) * w},${h - (s / max) * (h - 6) - 3}`).join(' ');
    const last = runs[runs.length - 1];
    const passed = runs.filter((r) => r.passed).length;
    return `<div class="wb-curve">
      <svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><polyline points="${pts}"/></svg>
      <div class="wb-curve-meta">
        <b>${esc(skill)}</b>
        <span class="dim">${runs.length} 次评估 · ${passed} 全过 · 最近 ${last.score ?? 'n/a'}（${esc(last.tag)}）</span>
      </div>
    </div>`;
  }).join('') || '<div class="dim">暂无评估记录</div>';
  $('#wbCurves').innerHTML = curves;

  const vers = (sb.skill_versions || []).map((v) => `
    <div class="wb-ver"><b>${esc(v.skill)}</b> v${esc(v.version)}
      <span class="chip">${v.test_score ?? '-'}</span>
      <span class="dim">${esc(v.commit || '无提交')} · ${esc((v.created || '').slice(0, 16))}</span>
    </div>`).join('') || '<div class="dim">暂无版本记录（merge 过门禁后才会有）</div>';
  $('#wbVersions').innerHTML = vers;
}

/* ---- 档案馆：EV 条目 + 图证 ---- */
async function wbLoadArch() {
  const rows = await wbFetch('/api/evidence?limit=24');
  $('#wbEvidence').innerHTML = rows.map((e) => {
    const figs = (e.figures || []).map((f) =>
      `<img loading="lazy" src="${WB_GW}/api/evidence/figure?skill=${encodeURIComponent(e.skill)}&name=${encodeURIComponent(f)}" alt="${esc(f)}">`
    ).join('');
    return `<div class="wb-ev ${e.verified ? 'verified' : ''}">
      <div class="wb-ev-head">
        <span class="chip">${esc(e.kind)}</span>
        <b>${esc(e.claim || e.id)}</b>
        <span class="dim">${esc(e.id)} · ${esc(e.skill)}${e.verified ? ' · ✅ 已验证' : ' · 草稿'}</span>
      </div>
      ${figs ? `<div class="wb-figs">${figs}</div>` : ''}
    </div>`;
  }).join('') || '<div class="dim">暂无证据条目</div>';
}

/* ---- 悬赏卡：agent 节点领卡/交付 ---- */
async function wbLoadCards() {
  const runs = await wbFetch('/api/runs?limit=12');
  const live = runs.filter((r) => ['waiting_agent', 'running', 'failed'].includes(r.status)).slice(0, 6);
  const cards = [];
  for (const r of live) {
    let d;
    try { d = await wbFetch(`/api/runs/${r.id}`); } catch (e) { continue; }
    d.nodes.filter((n) => ['agent_ready', 'agent_working', 'failed'].includes(n.status)).forEach((n) => {
      cards.push({ run: r.id, sop: d.sop_id, name: d.name || d.sop_id, node: n });
    });
  }
  $('#wbCardsList').innerHTML = cards.map(({ run, name, node }) => `
    <div class="wb-cardrow" data-run="${esc(run)}" data-node="${esc(node.node)}">
      <div class="wb-card-head">
        <b>${esc(node.node)}</b> · ${esc(name)}
        <span class="chip">${node.status === 'agent_ready' ? '停等领卡'
          : node.status === 'agent_working' ? `${esc(node.assignee || 'agent')} 执行中` : '❌ 失败'}</span>
        <span class="dim">${esc(run)}</span>
        ${node.summary ? `<div class="wb-card-sum dim">${esc(node.summary)}</div>` : ''}
      </div>
      <div class="wb-card-act">
        ${node.status === 'agent_ready' ? '<button class="primary" data-act="claim">🙋 领卡</button>' : ''}
        ${node.status === 'agent_working' ? `
          <button class="primary" data-act="done">✅ 交付完成</button>
          <button class="ghost" data-act="fail">⚠️ 交付失败</button>` : ''}
        ${node.status === 'failed' ? '<button class="ghost" data-act="retry">🔄 重试</button>' : ''}
      </div>
    </div>`).join('') || '<div class="dim">没有停等/失败的节点（全在自动跑）</div>';
}

/* ---- 设备厂：硬件/设备类技能 manifest.check 状态（世界只读投影） ---- */
async function wbLoadDevices() {
  const data = await jfetch('/api/device-factory');
  const stats = data.stats || {};
  if (!data.available) {
    $('#wbDevicesList').innerHTML = `<div class="dim">⚠️ 设备厂离线：${esc(data.error || 'gateway 不可达')}（世界其他部分照常）</div>`;
    return;
  }
  const head = `<div class="wb-dev-sum dim">共 ${stats.total ?? (data.skills || []).length} 个设备技能 ·
    ✅ ${stats.ok ?? 0} 就绪 · ❌ ${stats.failed ?? 0} 异常 · 检查于 ${esc((data.generated_at || '').replace('T', ' ').slice(0, 19))}${data.cached ? '（缓存）' : ''}</div>`;
  const rows = (data.skills || []).map((sk) => {
    const c = sk.check || {};
    const ok = !!c.ok;
    const devs = (sk.devices || []).map((d) => `<span class="chip">${esc(d)}</span>`).join(' ');
    return `<div class="wb-dev ${ok ? 'ok' : 'fail'}">
      <div class="wb-ev-head">
        <span class="chip">${ok ? '✅ 就绪' : (c.timed_out ? '⏱ 超时' : '❌ 异常')}</span>
        <b>${esc(sk.name || sk.skill)}</b>
        <span class="dim">v${esc(sk.version || '-')} · ${esc(sk.skill)} · exit=${c.exit_code ?? '?'} · ${c.duration_ms ?? 0}ms</span>
      </div>
      <div class="wb-dev-dev">${devs || '<span class="dim">无设备声明</span>'}</div>
      ${c.summary ? `<div class="wb-dev-sum">${esc(c.summary)}</div>` : ''}
      <div class="dim wb-dev-cmd">check: <code>${esc(c.cmd || '')}</code></div>
    </div>`;
  }).join('') || '<div class="dim">未发现声明 check 的硬件/设备类技能</div>';
  $('#wbDevicesList').innerHTML = head + rows;
}

async function wbCardAction(el, act) {
  if (!WB.who) {
    WB.who = (prompt('你的署名（领卡人，将记入运行账）') || '').trim();
    if (!WB.who) return;
    localStorage.setItem('wbWho', WB.who);
  }
  const run = el.closest('.wb-cardrow').dataset.run;
  const node = el.closest('.wb-cardrow').dataset.node;
  try {
    if (act === 'retry') {
      await wbFetch(`/api/runs/${run}/nodes/${node}/retry`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ by: WB.who }),
      });
      toast(`已重试：${node}`);
    } else if (act === 'claim') {
      await wbFetch(`/api/runs/${run}/nodes/${node}/claim`,
        { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ by: WB.who }) });
      toast(`已领卡：${node}（${WB.who}）`);
    } else {
      const summary = prompt('交付说明（一句话：干了什么/结果）') || `${WB.who} 交付`;
      await wbFetch(`/api/runs/${run}/nodes/${node}/deliver`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ by: WB.who, outcome: act === 'done' ? 'done' : 'fail', summary }),
      });
      toast(act === 'done' ? `已交付：${node}` : `已记失败：${node}`);
    }
  } catch (e) { toast(`操作失败：${e.message}`); }
  wbLoadCards();
}

function wbInit() {
  const bWb = $('#badgeWb');
  if (bWb) bWb.addEventListener('click', () => wbToggle());
  const close = $('#wbClose');
  if (close) close.addEventListener('click', () => wbToggle(false));
  $$('#wbPanel .wb-tabs button').forEach((b) => b.addEventListener('click', () => {
    wbSetTab(b.dataset.wt);
    wbLoad();
  }));
  const cards = $('#wbCardsList');
  if (cards) cards.addEventListener('click', (ev) => {
    const btn = ev.target.closest('button[data-act]');
    if (btn) wbCardAction(btn, btn.dataset.act);
  });
}
wbInit();

/* ============ 业务线分页：公司=业务线 → 工作流清单 → 步骤与进度（真实 SOP 投影） ============ */
const BIZ = { open: false, level: 'lines', line: null, workflow: null, view: 'steps', data: null, loading: false, error: null,
  nodeOpen: null, nodeData: {}, nodeErr: {}, nodeLoading: {}, artOpen: {}, artData: {}, artErr: {}, artLoading: {},
  kOpen: null, kData: {}, kErr: {}, kLoading: {}, kExpanded: {}, reviewAll: {},
  reportOpen: false, reportData: null, reportErr: null, reportLoading: false };

function bizFmtTime(s) {
  return s ? String(s).replace('T', ' ').slice(0, 16) : '';
}
function bizFmtShortTime(s) {
  return s ? String(s).replace('T', ' ').slice(5, 16) : '';
}
function bizFmtDuration(sec) {
  if (sec == null) return '';
  const n = Math.max(0, Math.round(Number(sec) || 0));
  if (n < 60) return `${n} 秒`;
  const m = Math.floor(n / 60), r = n % 60;
  if (m < 60) return r ? `${m} 分 ${r} 秒` : `${m} 分`;
  const h = Math.floor(m / 60), mm = m % 60;
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`;
}
function bizTrendBars(history, compact) {
  const runs = (history || []).slice(0, 12).reverse();  // 左旧 → 右新
  if (!runs.length) return '';
  const bars = runs.map((r) => {
    const hasStats = typeof r.steps_total === 'number' && r.steps_total > 0 && typeof r.steps_done === 'number';
    const pct = hasStats ? Math.max(0, Math.min(100, Number(r.pct != null ? r.pct : Math.round(r.steps_done * 100 / r.steps_total)))) : 0;
    const h = hasStats ? Math.max(10, pct) : 8;
    const tip = `${r.id || ''} · ${r.status_label || r.status || ''} · ${hasStats ? `步骤 ${r.steps_done}/${r.steps_total}` : '步骤统计未知'} · ${bizFmtTime(r.started)}`;
    return `<span class="biz-trend-bar biz-trend-${esc(r.status || 'unknown')}${hasStats ? '' : ' nodata'}" style="height:${h}%" title="${esc(tip)}"></span>`;
  }).join('');
  return `<div class="biz-trend${compact ? ' compact' : ''}" aria-label="最近运行进度变化">${bars}</div>`;
}
function bizHistoryBlock(wf) {
  const gwOn = !!(BIZ.data && BIZ.data.gateway && BIZ.data.gateway.available);
  const hist = wf.history || [];
  if (!wf.sop_id || !wf.history_loaded) {
    const why = !wf.sop_id ? '未绑定 SOP，暂无运行历史'
      : (!gwOn ? 'gateway 离线，历史运行暂不可用' : '历史运行暂不可用（gateway 未返回运行记录）');
    return `<div class="biz-history"><div class="biz-hist-head"><b>运行历史</b></div><div class="dim biz-hist-empty">${esc(why)}</div></div>`;
  }
  if (!hist.length) {
    return `<div class="biz-history"><div class="biz-hist-head"><b>运行历史</b></div><div class="dim biz-hist-empty">暂无历史运行记录，点「跑一次」后这里会出现</div></div>`;
  }
  const rows = hist.map((r) => {
    const hasStats = typeof r.steps_total === 'number' && r.steps_total > 0 && typeof r.steps_done === 'number';
    const pct = hasStats ? Number(r.pct != null ? r.pct : Math.round(r.steps_done * 100 / r.steps_total)) : null;
    const dur = r.duration_s != null ? bizFmtDuration(r.duration_s) : '';
    return `<div class="biz-hist-row${r.current ? ' current' : ''}">
      <div class="biz-hist-main">
        <span class="chip biz-st biz-st-${esc(r.status || 'unknown')}">${esc(r.status_label || r.status || '')}</span>
        <span class="biz-hist-time">${esc(bizFmtShortTime(r.started) || '—')}</span>
        <span class="biz-hist-run">${esc(r.id || '')}</span>
        ${r.current ? '<span class="chip biz-chip lock">最新</span>' : ''}
      </div>
      <div class="biz-hist-meta dim">${hasStats ? `步骤 ${r.steps_done}/${r.steps_total}（${pct}%）` : '步骤统计未知'}${dur ? ' · 耗时 ' + esc(dur) : ''}</div>
      ${r.note ? `<div class="biz-hist-note">${esc(r.note)}</div>` : ''}
    </div>`;
  }).join('');
  return `<div class="biz-history">
    <div class="biz-hist-head"><b>运行历史</b><span class="dim">最近 ${hist.length} 次 · 进度变化（左旧 → 右新）</span></div>
    ${bizTrendBars(hist, false)}
    <div class="biz-hist-legend dim">
      <span><i class="biz-dot done"></i>完成</span><span><i class="biz-dot waiting_agent"></i>停等上工</span>
      <span><i class="biz-dot running"></i>运行中</span><span><i class="biz-dot failed"></i>失败</span>
    </div>
    <div class="biz-hist-list">${rows}</div>
  </div>`;
}
function bizRunModeLabel(m) {
  return m === 'scheduled' ? '⏰ 定时' : '▶ 手动';
}
function bizKindLabel(st) {
  if (st.approval || st.kind === 'approval') return '🔒 审批';
  return st.kind === 'script' ? '脚本' : '专家';
}
function bizPctBar(p) {
  const pct = Math.max(0, Math.min(100, Number(p && p.pct) || 0));
  return `<div class="biz-bar"><i style="width:${pct}%"></i></div>`;
}
function bizLine(id) {
  return ((BIZ.data && BIZ.data.lines) || []).find((l) => l.id === id) || null;
}
function bizWorkflow(line, id) {
  return ((line && line.workflows) || []).find((w) => w.id === id) || null;
}
function bizInEmbed() {
  return document.body.classList.contains('embed') || /[?&]embed=1(&|$)/.test(location.search);
}
function bizPreviewLink(p) {
  if (!p) return '';
  const slug = encodeURIComponent(p.slug || '');
  const path = String(p.path || 'index.html').replace(/^\/+/, '');
  const href = p.href || `/preview/${slug}/${path}`;
  const tgt = bizInEmbed() ? '' : ' target="_blank" rel="noopener"';
  const dead = p.live === false ? ' <span class="chip biz-chip off">预览服务未启动</span>' : '';
  return `<div class="biz-preview-card">
    <a class="biz-preview-link" href="${esc(href)}"${tgt} data-biz-preview="${esc(p.slug || '')}">
      <span class="biz-preview-title">🎬 ${esc(p.title || '打开预览')}</span>${dead}
      <span class="biz-preview-arrow">点开预览 →</span>
    </a>
    ${p.note ? `<div class="dim biz-preview-note">${esc(p.note)}</div>` : ''}
  </div>`;
}
function bizPreviewsHtml(previews, head) {
  const list = (previews || []).filter(Boolean);
  if (!list.length) return '';
  return `<div class="biz-previews">
    ${head ? `<div class="biz-out-label">${esc(head)}</div>` : ''}
    ${list.map(bizPreviewLink).join('')}
  </div>`;
}
function bizOpenPreview(href) {
  let modal = $('#bizPreviewModal');
  if (!modal) {
    modal = document.createElement('div');
    modal.id = 'bizPreviewModal';
    modal.className = 'biz-preview-modal hidden';
    modal.innerHTML = `<div class="biz-preview-bar">
        <button class="ghost biz-preview-back" id="bizPreviewBack">← 返回业务线</button>
        <span class="biz-preview-bar-title">预览 · 点左上返回</span>
      </div>
      <iframe id="bizPreviewFrame" class="biz-preview-frame" allow="autoplay; fullscreen; clipboard-write"></iframe>`;
    document.body.appendChild(modal);
    $('#bizPreviewBack').addEventListener('click', () => bizClosePreview(false));
    window.addEventListener('popstate', () => {
      const m = $('#bizPreviewModal');
      if (m && !m.classList.contains('hidden')) bizClosePreview(true);
    });
  }
  const frame = $('#bizPreviewFrame');
  if (frame) frame.src = href;
  modal.classList.remove('hidden');
  try { history.pushState({ bizPreview: 1 }, '', location.href); } catch (_) {}
}
function bizClosePreview(fromPop) {
  const modal = $('#bizPreviewModal');
  if (!modal || modal.classList.contains('hidden')) return;
  modal.classList.add('hidden');
  const frame = $('#bizPreviewFrame');
  if (frame) frame.src = 'about:blank';
  if (!fromPop && history.state && history.state.bizPreview) {
    try { history.back(); } catch (_) {}
  }
}
function bizReviewArtItem(a) {
  const nodeId = a.step_id || '';
  const key = bizArtKey(nodeId, a.path);
  const open = !!BIZ.artOpen[key];
  const canPreview = a.previewable !== false;
  let body = '';
  if (open) {
    if (BIZ.artLoading[key]) body = `<div class="biz-art-body dim">读取中…</div>`;
    else if (BIZ.artErr[key]) body = `<div class="biz-art-body err">⚠️ ${esc(BIZ.artErr[key])}</div>`;
    else if (BIZ.artData[key]) {
      const ad = BIZ.artData[key];
      const lines = ad.lines_total ? ` · ${ad.lines_total} 行` : '';
      body = `<div class="biz-art-body">
        <div class="dim biz-art-meta">${esc(ad.path)} · ${bizFmtBytes(ad.size)}${lines}${ad.truncated ? ` · 仅预览前 ${esc((ad.content || '').length)} 字（共 ${esc(ad.chars_total)} 字）` : ''}</div>
        ${bizArtifactHtml(ad)}
      </div>`;
    }
  }
  return `<div class="biz-art-item biz-review-art">
    <button class="biz-art-btn${open ? ' open' : ''}" data-biz-art="${esc(a.path)}" data-biz-art-node="${esc(nodeId)}" ${canPreview ? '' : 'disabled'}>
      <span class="biz-art-name">${canPreview ? '📄' : '📦'} ${esc(a.path)}</span>
      <span class="dim biz-art-size">${a.step_name ? esc(a.step_name) + ' · ' : ''}${bizFmtBytes(a.size)}${open ? ' ▴' : ' ▾'}</span>
    </button>${body}
  </div>`;
}
function bizReviewHtml(st) {
  const arts = st.review_artifacts || [];
  const prevs = (st.review_previews && st.review_previews.length) ? st.review_previews : (st.previews || []);
  if (!arts.length && !prevs.length) return '';
  const expanded = !!BIZ.reviewAll[st.id];
  const shown = expanded ? arts : arts.slice(0, 5);
  const rest = arts.length - shown.length;
  const more = arts.length > 5
    ? `<button class="ghost biz-review-more" data-biz-review-more="${esc(st.id)}">${expanded ? '收起 ▴' : `展开其余 ${rest} 项 ▾`}</button>`
    : '';
  return `<div class="biz-review">
    <div class="biz-review-head">📄 待审产出 <span class="dim">点文件展开内容</span></div>
    ${prevs.length ? bizPreviewsHtml(prevs, '') : ''}
    ${arts.length ? `<div class="biz-art-list">${shown.map(bizReviewArtItem).join('')}</div>${more}` : ''}
  </div>`;
}
async function bizAutoOpenReview(stepId) {
  const line = bizLine(BIZ.line);
  const wf = line ? bizWorkflow(line, BIZ.workflow) : null;
  const st = wf ? (wf.steps || []).find((s) => s.id === stepId) : null;
  if (!st) return;
  const first = (st.review_artifacts || []).find((a) => a.previewable !== false);
  if (first) {
    const key = bizArtKey(first.step_id, first.path);
    if (!BIZ.artOpen[key]) await bizToggleArtifact(first.step_id, first.path);
  }
  const body = $('#bizBody');
  if (body) requestAnimationFrame(() => {
    const box = body.querySelector('.biz-step .biz-approval-box') || body.querySelector('.biz-approval-box');
    if (box) { try { box.scrollIntoView({ block: 'start' }); } catch (_) { box.scrollIntoView(); } }
  });
}

function bizOpen(lineId) {
  BIZ.open = true;
  window.__bizOpen = true;
  if (lineId) { BIZ.level = 'workflows'; BIZ.line = lineId; BIZ.workflow = null; }
  $('#bizPanel').classList.remove('hidden');
  const btn = $('#bizTab');
  if (btn) btn.classList.add('active');
  if (!BIZ.data) BIZ.level = BIZ.level || 'lines';
  bizRender();
  bizLoad(false);
}
function bizClose() {
  BIZ.open = false;
  window.__bizOpen = false;
  $('#bizPanel').classList.add('hidden');
  const btn = $('#bizTab');
  if (btn) btn.classList.remove('active');
}
function bizSetLevel(level, line, workflow) {
  BIZ.level = level;
  BIZ.line = line || null;
  BIZ.workflow = workflow || null;
  BIZ.view = 'steps';
  BIZ.nodeOpen = null;
  BIZ.kOpen = null;
  BIZ.reportOpen = false;
  BIZ.reportData = null;
  BIZ.reportErr = null;
  BIZ.reportLoading = false;
  bizRender();
  const body = $('#bizBody');
  if (body) body.scrollTop = 0;
  if (level === 'steps' && workflow && body) {
    const box = body.querySelector('.biz-step .biz-approval-box') || body.querySelector('.biz-step.biz-st-agent_ready') || body.querySelector('.biz-approval-box');
    if (box) requestAnimationFrame(() => { try { box.scrollIntoView({ block: 'center' }); } catch (_) { box.scrollIntoView(); } });
  }
}
function bizSetView(view) {
  BIZ.view = view === 'history' ? 'history' : 'steps';
  BIZ.nodeOpen = null;
  bizRender();
  const body = $('#bizBody');
  if (body) body.scrollTop = 0;
}

async function bizLoad(force) {
  BIZ.loading = true;
  BIZ.error = null;
  try {
    const data = await jfetch('/api/business-lines' + (force ? '?refresh=1' : ''));
    BIZ.data = data;
  } catch (e) {
    BIZ.error = e.message || String(e);
  } finally {
    BIZ.loading = false;
    if (BIZ.open) bizRender();
  }
}

function bizRenderLines() {
  const data = BIZ.data;
  const gw = data.gateway || {};
  const rules = data.rules || {};
  const modes = rules.run_modes || {};
  const legend = `<div class="biz-legend">
      <span class="chip">⏰ 定时：对内低风险</span>
      <span class="chip">▶ 手动：页面「跑一次」</span>
      <span class="chip">🔒 审批：对外动作停下等饲主</span>
      <span class="dim">点业务线 → 看工作流 → 再点进去看步骤与进度</span>
    </div>`;
  const gwNote = gw.available
    ? `<div class="biz-gw ok">● gateway 在线 · 真实 SOP 运行进度</div>`
    : `<div class="biz-gw off">● gateway 离线${gw.error ? '：' + esc(gw.error) : ''} · 仅展示注册表，进度暂不可用</div>`;
  const pend = [];
  (data.lines || []).forEach((l) => (l.pending_approvals || []).forEach((pa) => pend.push({ line_id: l.id, line_name: l.name, ...pa })));
  const pendHtml = pend.length
    ? `<div class="biz-approval-box biz-pending-banner">
        <div class="biz-approval-hint">⏳ 有 ${pend.length} 个步骤等你审批，点下面直达：</div>
        <div class="biz-approval-btns">${pend.map((x) => `<button class="primary biz-approve-jump" data-biz-jump-line="${esc(x.line_id)}" data-biz-jump-wf="${esc(x.workflow_id)}" data-biz-jump-step="${esc(x.step_id || '')}">${esc(x.line_name)} · ${esc(x.workflow_name)} · ${esc(x.step_name)}${x.review_count ? `（${x.review_count} 项待审产出）` : ''} →</button>`).join('')}</div>
      </div>`
    : '';
  const cards = (data.lines || []).map((l) => {
    const connected = l.status === 'connected';
    const p = l.progress || {};
    const exp = l.expert;
    const expertHtml = exp
      ? `<div class="biz-line-expert">🧑‍🏫 ${esc(exp.name)} · ${esc(exp.role)}</div>`
      : `<div class="biz-line-expert dim">条线专家：待接入</div>`;
    const foot = connected
      ? `<div class="biz-line-meta"><span>${l.workflow_count} 条工作流</span>${l.next_schedule ? `<span>⏰ 下次 ${esc(l.next_schedule.workflow_name || '')} ${esc(l.next_schedule.next_run_label || '')}</span>` : ''}<span>步骤 ${p.steps_done || 0}/${p.steps_total || 0}</span>${p.last_activity ? `<span>最近 ${esc(bizFmtTime(p.last_activity))}</span>` : ''}</div>
         ${bizPctBar(p)}`
      : `<div class="biz-line-meta"><span>${esc(l.note || '未接入，后续按需启动')}</span></div>`;
    return `<div class="biz-line-card ${connected ? 'connected' : 'pending'}" role="button" tabindex="0" data-line="${esc(l.id)}">
      <div class="biz-line-head">
        <span class="biz-ico">${esc(l.icon || '🏢')}</span>
        <b>${esc(l.name)}</b>
        <span class="chip biz-chip ${connected ? 'on' : 'off'}">${connected ? '已接通' : '未接入'}</span>
        ${(l.pending_approvals || []).length ? `<span class="chip biz-chip approval">⏳ ${l.pending_approvals.length} 项待你审批</span>` : ''}
      </div>
      <div class="biz-line-sum">${esc(l.summary || '')}</div>
      ${expertHtml}
      ${foot}
    </div>`;
  }).join('');
  return `<div class="biz-top">${gwNote}${pendHtml}${rules.note ? `<div class="dim biz-rule">${esc(rules.note)}</div>` : ''}${legend}</div>
    <div class="biz-grid">${cards || '<div class="dim">暂无业务线</div>'}</div>`;
}

function bizKnowledgeKey(path) {
  return `${BIZ.line}::${path}`;
}
function bizKnowledgeBlock(line) {
  const files = line.knowledge_files || [];
  const dirs = line.knowledge_dirs || [];
  const refs = line.knowledge_refs || [];
  if (!dirs.length && !refs.length) return '';
  const lid = line.id || BIZ.line || '';
  const expanded = !!BIZ.kExpanded[lid];
  const refTxt = refs.length ? ` · 可参考 ${refs.map((r) => r.name).join('、')}（只读）` : '';
  if (!files.length) {
    return `<div class="biz-knowledge"><div class="biz-hist-head"><b>📚 知识库文件</b><span class="dim">${esc(dirs.join('、'))} 暂无文件${esc(refTxt)}</span></div></div>`;
  }
  const toggle = `<button class="biz-knowledge-toggle" data-biz-ktoggle="1" aria-expanded="${expanded}">
      <b>📚 知识库文件</b>
      <span class="dim">${files.length} 个 · 本线 ${esc(dirs.join('、'))}${esc(refTxt)} · ${expanded ? '点收起 ▴' : '点展开 ▾'}</span>
    </button>`;
  if (!expanded) {
    return `<div class="biz-knowledge collapsed"><div class="biz-hist-head">${toggle}</div></div>`;
  }
  const rows = files.map((f) => {
    const key = bizKnowledgeKey(f.path);
    const open = BIZ.kOpen === key;
    const canPreview = f.previewable !== false;
    let body = '';
    if (open) {
      if (BIZ.kLoading[key]) body = `<div class="biz-art-body dim">读取中…</div>`;
      else if (BIZ.kErr[key]) body = `<div class="biz-art-body err">⚠️ ${esc(BIZ.kErr[key])}</div>`;
      else if (BIZ.kData[key]) {
        const ad = BIZ.kData[key];
        const lines = ad.lines_total ? ` · ${ad.lines_total} 行` : '';
        body = `<div class="biz-art-body">
          <div class="dim biz-art-meta">${esc(ad.path)} · ${bizFmtBytes(ad.size)}${lines} · 更新 ${esc(bizFmtTime(ad.mtime || f.mtime))}${ad.truncated ? ` · 仅预览前 ${esc((ad.content || '').length)} 字（共 ${esc(ad.chars_total)} 字）` : ''}</div>
          ${bizArtifactHtml(ad)}
        </div>`;
      }
    }
    const refChip = f.ref ? `<span class="chip biz-know-ref">${esc(f.source_line_name || '参考')}</span>` : '';
    return `<div class="biz-art-item">
      <button class="biz-art-btn${open ? ' open' : ''}" data-biz-kfile="${esc(f.path)}" ${canPreview ? '' : 'disabled'}>
        <span class="biz-art-name">${refChip}${canPreview ? '📄' : '📦'} ${esc(f.path)}</span>
        <span class="dim biz-art-size">${bizFmtBytes(f.size)} · ${esc(bizFmtShortTime(f.mtime))}${open ? ' ▴' : ' ▾'}</span>
      </button>${body}
    </div>`;
  }).join('');
  return `<div class="biz-knowledge">
    <div class="biz-hist-head">${toggle}</div>
    <div class="biz-art-list">${rows}</div>
  </div>`;
}

function bizRenderWorkflows(line) {
  const connected = line.status === 'connected';
  const exp = line.expert;
  const banner = `<div class="biz-banner">
      <button class="biz-back" data-biz-back="lines">← 业务线</button>
      <div class="biz-line-head">
        <span class="biz-ico">${esc(line.icon || '🏢')}</span>
        <h3>${esc(line.name)}</h3>
        <span class="chip biz-chip ${connected ? 'on' : 'off'}">${connected ? '已接通' : '未接入'}</span>
      </div>
      <p class="biz-desc">${esc(line.summary || '')}</p>
      ${exp ? `<div class="biz-meta-row"><span class="chip">🧑‍🏫 ${esc(exp.name)}</span><span class="dim">${esc(exp.role)}</span></div>` : ''}
      <div class="biz-meta-row">${(line.knowledge_dirs || []).length
        ? (line.knowledge_dirs || []).map((d) => `<span class="chip">📁 ${esc(d)}</span>`).join('')
        : '<span class="chip dim">📁 未接入 · 不预建知识目录</span>'}
        ${(line.knowledge_refs || []).length
          ? `<span class="chip biz-ref-chip">🔗 可参考：${esc((line.knowledge_refs || []).map((r) => r.name).join('、'))}（只读素材）</span>` : ''}
        ${(line.skills || []).map((s) => `<span class="chip dim">🧩 ${esc(s)}</span>`).join('')}</div>
      ${connected ? `<div class="biz-meta-row"><span>步骤 ${(line.progress || {}).steps_done || 0}/${(line.progress || {}).steps_total || 0}</span>
        ${(line.progress || {}).last_activity ? `<span>最近运行 ${esc(bizFmtTime(line.progress.last_activity))}</span>` : ''}</div>${bizPctBar(line.progress || {})}` : ''}
      ${line.note ? `<div class="biz-note dim">${esc(line.note)}</div>` : ''}
    </div>`;
  const wfs = line.workflows || [];
  if (!wfs.length) {
    return banner + `<div class="biz-empty">该业务线尚未接入：${esc(line.note || '暂未配置工作流，后续按需启动。')}<br>
      <span class="dim">知识库只在启动时认领已有知识域，不提前建空目录</span></div>`;
  }
  const cards = wfs.map((w) => {
    const p = w.progress || {};
    const lr = p.last_run;
    return `<div class="biz-wf-card${(w.pending_approvals || []).length ? ' pending-approval' : ''}" role="button" tabindex="0" data-wf="${esc(w.id)}">
      <div class="biz-wf-head">
        <b>${esc(w.name)}</b>
        <span class="chip">${bizRunModeLabel(w.run_mode)}</span>
        ${w.has_approval ? '<span class="chip biz-chip lock">🔒 含对外审批</span>' : ''}
        ${(w.pending_approvals || []).length ? `<span class="chip biz-chip approval">⏳ 待你审批：${esc(w.pending_approvals.map((x) => x.name).join('、'))}</span>` : ''}
        <span class="chip biz-st biz-st-${esc(p.status || 'unknown')}">${esc(p.status_label || '')}</span>
      </div>
      <div class="biz-wf-desc dim">${esc(w.desc || '')}</div>
      <div class="biz-wf-meta">
        <span>触发：${esc(w.trigger || '—')}</span>${w.schedule_label ? `<span>⏰ 定时：${esc(w.schedule_label)}${w.next_run_label ? ' · 下次 ' + esc(w.next_run_label) : ''}</span>` : ''}
        <span>${w.sop_id ? 'SOP：' + esc(w.sop_id) : '未绑定 SOP（专家手动）'}</span>
        <span>步骤 ${p.steps_done || 0}/${p.steps_total || 0}</span>
        ${lr ? `<span>最近运行：${esc(lr.id || '')} · ${esc(lr.status_label || lr.status || '')} ${esc(bizFmtTime(lr.started))}</span>` : ''}
      </div>
      ${(w.history_loaded && (w.history || []).length) ? `<div class="biz-wf-hist">${bizTrendBars(w.history, true)}<span class="dim">最近 ${w.history.length} 次运行 · 点开看历史</span></div>` : ''}
      ${bizPctBar(p)}
    </div>`;
  }).join('');
  return banner + bizKnowledgeBlock(line) + `<div class="biz-wf-list">${cards}</div>`;
}

/* ---- 轻量 Markdown 渲染（无外部依赖；先转义再排版，防 XSS） ---- */
function mdInline(raw) {
  const codes = [];
  let s = esc(raw);
  s = s.replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000C${codes.length - 1}\u0000`; });
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+|\/[^\s)]*|#[^\s)]*)\)/g,
    (_, t, u) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`);
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/__([^_]+)__/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
  s = s.replace(/\u0000C(\d+)\u0000/g, (_, i) => `<code>${codes[Number(i)]}</code>`);
  return s;
}
function renderMarkdown(md) {
  const text = String(md ?? '').replace(/\r\n?/g, '\n');
  const lines = text.split('\n');
  const out = [];
  let i = 0;
  let para = [];
  const flush = () => {
    if (para.length) {
      out.push(`<p>${para.map(mdInline).join('<br>')}</p>`);
      para = [];
    }
  };
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^\s*(```|~~~)\s*([\w+-]*)\s*$/);
    if (fence) {
      flush();
      const code = [];
      i += 1;
      while (i < lines.length && !new RegExp('^\\s*' + fence[1]).test(lines[i])) {
        code.push(lines[i]);
        i += 1;
      }
      i += 1;
      out.push(`<pre class="md-code"><code>${esc(code.join('\n'))}</code></pre>`);
      continue;
    }
    if (!line.trim()) { flush(); i += 1; continue; }
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      flush();
      const lv = Math.min(6, h[1].length);
      out.push(`<h${lv}>${mdInline(h[2].trim())}</h${lv}>`);
      i += 1;
      continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flush(); out.push('<hr>'); i += 1; continue; }
    if (line.includes('|') && i + 1 < lines.length &&
        /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(lines[i + 1])) {
      flush();
      const parseRow = (ln) => ln.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => mdInline(c.trim()));
      const head = parseRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
        rows.push(parseRow(lines[i]));
        i += 1;
      }
      out.push(`<div class="md-table-wrap"><table><thead><tr>${head.map((c) => `<th>${c}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
      continue;
    }
    if (/^\s*>\s?/.test(line)) {
      flush();
      const q = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        q.push(lines[i].replace(/^\s*>\s?/, ''));
        i += 1;
      }
      out.push(`<blockquote>${renderMarkdown(q.join('\n'))}</blockquote>`);
      continue;
    }
    const li = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
    if (li) {
      flush();
      const ordered = /\d/.test(li[2]);
      const tag = ordered ? 'ol' : 'ul';
      const items = [];
      while (i < lines.length) {
        const m = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
        if (!m) break;
        items.push(`<li>${mdInline(m[3].trim())}</li>`);
        i += 1;
      }
      out.push(`<${tag}>${items.join('')}</${tag}>`);
      continue;
    }
    para.push(line.trim());
    i += 1;
  }
  flush();
  return out.join('');
}
function bizArtifactHtml(ad) {
  const p = String(ad.path || '').toLowerCase();
  if (p.endsWith('.md') || p.endsWith('.markdown')) {
    return `<div class="md-render biz-md-render">${renderMarkdown(ad.content || '')}</div>`;
  }
  return `<pre class="biz-pre biz-art-pre">${esc(ad.content || '')}</pre>`;
}

function bizFmtBytes(n) {
  const v = Number(n) || 0;
  if (v < 1024) return `${v} B`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
  return `${(v / 1024 / 1024).toFixed(2)} MB`;
}
function bizNodeKey(nodeId) {
  return `${BIZ.line}/${BIZ.workflow}/${nodeId}`;
}
function bizArtKey(nodeId, path) {
  return `${bizNodeKey(nodeId)}::${path}`;
}
function bizNodeOutputHtml(st) {
  const key = bizNodeKey(st.id);
  if (BIZ.nodeLoading[key]) return `<div class="biz-node-out dim">正在读取节点产出…</div>`;
  if (BIZ.nodeErr[key]) return `<div class="biz-node-out err">⚠️ ${esc(BIZ.nodeErr[key])}</div>`;
  const d = BIZ.nodeData[key];
  if (!d) return '';
  const n = d.node || {};
  const run = d.run || {};
  const metas = [];
  if (run.id) metas.push(`运行 ${run.id}${run.current ? '（最新）' : ''}`);
  if (n.attempt) metas.push(`第 ${n.attempt} 次尝试`);
  if (n.exit_code != null) metas.push(`退出码 ${n.exit_code}`);
  if (n.finished) metas.push(`完成 ${bizFmtTime(n.finished)}`);
  const logHtml = n.log
    ? `<div class="biz-out-label">执行日志</div><pre class="biz-pre">${esc(n.log)}</pre>`
    : '';
  const arts = d.artifacts || [];
  const artHtml = arts.map((a) => {
    const ak = bizArtKey(st.id, a.path);
    const open = BIZ.artOpen[ak];
    const canPreview = a.previewable !== false;
    const label = `${canPreview ? '📄' : '📦'} ${esc(a.path)}`;
    let body = '';
    if (open) {
      if (BIZ.artLoading[ak]) body = `<div class="biz-art-body dim">读取中…</div>`;
      else if (BIZ.artErr[ak]) body = `<div class="biz-art-body err">⚠️ ${esc(BIZ.artErr[ak])}</div>`;
      else if (BIZ.artData[ak]) {
        const ad = BIZ.artData[ak];
        const lines = ad.lines_total ? ` · ${ad.lines_total} 行` : '';
        body = `<div class="biz-art-body">
          <div class="dim biz-art-meta">${esc(ad.path)} · ${bizFmtBytes(ad.size)}${lines}${ad.truncated ? ` · 仅预览前 ${esc((ad.content || '').length)} 字（共 ${esc(ad.chars_total)} 字）` : ''}</div>
          ${bizArtifactHtml(ad)}
        </div>`;
      }
    }
    return `<div class="biz-art-item">
      <button class="biz-art-btn${open ? ' open' : ''}" data-biz-art="${esc(a.path)}" data-biz-art-node="${esc(st.id)}" ${canPreview ? '' : 'disabled'}>
        <span class="biz-art-name">${label}</span><span class="dim biz-art-size">${bizFmtBytes(a.size)}${open ? ' ▴' : ' ▾'}</span>
      </button>${body}
    </div>`;
  }).join('');
  const emptyArt = !arts.length
    ? `<div class="dim biz-out-empty">${d.outputs_configured ? '本次运行没有找到落盘中间产出' : '该节点未配置产出白名单'}${d.date ? `（日期 ${esc(d.date)}）` : ''}</div>`
    : '';
  return `<div class="biz-node-out">
    <div class="dim biz-out-meta">${esc(metas.join(' · '))}</div>
    ${logHtml}
    ${arts.length ? `<div class="biz-out-label">中间产出（${arts.length}）</div><div class="biz-art-list">${artHtml}</div>` : ''}
    ${emptyArt}
  </div>`;
}
async function bizLoadReport() {
  if (!BIZ.line || !BIZ.workflow) return;
  BIZ.reportLoading = true;
  BIZ.reportErr = null;
  bizRenderKeepScroll();
  try {
    const url = `/api/business-lines/${encodeURIComponent(BIZ.line)}/workflows/${encodeURIComponent(BIZ.workflow)}/report`;
    BIZ.reportData = await jfetch(url);
  } catch (e) {
    BIZ.reportErr = e.message || String(e);
  } finally {
    BIZ.reportLoading = false;
  }
  bizRenderKeepScroll();
}
async function bizToggleReport() {
  if (BIZ.reportOpen) {
    BIZ.reportOpen = false;
    bizRenderKeepScroll();
    return;
  }
  BIZ.reportOpen = true;
  BIZ.view = 'steps';
  BIZ.reportData = null;
  await bizLoadReport();
}
function bizReportHtml() {
  const head = `<div class="biz-report-head"><b>📋 成果汇报</b><span class="dim">最近一次运行的关键产出汇总 · Markdown 渲染</span><button class="ghost biz-report-close" data-biz-report="1">收起</button></div>`;
  if (BIZ.reportLoading && !BIZ.reportData) {
    return `<div class="biz-report">${head}<div class="dim biz-report-loading">正在整理汇报…</div></div>`;
  }
  if (BIZ.reportErr) {
    return `<div class="biz-report">${head}<div class="err biz-report-err">⚠️ ${esc(BIZ.reportErr)}</div></div>`;
  }
  const d = BIZ.reportData;
  if (!d || !d.ok) return `<div class="biz-report">${head}<div class="dim biz-report-empty">暂无成果汇报</div></div>`;
  const run = d.run || {};
  const meta = `运行 ${esc(run.id || '—')} · ${esc(run.status_label || '')} · 步骤 ${run.steps_done ?? 0}/${run.steps_total ?? 0} · 开始 ${esc(bizFmtTime(run.started))}${run.duration_s != null ? ' · 耗时 ' + esc(bizFmtDuration(run.duration_s)) : ''}`;
  const ico = { done: '✅', failed: '❌', agent_ready: '⏳', agent_working: '⏳', ready: '○', pending: '○', todo: '○' };
  const steps = (d.steps || []).map((st) => `<li class="biz-report-step biz-st-${esc(st.status || 'unknown')}">
      <span class="biz-rep-ico">${ico[st.status] || '○'}</span><b>${esc(st.name)}</b>
      <span class="chip biz-st biz-st-${esc(st.status || 'unknown')}">${esc(st.status_label || st.status || '')}</span>
      ${st.summary ? `<span class="dim">${esc(st.summary)}</span>` : ''}
    </li>`).join('');
  const docs = (d.documents || []).map((doc, idx) => `<details class="biz-report-doc" ${idx === 0 ? 'open' : ''}>
      <summary><b>${esc(doc.name || doc.path)}</b><span class="dim"> ${esc(doc.step_name || '')} · ${esc(doc.path)} · ${bizFmtBytes(doc.size)}${doc.truncated ? ` · 仅展示前 ${esc(doc.content.length)} 字（共 ${esc(doc.chars_total)} 字）` : ''}</span></summary>
      <div class="md-render biz-md-render">${renderMarkdown(doc.content || '')}</div>
    </details>`).join('');
  const docPaths = new Set((d.documents || []).map((x) => x.path));
  const others = (d.files || []).filter((f) => !docPaths.has(f.path)).map((f) => `<li><code>${esc(f.path)}</code> <span class="dim">${esc(f.step_name || '')} · ${bizFmtBytes(f.size)}</span></li>`).join('');
  const empty = d.empty_reason ? `<div class="dim biz-report-empty">${esc(d.empty_reason)}</div>` : '';
  return `<div class="biz-report">
    ${head}
    <div class="biz-report-meta dim">${meta}</div>
    ${run.note ? `<div class="biz-report-note dim">${esc(run.note)}</div>` : ''}
    <div class="biz-report-sec"><div class="biz-out-label">步骤摘要（${(d.steps || []).length}）</div><ul class="biz-report-steps">${steps || '<li class="dim">暂无步骤</li>'}</ul></div>
    <div class="biz-report-sec"><div class="biz-out-label">汇报正文（${(d.documents || []).length} 份文档 · 已渲染）</div>
      ${docs ? `<div class="biz-report-docs">${docs}</div>` : empty}
    </div>
    ${others ? `<div class="biz-report-sec"><div class="biz-out-label">其他产出文件（${(d.files || []).length - (d.documents || []).length}）</div><ul class="biz-report-files">${others}</ul></div>` : ''}
  </div>`;
}

function bizRenderSteps(line, wf) {
  const p = wf.progress || {};
  const lr = p.last_run;
  const runHint = wf.runnable
    ? (wf.has_approval ? '内部步骤自动上工；对外审批步骤停下等你在步骤卡点「通过 / 驳回」，不会自动对外发布' : '内部低风险步骤自动上工，由 gateway 开一次 SOP 运行')
    : (wf.run_blocked_reason || '暂不可运行');
  const runBtn = `<button class="primary biz-run-btn" data-biz-run="1" ${wf.runnable ? '' : 'disabled'}>▶ 跑一次</button>`;
  const lastLine = lr
    ? `<div class="biz-lastrun dim">最近运行：${esc(lr.id || '')} · ${esc(lr.status_label || lr.status || '')}${lr.started ? ' · 开始 ' + esc(bizFmtTime(lr.started)) : ''}${lr.finished ? ' · 结束 ' + esc(bizFmtTime(lr.finished)) : ''}${lr.note ? ' · ' + esc(lr.note) : ''}</div>`
    : '';
  const view = BIZ.view === 'history' ? 'history' : 'steps';
  const histCount = wf.history_loaded ? (wf.history || []).length : '—';
  const tabs = `<div class="biz-subtabs" role="tablist" aria-label="工作流视图">
      <button class="biz-subtab ${view === 'steps' ? 'active' : ''}" role="tab" aria-selected="${view === 'steps'}" data-biz-view="steps">📋 步骤与进度 <span class="count">${p.steps_done || 0}/${p.steps_total || 0}</span></button>
      <button class="biz-subtab ${view === 'history' ? 'active' : ''}" role="tab" aria-selected="${view === 'history'}" data-biz-view="history">🕘 运行历史 <span class="count">${histCount}</span></button>
    </div>`;
  const banner = `<div class="biz-banner">
      <button class="biz-back" data-biz-back="workflows">← ${esc(line.name)}</button>
      <div class="biz-line-head">
        <span class="biz-ico">${esc(line.icon || '🏢')}</span>
        <h3>${esc(wf.name)}</h3>
        <span class="chip">${bizRunModeLabel(wf.run_mode)}</span>
        ${wf.has_approval ? '<span class="chip biz-chip lock">🔒 含对外审批</span>' : ''}
        <span class="chip biz-st biz-st-${esc(p.status || 'unknown')}">${esc(p.status_label || '')}</span>
      </div>
      ${tabs}
      <p class="biz-desc">${esc(wf.desc || '')}</p>
      <div class="biz-meta-row">
        <span>触发：${esc(wf.trigger || '—')}</span>
        <span>${wf.sop_id ? 'SOP：' + esc(wf.sop_id) : '未绑定 SOP（由条线专家手动执行）'}</span>
        <span>步骤 ${p.steps_done || 0}/${p.steps_total || 0}</span>
      </div>
      ${bizPctBar(p)}
      ${lastLine}
      ${(wf.previews || []).length ? `<div class="biz-wf-previews">${bizPreviewsHtml(wf.previews, '🎬 当前预览（手机点开直接看）')}</div>` : ''}
      ${(wf.pending_approvals || []).length ? `<div class="biz-approval-box biz-pending-banner"><div class="biz-approval-hint">⏳ 待你审批：${esc(wf.pending_approvals.map((x) => x.name).join('、'))}（下方对应步骤卡里可直接点开待审产出与预览，再点「通过 / 驳回」）</div></div>` : ''}
      <div class="biz-report-entry">
        <button class="primary biz-report-btn" data-biz-report="1">${BIZ.reportOpen ? '▴ 收起成果汇报' : '📋 成果汇报'}</button>
        <span class="dim">把最近一次运行的关键产出汇总成一份可读汇报（Markdown 渲染），不用逐个节点翻文件</span>
      </div>
      <div class="biz-run-row">${runBtn}<span class="dim">${esc(runHint)}</span></div>
    </div>`;
  const steps = (wf.steps || []).map((st, i) => {
    const status = st.status || 'todo';
    const pendingApproval = !!st.approval_pending || (st.approval && status === 'agent_ready' && !st.approved_by);
    const reviewHtml = pendingApproval ? bizReviewHtml(st) : '';
    const hasReview = !!reviewHtml;
    const approveActs = pendingApproval
      ? `<div class="biz-approval-box">
          <div class="biz-approval-hint">🔒 这一步是对外动作，需要你验收后才会执行：</div>
          ${reviewHtml || '<div class="dim biz-review-empty">本步骤还没有待审文件；通过后才会执行并落盘产出。</div>'}
          <div class="biz-approval-btns">
            <button class="primary biz-approve-btn" data-biz-action="approve" data-biz-act-node="${esc(st.id)}">✅ 通过</button>
            <button class="ghost biz-reject-btn" data-biz-action="reject" data-biz-act-node="${esc(st.id)}">❌ 驳回</button>
          </div>
        </div>`
      : (st.approval && st.approved_by && status !== 'done'
        ? `<div class="biz-approval-done">✅ 已由 ${esc(st.approved_by)} 批准${st.approved_at ? ' · ' + esc(bizFmtTime(st.approved_at)) : ''}，等待自动执行</div>`
        : '');
    const retryAct = status === 'failed'
      ? `<button class="ghost biz-retry-btn" data-biz-action="retry" data-biz-act-node="${esc(st.id)}">🔄 重试</button>`
      : '';
    return `<div class="biz-step biz-st-${esc(status)} ${st.approval ? 'approval' : ''}">
      <div class="biz-step-dot">${status === 'done' ? '✓' : (status === 'failed' ? '!' : i + 1)}</div>
      <div class="biz-step-main">
        <div class="biz-step-head">
          <b>${esc(st.name)}</b>
          <span class="chip">${bizKindLabel(st)}</span>
          <span class="chip biz-st biz-st-${esc(status)}">${esc(st.status_label || status)}</span>
        </div>
        <div class="biz-step-meta dim">技能：${esc(st.skill || '—')}${st.assignee ? ' · 执行：' + esc(st.assignee) : ''}${st.finished ? ' · 完成 ' + esc(bizFmtTime(st.finished)) : ''}</div>
        <div class="biz-step-acc">验收：${esc(st.acceptance || '—')}</div>
        ${st.summary ? `<div class="biz-step-sum">${esc(st.summary)}</div>` : ''}
        ${(st.previews || []).length ? `<div class="biz-step-previews">${bizPreviewsHtml(st.previews, '🎬 预览（点开直接看）')}</div>` : ''}
        ${approveActs}
        <div class="biz-step-actions">
          ${retryAct}
          <button class="biz-node-toggle${BIZ.nodeOpen === st.id ? ' open' : ''}" data-biz-node="${esc(st.id)}" aria-expanded="${BIZ.nodeOpen === st.id}">${BIZ.nodeOpen === st.id ? '▴ 收起产出' : '▾ 查看产出'}</button>
        </div>
        ${BIZ.nodeOpen === st.id ? bizNodeOutputHtml(st) : ''}
      </div>
    </div>`;
  }).join('');
  const reportHtml = (BIZ.reportOpen && view !== 'history') ? bizReportHtml() : '';
  const content = view === 'history'
    ? bizHistoryBlock(wf)
    : reportHtml + `<div class="biz-steps">${steps || '<div class="dim">暂无步骤</div>'}</div>`;
  return banner + content;
}

function bizRender() {
  const panel = $('#bizPanel');
  if (!panel || panel.classList.contains('hidden')) return;
  const title = $('#bizTitle');
  const sub = $('#bizSub');
  const body = $('#bizBody');
  if (BIZ.error) {
    title.textContent = '业务线';
    sub.textContent = '加载失败';
    body.innerHTML = `<div class="biz-empty">⚠️ ${esc(BIZ.error)}<br><button class="mini" id="bizRetry">重试</button></div>`;
    const retry = $('#bizRetry');
    if (retry) retry.onclick = () => bizLoad(true);
    return;
  }
  if (!BIZ.data) {
    body.innerHTML = `<div class="biz-empty dim">正在加载业务线…</div>`;
    return;
  }
  const line = BIZ.line ? bizLine(BIZ.line) : null;
  const wf = line && BIZ.workflow ? bizWorkflow(line, BIZ.workflow) : null;
  if (BIZ.level === 'steps' && line && wf) {
    title.textContent = wf.name;
    sub.textContent = `${line.name} · ${BIZ.view === 'history' ? '运行历史' : '步骤与进度'}${BIZ.loading ? ' · 刷新中…' : ''}`;
    body.innerHTML = bizRenderSteps(line, wf);
  } else if (BIZ.level === 'workflows' && line) {
    title.textContent = line.icon + ' ' + line.name;
    sub.textContent = `工作流清单${BIZ.loading ? ' · 刷新中…' : ''}`;
    body.innerHTML = bizRenderWorkflows(line);
  } else {
    BIZ.level = 'lines';
    BIZ.line = null;
    BIZ.workflow = null;
    title.textContent = '业务线';
    sub.textContent = `公司 = 业务线 · 工作流 · 步骤与真实进度${BIZ.loading ? ' · 刷新中…' : ''}`;
    body.innerHTML = BIZ.data.available === false
      ? `<div class="biz-empty">业务线数据不可用：${esc(BIZ.data.error || '未知错误')}</div>`
      : bizRenderLines();
  }
}

async function bizRunOnce(btn) {
  const lineId = BIZ.line;
  const wfId = BIZ.workflow;
  if (!lineId || !wfId) return;
  btn.disabled = true;
  btn.textContent = '运行中…';
  try {
    const r = await postJSON(`/api/business-lines/${encodeURIComponent(lineId)}/workflows/${encodeURIComponent(wfId)}/run`, {});
    const run = r.run || {};
    toast(`已触发「${wfId}」：${run.id || ''}（${run.status_label || run.status || '已启动'}）`);
  } catch (e) {
    toast(`触发失败：${e.message}`, true);
  }
  await bizLoad(true);
}

function bizRenderKeepScroll() {
  const body = $('#bizBody');
  const top = body ? body.scrollTop : 0;
  bizRender();
  if (body) body.scrollTop = top;
}

async function bizNodeAction(btn) {
  const action = btn.dataset.bizAction;
  const nodeId = btn.dataset.bizActNode;
  if (!BIZ.line || !BIZ.workflow || !nodeId || !action) return;
  // 对外审批两步确认（不依赖浏览器弹窗，手机内嵌 WebView 也能用）
  if (action === 'approve' || action === 'reject') {
    if (!btn.dataset.confirm) {
      btn.dataset.confirm = '1';
      btn.textContent = action === 'approve' ? '再点一次确认通过' : '再点一次确认驳回';
      return;
    }
  }
  btn.disabled = true;
  try {
    await postJSON(`/api/business-lines/${encodeURIComponent(BIZ.line)}/workflows/${encodeURIComponent(BIZ.workflow)}/nodes/${encodeURIComponent(nodeId)}/action`,
      { action, by: '饲主', reason: '' });
    toast(action === 'approve' ? `已通过：${nodeId}，将自动继续执行`
      : action === 'reject' ? `已驳回：${nodeId}` : `已重试：${nodeId}`);
  } catch (e) {
    toast(`操作失败：${e.message}`, true);
  }
  await bizLoad(true);
  if (BIZ.reportOpen) await bizLoadReport();
}

async function bizToggleNode(nodeId) {
  if (BIZ.nodeOpen === nodeId) { BIZ.nodeOpen = null; bizRenderKeepScroll(); return; }
  BIZ.nodeOpen = nodeId;
  const key = bizNodeKey(nodeId);
  if (!BIZ.nodeData[key] && !BIZ.nodeLoading[key]) {
    BIZ.nodeLoading[key] = true;
    delete BIZ.nodeErr[key];
    bizRenderKeepScroll();
    try {
      const url = `/api/business-lines/${encodeURIComponent(BIZ.line)}/workflows/${encodeURIComponent(BIZ.workflow)}/nodes/${encodeURIComponent(nodeId)}/output`;
      BIZ.nodeData[key] = await jfetch(url);
    } catch (e) {
      BIZ.nodeErr[key] = e.message || String(e);
    } finally {
      BIZ.nodeLoading[key] = false;
    }
  }
  bizRenderKeepScroll();
}

async function bizToggleArtifact(nodeId, path) {
  if (!nodeId || !path) return;
  const key = bizArtKey(nodeId, path);
  if (BIZ.artOpen[key]) {
    delete BIZ.artOpen[key];
    bizRenderKeepScroll();
    return;
  }
  BIZ.artOpen[key] = true;
  if (!BIZ.artData[key] && !BIZ.artLoading[key]) {
    BIZ.artLoading[key] = true;
    delete BIZ.artErr[key];
    bizRenderKeepScroll();
    try {
      const url = `/api/business-lines/${encodeURIComponent(BIZ.line)}/workflows/${encodeURIComponent(BIZ.workflow)}/nodes/${encodeURIComponent(nodeId)}/artifact?path=${encodeURIComponent(path)}`;
      BIZ.artData[key] = await jfetch(url);
    } catch (e) {
      BIZ.artErr[key] = e.message || String(e);
    } finally {
      BIZ.artLoading[key] = false;
    }
  }
  bizRenderKeepScroll();
}

async function bizToggleKnowledge(path) {
  if (!BIZ.line || !path) return;
  const key = bizKnowledgeKey(path);
  if (BIZ.kOpen === key) { BIZ.kOpen = null; bizRenderKeepScroll(); return; }
  BIZ.kOpen = key;
  if (!BIZ.kData[key] && !BIZ.kLoading[key]) {
    BIZ.kLoading[key] = true;
    delete BIZ.kErr[key];
    bizRenderKeepScroll();
    try {
      const url = `/api/business-lines/${encodeURIComponent(BIZ.line)}/knowledge/file?path=${encodeURIComponent(path)}`;
      BIZ.kData[key] = await jfetch(url);
    } catch (e) {
      BIZ.kErr[key] = e.message || String(e);
    } finally {
      BIZ.kLoading[key] = false;
    }
  }
  bizRenderKeepScroll();
}

function bizInit() {
  const tab = $('#bizTab');
  if (tab) tab.addEventListener('click', () => bizOpen());
  const close = $('#bizClose');
  if (close) close.addEventListener('click', bizClose);
  const refresh = $('#bizRefresh');
  if (refresh) refresh.addEventListener('click', () => bizLoad(true));
  const body = $('#bizBody');
  if (body) body.addEventListener('click', (ev) => {
    const pv = ev.target.closest('.biz-preview-link');
    if (pv && bizInEmbed()) {
      ev.preventDefault();
      bizOpenPreview(pv.getAttribute('href'));
      return;
    }
    const kToggle = ev.target.closest('[data-biz-ktoggle]');
    if (kToggle) {
      const lid = BIZ.line || '';
      BIZ.kExpanded[lid] = !BIZ.kExpanded[lid];
      bizRenderKeepScroll();
      return;
    }
    const kBtn = ev.target.closest('[data-biz-kfile]');
    if (kBtn) { bizToggleKnowledge(kBtn.dataset.bizKfile); return; }
    const repBtn = ev.target.closest('[data-biz-report]');
    if (repBtn) { bizToggleReport(); return; }
    const moreBtn = ev.target.closest('[data-biz-review-more]');
    if (moreBtn) {
      const sid = moreBtn.dataset.bizReviewMore;
      BIZ.reviewAll[sid] = !BIZ.reviewAll[sid];
      bizRenderKeepScroll();
      return;
    }
    const actBtn = ev.target.closest('[data-biz-action]');
    if (actBtn) { bizNodeAction(actBtn); return; }
    const artBtn = ev.target.closest('[data-biz-art]');
    if (artBtn) { bizToggleArtifact(artBtn.dataset.bizArtNode, artBtn.dataset.bizArt); return; }
    const nodeBtn = ev.target.closest('[data-biz-node]');
    if (nodeBtn) { bizToggleNode(nodeBtn.dataset.bizNode); return; }
    const view = ev.target.closest('[data-biz-view]');
    if (view) { bizSetView(view.dataset.bizView); return; }
    const run = ev.target.closest('[data-biz-run]');
    if (run) { bizRunOnce(run); return; }
    const back = ev.target.closest('[data-biz-back]');
    if (back) {
      if (back.dataset.bizBack === 'lines') bizSetLevel('lines');
      else bizSetLevel('workflows', BIZ.line);
      return;
    }
    const jump = ev.target.closest('[data-biz-jump-line]');
    if (jump) {
      bizSetLevel('steps', jump.dataset.bizJumpLine, jump.dataset.bizJumpWf);
      if (jump.dataset.bizJumpStep) bizAutoOpenReview(jump.dataset.bizJumpStep);
      return;
    }
    const wf = ev.target.closest('[data-wf]');
    if (wf) { bizSetLevel('steps', BIZ.line, wf.dataset.wf); return; }
    const line = ev.target.closest('[data-line]');
    if (line) { bizSetLevel('workflows', line.dataset.line); return; }
  });
  const panel = $('#bizPanel');
  if (panel) panel.addEventListener('click', (ev) => {
    if (ev.target === panel) bizClose();
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && BIZ.open) bizClose();
  });
}
bizInit();
