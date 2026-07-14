import os
import glob
import json
import threading
import uuid
import time
import shutil
from flask import Flask, request, jsonify, send_file, Response
import yt_dlp

app = Flask(__name__)

# ── Progress store ────────────────────────────────────────────────────────────
progress_store = {}   # job_id → state dict
store_lock     = threading.Lock()

# ── Speed constants ───────────────────────────────────────────────────────────
CONCURRENT_FRAGMENTS = 16   # parallel fragment threads per stream
BUFFER_SIZE          = 1024 * 1024 * 4   # 4 MB read buffer
HTTP_CHUNK_SIZE      = 1024 * 1024 * 10  # 10 MB HTTP chunk

# ── Quality map 360→8K ────────────────────────────────────────────────────────
QUALITY_MAP = {
    360:  {'label': '360p',  'tag': 'SD',      'color': '#6b7280'},
    480:  {'label': '480p',  'tag': 'nHD',     'color': '#8b5cf6'},
    720:  {'label': '720p',  'tag': 'HD',      'color': '#3b82f6'},
    1080: {'label': '1080p', 'tag': 'Full HD', 'color': '#10b981'},
    1440: {'label': '1440p', 'tag': '2K QHD',  'color': '#f59e0b'},
    2160: {'label': '2160p', 'tag': '4K UHD',  'color': '#ef4444'},
    4320: {'label': '4320p', 'tag': '8K UHD',  'color': '#ec4899'},
}

# ══════════════════════════════════════════════════════════════════════════════
#  SINGLE-FILE FRONTEND
# ══════════════════════════════════════════════════════════════════════════════
HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>DropVid — Turbo Downloader</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=Space+Grotesk:wght@600;700&display=swap" rel="stylesheet">
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#07080d; --surface:#0d0f17; --card:#111420;
  --border:#1c2135; --border2:#242b3d;
  --a1:#5c6fff; --a2:#8b5cf6; --a3:#06b6d4;
  --glow:rgba(92,111,255,.22);
  --ok:#10b981; --warn:#f59e0b; --err:#ef4444; --pink:#ec4899;
  --text:#e8eaf0; --muted:#64748b; --sub:#94a3b8;
  --font-d:'Space Grotesk',sans-serif;
  --font-u:'Inter',sans-serif;
}
html,body{min-height:100vh;background:var(--bg);color:var(--text);font-family:var(--font-u);-webkit-font-smoothing:antialiased}
body{display:flex;flex-direction:column;align-items:center;padding:36px 16px 80px}

/* ── Orbs ── */
.orb{position:fixed;border-radius:50%;filter:blur(130px);pointer-events:none;z-index:0;opacity:.35}
.o1{width:600px;height:600px;background:#5c6fff2a;top:-220px;left:-180px}
.o2{width:500px;height:500px;background:#8b5cf61e;bottom:-180px;right:-150px}
.o3{width:300px;height:300px;background:#06b6d415;top:50%;right:-80px}

/* ── Brand ── */
.brand{position:relative;z-index:1;margin-bottom:40px;display:flex;flex-direction:column;align-items:center;gap:8px}
.brand-logo{width:58px;height:58px;background:linear-gradient(135deg,var(--a1),var(--a2));border-radius:18px;display:flex;align-items:center;justify-content:center;font-size:26px;box-shadow:0 0 40px var(--glow),0 8px 24px rgba(0,0,0,.4)}
.brand-name{font-family:var(--font-d);font-size:34px;font-weight:700;letter-spacing:-.6px;background:linear-gradient(135deg,#fff 30%,var(--a1) 70%,var(--a2));-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}
.brand-sub{font-size:12px;color:var(--muted);letter-spacing:.4px;display:flex;align-items:center;gap:8px}
.speed-badge{background:linear-gradient(90deg,var(--a1),var(--a3));-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;font-weight:700;font-size:12px}

/* ── Card ── */
.card{position:relative;z-index:1;background:var(--card);border:1px solid var(--border);border-radius:22px;padding:32px;width:100%;max-width:580px;box-shadow:0 32px 80px rgba(0,0,0,.6)}
.card::before{content:'';position:absolute;inset:-1px;border-radius:23px;background:linear-gradient(135deg,var(--a1)18,transparent 45%,var(--a2)0a);pointer-events:none;z-index:-1}

/* ── Input ── */
.url-wrap{display:flex;gap:10px;margin-bottom:6px}
.url-in{flex:1;background:var(--surface);border:1.5px solid var(--border2);border-radius:11px;padding:13px 16px;color:var(--text);font-family:var(--font-u);font-size:14px;outline:none;transition:border-color .2s,box-shadow .2s}
.url-in::placeholder{color:var(--muted)}
.url-in:focus{border-color:var(--a1);box-shadow:0 0 0 3px var(--glow)}
.url-in.err{border-color:var(--err);box-shadow:0 0 0 3px rgba(239,68,68,.15)}
.hint{font-size:11.5px;color:var(--muted);margin-bottom:22px}

/* ── Buttons ── */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;padding:13px 22px;border:none;border-radius:11px;font-family:var(--font-u);font-size:14px;font-weight:600;cursor:pointer;outline:none;transition:all .18s;white-space:nowrap}
.btn-scan{background:linear-gradient(135deg,var(--a1),var(--a2));color:#fff;box-shadow:0 4px 20px var(--glow)}
.btn-scan:hover{transform:translateY(-1px);box-shadow:0 8px 30px var(--glow)}
.btn-scan:active{transform:none}
.btn-scan:disabled{opacity:.5;cursor:not-allowed;transform:none}

.btn-dl{background:linear-gradient(135deg,var(--ok),#059669);color:#fff;width:100%;padding:15px;font-size:15px;font-weight:700;border-radius:12px;box-shadow:0 4px 20px rgba(16,185,129,.3);letter-spacing:.2px}
.btn-dl:hover{transform:translateY(-1px);box-shadow:0 8px 30px rgba(16,185,129,.4)}
.btn-dl:disabled{opacity:.5;cursor:not-allowed;transform:none}

/* ── Divider ── */
.div{display:flex;align-items:center;gap:12px;margin:22px 0;color:var(--muted);font-size:11px;letter-spacing:.8px;font-weight:600}
.div::before,.div::after{content:'';flex:1;height:1px;background:var(--border)}

/* ── Meta panel ── */
.meta{display:flex;gap:14px;align-items:flex-start;background:var(--surface);border:1px solid var(--border);border-radius:13px;padding:14px;margin-bottom:18px}
.thumb{position:relative;flex-shrink:0;width:108px;height:66px;border-radius:9px;overflow:hidden;background:var(--border)}
.thumb img{width:100%;height:100%;object-fit:cover}
.thumb-dur{position:absolute;bottom:4px;right:4px;background:rgba(0,0,0,.8);color:#fff;font-size:10px;font-weight:700;padding:2px 5px;border-radius:4px}
.meta-info{flex:1;min-width:0}
.meta-title{font-size:13.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-bottom:7px}
.badges{display:flex;flex-wrap:wrap;gap:5px}
.badge{font-size:10.5px;font-weight:600;padding:3px 8px;border-radius:20px;background:var(--border2);color:var(--sub)}
.badge.yt{background:rgba(255,0,0,.12);color:#ff6060}
.badge.speed{background:rgba(6,182,212,.12);color:#06b6d4}

/* ── Format row ── */
.sec-label{font-size:12px;font-weight:600;color:var(--sub);letter-spacing:.5px;margin-bottom:10px;display:block}
.fmt-row{display:flex;gap:8px;margin-bottom:18px}
.fmt-btn{flex:1;padding:10px 6px;background:var(--surface);border:1.5px solid var(--border2);border-radius:9px;font-size:13px;font-weight:600;cursor:pointer;text-align:center;color:var(--sub);transition:all .18s;user-select:none}
.fmt-btn:hover{border-color:var(--a2);color:var(--a2)}
.fmt-btn.on{border-color:var(--a2);background:rgba(139,92,246,.12);color:var(--a2)}

/* ── Quality grid ── */
.q-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(76px,1fr));gap:7px;margin-bottom:18px}
.q-card{background:var(--surface);border:1.5px solid var(--border2);border-radius:9px;padding:9px 4px;text-align:center;cursor:pointer;transition:all .18s;user-select:none}
.q-card:hover{border-color:var(--a1)}
.q-card.on{border-color:var(--a1);background:rgba(92,111,255,.1);box-shadow:0 0 0 3px var(--glow)}
.q-res{font-size:15px;font-weight:800;font-family:var(--font-d)}
.q-tag{font-size:9.5px;font-weight:600;margin-top:2px;opacity:.7}
.q-card.on .q-res{color:var(--a1)}
.q-card.on .q-tag{opacity:1;color:var(--a1)}

/* ── Speed options ── */
.speed-row{display:flex;gap:8px;margin-bottom:18px}
.sp-btn{flex:1;padding:9px 4px;background:var(--surface);border:1.5px solid var(--border2);border-radius:9px;font-size:11.5px;font-weight:600;cursor:pointer;text-align:center;color:var(--sub);transition:all .18s;user-select:none}
.sp-btn:hover{border-color:var(--a3);color:var(--a3)}
.sp-btn.on{border-color:var(--a3);background:rgba(6,182,212,.1);color:var(--a3)}
.sp-icon{display:block;font-size:16px;margin-bottom:3px}

/* ── Progress ── */
.prog-wrap{margin-top:18px}
.prog-hdr{display:flex;justify-content:space-between;align-items:center;margin-bottom:7px}
.prog-lbl{font-size:12.5px;color:var(--sub)}
.prog-pct{font-size:13px;font-weight:800;color:var(--a1);font-family:var(--font-d)}
.bar-bg{height:8px;border-radius:20px;background:var(--border);overflow:hidden}
.bar-fill{height:100%;border-radius:20px;background:linear-gradient(90deg,var(--a1),var(--a3));width:0%;transition:width .25s ease;position:relative}
.bar-fill::after{content:'';position:absolute;right:0;top:0;width:20px;height:100%;background:rgba(255,255,255,.3);border-radius:20px;animation:shimmer 1s infinite}
@keyframes shimmer{0%,100%{opacity:0}50%{opacity:1}}
.prog-stats{display:flex;gap:16px;margin-top:7px}
.pstat{font-size:11px;color:var(--muted)}
.pstat span{color:var(--sub);font-weight:600}

/* ── Concurrent indicator ── */
.concur-bar{display:flex;gap:3px;margin-top:8px;align-items:center}
.concur-label{font-size:10px;color:var(--muted);margin-right:4px}
.frag{width:12px;height:12px;border-radius:3px;background:var(--border2);transition:background .2s}
.frag.active{background:var(--a3);box-shadow:0 0 6px var(--a3)}
.frag.done{background:var(--ok)}

/* ── Status ── */
.status{display:flex;align-items:center;gap:8px;margin-top:14px;padding:11px 14px;border-radius:11px;font-size:12.5px}
.status.info{background:rgba(92,111,255,.08);border:1px solid rgba(92,111,255,.2);color:#8b9dff}
.status.ok{background:rgba(16,185,129,.08);border:1px solid rgba(16,185,129,.2);color:#34d399}
.status.err{background:rgba(239,68,68,.08);border:1px solid rgba(239,68,68,.2);color:#f87171}
.dot{width:7px;height:7px;border-radius:50%;flex-shrink:0}
.status.info .dot{background:#8b9dff;animation:pulse 1.4s infinite}
.status.ok  .dot{background:#34d399}
.status.err .dot{background:#f87171}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.3}}

/* ── Spinner ── */
.spin{width:16px;height:16px;border:2px solid transparent;border-top-color:currentColor;border-radius:50%;animation:_spin .65s linear infinite;flex-shrink:0}
@keyframes _spin{to{transform:rotate(360deg)}}

/* ── Queue panel ── */
.queue-panel{position:relative;z-index:1;margin-top:20px;width:100%;max-width:580px}
.queue-title{font-size:12px;font-weight:700;color:var(--muted);letter-spacing:.6px;margin-bottom:10px;text-align:left;padding-left:4px}
.q-item{background:var(--card);border:1px solid var(--border);border-radius:13px;padding:14px 16px;margin-bottom:8px;display:flex;align-items:center;gap:12px}
.qi-thumb{width:60px;height:38px;border-radius:6px;object-fit:cover;background:var(--border);flex-shrink:0}
.qi-info{flex:1;min-width:0}
.qi-title{font-size:12px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-bottom:4px}
.qi-bar-bg{height:4px;border-radius:20px;background:var(--border)}
.qi-bar-fill{height:4px;border-radius:20px;background:linear-gradient(90deg,var(--a1),var(--a3));width:0%;transition:width .3s}
.qi-status{font-size:10px;color:var(--muted);margin-top:3px}
.qi-pct{font-size:11px;font-weight:700;color:var(--a1);flex-shrink:0;font-family:var(--font-d)}
.qi-cancel{background:none;border:none;color:var(--muted);cursor:pointer;font-size:16px;padding:4px;line-height:1;flex-shrink:0}
.qi-cancel:hover{color:var(--err)}

/* ── Features ── */
.feats{display:flex;gap:20px;justify-content:center;flex-wrap:wrap;margin-top:28px;position:relative;z-index:1}
.feat{display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--muted)}
.fi{font-size:13px}

/* ── Util ── */
.hidden{display:none!important}
@media(max-width:480px){
  .card{padding:22px 16px}
  .url-wrap{flex-direction:column}
  .btn-scan{width:100%}
  .q-grid{grid-template-columns:repeat(4,1fr)}
}
</style>
</head>
<body>

<div class="orb o1"></div>
<div class="orb o2"></div>
<div class="orb o3"></div>

<!-- Brand -->
<div class="brand">
  <div class="brand-logo">⚡</div>
  <div class="brand-name">DropVid</div>
  <div class="brand-sub">
    Turbo Video Downloader &nbsp;·&nbsp;
    <span class="speed-badge">16× Parallel Streams</span>
    &nbsp;·&nbsp; 360p → 8K
  </div>
</div>

<!-- Main card -->
<div class="card">

  <!-- URL -->
  <div class="url-wrap">
    <input id="urlIn" class="url-in" type="text"
           placeholder="Paste YouTube URL here…"
           oninput="clearErr()" onkeydown="if(event.key==='Enter')scanVideo()">
    <button class="btn btn-scan" id="scanBtn" onclick="scanVideo()">
      <span id="scanIco">🔍</span><span id="scanTxt">Scan</span>
    </button>
  </div>
  <p class="hint">Supports youtube.com &amp; youtu.be &nbsp;·&nbsp; Concurrent fragment downloading for maximum speed</p>

  <!-- Meta section -->
  <div id="metaSec" class="hidden">
    <div class="div">VIDEO FOUND</div>

    <div class="meta">
      <div class="thumb">
        <img id="thumbImg" src="" alt="">
        <span id="thumbDur" class="thumb-dur"></span>
      </div>
      <div class="meta-info">
        <div class="meta-title" id="metaTitle"></div>
        <div class="badges">
          <span class="badge yt">YouTube</span>
          <span class="badge speed" id="badgeFrags">⚡ 16 threads</span>
          <span class="badge" id="badgeViews"></span>
          <span class="badge" id="badgeUp"></span>
        </div>
      </div>
    </div>

    <!-- Format -->
    <span class="sec-label">FORMAT</span>
    <div class="fmt-row">
      <div class="fmt-btn on" id="fmtMp4" onclick="setFmt('mp4')">🎬 MP4</div>
      <div class="fmt-btn"    id="fmtMp3" onclick="setFmt('mp3')">🎵 MP3</div>
      <div class="fmt-btn"    id="fmtWebm" onclick="setFmt('webm')">📦 WebM</div>
    </div>

    <!-- Quality -->
    <div id="qualSec">
      <span class="sec-label">QUALITY — 360p to 8K</span>
      <div class="q-grid" id="qualGrid"></div>
    </div>

    <!-- Speed mode -->
    <span class="sec-label">DOWNLOAD MODE</span>
    <div class="speed-row">
      <div class="sp-btn on" id="spTurbo" onclick="setSpeed('turbo')">
        <span class="sp-icon">🚀</span>Turbo (16×)
      </div>
      <div class="sp-btn" id="spFast" onclick="setSpeed('fast')">
        <span class="sp-icon">⚡</span>Fast (8×)
      </div>
      <div class="sp-btn" id="spNormal" onclick="setSpeed('normal')">
        <span class="sp-icon">🔄</span>Normal (4×)
      </div>
    </div>

    <!-- Download button -->
    <button class="btn btn-dl" id="dlBtn" onclick="queueDownload()">
      ⬇&nbsp; Download Now
    </button>

    <!-- Main progress -->
    <div id="progSec" class="hidden prog-wrap">
      <div class="prog-hdr">
        <span class="prog-lbl" id="progLbl">Starting…</span>
        <span class="prog-pct" id="progPct">0%</span>
      </div>
      <div class="bar-bg"><div class="bar-fill" id="progFill"></div></div>
      <div class="prog-stats">
        <div class="pstat">Speed: <span id="progSpd">—</span></div>
        <div class="pstat">ETA: <span id="progEta">—</span></div>
        <div class="pstat">Threads: <span id="progThreads">—</span></div>
      </div>
      <!-- Fragment visualizer -->
      <div class="concur-bar" id="fragBar">
        <span class="concur-label">Fragments:</span>
      </div>
    </div>
  </div>

  <!-- Status -->
  <div id="statusBox" class="status info hidden">
    <div class="dot"></div>
    <span id="statusMsg"></span>
  </div>

</div><!-- /card -->

<!-- Queue panel -->
<div class="queue-panel hidden" id="queuePanel">
  <div class="queue-title">DOWNLOAD QUEUE</div>
  <div id="queueList"></div>
</div>

<!-- Feature pills -->
<div class="feats">
  <div class="feat"><span class="fi">⚡</span>16× fragment threads</div>
  <div class="feat"><span class="fi">📺</span>360p → 8K UHD</div>
  <div class="feat"><span class="fi">🎵</span>MP3 extraction</div>
  <div class="feat"><span class="fi">🔒</span>Zero storage</div>
  <div class="feat"><span class="fi">📦</span>Batch queue</div>
</div>

<script>
/* ════════════════════════════════════════
   State
═══════════════════════════════════════ */
let selQuality = null;
let selFormat  = 'mp4';
let selSpeed   = 'turbo';   // turbo=16, fast=8, normal=4
let fragCount  = 16;
let sseSource  = null;
let queue      = [];        // [{jobId, url, title, thumb, quality, format, fragCount}]
let activeJob  = null;

/* ════════════════════════════════════════
   Helpers
═══════════════════════════════════════ */
function showStatus(msg, type='info') {
  const b = document.getElementById('statusBox');
  b.className = `status ${type}`;
  document.getElementById('statusMsg').textContent = msg;
  b.classList.remove('hidden');
}
function hideStatus() { document.getElementById('statusBox').classList.add('hidden'); }

function setScanBusy(on) {
  const btn = document.getElementById('scanBtn');
  const ico = document.getElementById('scanIco');
  const txt = document.getElementById('scanTxt');
  btn.disabled = on;
  if (on) { ico.innerHTML = '<span class="spin"></span>'; txt.textContent = 'Scanning…'; }
  else    { ico.textContent = '🔍'; txt.textContent = 'Scan'; }
}
function clearErr() { document.getElementById('urlIn').classList.remove('err'); }

/* Fragment visualizer */
function buildFragBar(n) {
  const bar = document.getElementById('fragBar');
  bar.innerHTML = '<span class="concur-label">Fragments:</span>';
  for (let i=0; i<n; i++) {
    const d = document.createElement('div');
    d.className = 'frag';
    d.id = `frag_${i}`;
    bar.appendChild(d);
  }
}
function animateFrags(n) {
  // randomly light up frags to simulate parallel downloads
  clearInterval(window._fragTimer);
  window._fragTimer = setInterval(() => {
    for (let i=0; i<n; i++) {
      const el = document.getElementById(`frag_${i}`);
      if (!el) continue;
      if (el.classList.contains('done')) continue;
      el.classList.toggle('active', Math.random() > .45);
    }
  }, 180);
}
function markFragsDone(n) {
  clearInterval(window._fragTimer);
  for (let i=0; i<n; i++) {
    const el = document.getElementById(`frag_${i}`);
    if (el) { el.classList.remove('active'); el.classList.add('done'); }
  }
}

/* ════════════════════════════════════════
   Selectors
═══════════════════════════════════════ */
function setFmt(f) {
  selFormat = f;
  ['mp4','mp3','webm'].forEach(x =>
    document.getElementById('fmt'+x.charAt(0).toUpperCase()+x.slice(1))
      .classList.toggle('on', x===f));
  document.getElementById('qualSec').classList.toggle('hidden', f==='mp3');
}

function setSpeed(s) {
  selSpeed = s;
  const map = {turbo:16, fast:8, normal:4};
  fragCount = map[s];
  document.getElementById('badgeFrags').textContent = `⚡ ${fragCount} threads`;
  ['turbo','fast','normal'].forEach(x =>
    document.getElementById('sp'+x.charAt(0).toUpperCase()+x.slice(1))
      .classList.toggle('on', x===s));
}

function buildQualGrid(resolutions) {
  const grid = document.getElementById('qualGrid');
  grid.innerHTML = '';
  const colorMap = {360:'#6b7280',480:'#8b5cf6',720:'#3b82f6',1080:'#10b981',1440:'#f59e0b',2160:'#ef4444',4320:'#ec4899'};
  const tagMap   = {360:'SD',480:'nHD',720:'HD',1080:'Full HD',1440:'2K QHD',2160:'4K UHD',4320:'8K UHD'};

  // Fill in any missing standard steps so 360→8K range is always shown
  const all = [360,480,720,1080,1440,2160,4320];
  const available = new Set(resolutions);

  all.forEach((res, i) => {
    const avail = available.has(res);
    const d = document.createElement('div');
    d.className = 'q-card' + (i===0 && avail?' on':'') + (avail?'':' disabled');
    d.style.cssText = avail ? '' : 'opacity:.35;cursor:not-allowed';
    d.innerHTML = `<div class="q-res" style="color:${avail?colorMap[res]:'var(--muted)'}">${res}p</div>
                   <div class="q-tag" style="color:${avail?colorMap[res]:'var(--muted)'}">${tagMap[res]||''}</div>
                   ${!avail?'<div style="font-size:9px;color:var(--muted);margin-top:1px">N/A</div>':''}`;
    if (avail) {
      d.onclick = () => {
        document.querySelectorAll('.q-card').forEach(c=>c.classList.remove('on'));
        d.classList.add('on');
        selQuality = res;
      };
      if (i === 0 || (selQuality === null && avail)) selQuality = res;
      if (i === 0) d.classList.add('on');
    }
    grid.appendChild(d);
  });

  // auto-select highest available
  const highest = resolutions[0];
  if (highest) {
    selQuality = highest;
    grid.querySelectorAll('.q-card').forEach(c => c.classList.remove('on'));
    const allCards = grid.querySelectorAll('.q-card:not(.disabled)');
    // find the one matching highest
    all.forEach((res, i) => {
      if (res === highest) {
        const card = grid.children[i];
        if (card) card.classList.add('on');
      }
    });
  }
}

/* ════════════════════════════════════════
   Scan
═══════════════════════════════════════ */
async function scanVideo() {
  const url = document.getElementById('urlIn').value.trim();
  if (!url) {
    document.getElementById('urlIn').classList.add('err');
    showStatus('Please paste a YouTube URL first.', 'err'); return;
  }
  setScanBusy(true);
  document.getElementById('metaSec').classList.add('hidden');
  showStatus('Fetching metadata…', 'info');

  try {
    const r = await fetch('/api/info', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({url})
    });
    const d = await r.json();
    if (d.error) { showStatus('Error: '+d.error, 'err'); return; }

    document.getElementById('metaTitle').textContent   = d.title;
    document.getElementById('thumbImg').src            = d.thumbnail||'';
    document.getElementById('thumbDur').textContent    = d.duration||'';
    document.getElementById('badgeViews').textContent  = d.views||'';
    document.getElementById('badgeUp').textContent     = d.uploader||'';
    buildQualGrid(d.resolutions);
    document.getElementById('metaSec').classList.remove('hidden');
    document.getElementById('progSec').classList.add('hidden');
    hideStatus();
  } catch(e) {
    showStatus('Network error: '+e.message,'err');
  } finally {
    setScanBusy(false);
  }
}

/* ════════════════════════════════════════
   Queue
═══════════════════════════════════════ */
function queueDownload() {
  const url   = document.getElementById('urlIn').value.trim();
  const title = document.getElementById('metaTitle').textContent;
  const thumb = document.getElementById('thumbImg').src;
  const job   = {
    jobId: crypto.randomUUID?.() || Date.now().toString(36)+Math.random().toString(36).slice(2),
    url, title, thumb, quality: selQuality, format: selFormat, frags: fragCount
  };
  queue.push(job);
  renderQueue();
  if (!activeJob) processNext();
}

function renderQueue() {
  const panel = document.getElementById('queuePanel');
  const list  = document.getElementById('queueList');
  if (!queue.length) { panel.classList.add('hidden'); return; }
  panel.classList.remove('hidden');
  list.innerHTML = '';
  queue.forEach((j,i) => {
    const div = document.createElement('div');
    div.className = 'q-item'; div.id = `qi_${j.jobId}`;
    div.innerHTML = `
      <img class="qi-thumb" src="${j.thumb}" alt="">
      <div class="qi-info">
        <div class="qi-title">${j.title}</div>
        <div class="qi-bar-bg"><div class="qi-bar-fill" id="qib_${j.jobId}"></div></div>
        <div class="qi-status" id="qis_${j.jobId}">${i===0?'Queued…':'Waiting…'}</div>
      </div>
      <div class="qi-pct" id="qip_${j.jobId}">0%</div>
      <button class="qi-cancel" onclick="cancelJob('${j.jobId}')">✕</button>
    `;
    list.appendChild(div);
  });
}

function cancelJob(id) {
  queue = queue.filter(j => j.jobId !== id);
  renderQueue();
}

function updateQueueItem(jobId, pct, status) {
  const bar = document.getElementById(`qib_${jobId}`);
  const lbl = document.getElementById(`qis_${jobId}`);
  const pEl = document.getElementById(`qip_${jobId}`);
  if (bar) bar.style.width = pct + '%';
  if (lbl) lbl.textContent = status;
  if (pEl) pEl.textContent = Math.round(pct) + '%';
}

async function processNext() {
  if (!queue.length) { activeJob = null; return; }
  const job = queue[0];
  activeJob = job;

  // show main progress
  document.getElementById('progSec').classList.remove('hidden');
  setProgress(0, 'Connecting…', '', '', job.frags);
  buildFragBar(job.frags);
  animateFrags(job.frags);
  document.getElementById('progThreads').textContent = job.frags + '×';
  document.getElementById('dlBtn').disabled = true;
  document.getElementById('dlBtn').innerHTML = '<span class="spin"></span>&nbsp;Downloading…';

  // SSE
  if (sseSource) sseSource.close();
  sseSource = new EventSource(`/api/progress/${job.jobId}`);
  sseSource.onmessage = e => {
    const d = JSON.parse(e.data);
    if (d.status==='downloading') {
      setProgress(d.percent||0,'Downloading…',d.speed||'',d.eta||'',job.frags);
      updateQueueItem(job.jobId, d.percent||0, `Downloading at ${d.speed||'—'}`);
    } else if (d.status==='merging') {
      setProgress(95,'Merging streams…','','',job.frags);
      markFragsDone(job.frags);
      updateQueueItem(job.jobId, 95, 'Merging…');
    } else if (d.status==='done') {
      setProgress(100,'Complete!','','',job.frags);
      markFragsDone(job.frags);
      sseSource.close();
    }
  };
  sseSource.onerror = () => sseSource.close();

  try {
    const res = await fetch('/api/download', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({url:job.url, quality:job.quality, format:job.format, job_id:job.jobId, frags:job.frags})
    });

    if (!res.ok) {
      const err = await res.json().catch(()=>({}));
      showStatus('Failed: '+(err.error||res.statusText),'err');
      updateQueueItem(job.jobId, 0, '❌ Failed');
    } else {
      const blob = await res.blob();
      const cd   = res.headers.get('Content-Disposition')||'';
      const m    = cd.match(/filename\*?=(?:UTF-8'')?([^;]+)/i);
      const name = m ? decodeURIComponent(m[1].replace(/"/g,'')) : `dropvid.${job.format}`;
      const a    = document.createElement('a');
      a.href = URL.createObjectURL(blob); a.download = name;
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      setProgress(100,'✅ Saved!','','',job.frags);
      showStatus(`✅ "${job.title}" saved!`,'ok');
      updateQueueItem(job.jobId, 100, '✅ Done');
    }
  } catch(e) {
    showStatus('Error: '+e.message,'err');
  } finally {
    queue.shift();
    activeJob = null;
    document.getElementById('dlBtn').disabled = false;
    document.getElementById('dlBtn').innerHTML = '⬇&nbsp; Download Now';
    clearInterval(window._fragTimer);
    renderQueue();
    if (queue.length) setTimeout(processNext, 600);
  }
}

function setProgress(pct, lbl, spd, eta, frags) {
  document.getElementById('progFill').style.width  = pct+'%';
  document.getElementById('progPct').textContent   = Math.round(pct)+'%';
  document.getElementById('progLbl').textContent   = lbl;
  document.getElementById('progSpd').textContent   = spd||'—';
  document.getElementById('progEta').textContent   = eta||'—';
  if (frags) document.getElementById('progThreads').textContent = frags+'×';
}
</script>
</body>
</html>
"""


# ══════════════════════════════════════════════════════════════════════════════
#  BACKEND
# ══════════════════════════════════════════════════════════════════════════════

OUTPUT_DIR = "temp_downloads"
os.makedirs(OUTPUT_DIR, exist_ok=True)


def _frag_opts(frags: int) -> dict:
    """Return yt-dlp options for maximum concurrent speed."""
    return {
        'concurrent_fragment_downloads': frags,
        'http_chunk_size':               HTTP_CHUNK_SIZE,
        'buffersize':                    BUFFER_SIZE,
        'retries':                       5,
        'fragment_retries':              10,
        'file_access_retries':           5,
        'extractor_retries':             5,
        'socket_timeout':                15,
        # Try to use aria2c if installed for even faster downloads
        # 'external_downloader': 'aria2c',
        # 'external_downloader_args': {'aria2c': ['-x16', '-s16', '-k1M']},
        'hls_use_mpegts':                True,
        'noprogress':                    False,
    }


@app.route('/')
def home():
    return HTML_PAGE


@app.route('/api/info', methods=['POST'])
def get_info():
    data = request.json or {}
    url  = (data.get('url') or '').strip()
    if not url:
        return jsonify({'error': 'No URL provided'}), 400

    opts = {'quiet': True, 'no_warnings': True,
            'skip_download': True, 'socket_timeout': 10}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

        formats     = info.get('formats', [])
        resolutions = sorted(
            list({f.get('height') for f in formats if f.get('height') and f.get('height') >= 360}),
            reverse=True
        )

        # Duration
        dur = info.get('duration', 0) or 0
        m, s = divmod(int(dur), 60)
        h, m = divmod(m, 60)
        dur_str = f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

        # Views
        v = info.get('view_count') or 0
        views_str = (f"{v/1_000_000:.1f}M views" if v>=1_000_000
                     else f"{v/1_000:.0f}K views" if v>=1_000
                     else f"{v} views")

        return jsonify({
            'title':       info.get('title', 'YouTube Video'),
            'thumbnail':   info.get('thumbnail', ''),
            'duration':    dur_str,
            'views':       views_str,
            'uploader':    info.get('uploader', ''),
            'resolutions': resolutions,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 400


@app.route('/api/progress/<job_id>')
def progress_stream(job_id):
    def generate():
        for _ in range(600):          # 5 minutes max
            with store_lock:
                state = progress_store.get(job_id)
            if state:
                yield f"data: {json.dumps(state)}\n\n"
                if state.get('status') in ('done', 'error'):
                    break
            time.sleep(0.4)

    return Response(generate(),
                    mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache',
                             'X-Accel-Buffering': 'no'})


@app.route('/api/download', methods=['POST'])
def download_video():
    data    = request.json or {}
    url     = (data.get('url') or '').strip()
    quality = int(data.get('quality') or 1080)
    fmt     = data.get('format', 'mp4')
    job_id  = data.get('job_id', str(uuid.uuid4()))
    frags   = int(data.get('frags') or CONCURRENT_FRAGMENTS)
    frags   = max(1, min(frags, 32))   # clamp 1–32

    if not url:
        return jsonify({'error': 'No URL provided'}), 400

    # Per-job temp dir so concurrent downloads don't collide
    job_dir = os.path.join(OUTPUT_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)

    def progress_hook(d):
        with store_lock:
            if d['status'] == 'downloading':
                raw = d.get('_percent_str', '0').strip().replace('%', '')
                try:    pct = float(raw)
                except: pct = 0.0
                # downloaded / total bytes fallback
                if pct == 0 and d.get('total_bytes'):
                    pct = 100 * d.get('downloaded_bytes', 0) / d['total_bytes']
                progress_store[job_id] = {
                    'status':  'downloading',
                    'percent': round(pct, 1),
                    'speed':   d.get('_speed_str', '').strip(),
                    'eta':     d.get('_eta_str', '').strip(),
                }
            elif d['status'] == 'finished':
                progress_store[job_id] = {'status': 'merging', 'percent': 95}

    # Build yt-dlp format string
    if fmt == 'mp3':
        ydl_format = 'bestaudio/best'
        pp = [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3',
               'preferredquality': '320'}]
        merge_fmt = None
    elif fmt == 'webm':
        ydl_format = (f'bestvideo[height<={quality}][ext=webm]'
                      f'+bestaudio[ext=webm]/best[ext=webm]/best')
        pp = []
        merge_fmt = 'webm'
    else:  # mp4
        ydl_format = (
            f'bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]'
            f'/bestvideo[height<={quality}]+bestaudio'
            f'/best[height<={quality}][ext=mp4]/best'
        )
        pp = []
        merge_fmt = 'mp4'

    ydl_opts = {
        'format':                         ydl_format,
        'outtmpl':                        os.path.join(job_dir, '%(title)s.%(ext)s'),
        'quiet':                          True,
        'no_warnings':                    True,
        'progress_hooks':                 [progress_hook],
        'postprocessors':                 pp,
        **_frag_opts(frags),
    }
    if merge_fmt:
        ydl_opts['merge_output_format'] = merge_fmt

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        # Locate output
        ext_glob = '*.mp3' if fmt == 'mp3' else (f'*.{merge_fmt}' if merge_fmt else '*')
        files = glob.glob(os.path.join(job_dir, ext_glob))
        if not files:
            files = glob.glob(os.path.join(job_dir, '*'))
        if not files:
            return jsonify({'error': 'File not found after download.'}), 500

        filepath = files[0]
        filename = os.path.basename(filepath)
        safe_name = filename.encode('ascii', 'ignore').decode('ascii').replace('"', '')

        with store_lock:
            progress_store[job_id] = {'status': 'done', 'percent': 100}

        mime_map = {'mp4': 'video/mp4', 'mp3': 'audio/mpeg', 'webm': 'video/webm'}
        mimetype = mime_map.get(fmt, 'application/octet-stream')

        def cleanup():
            time.sleep(30)
            shutil.rmtree(job_dir, ignore_errors=True)

        threading.Thread(target=cleanup, daemon=True).start()

        return send_file(
            filepath,
            as_attachment=True,
            download_name=safe_name,
            mimetype=mimetype,
        )

    except Exception as e:
        with store_lock:
            progress_store[job_id] = {'status': 'error', 'percent': 0}
        shutil.rmtree(job_dir, ignore_errors=True)
        return jsonify({'error': str(e)}), 500


if __name__ == '__main__':
    # Use threaded=True so multiple downloads don't block each other
    app.run(host='0.0.0.0', port=5000, debug=False, threaded=True)
