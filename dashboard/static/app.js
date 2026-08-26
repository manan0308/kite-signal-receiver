const state = {
  payload: null,
  range: "all",
};

const colors = [
  "#087f5b",
  "#c39438",
  "#376a9a",
  "#7b68a8",
  "#be6c45",
  "#477a72",
  "#9f576e",
];

const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  })[character]);
}

function formatINR(value, digits = 2) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(number);
}

function formatPct(value, digits = 2) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return `${(number * 100).toFixed(digits)}%`;
}

function formatDate(value, includeYear = true) {
  if (!value) return "—";
  const date = new Date(`${value.slice(0, 10)}T00:00:00`);
  return new Intl.DateTimeFormat("en-IN", {
    day: "numeric",
    month: "short",
    ...(includeYear ? { year: "numeric" } : {}),
  }).format(date);
}

function formatDateTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat("en-IN", {
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "Asia/Kolkata",
  }).format(date);
}

function setSignedClass(element, value) {
  element.classList.toggle("negative", Number(value) < 0);
}

function visibleSeries(series) {
  if (state.range === "all" || !series.length) return series;
  const last = new Date(`${series.at(-1).date}T00:00:00`);
  const cutoff = new Date(last);
  cutoff.setDate(cutoff.getDate() - Number(state.range));
  return series.filter(
    (item) => new Date(`${item.date}T00:00:00`) >= cutoff,
  );
}

function setupCanvas(canvas) {
  const ratio = window.devicePixelRatio || 1;
  const bounds = canvas.getBoundingClientRect();
  canvas.width = Math.max(1, Math.round(bounds.width * ratio));
  canvas.height = Math.max(1, Math.round(bounds.height * ratio));
  const context = canvas.getContext("2d");
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  return { context, width: bounds.width, height: bounds.height };
}

function roundedValue(value) {
  const absolute = Math.abs(value);
  if (absolute >= 10000000) return `${(value / 10000000).toFixed(1)}Cr`;
  if (absolute >= 100000) return `${(value / 100000).toFixed(1)}L`;
  if (absolute >= 1000) return `${(value / 1000).toFixed(1)}K`;
  return value.toFixed(0);
}

function drawLineChart({
  canvasId,
  tooltipId,
  data,
  accessor,
  color,
  fill,
  valueFormatter,
  zeroFloor = false,
}) {
  const canvas = $(canvasId);
  const tooltip = $(tooltipId);
  if (!canvas || !data.length) return;
  const { context, width, height } = setupCanvas(canvas);
  const padding = { top: 18, right: 18, bottom: 32, left: 56 };
  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;
  const values = data.map((item) => Number(accessor(item)));
  let min = Math.min(...values);
  let max = Math.max(...values);
  if (zeroFloor) min = Math.min(min, 0);
  if (max === min) {
    const buffer = Math.max(Math.abs(max) * 0.03, 1);
    min -= buffer;
    max += buffer;
  } else {
    const buffer = (max - min) * 0.12;
    min -= buffer;
    max += buffer;
  }
  const x = (index) =>
    padding.left +
    (data.length === 1 ? plotWidth / 2 : (index / (data.length - 1)) * plotWidth);
  const y = (value) =>
    padding.top + ((max - value) / (max - min)) * plotHeight;

  context.clearRect(0, 0, width, height);
  context.lineWidth = 1;
  context.font = "10px Inter, system-ui, sans-serif";
  context.textAlign = "right";
  context.textBaseline = "middle";
  for (let index = 0; index <= 4; index += 1) {
    const ratio = index / 4;
    const gridY = padding.top + ratio * plotHeight;
    const gridValue = max - ratio * (max - min);
    context.strokeStyle = "rgba(23,32,29,0.09)";
    context.beginPath();
    context.moveTo(padding.left, gridY);
    context.lineTo(width - padding.right, gridY);
    context.stroke();
    context.fillStyle = "#7b837f";
    context.fillText(
      zeroFloor ? `${(gridValue * 100).toFixed(1)}%` : `₹${roundedValue(gridValue)}`,
      padding.left - 9,
      gridY,
    );
  }

  const tickIndexes = [...new Set([
    0,
    Math.floor((data.length - 1) / 2),
    data.length - 1,
  ])];
  context.textAlign = "center";
  context.textBaseline = "top";
  tickIndexes.forEach((index) => {
    context.fillStyle = "#7b837f";
    context.fillText(
      formatDate(data[index].date, data.length < 120),
      x(index),
      height - padding.bottom + 11,
    );
  });

  const points = values.map((value, index) => ({
    x: x(index),
    y: y(value),
    value,
    item: data[index],
  }));

  if (fill) {
    const gradient = context.createLinearGradient(0, padding.top, 0, height);
    gradient.addColorStop(0, fill);
    gradient.addColorStop(1, "rgba(8,127,91,0)");
    context.beginPath();
    context.moveTo(points[0].x, height - padding.bottom);
    points.forEach((point, index) => {
      if (index === 0) context.lineTo(point.x, point.y);
      else context.lineTo(point.x, point.y);
    });
    context.lineTo(points.at(-1).x, height - padding.bottom);
    context.closePath();
    context.fillStyle = gradient;
    context.fill();
  }

  context.beginPath();
  points.forEach((point, index) => {
    if (index === 0) context.moveTo(point.x, point.y);
    else context.lineTo(point.x, point.y);
  });
  context.strokeStyle = color;
  context.lineWidth = 2.5;
  context.lineJoin = "round";
  context.lineCap = "round";
  context.stroke();

  points.forEach((point) => {
    context.beginPath();
    context.arc(point.x, point.y, data.length === 1 ? 4 : 2.5, 0, Math.PI * 2);
    context.fillStyle = "#fbfaf6";
    context.fill();
    context.strokeStyle = color;
    context.lineWidth = 2;
    context.stroke();
    if (Number(point.item.net_flow)) {
      context.beginPath();
      context.arc(point.x, point.y, 6, 0, Math.PI * 2);
      context.strokeStyle = "#c39438";
      context.lineWidth = 2;
      context.stroke();
    }
  });

  canvas.onmousemove = (event) => {
    const bounds = canvas.getBoundingClientRect();
    const mouseX = event.clientX - bounds.left;
    const nearest = points.reduce((best, point) =>
      Math.abs(point.x - mouseX) < Math.abs(best.x - mouseX) ? point : best
    );
    tooltip.innerHTML = `<strong>${formatDate(nearest.item.date)}</strong><br>${valueFormatter(nearest.value)}`;
    tooltip.style.left = `${nearest.x}px`;
    tooltip.style.top = `${nearest.y}px`;
    tooltip.hidden = false;
  };
  canvas.onmouseleave = () => {
    tooltip.hidden = true;
  };
}

function renderCharts() {
  const payload = state.payload;
  const performance = visibleSeries(payload.series);
  drawLineChart({
    canvasId: "performanceChart",
    tooltipId: "performanceTooltip",
    data: performance,
    accessor: (item) => item.value,
    color: "#087f5b",
    fill: "rgba(8,127,91,0.18)",
    valueFormatter: (value) => formatINR(value),
  });

  const visibleDates = new Set(performance.map((item) => item.date));
  const drawdowns = payload.drawdowns.filter((item) => visibleDates.has(item.date));
  drawLineChart({
    canvasId: "drawdownChart",
    tooltipId: "drawdownTooltip",
    data: drawdowns,
    accessor: (item) => item.drawdown,
    color: "#be3d3d",
    fill: "rgba(190,61,61,0.16)",
    valueFormatter: (value) => formatPct(value),
    zeroFloor: true,
  });
}

function renderAllocation(payload) {
  const ring = $("allocationRing");
  const list = $("allocationList");
  const items = payload.allocation || [];
  if (!items.length) {
    ring.style.background = "#e4e4dd";
    list.innerHTML = "<li><span>No invested securities yet</span></li>";
    return;
  }
  let cursor = 0;
  const segments = items.map((item, index) => {
    const start = cursor;
    cursor += item.weight * 100;
    return `${colors[index % colors.length]} ${start}% ${cursor}%`;
  });
  ring.style.background = `conic-gradient(${segments.join(",")})`;
  list.innerHTML = items.map((item, index) => `
    <li>
      <i style="background:${colors[index % colors.length]}"></i>
      <span title="${escapeHtml(item.symbol)}">${escapeHtml(item.symbol)}</span>
      <strong>${formatPct(item.weight, 1)}</strong>
    </li>
  `).join("");
}

function renderCashflows(payload) {
  const list = $("cashflowList");
  if (!payload.cashflows.length) {
    list.innerHTML = '<p class="empty-row">No external cash flows recorded.</p>';
    return;
  }
  list.innerHTML = payload.cashflows.slice().reverse().map((flow) => {
    const isWithdrawal = flow.net < 0;
    return `
      <div class="cashflow-row ${isWithdrawal ? "withdrawal" : ""}">
        <span>${formatDate(flow.date)}</span>
        <span>${escapeHtml(flow.source)}</span>
        <strong>${isWithdrawal ? "−" : "+"}${formatINR(Math.abs(flow.net))}</strong>
      </div>
    `;
  }).join("");
}

function renderAssets(payload) {
  const body = $("assetsTable");
  $("assetCount").textContent =
    `${payload.assets.length} ${payload.assets.length === 1 ? "security" : "securities"}`;
  if (!payload.assets.length) {
    body.innerHTML =
      '<tr><td colspan="6" class="empty-row">No securities in the latest snapshot.</td></tr>';
    return;
  }
  body.innerHTML = payload.assets.map((asset) => `
    <tr>
      <td class="symbol-cell">
        <strong>${escapeHtml(asset.symbol)}</strong>
        <small>${escapeHtml(asset.exchange)}</small>
      </td>
      <td><span class="status-label">${escapeHtml(asset.status)}</span></td>
      <td class="numeric">${asset.quantity}</td>
      <td class="numeric">${formatINR(asset.last_price)}</td>
      <td class="numeric">${formatINR(asset.value)}</td>
      <td class="numeric ${asset.pnl < 0 ? "negative" : ""}">${formatINR(asset.pnl)}</td>
    </tr>
  `).join("");
}

function renderTrades(payload) {
  const body = $("tradesTable");
  if (!payload.trades.length) {
    body.innerHTML =
      '<tr><td colspan="5" class="empty-row">No trades in the latest snapshot.</td></tr>';
    return;
  }
  body.innerHTML = payload.trades.map((trade) => `
    <tr>
      <td class="symbol-cell">
        <strong>${escapeHtml(trade.symbol)}</strong>
        <small>${escapeHtml(trade.exchange)}</small>
      </td>
      <td><span class="side-label ${escapeHtml(trade.side.toLowerCase())}">${escapeHtml(trade.side)}</span></td>
      <td class="numeric">${trade.quantity}</td>
      <td class="numeric">${formatINR(trade.price)}</td>
      <td class="numeric">${formatDateTime(trade.time)}</td>
    </tr>
  `).join("");
}

function render(payload) {
  state.payload = payload;
  const metrics = payload.metrics;
  const latest = payload.latest;
  const coverage = payload.coverage;
  const profit = metrics.profit;
  const absolute = metrics.absolute_return;

  $("accountValue").textContent = formatINR(metrics.account_value);
  $("profitValue").textContent =
    `${profit >= 0 ? "+" : "−"}${formatINR(Math.abs(profit))}`;
  setSignedClass($("profitValue"), profit);
  $("absoluteReturn").textContent = formatPct(absolute);
  setSignedClass($("absoluteReturn"), absolute);
  $("absoluteReturnCard").textContent = formatPct(absolute);
  setSignedClass($("absoluteReturnCard"), absolute);
  $("xirrValue").textContent = formatPct(metrics.xirr);
  setSignedClass($("xirrValue"), metrics.xirr);
  $("xirrNote").textContent = metrics.xirr === null
    ? "Needs cash flows on at least two dates"
    : `${coverage.day_count}-day history, annualised`;
  $("drawdownValue").textContent = formatPct(metrics.max_drawdown);
  setSignedClass($("drawdownValue"), metrics.max_drawdown);
  $("dayPnlValue").textContent = formatINR(latest.market_pnl);
  setSignedClass($("dayPnlValue"), latest.market_pnl);
  $("snapshotDate").textContent = formatDate(latest.date);
  $("coverageText").textContent =
    `${coverage.snapshot_count} snapshot${coverage.snapshot_count === 1 ? "" : "s"} · ${coverage.day_count} days`;
  $("lastUpdated").textContent = `Snapshot ${formatDateTime(latest.timestamp)}`;
  const cashflowNote = coverage.cashflow_quality === "includes_inferred_withdrawals"
    ? " One material withdrawal was reconstructed from Kite's opening-balance reset."
    : "";
  $("historyNote").textContent = coverage.snapshot_count < 2
    ? "Performance history begins with this snapshot. XIRR, volatility and drawdown become meaningful as daily observations accumulate."
    : `Showing ${coverage.snapshot_count} daily account observations from ${formatDate(coverage.start)}.${cashflowNote}`;
  $("volatilityValue").textContent =
    `Volatility ${formatPct(metrics.annualised_volatility)}`;
  $("sharpeValue").textContent = Number.isFinite(metrics.sharpe)
    ? metrics.sharpe.toFixed(2)
    : "—";
  $("positiveDays").textContent = metrics.positive_days;
  $("negativeDays").textContent = metrics.negative_days;
  $("netContributions").textContent =
    `${formatINR(metrics.net_contributions)} net`;
  $("cashBalance").textContent = formatINR(latest.cash_balance);
  $("settledHoldings").textContent = formatINR(latest.settled_holdings);
  $("sameDayPositions").textContent = formatINR(latest.same_day_cnc);
  $("blockedCash").textContent = formatINR(latest.blocked_cash);
  $("orderTradeCount").textContent = `${latest.orders} / ${latest.trades}`;
  const invested = latest.settled_holdings + latest.same_day_cnc;
  $("investedValue").textContent = formatINR(invested);

  renderAllocation(payload);
  renderCashflows(payload);
  renderAssets(payload);
  renderTrades(payload);
  renderCharts();
}

async function loadDashboard(silent = false) {
  if (!silent) {
    $("loadingState").hidden = false;
    $("dashboard").hidden = true;
    $("errorState").hidden = true;
  }
  try {
    const response = await fetch("/api/portfolio", {
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    if (payload.status !== "ok") {
      throw new Error(payload.message || "No portfolio data is available yet.");
    }
    render(payload);
    $("loadingState").hidden = true;
    $("dashboard").hidden = false;
  } catch (error) {
    if (!silent) {
      $("loadingState").hidden = true;
      $("errorState").hidden = false;
      $("errorMessage").textContent = error.message;
    }
  }
}

document.querySelectorAll("[data-range]").forEach((button) => {
  button.addEventListener("click", () => {
    state.range = button.dataset.range;
    document.querySelectorAll("[data-range]").forEach((item) => {
      item.classList.toggle("active", item === button);
    });
    renderCharts();
  });
});

$("retryButton").addEventListener("click", () => loadDashboard());
window.addEventListener("resize", () => {
  window.clearTimeout(window.__portfolioResizeTimer);
  window.__portfolioResizeTimer = window.setTimeout(() => {
    if (state.payload) renderCharts();
  }, 120);
});

loadDashboard();
window.setInterval(() => loadDashboard(true), 5 * 60 * 1000);
