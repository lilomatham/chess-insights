/* Chess Insights front end: reads data/summary.json + data/games.json and renders everything. */
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const TC_ORDER = ["bullet", "blitz", "rapid", "daily"];
  const TC_COLOR = { bullet: "--series-2", blitz: "--series-1", rapid: "#00b894", daily: "#6a4ce2" };
  const tcColor = (tc) => (TC_COLOR[tc] || "--series-1").startsWith("--") ? css(TC_COLOR[tc] || "--series-1") : TC_COLOR[tc];
  const TAG_LABEL = {
    hung_piece: "Hung a piece", allowed_mate: "Allowed mate", missed_mate: "Missed a mate",
    threw_advantage: "Threw away a winning position", missed_capture: "Missed a capture", positional: "Other / positional",
  };
  const PHASE_LABEL = { opening: "Opening (moves 1–10)", middlegame: "Middlegame", endgame: "Endgame" };

  let summary, games, view = "all";

  // ---------------------------------------------------------------- tooltip
  const tip = $("#tooltip");
  function showTip(html, ev) {
    tip.innerHTML = html;
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    let x = ev.clientX + 14, y = ev.clientY + 14;
    if (x + r.width > innerWidth - 8) x = ev.clientX - r.width - 14;
    if (y + r.height > innerHeight - 8) y = ev.clientY - r.height - 14;
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }
  const hideTip = () => (tip.hidden = true);
  function bindTips(root) {
    root.querySelectorAll("[data-tip]").forEach((el) => {
      el.addEventListener("mousemove", (e) => showTip(el.dataset.tip, e));
      el.addEventListener("mouseleave", hideTip);
    });
  }

  // ---------------------------------------------------------------- charts
  /** Horizontal bars. rows: [{label, value, tip, sub}] */
  function hbar(el, rows, opts = {}) {
    if (!rows.length) { el.innerHTML = `<div class="empty">Not enough data yet.</div>`; return; }
    const W = 520, labelW = opts.labelW ?? 170, valW = 70, rowH = 26, barH = 14;
    const H = rows.length * rowH + 4;
    const max = opts.max ?? Math.max(...rows.map((r) => r.value), 1e-9);
    const plotW = W - labelW - valW;
    const x = (v) => labelW + (Math.max(0, v) / max) * plotW;
    const color = opts.color || css("--series-1");
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.aria || "bar chart")}">`;
    if (opts.ref != null) {
      const rx = x(opts.ref);
      s += `<line x1="${rx}" x2="${rx}" y1="0" y2="${H}" stroke="${css("--text-secondary")}" stroke-dasharray="3 3" stroke-width="1"/>`;
    }
    rows.forEach((r, i) => {
      const y = i * rowH;
      const w = Math.max(2, x(r.value) - labelW);
      s += `<g data-tip="${esc(r.tip || `${r.label}: ${r.value}`)}">
        <rect x="0" y="${y}" width="${W}" height="${rowH}" fill="transparent"/>
        <text x="${labelW - 10}" y="${y + rowH / 2 + 4}" text-anchor="end" class="lbl">${esc(r.label)}</text>
        <path d="${roundedBar(labelW, y + (rowH - barH) / 2, w, barH, 4)}" fill="${r.color || color}"/>
        <text x="${labelW + plotW + 8}" y="${y + rowH / 2 + 4}" class="lbl">${esc(opts.fmt ? opts.fmt(r.value) : r.value)}${r.sub ? ` <tspan fill="${css("--text-secondary")}">${esc(r.sub)}</tspan>` : ""}</text>
      </g>`;
    });
    el.innerHTML = s + "</svg>";
    bindTips(el);
  }
  // bar anchored at the left baseline, rounded at the data end only
  function roundedBar(x, y, w, h, r) {
    r = Math.min(r, w, h / 2);
    return `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h - r}Q${x + w},${y + h} ${x + w - r},${y + h}H${x}Z`;
  }
  function roundedCol(x, y, w, h, r) {
    r = Math.min(r, h, w / 2);
    return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  }

  /** Vertical columns over months. rows: [{label, value, tip}] */
  function columns(el, rows, opts = {}) {
    rows = rows.filter((r) => r.value != null);
    if (!rows.length) { el.innerHTML = `<div class="empty">Not enough data yet.</div>`; return; }
    const W = 560, H = 220, padL = 36, padB = 26, padT = 10;
    const max = opts.max ?? niceMax(Math.max(...rows.map((r) => r.value)));
    const plotW = W - padL - 6, plotH = H - padB - padT;
    const step = plotW / rows.length;
    const bw = Math.max(3, Math.min(28, step - 2));
    const y = (v) => padT + plotH - (v / max) * plotH;
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.aria || "column chart")}">`;
    for (let i = 0; i <= 4; i++) {
      const v = (max / 4) * i, yy = y(v);
      s += `<line x1="${padL}" x2="${W}" y1="${yy}" y2="${yy}" stroke="${css("--grid")}"/>`;
      s += `<text x="${padL - 6}" y="${yy + 4}" text-anchor="end">${opts.fmt ? opts.fmt(v) : +v.toFixed(1)}</text>`;
    }
    if (opts.ref != null) s += `<line x1="${padL}" x2="${W}" y1="${y(opts.ref)}" y2="${y(opts.ref)}" stroke="${css("--text-secondary")}" stroke-dasharray="3 3"/>`;
    const every = Math.ceil(rows.length / 8);
    rows.forEach((r, i) => {
      const cx = padL + step * i + step / 2;
      const h = Math.max(1, plotH - (y(r.value) - padT));
      s += `<g data-tip="${esc(r.tip)}"><rect x="${cx - step / 2}" y="${padT}" width="${step}" height="${plotH}" fill="transparent"/>
        <path d="${roundedCol(cx - bw / 2, y(r.value), bw, h, 4)}" fill="${opts.color || css("--series-1")}" opacity="${r.faint ? 0.35 : 1}"/></g>`;
      if (i % every === 0) s += `<text x="${cx}" y="${H - 8}" text-anchor="middle">${esc(r.label)}</text>`;
    });
    el.innerHTML = s + "</svg>";
    bindTips(el);
  }
  const niceMax = (v) => { if (v <= 0) return 1; const p = 10 ** Math.floor(Math.log10(v)); return Math.ceil(v / p * 2) / 2 * p; };

  /** Rating lines with crosshair tooltip. series: {tc: [[date, rating], ...]} */
  function ratingChart(el, series) {
    const keys = TC_ORDER.filter((k) => series[k]?.length).concat(Object.keys(series).filter((k) => !TC_ORDER.includes(k) && series[k].length));
    if (!keys.length) { el.innerHTML = `<div class="empty">No rated games.</div>`; return; }
    const W = 560, H = 240, padL = 42, padR = 64, padB = 24, padT = 10;
    const all = keys.flatMap((k) => series[k]);
    const t = (d) => new Date(d + "T00:00:00Z").getTime();
    const tMin = Math.min(...all.map((p) => t(p[0]))), tMax = Math.max(...all.map((p) => t(p[0]))) || tMin + 1;
    let rMin = Math.min(...all.map((p) => p[1])), rMax = Math.max(...all.map((p) => p[1]));
    rMin = Math.floor((rMin - 20) / 50) * 50; rMax = Math.ceil((rMax + 20) / 50) * 50;
    const x = (d) => padL + ((t(d) - tMin) / (tMax - tMin || 1)) * (W - padL - padR);
    const y = (r) => padT + (1 - (r - rMin) / (rMax - rMin)) * (H - padT - padB);
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Rating over time">`;
    const ticks = 4;
    for (let i = 0; i <= ticks; i++) {
      const r = rMin + ((rMax - rMin) / ticks) * i;
      s += `<line x1="${padL}" x2="${W - padR}" y1="${y(r)}" y2="${y(r)}" stroke="${css("--grid")}"/><text x="${padL - 6}" y="${y(r) + 4}" text-anchor="end">${Math.round(r)}</text>`;
    }
    const y0 = new Date(tMin).getUTCFullYear(), y1 = new Date(tMax).getUTCFullYear();
    for (let yr = y0 + 1; yr <= y1; yr++) {
      const xx = x(`${yr}-01-01`);
      s += `<text x="${xx}" y="${H - 6}" text-anchor="middle">${yr}</text><line x1="${xx}" x2="${xx}" y1="${padT}" y2="${H - padB}" stroke="${css("--grid")}"/>`;
    }
    const labelYs = [];
    keys.forEach((k) => {
      const pts = series[k];
      const d = pts.map((p, i) => `${i && t(p[0]) - t(pts[i - 1][0]) < 60 * 864e5 ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
      s += `<path d="${d}" fill="none" stroke="${tcColor(k)}" stroke-width="2" stroke-linejoin="round"/>`;
      const last = pts[pts.length - 1];
      let ly = y(last[1]);
      while (labelYs.some((v) => Math.abs(v - ly) < 14)) ly += 14;
      labelYs.push(ly);
      s += `<text x="${x(last[0]) + 6}" y="${ly + 4}" class="lbl">${esc(k)} ${last[1]}</text>`;
    });
    s += `<line id="xh" x1="0" x2="0" y1="${padT}" y2="${H - padB}" stroke="${css("--text-secondary")}" visibility="hidden"/>`;
    s += `<rect id="hit" x="${padL}" y="${padT}" width="${W - padL - padR}" height="${H - padT - padB}" fill="transparent"/>`;
    el.innerHTML = (keys.length > 1 ? `<div class="legend">${keys.map((k) => `<span><i style="background:${tcColor(k)}"></i>${esc(k)}</span>`).join("")}</div>` : "") + s + "</svg>";
    const svg = el.querySelector("svg"), xh = svg.querySelector("#xh");
    svg.querySelector("#hit").addEventListener("mousemove", (ev) => {
      const pt = svg.createSVGPoint(); pt.x = ev.clientX; pt.y = ev.clientY;
      const p = pt.matrixTransform(svg.getScreenCTM().inverse());
      const tt = tMin + ((p.x - padL) / (W - padL - padR)) * (tMax - tMin);
      xh.setAttribute("x1", p.x); xh.setAttribute("x2", p.x); xh.setAttribute("visibility", "visible");
      const date = new Date(tt).toISOString().slice(0, 10);
      const lines = keys.map((k) => {
        const pts = series[k]; let best = null;
        for (const q of pts) { if (q[0] <= date) best = q; else break; }
        return best ? `<span style="color:${tcColor(k)}">■</span> ${esc(k)}: <b>${best[1]}</b> <span style="opacity:.7">(${best[0]})</span>` : null;
      }).filter(Boolean);
      showTip(`<b>${date}</b><br>${lines.join("<br>")}`, ev);
    });
    svg.querySelector("#hit").addEventListener("mouseleave", () => { xh.setAttribute("visibility", "hidden"); hideTip(); });
  }

  // ---------------------------------------------------------------- board
  const GLYPH = Object.fromEntries(Object.entries({ k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟" }).map(([k, v]) => [k, v + "\uFE0E"]));  // FE0E = text style, never emoji
  function board(fen, flip, marks = {}) {
    const rows = fen.split(" ")[0].split("/");
    const grid = rows.map((r) => r.replace(/\d/g, (d) => ".".repeat(+d)).split(""));
    let html = "";
    for (let ri = 0; ri < 8; ri++) {
      for (let fi = 0; fi < 8; fi++) {
        const r = flip ? 7 - ri : ri, f = flip ? 7 - fi : fi;
        const sq = "abcdefgh"[f] + (8 - r);
        const c = grid[r][f];
        const light = (r + f) % 2 === 0;
        const mk = marks[sq] ? ` ${marks[sq]}` : "";
        const piece = c === "." ? "" : `<span class="pc ${c === c.toUpperCase() ? "w" : "b"}">${GLYPH[c.toLowerCase()]}</span>`;
        const coords = (fi === 0 ? `<span class="co rk">${8 - r}</span>` : "") + (ri === 7 ? `<span class="co fl">${"abcdefgh"[f]}</span>` : "");
        html += `<div class="sq ${light ? "l" : "d"}${mk}" data-sq="${sq}">${coords}${piece}</div>`;
      }
    }
    return `<div class="board">${html}</div>`;
  }

  // ---------------------------------------------------------------- sections
  const pct = (v) => (v == null ? "–" : `${Math.round(v)}%`);
  function delta(now, before, better = "up", unit = "") {
    if (now == null || before == null) return "";
    const d = +(now - before).toFixed(2);
    if (Math.abs(d) < 0.01) return `<span class="delta">no change</span>`;
    const good = (d > 0) === (better === "up");
    return `<span class="delta ${good ? "up" : "down"}">${d > 0 ? "▲" : "▼"} ${Math.abs(d)}${unit}</span>`;
  }

  function renderKpis(v) {
    const a = v.agg, t = a.totals, e = a.engine, rec = a.recent;
    const r = rec.recent, b = rec.before || {};
    const ratings = Object.entries(a.current_rating).sort((x, y) => TC_ORDER.indexOf(x[0]) - TC_ORDER.indexOf(y[0]));
    const tiles = [
      { label: "Games", value: t.n.toLocaleString(), sub: `${t.w}W · ${t.d}D · ${t.l}L` },
      { label: "Score", value: pct(t.score), sub: `Last ${rec.window}: ${pct(r.score)} ${delta(r.score, b.score, "up", "pp")}` },
      ...ratings.slice(0, 4).map(([tc, rt]) => ({ label: `${tc} rating`, value: rt, sub: `Peak ${a.peak_rating[tc]}` })),
    ];
    if (e) {
      tiles.push({ label: "Accuracy", value: pct(e.accuracy), sub: `Last ${rec.window}: ${pct(r.accuracy)} ${delta(r.accuracy, b.accuracy, "up", "pp")}` });
      tiles.push({ label: "Blunders / game", value: e.blunders_pg, sub: `Last ${rec.window}: ${r.blunders_pg} ${delta(r.blunders_pg, b.blunders_pg, "down")}` });
    }
    $("#kpis").innerHTML = tiles.map((k) => `<div class="kpi"><div class="label">${esc(k.label)}</div><div class="value">${esc(k.value)}</div><div class="sub">${k.sub}</div></div>`).join("");
  }

  function renderInsights(v) {
    const list = v.insights;
    if (!list.length) { $("#insights").innerHTML = `<div class="empty">No strong patterns yet: play more games or wait for engine analysis.</div>`; return; }
    let n = 0;
    $("#insights").innerHTML = list.map((i) => `
      <article class="insight ${i.tone === "keep" ? "keep" : ""}">
        <div class="rank">${i.tone === "keep" ? "Strength" : `Priority ${++n}`}</div>
        <h4>${esc(i.title)}</h4>
        <p>${esc(i.detail)}</p>
        <p class="action"><b>${i.tone === "keep" ? "Keep doing" : "Try this"}</b>${esc(i.action)}</p>
      </article>`).join("");
  }

  function renderTraining(v) {
    const q = v.training;
    if (!q.length) { $("#training").innerHTML = `<div class="empty">No analysed blunders yet.</div>`; return; }
    $("#training").innerHTML = q.map((p, idx) => {
      const flip = p.fen.split(" ")[1] === "b";
      const side = flip ? "Black" : "White";
      return `<div class="puzzle" data-idx="${idx}">
        <div class="head"><b>${esc(p.date)}</b> vs ${esc(p.opponent)} · ${esc(p.time_class)} · <span class="tag">${esc(p.phase)}</span></div>
        <div class="bd">${board(p.fen, flip)}</div>
        <div class="q">${side} to play (move ${p.move_no}). You played <b>${esc(p.played)}</b>${p.clock != null ? ` with ${fmtClock(p.clock)} left` : ""}. What was better?</div>
        <button type="button">Reveal answer</button>
        <div class="answer" hidden>
          Best was <b style="color:var(--good)">${esc(p.best)}</b>. <span class="tag">${esc(TAG_LABEL[p.tag] || p.tag)}</span><br>
          ${explain(p)} <a href="${esc(p.url)}" target="_blank" rel="noopener">Open game ↗</a>
        </div>
      </div>`;
    }).join("") + (q.length > 6 ? `<button type="button" id="more-puzzles" class="more">Show ${q.length - 6} more</button>` : "");
    $("#training").querySelectorAll(".puzzle").forEach((el, i) => { if (i >= 6) el.hidden = true; });
    $("#more-puzzles")?.addEventListener("click", (e) => { $("#training").querySelectorAll(".puzzle").forEach((el) => (el.hidden = false)); e.target.remove(); });
    $("#training").querySelectorAll(".puzzle").forEach((el) => {
      el.querySelector("button").addEventListener("click", (e) => {
        const p = q[+el.dataset.idx];
        const flip = p.fen.split(" ")[1] === "b";
        const marks = {};
        if (p.played_uci) { marks[p.played_uci.slice(0, 2)] = "hl-bad"; marks[p.played_uci.slice(2, 4)] = "hl-bad"; }
        if (p.best_uci) { marks[p.best_uci.slice(0, 2)] = "hl-good"; marks[p.best_uci.slice(2, 4)] = "hl-good"; }
        el.querySelector(".bd").innerHTML = board(p.fen, flip, marks);
        el.querySelector(".answer").hidden = false;
        e.target.remove();
      });
    });
  }
  const fmtClock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  function explain(p) {
    const ev = (cp) => (Math.abs(cp) >= 9000 ? (cp > 0 ? "mate" : "getting mated") : `${cp > 0 ? "+" : ""}${(cp / 100).toFixed(1)}`);
    const pov = p.fen.split(" ")[1] === "w" ? 1 : -1;
    const reply = p.reply ? ` After ${esc(p.played)}, your opponent's best reply was <b>${esc(p.reply)}</b>${p.piece ? `, winning your ${esc(p.piece)}` : ""}.` : "";
    return `Evaluation went from ${ev(pov * p.eval_before)} to ${ev(pov * p.eval_after)} (your view).${reply}`;
  }

  function renderCharts(v) {
    const a = v.agg;
    ratingChart($("#rating-chart"), view === "all" ? a.rating_history : { [view]: a.rating_history[view] || [] });

    const total = a.totals.n;
    hbar($("#categories"), a.by_category.map(([k, n]) => ({ label: k, value: n, sub: `${Math.round(100 * n / total)}%`, tip: `${k}: ${n} games (${Math.round(100 * n / total)}%)` })), { labelW: 200, aria: "Game categories" });

    columns($("#trend-score"), a.trend.map((m) => ({ label: m.month.slice(2).replace("-", "/"), value: m.score, faint: m.n < 5, tip: `<b>${m.month}</b><br>Score ${m.score}% · ${m.n} games${m.n < 5 ? " (small sample)" : ""}<br>${m.w}W ${m.d}D ${m.l}L` })), { max: 100, ref: 50, fmt: (x) => `${Math.round(x)}%`, aria: "Score by month" });
    columns($("#trend-blunders"), a.trend.map((m) => ({ label: m.month.slice(2).replace("-", "/"), value: m.blunders_pg, tip: `<b>${m.month}</b><br>${m.blunders_pg} blunders/game<br>Accuracy ${m.accuracy ?? "–"}%` })), { color: css("--series-2"), aria: "Blunders per game by month" });

    const e = a.engine;
    if (e) {
      hbar($("#phase"), ["opening", "middlegame", "endgame"].map((p) => ({ label: PHASE_LABEL[p], value: e.phase_blunders[p] || 0, tip: `${e.phase_blunders[p]} blunders per game in the ${p}` })), { color: css("--series-2"), fmt: (x) => x.toFixed(2), aria: "Blunders per game by phase" });
      const tot = Object.values(e.tags).reduce((s, x) => s + x, 0) || 1;
      hbar($("#tags"), Object.entries(e.tags).map(([k, n]) => ({ label: TAG_LABEL[k] || k, value: n, sub: `${Math.round(100 * n / tot)}%`, tip: `${TAG_LABEL[k] || k}: ${n} blunders` })), { color: css("--series-2"), labelW: 200, aria: "Blunder types" });
    } else {
      $("#phase").innerHTML = $("#tags").innerHTML = `<div class="empty">Engine analysis hasn't run yet.</div>`;
    }
    const lossN = a.totals.l || 1, winN = a.totals.w || 1;
    hbar($("#losses-by"), a.losses_by.map(([k, n]) => ({ label: k, value: n, sub: `${Math.round(100 * n / lossN)}%` })), { color: css("--series-2"), aria: "How you lose" });
    hbar($("#wins-by"), a.wins_by.map(([k, n]) => ({ label: k, value: n, sub: `${Math.round(100 * n / winN)}%` })), { aria: "How you win" });
  }

  let openSort = { key: "n", dir: -1 };
  function renderOpenings(v) {
    const min = 3;
    const rows = v.agg.by_opening.filter((r) => r.n >= min).map((r) => {
      const [name, color] = r.key.split(" · ");
      return { ...r, name, color };
    });
    rows.sort((x, y) => ((x[openSort.key] ?? -1) > (y[openSort.key] ?? -1) ? 1 : -1) * openSort.dir);
    const cols = [["name", "Opening"], ["color", "As"], ["n", "Games", 1], ["wdl", "W / D / L"], ["score", "Score", 1], ["accuracy", "Accuracy", 1], ["blunders_pg", "Blunders/g", 1]];
    const head = cols.map(([k, l, num]) => `<th data-k="${k}" class="${num ? "num" : ""}">${l}${openSort.key === k ? (openSort.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("");
    const body = rows.map((r) => `<tr>
      <td>${esc(r.name)}</td><td>${esc(r.color)}</td><td class="num">${r.n}</td>
      <td>${wdlBar(r)}</td><td class="num">${pct(r.score)}</td><td class="num">${r.accuracy != null ? pct(r.accuracy) : "–"}</td><td class="num">${r.blunders_pg ?? "–"}</td></tr>`).join("");
    $("#openings").innerHTML = `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table><p class="muted small">Openings with at least ${min} games.</p>`;
    $("#openings").querySelectorAll("th").forEach((th) => th.addEventListener("click", () => {
      const k = th.dataset.k; if (k === "wdl") return;
      openSort = { key: k, dir: openSort.key === k ? -openSort.dir : (k === "name" || k === "color" ? 1 : -1) };
      renderOpenings(v);
    }));
    bindTips($("#openings"));
  }
  function wdlBar(r) {
    const seg = (n, c, l) => (n ? `<span style="flex:${n};background:${c}"></span>` : "");
    return `<div class="wdl" data-tip="${r.w} wins · ${r.d} draws · ${r.l} losses">${seg(r.w, css("--series-1"))}${seg(r.d, css("--neutral"))}${seg(r.l, css("--series-2"))}</div>`;
  }

  function renderSplits(v) {
    const a = v.agg, ref = a.totals.score;
    const blocks = [
      ["By colour", a.by_color], ["By opponent rating", a.by_rating_diff], ["By time of day", a.by_hour],
      ["By weekday", a.by_weekday], ["Game # in a session", a.by_session_idx], ["After the previous game", a.by_prev_result],
      ["By game length (moves)", a.by_length], ...(view === "all" ? [["By time control", a.by_time_class]] : []),
    ];
    $("#splits").innerHTML = blocks.map(([t], i) => `<div><h3>${t}</h3><div class="chart" id="split-${i}"></div></div>`).join("");
    blocks.forEach(([t, rows], i) => hbar($(`#split-${i}`), rows.map((r) => ({
      label: r.key, value: r.score ?? 0, sub: `n=${r.n}`,
      tip: `<b>${esc(r.key)}</b><br>Score ${r.score}% over ${r.n} games<br>${r.w}W ${r.d}D ${r.l}L${r.accuracy ? `<br>Accuracy ${r.accuracy}%` : ""}`,
    })), { max: 100, ref, fmt: pct, labelW: 150, aria: t }));
  }

  // ---------------------------------------------------------------- games table
  let page = 0;
  const PAGE = 40;
  function filteredGames() {
    const r = $("#f-result").value, c = $("#f-category").value, q = $("#f-search").value.trim().toLowerCase();
    return games.filter((g) => (view === "all" || g.time_class === view) && (!r || g.result === r) && (!c || g.category === c) &&
      (!q || g.opening.toLowerCase().includes(q) || (g.opponent || "").toLowerCase().includes(q) || g.eco.toLowerCase().includes(q)));
  }
  function renderGames() {
    const list = filteredGames();
    const pages = Math.max(1, Math.ceil(list.length / PAGE));
    page = Math.min(page, pages - 1);
    const rows = list.slice(page * PAGE, page * PAGE + PAGE).map((g) => `<tr>
      <td>${g.date}</td><td>${esc(g.time_class)}</td><td>${g.color === "white" ? "♔" : "♚"} ${esc(g.opponent)} <span class="muted">(${g.opp_rating ?? "?"})</span></td>
      <td class="res-${g.result}">${g.result}</td><td>${esc(g.category)}</td><td>${esc(g.opening)}</td><td class="num">${g.moves_n}</td>
      <td class="num">${g.engine?.accuracy != null ? Math.round(g.engine.accuracy) + "%" : "–"}</td><td class="num">${g.engine ? g.engine.blunders : "–"}</td>
      <td><a href="${esc(g.url)}" target="_blank" rel="noopener">view ↗</a></td></tr>`).join("");
    $("#games").innerHTML = `<table><thead><tr><th>Date</th><th>Type</th><th>Opponent</th><th>Result</th><th>Category</th><th>Opening</th><th class="num">Moves</th><th class="num">Acc.</th><th class="num">Blund.</th><th></th></tr></thead><tbody>${rows || `<tr><td colspan="10" class="empty">No games match.</td></tr>`}</tbody></table>`;
    $("#pager").innerHTML = `<button ${page === 0 ? "disabled" : ""} data-d="-1">← Prev</button><span>Page ${page + 1} of ${pages} · ${list.length} games</span><button ${page >= pages - 1 ? "disabled" : ""} data-d="1">Next →</button>`;
    $("#pager").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { page += +b.dataset.d; renderGames(); }));
  }

  // ---------------------------------------------------------------- boot
  function render() {
    const v = summary.views[view];
    renderKpis(v); renderInsights(v); renderTraining(v); renderCharts(v); renderOpenings(v); renderSplits(v);
    const cats = [...new Set(games.filter((g) => view === "all" || g.time_class === view).map((g) => g.category))].sort();
    const sel = $("#f-category"), cur = sel.value;
    sel.innerHTML = `<option value="">All categories</option>` + cats.map((c) => `<option ${c === cur ? "selected" : ""}>${esc(c)}</option>`).join("");
    page = 0; renderGames();
    document.querySelectorAll("#views button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.v === view));
  }

  async function boot() {
    try {
      [summary, games] = await Promise.all([fetch("data/summary.json").then((r) => r.json()), fetch("data/games.json").then((r) => r.json())]);
    } catch (e) {
      document.querySelector("main").innerHTML = `<div class="card">Couldn't load data/summary.json. Run <code>python scripts/analyze.py</code> first.</div>`;
      return;
    }
    $("#handle").textContent = "@" + summary.username;
    const e = summary.views.all.agg.engine;
    $("#meta").textContent = `${summary.range.first} → ${summary.range.last} · ${summary.views.all.agg.totals.n} games · ${e ? e.analysed + " engine-analysed" : "no engine analysis yet"} · updated ${new Date(summary.generated_at).toLocaleString()}`;
    const vs = Object.keys(summary.views).sort((a, b) => (a === "all" ? -1 : b === "all" ? 1 : TC_ORDER.indexOf(a) - TC_ORDER.indexOf(b)));
    $("#views").innerHTML = vs.map((k) => `<button type="button" data-v="${k}" aria-pressed="false">${k === "all" ? "All games" : k}</button>`).join("");
    $("#views").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { view = b.dataset.v; history.replaceState(null, "", "#" + view); render(); }));
    if (location.hash && summary.views[location.hash.slice(1)]) view = location.hash.slice(1);
    ["#f-result", "#f-category"].forEach((s) => $(s).addEventListener("change", () => { page = 0; renderGames(); }));
    $("#f-search").addEventListener("input", () => { page = 0; renderGames(); });
    render();
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", render);
  }
  boot();
})();
