// 知识星云：canvas 星图 + 简单力导布局，不依赖外部库。
// 数据由页面里的 <script id="nebula-data" type="application/json"> 提供。
(function () {
  "use strict";

  var courseSelect = document.querySelector("[data-nebula-course]");
  if (courseSelect) {
    courseSelect.addEventListener("change", function () {
      window.location.href = "/courses/" + encodeURIComponent(courseSelect.value) + "/nebula";
    });
  }

  var dataEl = document.getElementById("nebula-data");
  var canvas = document.querySelector("[data-nebula-canvas]");
  if (!dataEl || !canvas) return;

  var DATA = JSON.parse(dataEl.textContent);
  var WEAK = 5;
  var PALETTE = ["#7aa2ff", "#5ee0c0", "#ffb36b", "#d58cff", "#ff7a9c", "#9be36b", "#6bd6ff", "#ffd96b"];
  var NO_TAG = "#aab4d4";

  var ctx = canvas.getContext("2d");
  var tip = document.querySelector("[data-nebula-tip]");
  var card = document.querySelector("[data-nebula-card]");
  var cardBody = document.querySelector("[data-nebula-card-body]");
  var quizForm = document.querySelector("[data-nebula-quiz]");
  var emptyEl = document.querySelector("[data-nebula-empty]");

  // 深色标签在夜空上看不清：亮度不足的颜色往白色混一半。
  function brighten(hex) {
    var v = parseInt(hex.slice(1), 16), r = v >> 16, g = (v >> 8) & 255, b = v & 255;
    if (0.299 * r + 0.587 * g + 0.114 * b >= 140) return hex;
    var mix = function (c) { return Math.round(c + (255 - c) * 0.5); };
    return "#" + ((1 << 24) + (mix(r) << 16) + (mix(g) << 8) + mix(b)).toString(16).slice(1);
  }

  var tagById = {};
  DATA.tags.forEach(function (tag, i) {
    // 标签默认色是灰色 #64748b，在夜空上看不清，换成调色板里的颜色。
    var color = tag.color && tag.color.toLowerCase() !== "#64748b" ? tag.color : PALETTE[i % PALETTE.length];
    tagById[tag.id] = { id: tag.id, name: tag.name, color: brighten(color) };
  });

  var rand = (function (seed) {
    return function () { seed = (seed * 9301 + 49297) % 233280; return seed / 233280; };
  })(DATA.course.id * 7 + 3);

  var spread = 60 + Math.sqrt(DATA.nodes.length) * 40;
  var nodes = DATA.nodes.map(function (n, i) {
    var tag = n.primary_tag != null ? tagById[n.primary_tag] : null;
    return {
      idx: i, id: n.id, raw: n, name: n.name,
      m: n.score == null ? null : n.score / 10,
      tag: tag ? tag.id : null,
      color: tag ? tag.color : NO_TAG,
      x: (rand() - 0.5) * spread * 2, y: (rand() - 0.5) * spread * 2, vx: 0, vy: 0,
    };
  });
  var nodeById = {};
  nodes.forEach(function (n) { nodeById[n.id] = n; });

  var state = { edgeMode: "conversation", view: "all", hover: null, selected: null };
  var cam = { x: 0, y: 0, k: 1 };
  var edges = [];
  var heat = 1;
  var userMoved = false;
  var W = 0, H = 0, dpr = 1;
  var bg = [];
  for (var s = 0; s < 220; s++) bg.push({ x: Math.random() * 2 - 1, y: Math.random() * 2 - 1, r: Math.random() * 1.1, a: Math.random() * 0.5 + 0.1 });

  function visible(n) { return state.view !== "weak" || (n.m != null && n.m * 10 < WEAK); }

  function rebuildEdges() {
    edges = (DATA.edges[state.edgeMode] || []).map(function (e) {
      return { a: nodeById[e[0]], b: nodeById[e[1]], w: e[2] };
    }).filter(function (e) { return e.a && e.b; });
    heat = 1;
    userMoved = false;
  }

  function updateEmpty() {
    if (!emptyEl) return;
    var msg = "";
    if (state.view === "weak" && !nodes.some(visible)) msg = "没有掌握度低于 5 分的知识点。";
    else if (!edges.length) {
      msg = { conversation: "知识点还没有关联到同一段会话，暂时没有连线。",
              tag: "知识点所在的会话还没有共用标签，暂时没有连线。",
              prereq: "知识先修图里还没有涉及这些标签的先修关系。" }[state.edgeMode];
    }
    emptyEl.textContent = msg;
    emptyEl.hidden = !msg;
  }

  // ---------- 力导布局 ----------
  var tagOrder = DATA.tags.map(function (t) { return t.id; });
  function step() {
    if (heat < 0.003) return;
    var n = nodes.length, i, j, a, b, dx, dy, d2, d, f;
    for (i = 0; i < n; i++) {
      a = nodes[i];
      for (j = i + 1; j < n; j++) {
        b = nodes[j];
        dx = a.x - b.x; dy = a.y - b.y; d2 = dx * dx + dy * dy + 0.01;
        if (d2 > 250000) continue;
        d = Math.sqrt(d2); f = 5000 / d2;
        a.vx += dx / d * f; a.vy += dy / d * f; b.vx -= dx / d * f; b.vy -= dy / d * f;
      }
      if (state.view === "cluster") {
        var k = a.tag == null ? tagOrder.length : tagOrder.indexOf(a.tag);
        var ang = k / (tagOrder.length + 1) * Math.PI * 2, R = 140 + tagOrder.length * 25;
        a.vx += (Math.cos(ang) * R - a.x) * 0.02; a.vy += (Math.sin(ang) * R - a.y) * 0.02;
      } else { a.vx -= a.x * 0.004; a.vy -= a.y * 0.004; }
    }
    var springK = state.view === "cluster" ? 0.004 : 0.01;
    edges.forEach(function (e) {
      dx = e.b.x - e.a.x; dy = e.b.y - e.a.y; d = Math.sqrt(dx * dx + dy * dy) + 0.01;
      f = (d - 120) * springK;
      e.a.vx += dx / d * f; e.a.vy += dy / d * f; e.b.vx -= dx / d * f; e.b.vy -= dy / d * f;
    });
    nodes.forEach(function (p) {
      if (p === dragNode) return;
      p.vx *= 0.82; p.vy *= 0.82; p.x += p.vx * heat; p.y += p.vy * heat;
    });
    heat *= 0.992;
  }

  function fit() {
    var vs = nodes.filter(visible);
    if (!vs.length) return;
    var x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
    vs.forEach(function (n) { x0 = Math.min(x0, n.x); x1 = Math.max(x1, n.x); y0 = Math.min(y0, n.y); y1 = Math.max(y1, n.y); });
    var k = Math.min(2.2, Math.min(W * 0.8 / (x1 - x0 + 80), H * 0.8 / (y1 - y0 + 80)));
    cam.k += (k - cam.k) * 0.1;
    cam.x += (-(x0 + x1) / 2 - cam.x) * 0.1;
    cam.y += (-(y0 + y1) / 2 - cam.y) * 0.1;
  }

  // ---------- 绘制 ----------
  function toScreen(x, y) { return [W / 2 + (x + cam.x) * cam.k, H / 2 + (y + cam.y) * cam.k]; }
  function toWorld(sx, sy) { return [(sx - W / 2) / cam.k - cam.x, (sy - H / 2) / cam.k - cam.y]; }
  function rgba(hex, a) {
    var v = parseInt(hex.slice(1), 16);
    return "rgba(" + (v >> 16) + "," + ((v >> 8) & 255) + "," + (v & 255) + "," + a + ")";
  }
  function radius(n) { return 3 + (n.m == null ? 0.1 : n.m) * 6; }

  var t0 = performance.now();
  function draw(t) {
    step();
    if (!userMoved && heat > 0.05) fit();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#070b1a"; ctx.fillRect(0, 0, W, H);
    var g = ctx.createRadialGradient(W * 0.5, H * 0.45, 0, W * 0.5, H * 0.45, Math.max(W, H) * 0.6);
    g.addColorStop(0, "rgba(60,70,140,.25)"); g.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    bg.forEach(function (s) {
      ctx.fillStyle = "rgba(255,255,255," + s.a + ")";
      ctx.fillRect(W / 2 + s.x * W * 0.6 + cam.x * 0.15, H / 2 + s.y * H * 0.6 + cam.y * 0.15, s.r, s.r);
    });

    var focus = state.selected || state.hover;
    var linked = {};
    if (focus) edges.forEach(function (e) { if (e.a === focus) linked[e.b.id] = 1; if (e.b === focus) linked[e.a.id] = 1; });

    if (state.view === "cluster") drawClusters();

    edges.forEach(function (e) {
      if (!visible(e.a) || !visible(e.b)) return;
      var on = focus && (e.a === focus || e.b === focus);
      var p1 = toScreen(e.a.x, e.a.y), p2 = toScreen(e.b.x, e.b.y);
      ctx.strokeStyle = on ? "rgba(200,215,255,.75)" : "rgba(140,160,230," + (focus ? 0.05 : Math.min(0.4, 0.12 + 0.06 * e.w)) + ")";
      ctx.lineWidth = on ? 1.4 : 0.8;
      ctx.beginPath(); ctx.moveTo(p1[0], p1[1]); ctx.lineTo(p2[0], p2[1]); ctx.stroke();
    });

    var tw = (t - t0) / 1000;
    nodes.forEach(function (n) {
      if (!visible(n)) return;
      var p = toScreen(n.x, n.y), x = p[0], y = p[1];
      var dim = focus && n !== focus && !linked[n.id] ? 0.25 : 1;
      var r = radius(n) * Math.sqrt(cam.k);
      if (n.m == null) {
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = "rgba(200,210,240," + 0.55 * dim + ")"; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(x, y, r + 3, 0, 7); ctx.stroke(); ctx.setLineDash([]);
        ctx.fillStyle = "rgba(200,210,240," + 0.35 * dim + ")";
        ctx.beginPath(); ctx.arc(x, y, r * 0.5, 0, 7); ctx.fill();
      } else {
        var b = (0.15 + 0.85 * n.m) * (0.9 + 0.1 * Math.sin(tw * 2 + n.idx)) * dim;
        var gr = r * (2 + n.m * 4);
        var glow = ctx.createRadialGradient(x, y, 0, x, y, gr);
        glow.addColorStop(0, rgba(n.color, 0.55 * b)); glow.addColorStop(1, rgba(n.color, 0));
        ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(x, y, gr, 0, 7); ctx.fill();
        ctx.fillStyle = "rgba(255,255,255," + b + ")";
        ctx.beginPath(); ctx.arc(x, y, r * 0.55, 0, 7); ctx.fill();
      }
      if (cam.k > 1.15 || n === focus || linked[n.id] || (n.m != null && n.m >= 0.6) || nodes.length <= 30) {
        ctx.fillStyle = "rgba(230,233,245," + 0.85 * dim + ")";
        ctx.font = "12px system-ui, sans-serif"; ctx.textAlign = "center";
        ctx.fillText(n.name, x, y + r + 15);
      }
    });
    requestAnimationFrame(draw);
  }

  function drawClusters() {
    var groups = {};
    nodes.forEach(function (n) {
      if (!visible(n)) return;
      var key = n.tag == null ? "none" : n.tag;
      (groups[key] = groups[key] || []).push(n);
    });
    Object.keys(groups).forEach(function (key) {
      var ms = groups[key], tag = tagById[key];
      var cx = 0, cy = 0, sum = 0, cnt = 0;
      ms.forEach(function (n) { cx += n.x; cy += n.y; if (n.m != null) { sum += n.m * 10; cnt++; } });
      cx /= ms.length; cy /= ms.length;
      var p = toScreen(cx, cy), R = (70 + Math.sqrt(ms.length) * 20) * cam.k, color = tag ? tag.color : NO_TAG;
      var gg = ctx.createRadialGradient(p[0], p[1], 0, p[0], p[1], R);
      gg.addColorStop(0, rgba(color, 0.18)); gg.addColorStop(1, rgba(color, 0));
      ctx.fillStyle = gg; ctx.beginPath(); ctx.arc(p[0], p[1], R, 0, 7); ctx.fill();
      ctx.fillStyle = rgba(color, 0.9); ctx.font = "600 13px system-ui, sans-serif"; ctx.textAlign = "center";
      var label = (tag ? tag.name : "无标签") + (cnt ? " · 平均 " + (sum / cnt).toFixed(1) + "/10" : " · 未评估");
      ctx.fillText(label, p[0], p[1] - R * 0.85);
    });
  }

  // ---------- 交互 ----------
  function resize() {
    dpr = window.devicePixelRatio || 1;
    W = canvas.clientWidth; H = canvas.clientHeight;
    canvas.width = W * dpr; canvas.height = H * dpr;
  }
  function pick(sx, sy) {
    var best = null, bd = 1e9;
    nodes.forEach(function (n) {
      if (!visible(n)) return;
      var p = toScreen(n.x, n.y), d = Math.hypot(p[0] - sx, p[1] - sy);
      if (d < Math.max(14, radius(n) * 2) && d < bd) { bd = d; best = n; }
    });
    return best;
  }
  function pos(e) { var r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }

  var drag = null, dragNode = null, moved = false;
  canvas.addEventListener("pointerdown", function (e) {
    var p = pos(e);
    drag = p; dragNode = pick(p[0], p[1]); moved = false; userMoved = true;
    canvas.classList.add("dragging");
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener("pointermove", function (e) {
    var p = pos(e);
    if (drag) {
      var dx = p[0] - drag[0], dy = p[1] - drag[1];
      if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
      if (dragNode) {
        var w = toWorld(p[0], p[1]); dragNode.x = w[0]; dragNode.y = w[1]; dragNode.vx = dragNode.vy = 0;
        heat = Math.max(heat, 0.3);
      } else { cam.x += dx / cam.k; cam.y += dy / cam.k; }
      drag = p;
      return;
    }
    state.hover = pick(p[0], p[1]);
    if (state.hover && tip) {
      tip.hidden = false;
      tip.style.left = p[0] + 14 + "px"; tip.style.top = p[1] + 10 + "px";
      tip.textContent = state.hover.name + " · " + scoreText(state.hover.raw);
    } else if (tip) tip.hidden = true;
  });
  canvas.addEventListener("pointerup", function (e) {
    canvas.classList.remove("dragging");
    if (!moved) { var p = pos(e); select(pick(p[0], p[1])); }
    drag = null; dragNode = null;
  });
  canvas.addEventListener("pointerleave", function () { state.hover = null; if (tip) tip.hidden = true; });
  canvas.addEventListener("wheel", function (e) {
    e.preventDefault(); userMoved = true;
    var p = pos(e), before = toWorld(p[0], p[1]);
    cam.k = Math.min(4, Math.max(0.2, cam.k * Math.exp(-e.deltaY * 0.0015)));
    var after = toWorld(p[0], p[1]);
    cam.x += after[0] - before[0]; cam.y += after[1] - before[1];
  }, { passive: false });

  function scoreText(n) { return n.score == null ? "未评估" : "掌握 " + n.score + "/10"; }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function select(n) {
    state.selected = n;
    if (!card) return;
    if (!n) { card.hidden = true; return; }
    var raw = n.raw;
    var neighbors = [];
    edges.forEach(function (e) { if (e.a === n) neighbors.push(e.b.name); else if (e.b === n) neighbors.push(e.a.name); });
    var html = "<h3>" + esc(raw.name) + "</h3>";
    html += '<p class="muted">' + esc(DATA.course.name) + " · 作答 " + raw.sample_count + " 次" + (raw.origin === "llm" ? " · AI 提取" : "") + "</p>";
    if (raw.score == null) html += '<p><span class="chip chip-warn">未评估</span></p>';
    else html += "<p>掌握度 " + raw.score + '/10</p><div class="progress-track" aria-hidden="true"><span style="width:' + raw.score * 10 + '%"></span></div>';
    if (raw.description) html += "<p>" + esc(raw.description) + "</p>";
    if (raw.tags.length) {
      html += '<p class="nebula-chips">' + raw.tags.map(function (id) { return '<span class="chip">#' + esc(tagById[id].name) + "</span>"; }).join("") + "</p>";
    }
    if (raw.conversations.length) {
      html += '<p class="muted">出现在 ' + raw.conversations.length + " 段会话里：</p><ul class=\"nebula-convs\">";
      raw.conversations.slice(0, 5).forEach(function (c) {
        html += '<li><a class="link" href="/conversations/' + encodeURIComponent(c.id) + '">' + esc(c.title) + "</a></li>";
      });
      html += "</ul>";
    }
    html += '<p class="muted">相连：' + (neighbors.length ? esc(neighbors.slice(0, 6).join("、")) + (neighbors.length > 6 ? " 等 " + neighbors.length + " 个" : "") : "无") + "</p>";
    cardBody.innerHTML = html;
    if (quizForm) quizForm.elements.knowledge_point_id.value = raw.id;
    card.hidden = false;
  }

  var closeBtn = document.querySelector("[data-nebula-close]");
  if (closeBtn) closeBtn.addEventListener("click", function () { select(null); });

  function seg(selector, cb) {
    var root = document.querySelector(selector);
    if (!root) return;
    root.querySelectorAll("button").forEach(function (btn) {
      btn.addEventListener("click", function () {
        root.querySelectorAll("button").forEach(function (x) { x.classList.remove("on"); x.setAttribute("aria-pressed", "false"); });
        btn.classList.add("on"); btn.setAttribute("aria-pressed", "true");
        cb(btn.dataset.v);
      });
    });
  }
  seg("[data-nebula-edges]", function (v) { state.edgeMode = v; rebuildEdges(); updateEmpty(); });
  seg("[data-nebula-view]", function (v) {
    state.view = v; heat = 1; userMoved = false;
    if (state.selected && !visible(state.selected)) select(null);
    updateEmpty();
  });

  window.addEventListener("resize", resize);
  resize();
  rebuildEdges();
  updateEmpty();
  // 便于直接分享某个视图：#view=cluster&edges=tag
  var hp = new URLSearchParams(window.location.hash.slice(1));
  // 默认连线依据：按「同一会话 → 共用标签 → 先修关系」取第一个有连线的。
  if (!hp.get("edges")) {
    var auto = ["conversation", "tag", "prereq"].filter(function (m) { return (DATA.edges[m] || []).length; })[0];
    if (auto && auto !== state.edgeMode) hp.set("edges", auto);
  }
  ["edges", "view"].forEach(function (key) {
    var v = hp.get(key);
    var btn = v && document.querySelector("[data-nebula-" + key + '] button[data-v="' + v.replace(/[^a-z]/g, "") + '"]');
    if (btn) btn.click();
  });
  // #point=<知识点 id> 直接打开那颗星的详情
  var pointId = parseInt(hp.get("point"), 10);
  if (nodeById[pointId] && visible(nodeById[pointId])) select(nodeById[pointId]);
  requestAnimationFrame(draw);
})();
