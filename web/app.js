/* Dashboard en vivo – 3 carteras independientes (BYMA + S&P 500 + Plazo Fijo Galicia) */
const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);
const fmt = (n, d = 2) => (n === null || n === undefined || Number.isNaN(n)) ? "—" :
  Number(n).toLocaleString("es-AR", { minimumFractionDigits: d, maximumFractionDigits: d });
const money = (n, cur = "ARS") => (n === null || n === undefined) ? "—" : (cur === "USD" ? "US$ " : "$ ") + fmt(n, 2);
const moneyArs = (n) => money(n, "ARS");
const pct = (n, d = 2) => (n === null || n === undefined) ? "—" : fmt(n * 100, d) + "%";
const cls = (n) => (n > 0 ? "pos" : n < 0 ? "neg" : "");
const time = (ts) => new Date(ts * 1000).toLocaleTimeString("es-AR");
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmtQty = (q) => Number.isInteger(q) ? String(q) : fmt(q, 4);

const SLEEVE_LABELS = {
  byma: { conservative: "Conservadora", aggressive: "Agresiva" },
  sp500: { conservative: "Core S&P 500", aggressive: "Táctica S&P 500" },
  plazo_fijo: { plazo_fijo: "Plazo Fijo 30d" },
};

let pnlChart, sleeveChart;
let activeDesk = "byma";
let allDesks = {};
let comparisonData = null;
let lastBib = [];

function sleeveName(deskId, key) {
  return (SLEEVE_LABELS[deskId] && SLEEVE_LABELS[deskId][key]) || key;
}

function initCharts() {
  pnlChart = new Chart($("#pnl-chart"), {
    type: "line",
    data: { labels: [], datasets: [
      { label: "P&L día", data: [], borderColor: "#4f8cff", backgroundColor: "rgba(79,140,255,.12)", fill: true, tension: .25, pointRadius: 0, borderWidth: 2 },
      { label: "Realizado", data: [], borderColor: "#19c37d", tension: .25, pointRadius: 0, borderWidth: 1.5 },
      { label: "No realizado", data: [], borderColor: "#a26bff", tension: .25, pointRadius: 0, borderWidth: 1, borderDash: [4, 3] },
    ]},
    options: { animation: false, responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { color: "#8a97ad" } } },
      scales: { x: { ticks: { color: "#8a97ad", maxTicksLimit: 8 }, grid: { color: "#1c2536" } },
                y: { ticks: { color: "#8a97ad" }, grid: { color: "#1c2536" } } } },
  });
  sleeveChart = new Chart($("#sleeve-chart"), {
    type: "bar",
    data: { labels: ["Conservadora", "Agresiva"], datasets: [
      { label: "Objetivo %", data: [80, 20], backgroundColor: "rgba(138,151,173,.35)" },
      { label: "Capital %", data: [80, 20], backgroundColor: "#4f8cff" },
      { label: "Invertido % del total invertido", data: [0, 0], backgroundColor: "#19c37d" },
    ]},
    options: { animation: false, responsive: true, maintainAspectRatio: false, indexAxis: "y",
      plugins: { legend: { labels: { color: "#8a97ad", boxWidth: 10, font: { size: 10 } } } },
      scales: { x: { max: 100, ticks: { color: "#8a97ad" }, grid: { color: "#1c2536" } }, y: { ticks: { color: "#8a97ad" } } } },
  });
}

function renderTabsAndLeaderboard() {
  let totalCapArs = 0;
  let totalDayPnlArs = 0;

  ["byma", "sp500", "plazo_fijo"].forEach((id) => {
    const d = allDesks[id];
    const btn = $(`#tab-${id}`);
    if (btn) btn.classList.toggle("active", id === activeDesk);
    if (!d) return;
    const k = d.kpis || {};
    const capArs = d.capital_base_ars || d.capital || 1000000;
    const dayPnlArs = k.day_pnl_ars ?? k.day_pnl ?? 0;
    const dayPct = k.day_pnl_pct ?? k.pnl_pct ?? 0;
    totalCapArs += capArs;
    totalDayPnlArs += dayPnlArs;

    const stEl = $(`#tab-${id}-state`);
    if (stEl) {
      stEl.className = "badge " + d.state;
      stEl.textContent = d.state;
    }
    const pnlEl = $(`#tab-${id}-pnl`);
    if (pnlEl) {
      pnlEl.className = cls(dayPnlArs);
      pnlEl.textContent = `Hoy: ${moneyArs(dayPnlArs)} (${pct(dayPct, 2)})`;
    }
    if (id === "sp500" && $("#tab-sp500-fx")) {
      $("#tab-sp500-fx").textContent = `$1M ARS → US$ ${fmt(d.capital, 2)} (MEP $${fmt(d.fx_rate, 0)})`;
    }
    if (id === "plazo_fijo" && $("#tab-pf-tna") && d.fixed_deposit) {
      $("#tab-pf-tna").textContent = `$1M ARS · TNA ${fmt(d.fixed_deposit.tna_pct, 2)}%`;
    }
  });

  const sumEl = $("#combined-summary");
  if (sumEl && Object.keys(allDesks).length) {
    sumEl.innerHTML = `Total 3 carteras: <b>${moneyArs(totalCapArs)}</b> · P&amp;L Hoy: <b class="${cls(totalDayPnlArs)}">${moneyArs(totalDayPnlArs)}</b>`;
  }

  // Ranking vivo en barra superior
  const lb = $("#leaderboard-bar");
  if (lb && comparisonData && comparisonData.ranking) {
    const medals = ["🥇", "🥈", "🥉"];
    lb.innerHTML = `<span class="lb-title">🏆 COMPARATIVA VIVA ($1M ARS c/u):</span>` +
      comparisonData.ranking.map((r, i) => `
        <div class="lb-chip ${i === 0 ? "leader" : ""}" data-jump-desk="${r.desk_id}">
          <span class="lb-rank">${medals[i] || "#" + r.rank}</span>
          <b>${esc(r.name)}</b>
          <span>${moneyArs(r.equity_ars)}</span>
          <span class="${cls(r.total_pnl_ars)}">(${r.total_pnl_ars >= 0 ? "+" : ""}${moneyArs(r.total_pnl_ars)} · ${pct(r.total_pnl_pct, 2)})</span>
        </div>`).join("");
    lb.querySelectorAll("[data-jump-desk]").forEach((el) => {
      el.addEventListener("click", () => {
        activeDesk = el.dataset.jumpDesk;
        renderTabsAndLeaderboard();
        renderDesk(allDesks[activeDesk]);
      });
    });
  }
}

function renderInstrumentAnalyst(s) {
  const ia = s.instrument_analysis || {};
  const macro = ia.macro || {};
  if (ia.bibliography && ia.bibliography.length) {
    lastBib = ia.bibliography;
  }

  const stanceEl = $("#ia-stance");
  stanceEl.className = "badge " + (macro.stance || "WARMUP");
  stanceEl.textContent = macro.stance_label || macro.stance || "Pendiente";

  const sel = ia.selected_symbols || [];
  const total = (ia.rankings || []).length;
  const runTime = ia.ts ? time(ia.ts) : "sin ejecutar";
  $("#ia-meta").textContent = ia.executed
    ? `Ejecutado ${ia.day || ""} a las ${runTime} · ${sel.length}/${total} instrumentos seleccionados hoy (${sel.join(", ") || "ninguno"})`
    : "Se ejecutará automáticamente al iniciar la jornada.";

  $("#ia-global").textContent = macro.global_context || "—";
  $("#ia-local").textContent = macro.local_context || "—";
  $("#ia-thesis").textContent = macro.direction_thesis || "—";

  const met = macro.metrics || {};
  $("#ia-metrics").innerHTML = [
    ["Amplitud", met.breadth_pct != null ? `${fmt(met.breadth_pct, 1)}%` : "—", met.breadth_pct >= 50 ? "pos" : "neg"],
    ["Tendencia base", met.avg_trend_pct != null ? `${fmt(met.avg_trend_pct, 3)}%` : "—", cls(met.avg_trend_pct)],
    ["Volatilidad", met.avg_vol_pct != null ? `${fmt(met.avg_vol_pct, 3)}%` : "—", ""],
    ["Cíclicos vs Def.", met.cyclical_vs_defensive_pct != null ? `${fmt(met.cyclical_vs_defensive_pct, 3)}%` : "—", cls(met.cyclical_vs_defensive_pct)],
  ].map(([l, v, c]) => `<span class="pill ${c}">${l}: <b>${v}</b></span>`).join("");

  const fav = (macro.favored_sectors || []).map((sec) => `<span class="pill pos">▲ ${esc(sec)}</span>`);
  const avd = (macro.avoid_sectors || []).map((sec) => `<span class="pill neg">▼ ${esc(sec)}</span>`);
  $("#ia-sectors").innerHTML = fav.concat(avd).join("") || `<span class="pill">Sectores balanceados</span>`;

  $("#ia-bullish").innerHTML = (macro.bullish_drivers || []).map((x) => `<li>${esc(x)}</li>`).join("") || "<li>—</li>";
  $("#ia-bearish").innerHTML = (macro.bearish_risks || []).map((x) => `<li>${esc(x)}</li>`).join("") || "<li>—</li>";

  const vClass = (v) => v === "SELECCIONADO" ? "SELECCIONADO" : v === "DESCARTADO" ? "DESCARTADO" : "OBSERVACION";
  $("#instrument-rankings tbody").innerHTML = (ia.rankings || []).map((r) => {
    const sc = r.scores || {};
    return `<tr class="${r.selected ? "" : "row-excluded"}">
      <td><b>${esc(r.symbol)}</b></td>
      <td>${esc(r.sector)}</td>
      <td><span class="verdict ${vClass(r.verdict)}">${esc(r.verdict)}</span></td>
      <td><b>${fmt(r.total_score, 1)}</b></td>
      <td>${fmt(sc.value, 0)}</td>
      <td>${fmt(sc.technical, 0)}</td>
      <td>${fmt(sc.macro_fi, 0)}</td>
      <td>${fmt(sc.quant, 0)} <span class="muted">(${fmt(r.ker, 2)})</span></td>
      <td>${fmt(sc.micro, 0)}</td>
      <td class="pattern-cell">${esc(r.pattern)}</td>
      <td class="thesis-cell">${esc(r.rationale)}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="11" class="muted">Iniciá la cartera para ejecutar el análisis diario de instrumentos…</td></tr>`;
}

function renderFixedDeposit(s) {
  const fd = s.fixed_deposit || {};
  $("#pf-cycle-badge").textContent = `Ciclo #${fd.cycle_number || 1} · Día ${fd.days_in_cycle || 0}/${fd.term_days || 30}`;
  const fmtDate = (iso) => iso ? new Date(iso).toLocaleDateString("es-AR") : "—";
  $("#pf-kv").innerHTML = [
    ["Banco / Producto", `${esc(fd.bank || "Banco Galicia")} · ${esc(fd.product || "PF 30d")}`],
    ["Capital invertido ciclo actual", moneyArs(fd.principal_ars)],
    ["TNA (Tasa Nominal Anual)", `${fmt(fd.tna_pct, 2)}%`],
    ["TEM (Rendimiento 30 días)", `${fmt(fd.tem_30d_pct, 3)}%`],
    ["TEA (Anual efectiva c/renovación)", `${fmt(fd.tea_pct, 2)}%`],
    ["Interés diario devengado", `+${moneyArs(fd.daily_interest_ars)} / día`],
    ["Interés al vencimiento (30d)", `+${moneyArs(fd.cycle_interest_ars)}`],
    ["Devengado acumulado ciclo actual", `+${moneyArs(fd.accrued_interest_ars)}`],
    ["Fecha constitución / Vencimiento", `${fmtDate(fd.cycle_started_at)} → ${fmtDate(fd.maturity_at)}`],
    ["Días restantes del ciclo", `${fd.days_remaining ?? 30} días`],
    ["Renovación automática", fd.auto_renew ? "SÍ (capital + intereses)" : "NO"],
  ].map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`).join("");

  $("#pf-projections tbody").innerHTML = (fd.projections || []).map((p) => `
    <tr>
      <td><b>${esc(p.label)}</b></td>
      <td>${moneyArs(p.equity_ars)}</td>
      <td class="pos">+${moneyArs(p.gain_ars)}</td>
      <td class="pos">+${fmt(p.gain_pct, 2)}%</td>
    </tr>`).join("");

  if (comparisonData) {
    const leader = comparisonData.leader;
    $("#cmp-leader-lbl").textContent = leader ? `Líder actual: ${leader.name} (${pct(leader.total_pnl_pct, 2)})` : "—";
    $("#cmp-ranking tbody").innerHTML = (comparisonData.ranking || []).map((r) => `
      <tr>
        <td><b>#${r.rank}</b></td>
        <td><b>${esc(r.name)}</b></td>
        <td>${esc(r.strategy)}</td>
        <td><b>${moneyArs(r.equity_ars)}</b></td>
        <td class="${cls(r.day_pnl_ars)}">${moneyArs(r.day_pnl_ars)}</td>
        <td class="${cls(r.total_pnl_ars)}">${moneyArs(r.total_pnl_ars)}</td>
        <td class="${cls(r.total_pnl_pct)}"><b>${pct(r.total_pnl_pct, 2)}</b></td>
        <td class="thesis-cell">${esc(r.extra)}</td>
      </tr>`).join("");

    $("#cmp-history tbody").innerHTML = (comparisonData.daily_history || []).map((h) => `
      <tr>
        <td><b>${esc(h.date)}</b></td>
        <td>${esc(h.updated_at)}</td>
        <td class="${cls(h.byma_pnl_pct)}">${moneyArs(h.byma_equity_ars)} (${pct(h.byma_pnl_pct, 2)})</td>
        <td class="${cls(h.sp500_pnl_pct)}">${moneyArs(h.sp500_equity_ars)} (${pct(h.sp500_pnl_pct, 2)})</td>
        <td class="${cls(h.pf_pnl_pct)}">${moneyArs(h.pf_equity_ars)} (${pct(h.pf_pnl_pct, 2)})</td>
        <td><b>${esc(h.leader_name)}</b></td>
      </tr>`).join("") || `<tr><td colspan="6" class="muted">Registrando primer día…</td></tr>`;
  }

  $("#pf-activity").innerHTML = (s.activity || []).map((a) => `<div class="item ${a.level}"><div class="meta">${time(a.ts)} · ${esc(a.agent)}</div>${esc(a.msg)}</div>`).join("") || `<div class="muted">Sin actividad aún</div>`;
}

function renderDesk(s) {
  if (!s) return;
  const deskId = s.desk_id || activeDesk;
  const cur = s.currency || "ARS";
  const isPF = deskId === "plazo_fijo" || s.strategy_mode === "fixed_deposit";
  const isUSD = cur === "USD" && (s.fx_rate || 1) > 1;

  // Toggle visibility between Trading view and Plazo Fijo view
  $$(".trading-only").forEach((el) => el.classList.toggle("hidden", isPF));
  $$(".pf-only").forEach((el) => el.classList.toggle("hidden", !isPF));

  // header
  const deskLabel = s.desk_name || deskId.toUpperCase();
  const fxNote = isUSD ? ` · TC MEP $${fmt(s.fx_rate, 0)} ($1M ARS → US$ ${fmt(s.capital, 2)})` : "";
  $("#mode").innerHTML = (s.live ? `<span class="badge live">LIVE · DINERO REAL</span> ${esc(s.broker)}` : esc(s.mode)) +
    ` · <b>${esc(deskLabel)}</b>${esc(fxNote)}`;
  $("#state-badge").className = "badge " + s.state; $("#state-badge").textContent = s.state;
  const ses = s.session || {};
  $("#session-badge").className = "badge " + (ses.phase || ""); $("#session-badge").textContent = ses.phase || "—";
  const tz = deskId === "sp500" ? "America/New_York" : "America/Argentina/Buenos_Aires";
  const tzLbl = deskId === "sp500" ? "EST/EDT" : "ART";
  $("#clock").textContent = ses.now ? new Date(ses.now).toLocaleTimeString("es-AR", { timeZone: tz }) + " " + tzLbl : "";
  $("#state-reason").textContent = `[${deskLabel}] ${s.state_reason} · Sesión: ${ses.reason || "—"}` +
    (ses.opens_at && !ses.is_open ? ` · Próxima apertura: ${new Date(ses.opens_at).toLocaleString("es-AR")}` : "");

  const st = s.state;
  $("#btn-start").disabled = st === "RUNNING" || st === "PAUSED";
  $("#btn-pause").disabled = st !== "RUNNING";
  $("#btn-resume").disabled = st !== "PAUSED";
  $("#btn-stop").disabled = st === "STOPPED";
  $("#btn-broker").disabled = isPF;

  // KPIs
  const k = s.kpis;
  const dayPnl = k.day_pnl ?? k.pnl;
  const dayPnlPct = k.day_pnl_pct ?? k.pnl_pct;
  const totPnl = k.total_pnl ?? (k.equity - s.capital);
  const totPnlPct = k.total_pnl_pct ?? (s.capital ? (k.equity / s.capital - 1) : 0);

  let kp;
  if (isPF) {
    const fd = s.fixed_deposit || {};
    kp = [
      ["Equity Total (ARS)", moneyArs(k.equity_ars), ""],
      ["Interés Diario (ARS)", `+${moneyArs(k.day_pnl_ars)}`, "pos"],
      ["Rendimiento Día %", pct(dayPnlPct, 3), "pos"],
      ["Devengado Ciclo 30d", `+${moneyArs(fd.accrued_interest_ars)}`, "pos"],
      ["Interés a 30 días", `+${moneyArs(fd.cycle_interest_ars)}`, "pos"],
      ["TNA Banco Galicia", `${fmt(fd.tna_pct, 2)}%`, ""],
      ["TEM (30 días)", `${fmt(fd.tem_30d_pct, 2)}%`, ""],
      ["TEA Anual", `${fmt(fd.tea_pct, 2)}%`, "pos"],
      ["Realizado (Renov.)", moneyArs(k.realized), cls(k.realized)],
      ["Costos / Comisiones", moneyArs(0), ""],
    ];
  } else if (isUSD) {
    kp = [
      ["Equity (ARS equiv.)", moneyArs(k.equity_ars), ""],
      ["Equity (USD)", money(k.equity, "USD"), ""],
      ["P&L Hoy (ARS)", moneyArs(k.day_pnl_ars), cls(k.day_pnl_ars)],
      ["P&L Hoy (USD)", money(dayPnl, "USD"), cls(dayPnl)],
      ["P&L Hoy %", pct(dayPnlPct, 2), cls(dayPnl)],
      ["P&L Acum. (ARS)", moneyArs(k.total_pnl_ars), cls(k.total_pnl_ars)],
      ["Realizado (USD)", money(k.realized, "USD"), cls(k.realized)],
      ["No realizado (USD)", money(k.unrealized, "USD"), cls(k.unrealized)],
      ["Operaciones", k.trades, ""],
      ["Win rate", k.win_rate == null ? "—" : pct(k.win_rate, 1), ""],
      ["Exposición", pct(k.exposure_pct, 1), ""],
      ["Costos (USD)", money(k.fees, "USD"), "neg"],
    ];
  } else {
    kp = [
      ["Equity (ARS)", moneyArs(k.equity), ""],
      ["P&L Hoy (Día)", moneyArs(dayPnl), cls(dayPnl)],
      ["P&L Hoy %", pct(dayPnlPct, 2), cls(dayPnl)],
      ["P&L Acumulado", moneyArs(totPnl), cls(totPnl)],
      ["P&L Acum. %", pct(totPnlPct, 2), cls(totPnl)],
      ["Realizado", moneyArs(k.realized), cls(k.realized)],
      ["No realizado", moneyArs(k.unrealized), cls(k.unrealized)],
      ["Operaciones", k.trades, ""],
      ["Win rate", k.win_rate == null ? "—" : pct(k.win_rate, 1), ""],
      ["Profit factor", k.profit_factor == null ? "—" : (k.profit_factor >= 999 ? "∞" : fmt(k.profit_factor)), k.profit_factor >= 1 ? "pos" : k.profit_factor == null ? "" : "neg"],
      ["Exposición", pct(k.exposure_pct, 1), ""],
      ["Costos pagados", moneyArs(k.fees), "neg"],
    ];
  }
  $("#kpis").innerHTML = kp.map(([l, v, c]) => `<div class="kpi"><div class="l">${l}</div><div class="v ${c}">${v}</div></div>`).join("");

  // P&L chart (siempre en moneda nativa del desk o ARS en PF)
  const curve = s.equity_curve || [];
  pnlChart.data.labels = curve.map((p) => time(p.ts));
  pnlChart.data.datasets[0].data = curve.map((p) => isPF ? p.total_pnl : p.pnl);
  pnlChart.data.datasets[1].data = curve.map((p) => p.realized);
  pnlChart.data.datasets[2].data = curve.map((p) => p.unrealized);
  const last = curve[curve.length - 1];
  pnlChart.data.datasets[0].borderColor = isPF ? "#19c37d" : (last && last.pnl < 0 ? "#ff4d5e" : "#4f8cff");
  pnlChart.update();
  $("#pnl-label").textContent = isPF
    ? `${deskLabel} · Capital ${moneyArs(s.capital)} · Día ${s.minute}`
    : isUSD
      ? `${deskLabel} · $1M ARS → ${money(s.capital, "USD")} (MEP $${fmt(s.fx_rate, 0)}) · min ${s.minute}`
      : `${deskLabel} · Capital ${moneyArs(s.capital)} · minuto ${s.minute}`;

  if (isPF) {
    renderFixedDeposit(s);
    return;
  }

  // Instrument Analyst panel
  renderInstrumentAnalyst(s);

  // Mood
  const m = s.mood || {};
  $("#regime").className = "badge " + m.regime; $("#regime").textContent = m.regime || "—";
  $("#mood-needle").style.left = `calc(${(((m.score || 0) + 100) / 200) * 100}% - 2px)`;
  $("#mood-reason").textContent = m.reason || "";
  $("#mood-kv").innerHTML = [
    ["Score de ánimo", fmt(m.score, 1)], ["Amplitud (activos subiendo)", m.breadth == null ? "—" : pct(m.breadth, 0)],
    ["Tendencia índice 15m", m.trend_15m_pct == null ? "—" : fmt(m.trend_15m_pct, 3) + "%"],
    ["Ratio volatilidad", fmt(m.vol_ratio)], ["Z-score índice 1m", fmt(m.index_z)], ["Ensanche de spreads", fmt(m.spread_ratio)],
    ["Entradas permitidas", m.entries_allowed ? "SÍ" : "NO"], ["Multiplicador de tamaño", fmt(m.size_multiplier, 1)],
  ].map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`).join("");
  $("#anomalies").innerHTML = (m.anomalies || []).map((a) => `<li>${esc(a)}</li>`).join("");

  // Risk
  const r = s.risk, g = r.gate || {}, L = r.limits;
  const isLongTerm = s.strategy_mode === "long_term" || L.max_holding_minutes === 0;
  const minHold = L.min_holding_minutes || 30;
  const maxHold = L.max_holding_minutes || 120;
  const titleEl = $("#assessments-title");
  if (titleEl) {
    titleEl.textContent = isLongTerm
      ? `Oportunidades en mínimos · ${deskLabel} (Largo Plazo · retiene días/semanas)`
      : `Riesgo por activo · ${deskLabel} (ventana intradiaria ${minHold}-${maxHold} min)`;
  }
  const meter = (label, used, txt) => {
    const u = Math.max(0, Math.min(1, used || 0)); const color = u > .8 ? "var(--bad)" : u > .5 ? "var(--warn)" : "var(--ok)";
    return `<div class="meter"><div class="lbl"><span>${label}</span><span>${txt}</span></div><div class="bar"><div class="fill" style="width:${u * 100}%;background:${color}"></div></div></div>`;
  };
  const eff = r.cost_efficiency || g.cost_efficiency || {};
  const effStatus = eff.status || "WARMUP";
  const effRatioTxt = eff.gross_to_fee != null ? `${fmt(eff.gross_to_fee, 1)}x costos` : "calibrando";
  const effUsed = effStatus === "AJUSTADO" ? 0.85 : effStatus === "NORMAL" ? 0.45 : effStatus === "ESTIMULADO" ? 0.15 : 0.25;
  const maxHr = r.max_trades_per_hour || 0;
  const hrLabel = maxHr > 0 ? `${r.trades_last_hour} / ${maxHr}` : `${r.trades_last_hour} (sin tope)`;
  const hrUsed = maxHr > 0 ? r.trades_last_hour / maxHr : 0.1;
  $("#risk-meters").innerHTML =
    meter("Límite de pérdida diaria", g.daily_loss_used, `${pct(Math.min(0, g.day_pnl_pct || 0))} / -${pct(L.daily_max_loss_pct)}`) +
    meter("Drawdown intradiario", g.drawdown_used, `${pct(g.drawdown_pct || 0)} / ${pct(L.max_drawdown_pct)}`) +
    meter("Eficiencia viva (Bruto vs Costos)", effUsed, `${effStatus} · ${effRatioTxt} (req ${fmt(eff.req_cost_ratio || 4.5, 1)}x)`) +
    meter("Ritmo horario (sin tope diario)", hrUsed, `${hrLabel} · hoy: ${r.trades_today ?? k.trades ?? 0}`) +
    meter("Exposición", (k.exposure_pct || 0) / L.max_total_exposure_pct, `${pct(k.exposure_pct, 1)} / ${pct(L.max_total_exposure_pct, 0)}`);
  const dynFloor = g.dynamic_profit_floor_pct || L.positive_day_floor_pct || 0.0015;
  const peakPct = g.peak_pnl_pct || 0;
  $("#risk-kv").innerHTML = [
    ["Estrategia", isLongTerm ? "Largo Plazo (Compra en mínimos)" : `Intradiario (${minHold}-${maxHold} min)`],
    ["Horizonte de tenencia", isLongTerm ? "Días / Semanas (sin cierre forzado)" : `Máx. ${maxHold} min (cierre diario)`],
    ["Motor costos vs ganancia", `${effStatus} · prom. bruto ${money(eff.avg_gross || 0, cur)} vs fee ${money(eff.avg_fee || 0, cur)}`],
    ["Límite de operaciones/día", L.max_trades_per_day > 0 ? `${L.max_trades_per_day} ops` : "Dinámico (sin techo rígido)"],
    ["Piso móvil (sin techo)", isLongTerm ? "No aplica (largo plazo)" : (g.positive_day_protected ? `ACTIVO · piso +${pct(dynFloor)} (pico +${pct(peakPct)})` : `En espera (activa a +${pct(L.positive_day_protect_trigger_pct || 0.005)})`)],
    ["Ganancia asegurada", g.profit_locked ? "SÍ (piso alcanzado)" : "No (ganando libre)"],
    ["Enfriamiento", r.cooldown_active ? "ACTIVO" : "no"],
    ["Circuit breaker", r.halted_reason ? esc(r.halted_reason) : "OK"],
  ].map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`).join("");

  // Sleeves
  $("#sleeves-title").textContent = deskId === "sp500"
    ? "Sub-carteras S&P 500 (80% Core · 20% Táctica · USD)"
    : "Sub-carteras BYMA (80% Conservadora · 20% Agresiva · 45% máx/pos)";
  const total = s.sleeves.reduce((a, x) => a + x.capital, 0) || 1;
  sleeveChart.data.labels = s.sleeves.map((x) => sleeveName(deskId, x.name));
  sleeveChart.data.datasets[0].data = s.sleeves.map((x) => x.target_weight * 100);
  sleeveChart.data.datasets[1].data = s.sleeves.map((x) => (x.capital / total) * 100);
  sleeveChart.data.datasets[2].data = s.sleeves.map((x) => x.share_of_invested * 100);
  sleeveChart.update();
  $("#sleeves").innerHTML = s.sleeves.map((x) => `<div class="sleeve"><b>${sleeveName(deskId, x.name)}</b> (${x.allowed_risk.join("/")}) ·
    capital ${money(x.capital, cur)} · invertido ${money(x.invested, cur)} (${pct(x.utilization, 1)}) · posiciones ${x.open_positions}/${x.max_open_positions} ·
    realizado <span class="${cls(x.realized_pnl)}">${money(x.realized_pnl, cur)}</span> · win ${x.win_rate == null ? "—" : pct(x.win_rate, 0)}</div>`).join("");

  // Agents
  $("#agents").innerHTML = s.agents.map((a, idx) => `<div class="agent"><b>${idx + 1}. ${esc(a.title)}</b><p>${esc(a.mission)}</p></div>`).join("");

  // Positions
  $("#pos-count").textContent = `${s.positions.length} abiertas`;
  $("#positions tbody").innerHTML = s.positions.map((p) => `<tr><td><b>${p.symbol}</b></td><td>${sleeveName(deskId, p.sleeve)}</td>
    <td class="lvl ${p.risk_level}">${p.risk_level}</td><td>${fmtQty(p.quantity)}</td><td>${fmt(p.entry_price)}</td><td>${fmt(p.last_price)}</td>
    <td>${fmt(p.stop)}</td><td>${fmt(p.target)}</td><td class="${cls(p.r_multiple)}">${fmt(p.r_multiple)}</td>
    <td class="${cls(p.unrealized_pnl)}">${money(p.unrealized_pnl, cur)}</td><td>${p.held_min}</td></tr>`).join("") ||
    `<tr><td colspan="11" class="muted">Sin posiciones abiertas</td></tr>`;

  // Assessments
  $("#assessments tbody").innerHTML = (s.assessments || []).map((a) => {
    const selToday = a.selected_today !== false;
    const trCls = (a.trend === "UP" || a.trend === "DIP_LOW") ? "pos" : "neg";
    const trTxt = a.trend === "DIP_LOW" ? "PUNTA BAJA" : a.trend;
    return `<tr class="${selToday ? "" : "row-excluded"}"><td><b>${a.symbol}</b></td>
      <td>${selToday ? '<span class="pos">✔</span>' : '<span class="muted">✘</span>'}</td>
      <td>${fmt(a.price)}</td>
      <td class="lvl ${a.risk_level}">${a.risk_level}</td><td>${fmt(a.risk_score, 0)}</td><td>${fmt(a.vol_1m_pct, 3)}</td>
      <td>${fmt(a.atr_pct, 3)}</td><td>${fmt(a.spread_pct, 3)}</td><td>${fmt(a.rsi, 0)}</td>
      <td class="${trCls}">${trTxt}</td><td>${a.signal}</td><td>${fmt(a.confidence)}</td>
      <td class="${a.edge_vs_cost >= 5.0 ? "pos" : "neg"}">${fmt(a.edge_vs_cost)}x</td></tr>`;
  }).join("") || `<tr><td colspan="13" class="muted">Calentando indicadores…</td></tr>`;

  // Decisions
  $("#decisions").innerHTML = (s.decisions || []).map((d) => `<div class="item ${d.approved ? "ok" : "rej"}">
    <div class="meta">${time(d.ts)} · ${d.symbol} · ${d.approved ? "APROBADA" : "RECHAZADA"} · ${sleeveName(deskId, d.sleeve)}</div>
    <ul>${d.reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`).join("") || `<div class="muted">Sin decisiones aún</div>`;

  // Trades
  $("#trades tbody").innerHTML = (s.trades || []).map((t) => `<tr><td><b>${t.symbol}</b></td><td>${sleeveName(deskId, t.sleeve)}</td>
    <td>${fmtQty(t.quantity)}</td><td>${fmt(t.entry_price)}</td><td>${fmt(t.exit_price)}</td><td>${esc(t.reason)}</td><td>${t.held_minutes}</td>
    <td>${money(t.fees, cur)}</td><td class="${cls(t.net_pnl)}">${money(t.net_pnl, cur)}</td></tr>`).join("") ||
    `<tr><td colspan="9" class="muted">Sin operaciones cerradas</td></tr>`;

  // Activity
  $("#activity").innerHTML = (s.activity || []).map((a) => `<div class="item ${a.level}"><div class="meta">${time(a.ts)} · ${esc(a.agent)}</div>${esc(a.msg)}</div>`).join("");
}

function handlePayload(payload) {
  if (payload && payload.desks) {
    allDesks = payload.desks;
    if (payload.comparison) comparisonData = payload.comparison;
  } else if (payload && payload.kpis) {
    allDesks[payload.desk_id || "byma"] = payload;
  }
  renderTabsAndLeaderboard();
  renderDesk(allDesks[activeDesk] || Object.values(allDesks)[0]);
}

$$(".desk-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    activeDesk = btn.dataset.desk;
    renderTabsAndLeaderboard();
    renderDesk(allDesks[activeDesk]);
  });
});

async function control(action, deskOverride = null) {
  const targetDesk = deskOverride || activeDesk;
  const names = { all: "LAS 3 CARTERAS", byma: "Cartera BYMA", sp500: "Cartera S&P 500", plazo_fijo: "Plazo Fijo Galicia" };
  const label = names[targetDesk] || targetDesk;
  if (action === "kill" && !confirm(`KILL SWITCH (${label}): se cierran TODAS las posiciones y se bloquea la operación por hoy. ¿Confirmás?`)) return;
  if (action === "stop" && !confirm(`Detener (${label}): se cierran las posiciones abiertas y se apaga la cartera. ¿Confirmás?`)) return;
  if (action === "reset" && !confirm(`Reiniciar (${label}): se resetea el día de prueba desde $1.000.000 ARS. ¿Confirmás?`)) return;
  await fetch(`/api/control/${action}?desk=${encodeURIComponent(targetDesk)}`, { method: "POST" });
  refresh();
}
$$("[data-action]").forEach((b) => b.addEventListener("click", () => control(b.dataset.action)));
$("#btn-reset-all").addEventListener("click", () => control("reset", "all"));

/* ------------------------- Modal Bibliografía ------------------------- */
$("#btn-bib").addEventListener("click", () => {
  $("#bib-list").innerHTML = (lastBib || []).map((b) => `<div class="bib-card">
    <div class="bib-head"><span class="bib-num">#${b.id}</span><span class="bib-pillar">${esc(b.pillar)}</span></div>
    <div class="bib-title">${esc(b.title)}</div>
    <div class="bib-author">${esc(b.author)}</div>
    <div class="bib-app">${esc(b.application)}</div>
  </div>`).join("") || `<p class="muted">Sin bibliografía cargada.</p>`;
  $("#bib-modal").classList.remove("hidden");
});
$("#close-bib").addEventListener("click", () => $("#bib-modal").classList.add("hidden"));

async function refresh() { try { handlePayload(await (await fetch("/api/state")).json()); } catch (e) { console.error(e); } }

function connectWS() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  let poll = null;
  ws.onmessage = (ev) => handlePayload(JSON.parse(ev.data));
  ws.onopen = () => { if (poll) clearInterval(poll); };
  ws.onclose = () => { poll = setInterval(refresh, 2000); setTimeout(connectWS, 3000); };
}

/* ------------------------- Broker wizard ------------------------- */
let brokerInfo = null, selected = null;
$("#btn-broker").addEventListener("click", openBroker);
$("#close-modal").addEventListener("click", () => $("#broker-modal").classList.add("hidden"));

async function openBroker() {
  brokerInfo = await (await fetch(`/api/brokers?desk=${encodeURIComponent(activeDesk)}`)).json();
  $("#dma-note").textContent = "ℹ️ " + brokerInfo.direct_market_access;
  $("#plan").innerHTML = brokerInfo.plan.map((p) => `<li>${esc(p)}</li>`).join("");
  $("#broker-list").innerHTML = brokerInfo.ranking.map((b) => `<div class="broker ${b.id === brokerInfo.recommended ? "rec" : ""}">
    <div><b>${esc(b.name)}</b> ${b.id === brokerInfo.recommended ? '<span class="badge RUNNING">RECOMENDADO</span>' : ""}
      ${brokerInfo.current.broker === b.id ? '<span class="badge">CONECTADO</span>' : ""}
      <div class="small muted">${esc(b.kind)} · ${esc(b.markets)}</div>
      <ul>${b.pros.map((p) => `<li class="pos">${esc(p)}</li>`).join("")}${b.cons.map((c) => `<li class="neg">${esc(c)}</li>`).join("")}</ul></div>
    <div><div class="score">${b.score}</div>${b.adapter ? `<button class="btn ok" data-broker="${b.id}">Seleccionar</button>` : '<span class="small muted">Sin adaptador</span>'}</div>
  </div>`).join("");
  $$("[data-broker]").forEach((btn) => btn.addEventListener("click", () => selectBroker(btn.dataset.broker)));
  $("#broker-form").classList.add("hidden");
  $("#broker-modal").classList.remove("hidden");
}

function selectBroker(id) {
  selected = brokerInfo.ranking.find((b) => b.id === id);
  $("#form-title").textContent = `Conectar (${activeDesk.toUpperCase()}): ${selected.name}`;
  $("#form-fields").innerHTML = selected.fields.map((f) => `<label class="small">${esc(f.label)}
    <input name="${f.key}" type="${f.secret ? "password" : "text"}" value="${esc(f.default || "")}" autocomplete="off"/></label>`).join("") ||
    `<p class="small muted">No requiere credenciales.</p>`;
  const live = id === "iol";
  $("#live-block").classList.toggle("hidden", !live && id !== "primary");
  $("#live-phrase").textContent = brokerInfo.live_confirmation_phrase;
  $("#form-msg").textContent = brokerInfo.live_allowed_by_env ? "" : "Modo LIVE bloqueado (ALLOW_LIVE_TRADING=false en .env). Sólo paper/demo.";
  $("#broker-form").classList.remove("hidden");
}

$("#broker-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const credentials = {};
  $("#form-fields").querySelectorAll("input").forEach((i) => (credentials[i.name] = i.value));
  $("#form-msg").textContent = "Validando…";
  const res = await fetch("/api/brokers/connect", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ desk: activeDesk, broker: selected.id, credentials, confirmation: $("#live-confirm").value }) });
  const j = await res.json();
  $("#form-msg").innerHTML = res.ok ? `<span class="pos">✔ Conectado a ${esc(j.broker)} (${j.live ? "LIVE" : "demo/paper"}) · feed ${esc(j.feed)}</span>`
    : `<span class="neg">✘ ${esc(j.detail)}</span>`;
  refresh();
});

initCharts();
refresh();
connectWS();
