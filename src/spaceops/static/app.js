const byId = (id) => document.getElementById(id);
const metricMeta = {
  temperature_c: { label: "Temperatura OBC", unit: "°C", threshold: 75, thresholdLabel: "máx. 75 °C" },
  voltage_v: { label: "Tensão PDU", unit: "V", threshold: 6, thresholdLabel: "mín. 6 V" },
  comm_signal_dbm: { label: "Sinal COMMS", unit: "dBm", threshold: -120, thresholdLabel: "mín. -120 dBm" },
  battery_soc_pct: { label: "Carga da bateria", unit: "%", threshold: 20, thresholdLabel: "mín. 20%" },
  angular_rate_deg_s: { label: "Velocidade angular", unit: "°/s", threshold: 10, thresholdLabel: "máx. 10 °/s" },
};
let toastTimer;

function showToast(message) {
  const toast = byId("toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 4500);
}

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try { detail = (await response.json()).detail || detail; } catch (_) { /* keep fallback */ }
    throw new Error(`${path}: ${detail}`);
  }
  return response.json();
}

function fmtTime(value) {
  if (!value) return "—";
  return new Date(value).toLocaleTimeString("pt-BR", { hour12: false, timeZone: "UTC" }) + " UTC";
}

function setMissionStatus(status, alertCount) {
  const pill = byId("mission-status");
  if (status !== "ok") {
    pill.textContent = "API OFFLINE";
    pill.className = "status-pill critical";
    byId("health-detail").textContent = "Não foi possível consultar o serviço";
    return;
  }
  if (alertCount === null) {
    pill.textContent = "API ONLINE";
    pill.className = "status-pill neutral";
    byId("health-detail").textContent = "Banco conectado; resumo indisponível";
    return;
  }
  pill.textContent = alertCount ? "ATENÇÃO" : "NOMINAL";
  pill.className = `status-pill ${alertCount ? "warning" : "ok"}`;
  byId("health-detail").textContent = alertCount ? "Componente requer investigação" : "API e banco conectados";
}

function renderChart(readings) {
  const metric = byId("metric-select").value;
  const meta = metricMeta[metric];
  const data = readings.filter((r) => r.metric === metric && r.value !== null).sort((a, b) => new Date(a.timestamp) - new Date(b.timestamp));
  const svg = byId("telemetry-chart");
  byId("metric-unit").textContent = meta.unit;
  if (!data.length) {
    byId("metric-latest").textContent = "Sem dados para esta métrica";
    byId("chart-range").textContent = "Aguardando amostras";
    svg.innerHTML = '<text x="450" y="150" text-anchor="middle" class="chart-empty">Inicie uma simulação para ver a telemetria</text>';
    return;
  }

  const values = data.map((r) => Number(r.value));
  let min = Math.min(...values, meta.threshold);
  let max = Math.max(...values, meta.threshold);
  const padding = Math.max((max - min) * 0.13, Math.abs(max || min || 1) * 0.04, 0.1);
  min -= padding;
  max += padding;
  const left = 58, right = 880, top = 18, bottom = 255;
  const x = (i) => left + (data.length < 2 ? 0 : i * (right - left) / (data.length - 1));
  const y = (v) => bottom - (v - min) * (bottom - top) / (max - min);
  const points = values.map((value, i) => [x(i), y(value)]);
  const line = points.map(([px, py], i) => `${i ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`).join(" ");
  const area = `${line} L${right},${bottom} L${left},${bottom} Z`;
  const grid = Array.from({ length: 5 }, (_, i) => {
    const gy = top + i * (bottom - top) / 4;
    const val = max - i * (max - min) / 4;
    return `<line class="grid-line" x1="${left}" y1="${gy}" x2="${right}" y2="${gy}"/><text class="grid-label" x="${left - 9}" y="${gy + 3}" text-anchor="end">${val.toFixed(1)}</text>`;
  }).join("");
  const thresholdY = y(meta.threshold);
  const threshold = thresholdY >= top && thresholdY <= bottom
    ? `<line class="threshold-line" x1="${left}" y1="${thresholdY}" x2="${right}" y2="${thresholdY}"/><text class="threshold-label" x="${right - 4}" y="${thresholdY - 5}" text-anchor="end">${meta.thresholdLabel}</text>` : "";
  const [lastX, lastY] = points[points.length - 1];
  svg.innerHTML = `<defs><linearGradient id="area-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="#63e6be" stop-opacity=".22"/><stop offset="100%" stop-color="#63e6be" stop-opacity="0"/></linearGradient></defs>${grid}${threshold}<path class="series-area" d="${area}"/><path class="series-line" d="${line}"/><circle class="last-dot" cx="${lastX}" cy="${lastY}" r="5"/>`;
  const latest = data[data.length - 1];
  byId("metric-latest").textContent = `${meta.label} · ${Number(latest.value).toFixed(2)} ${meta.unit}`;
  byId("chart-range").textContent = `${data.length} amostras · ${fmtTime(data[0].timestamp)} — ${fmtTime(latest.timestamp)}`;
}

function renderAlerts(alerts) {
  byId("alert-total-label").textContent = `${alerts.length} evento${alerts.length === 1 ? "" : "s"}`;
  const body = byId("alerts-body");
  if (!alerts.length) {
    body.innerHTML = '<tr><td class="empty-cell" colspan="4">Nenhum alerta registrado. Execute uma simulação para começar.</td></tr>';
    return;
  }
  body.innerHTML = alerts.slice(0, 12).map((alert) => `<tr>
    <td><span class="severity-tag ${alert.severity}">${alert.severity === "critical" ? "CRÍTICO" : "AVISO"}</span></td>
    <td>${escapeHtml(alert.component)} <span class="muted">/ ${escapeHtml(alert.metric)}</span><br><small class="muted">${fmtTime(alert.first_seen)}</small></td>
    <td class="alert-message" title="${escapeHtml(alert.message)}">${escapeHtml(alert.message)}</td>
    <td><span class="state-tag ${alert.status}">${alert.status === "active" ? "ATIVO" : "RESOLVIDO"}</span></td>
  </tr>`).join("");
}

function renderComponents(components) {
  const container = byId("components-list");
  if (!components.length) {
    container.innerHTML = '<div class="empty-state">Aguardando primeira telemetria…</div>';
    return;
  }
  container.innerHTML = components.map((component) => {
    const measurements = Object.entries(component.measurements).map(([metric, item]) => `${escapeHtml(metric)}: ${item.value === null ? "ausente" : Number(item.value).toFixed(2)} ${escapeHtml(item.unit)}`).join(" · ");
    const state = component.status === "alert" ? "ALERTA" : "NOMINAL";
    return `<div class="component-row"><span class="component-name">${escapeHtml(component.subsystem)} / ${escapeHtml(component.component)}</span><span class="component-state ${component.status === "alert" ? "alert" : ""}">${state}</span><span class="component-detail">${measurements}</span></div>`;
  }).join("");
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;" })[char]);
}

async function refreshDashboard() {
  const specs = [
    ["health", "/health"], ["metrics", "/metrics"], ["alerts", "/alerts?limit=30"],
    ["components", "/components"], ["readings", "/telemetry?limit=1000"],
  ];
  const results = await Promise.allSettled(specs.map(([, path]) => request(path)));
  const values = Object.fromEntries(specs.map(([name], index) => [
    name, results[index].status === "fulfilled" ? results[index].value : null,
  ]));
  const failures = results.map((result, index) => result.status === "rejected" ? `${specs[index][1]}: ${result.reason.message}` : null).filter(Boolean);

  if (!values.health) {
    setMissionStatus("error", 0);
  } else {
    setMissionStatus(values.health.status, values.metrics ? values.metrics.active_alerts : null);
  }
  if (values.metrics) {
    byId("reading-count").textContent = Number(values.metrics.telemetry_readings_total).toLocaleString("pt-BR");
    byId("alert-count").textContent = Number(values.metrics.active_alerts).toLocaleString("pt-BR");
    byId("api-latency").textContent = values.metrics.request_latency_seconds_avg == null ? "0.0" : (values.metrics.request_latency_seconds_avg * 1000).toFixed(1);
  }
  if (values.alerts) renderAlerts(values.alerts);
  if (values.components) renderComponents(values.components);
  if (values.readings) renderChart(values.readings);
  if (failures.length) showToast(failures[0]);
}

function renderScore(result) {
  const panel = byId("score-panel");
  const fields = [
    ["PRECISÃO", result.precision], ["RECALL", result.recall], ["F1", result.f1],
    ["FALSOS ALARMES", result.false_alarm_rate], ["ALARMES (TP/FP)", `${result.true_positives}/${result.false_positives}`],
    ["LATÊNCIA DE DETECÇÃO", result.detection_latency_seconds == null ? null : `${result.detection_latency_seconds.toFixed(1)} s`],
  ];
  byId("score-content").innerHTML = fields.map(([label, value]) => `<div class="score-item"><span>${label}</span><strong>${typeof value === "number" ? `${(value * 100).toFixed(1)}%` : (value ?? "—")}</strong></div>`).join("");
  panel.classList.remove("hidden");
}

byId("simulator-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = byId("run-button");
  button.disabled = true;
  button.innerHTML = "<span>◌</span> Gerando telemetria…";
  byId("run-result").classList.add("hidden");
  try {
    const result = await request("/simulator/run", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scenario: byId("scenario").value, count: Number(byId("sample-count").value), seed: Number(byId("seed").value) }),
    });
    renderScore(result);
    const info = byId("run-result");
    const latency = result.detection_latency_seconds == null ? "sem detecção durante a falha" : `detecção em ${result.detection_latency_seconds.toFixed(1)} s`;
    info.innerHTML = `<strong>Simulação concluída.</strong> ${result.readings_generated} leituras · ${result.alerts_opened_or_updated} ocorrências de alerta · ${latency}.`;
    info.classList.remove("hidden");
    await refreshDashboard();
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
    button.innerHTML = "<span>▶</span> Iniciar simulação";
  }
});

byId("metric-select").addEventListener("change", refreshDashboard);
function updateClock() { byId("clock").textContent = new Date().toLocaleTimeString("pt-BR", { hour12: false, timeZone: "UTC" }) + " UTC"; }
updateClock();
setInterval(updateClock, 1000);
refreshDashboard();
setInterval(refreshDashboard, 8000);
