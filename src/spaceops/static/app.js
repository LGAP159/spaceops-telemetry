const byId = (id) => document.getElementById(id);
const metricMeta = {
  temperature_c: { label: "Temperatura OBC", unit: "°C", threshold: 75, bound: "upper", subsystem: "THERMAL", component: "OBC" },
  voltage_v: { label: "Tensão PDU", unit: "V", threshold: 6, bound: "lower", subsystem: "EPS", component: "PDU" },
  comm_signal_dbm: { label: "Sinal COMMS", unit: "dBm", threshold: -120, bound: "lower", subsystem: "COMMS", component: "RADIO" },
  battery_soc_pct: { label: "Carga da bateria", unit: "%", threshold: 20, bound: "lower", subsystem: "EPS", component: "BATTERY" },
  angular_rate_deg_s: { label: "Velocidade angular", unit: "°/s", threshold: 10, bound: "upper", subsystem: "ADCS", component: "IMU" },
  electrical_load_w: { label: "Carga elétrica", unit: "W", threshold: 10, bound: "upper", subsystem: "EPS", component: "PDU" },
  solar_generation_w: { label: "Geração solar", unit: "W", threshold: 6, bound: "upper", subsystem: "EPS", component: "SOLAR_ARRAY" },
};
let toastTimer;
let activeReplay = null;
let replayFrames = [];
let replayIndex = 0;
let replayTimer = null;
let liveReadings = [];
let satelliteRotation = { x: -16, y: -28 };
let currentOperationalLimits = {};
let apiKeyPrompt = null;

function showToast(message) {
  const toast = byId("toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 4500);
}

async function request(path, options, retriedWithKey = false) {
  const headers = new Headers(options?.headers || {});
  const apiKey = sessionStorage.getItem("spaceops-api-key");
  if (apiKey) headers.set("X-API-Key", apiKey);
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401 && !retriedWithKey) {
    const newlyStoredKey = sessionStorage.getItem("spaceops-api-key");
    if (newlyStoredKey && newlyStoredKey !== apiKey) return request(path, options, true);
    if (!apiKeyPrompt) {
      apiKeyPrompt = Promise.resolve(window.prompt("A API está protegida. Informe a chave configurada em SPACEOPS_API_KEY:"))
        .finally(() => { apiKeyPrompt = null; });
    }
    const enteredKey = await apiKeyPrompt;
    if (enteredKey) {
      sessionStorage.setItem("spaceops-api-key", enteredKey.trim());
      return request(path, options, true);
    }
  }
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

function renderChart(readings, replayTimestamp = null) {
  const metric = byId("metric-select").value;
  const meta = metricMeta[metric];
  const configuredLimit = currentOperationalLimits[metric];
  const thresholdValue = configuredLimit?.[meta.bound] ?? meta.threshold;
  const thresholdLabel = `${meta.bound === "upper" ? "máx." : "mín."} ${thresholdValue} ${meta.unit}`;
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
  let min = Math.min(...values, thresholdValue);
  let max = Math.max(...values, thresholdValue);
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
  const thresholdY = y(thresholdValue);
  const thresholdMarkup = thresholdY >= top && thresholdY <= bottom
    ? `<line class="threshold-line" x1="${left}" y1="${thresholdY}" x2="${right}" y2="${thresholdY}"/><text class="threshold-label" x="${right - 4}" y="${thresholdY - 5}" text-anchor="end">${thresholdLabel}</text>` : "";
  const [lastX, lastY] = points[points.length - 1];
  let cursor = "";
  if (replayTimestamp) {
    const wanted = new Date(replayTimestamp).getTime();
    let cursorIndex = 0;
    for (let index = 1; index < data.length; index += 1) {
      if (Math.abs(new Date(data[index].timestamp).getTime() - wanted) < Math.abs(new Date(data[cursorIndex].timestamp).getTime() - wanted)) cursorIndex = index;
    }
    const [cursorX, cursorY] = points[cursorIndex];
    cursor = `<line class="replay-cursor" x1="${cursorX}" y1="${top}" x2="${cursorX}" y2="${bottom}"/><circle class="replay-cursor-dot" cx="${cursorX}" cy="${cursorY}" r="5"/>`;
  }
  svg.innerHTML = `<defs><linearGradient id="area-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="#63e6be" stop-opacity=".22"/><stop offset="100%" stop-color="#63e6be" stop-opacity="0"/></linearGradient></defs>${grid}${thresholdMarkup}<path class="series-area" d="${area}"/><path class="series-line" d="${line}"/><circle class="last-dot" cx="${lastX}" cy="${lastY}" r="5"/>${cursor}`;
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
    <td>${escapeHtml(alert.component)} <span class="muted">/ ${escapeHtml(alert.metric)}</span><br><small class="muted">${fmtTime(alert.first_seen)} · ${alert.occurrences} ocorrência(s)</small>${alert.resolved_at ? `<br><small class="muted">Encerrado ${fmtTime(alert.resolved_at)}</small>` : ""}${alert.resolution_reason ? `<br><small class="muted">${escapeHtml(alert.resolution_reason)}</small>` : ""}${alert.correlation_id ? `<br><small class="muted" title="${escapeHtml(alert.correlation_id)}">ID ${escapeHtml(alert.correlation_id.slice(0, 8))}</small>` : ""}</td>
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
  if (values.readings) {
    liveReadings = values.readings;
    if (!activeReplay) renderChart(liveReadings);
  }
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

const scenarioLabels = {
  normal: "Telemetria nominal", overheating: "Superaquecimento", voltage_drop: "Queda de tensão",
  sensor_stuck: "Sensor travado", comm_loss: "Perda de comunicação", gradual_degradation: "Degradação gradual",
};
const componentMetrics = {
  OBC: "temperature_c", PDU: "voltage_v", BATTERY: "battery_soc_pct",
  IMU: "angular_rate_deg_s", RADIO: "comm_signal_dbm", SOLAR_ARRAY: "solar_generation_w",
};

async function refreshReplayRuns(preferredRunId = null) {
  const runs = await request("/simulations?limit=50");
  const select = byId("replay-select");
  const previous = preferredRunId || select.value;
  select.innerHTML = runs.length
    ? runs.map((run) => `<option value="${escapeHtml(run.run_id)}">${escapeHtml(scenarioLabels[run.scenario] || run.scenario)} · ${fmtTime(run.started_at)}</option>`).join("")
    : '<option value="">Nenhuma simulação salva</option>';
  if (previous && runs.some((run) => run.run_id === previous)) select.value = previous;
  else if (runs.length) select.value = runs[0].run_id;
  if (preferredRunId && runs.some((run) => run.run_id === preferredRunId)) await loadReplay(preferredRunId);
  else if (!activeReplay && runs.length) await loadReplay(runs[0].run_id);
}

async function loadOperationalLimits(operatingMode) {
  try {
    const response = await request(`/operational-limits?operating_mode=${encodeURIComponent(operatingMode)}`);
    if (activeReplay && operatingMode !== activeReplay.run.operating_mode) return;
    currentOperationalLimits = response.limits || {};
  } catch (error) {
    currentOperationalLimits = {};
    showToast(`Limites configurados indisponíveis: ${error.message}`);
  }
  if (activeReplay && replayFrames.length) renderChart(activeReplay.readings, replayFrames[replayIndex].timestamp);
  else renderChart(liveReadings);
}

function stopReplay() {
  if (replayTimer) clearInterval(replayTimer);
  replayTimer = null;
  const button = byId("replay-play");
  button.textContent = "▶";
  button.setAttribute("aria-label", "Reproduzir replay");
}

function groupReplayFrames(readings) {
  const grouped = new Map();
  for (const reading of readings) {
    const frame = grouped.get(reading.timestamp) || [];
    frame.push(reading);
    grouped.set(reading.timestamp, frame);
  }
  return [...grouped.entries()]
    .sort(([a], [b]) => new Date(a) - new Date(b))
    .map(([timestamp, frameReadings]) => ({ timestamp, readings: frameReadings }));
}

async function loadReplay(runId) {
  if (!runId) return;
  stopReplay();
  try {
    activeReplay = await request(`/simulations/${encodeURIComponent(runId)}/replay`);
    byId("operating-mode").value = activeReplay.run.operating_mode;
    await loadOperationalLimits(activeReplay.run.operating_mode);
    replayFrames = groupReplayFrames(activeReplay.readings);
    replayIndex = 0;
    const slider = byId("replay-slider");
    slider.min = "0";
    slider.max = String(Math.max(0, replayFrames.length - 1));
    slider.value = "0";
    slider.disabled = replayFrames.length < 2;
    byId("replay-play").disabled = replayFrames.length < 2;
    byId("replay-speed").disabled = replayFrames.length < 2;
    byId("replay-select").value = runId;
    byId("replay-scenario").textContent = scenarioLabels[activeReplay.run.scenario] || activeReplay.run.scenario;
    renderScore(activeReplay.run);
    renderReplayFrame(0);
  } catch (error) {
    activeReplay = null;
    replayFrames = [];
    renderChart(liveReadings);
    showToast(`Não foi possível carregar replay: ${error.message}`);
  }
}

function renderReplayFrame(index) {
  if (!activeReplay || !replayFrames.length) return;
  replayIndex = Math.max(0, Math.min(index, replayFrames.length - 1));
  const frame = replayFrames[replayIndex];
  const frameTime = new Date(frame.timestamp).getTime();
  const injected = frame.readings.filter((reading) => reading.is_injected_fault);
  const injectedComponents = new Set(injected.map((reading) => reading.component));
  const activeAlertByComponent = new Map();
  for (const alert of activeReplay.alerts) {
    const first = new Date(alert.first_seen).getTime();
    const last = new Date(alert.last_seen).getTime();
    const sameRunAndComponent = frame.readings.some((reading) => reading.component === alert.component);
    const remainsDetectedDuringFault = injectedComponents.has(alert.component) && frameTime >= first;
    if (sameRunAndComponent && ((frameTime >= first && frameTime <= last) || remainsDetectedDuringFault)) {
      activeAlertByComponent.set(alert.component, alert);
    }
  }

  for (const module of document.querySelectorAll("#satellite-model [data-component]")) {
    const component = module.dataset.component;
    const metric = componentMetrics[component];
    const reading = frame.readings.find((item) => item.component === component && item.metric === metric);
    const alert = activeAlertByComponent.get(component);
    const isFault = injectedComponents.has(component);
    module.classList.toggle("injected", isFault && !alert);
    module.classList.toggle("alert", Boolean(alert));
    module.classList.toggle("stuck", isFault && activeReplay.run.scenario === "sensor_stuck" && !alert);
    const valueNode = module.querySelector(".module-value");
    const stateNode = module.querySelector(".module-state");
    if (reading && reading.value !== null) {
      const meta = metricMeta[reading.metric];
      valueNode.textContent = `${Number(reading.value).toFixed(1)} ${meta?.unit || reading.unit}`;
    } else valueNode.textContent = "—";
    stateNode.textContent = alert ? "DETECTADO" : isFault ? "INJETADO" : "NOMINAL";
  }

  const eventNode = byId("replay-event-state");
  const firstAlert = [...activeAlertByComponent.values()][0];
  if (firstAlert) {
    eventNode.className = "event-state detected";
    eventNode.textContent = "ALERTA DETECTADO";
    byId("replay-event-detail").textContent = `${firstAlert.component} · ${firstAlert.metric}: ${firstAlert.message}`;
  } else if (injected.length) {
    eventNode.className = "event-state injected";
    eventNode.textContent = "FALHA INJETADA · EM ANÁLISE";
    const measurement = injected[0];
    const meta = metricMeta[measurement.metric];
    byId("replay-event-detail").textContent = `${measurement.component} · ${meta?.label || measurement.metric}: ${Number(measurement.value).toFixed(2)} ${meta?.unit || measurement.unit}. O detector ainda não abriu um alerta neste instante.`;
  } else {
    eventNode.className = "event-state nominal";
    eventNode.textContent = "SISTEMAS NOMINAIS";
    byId("replay-event-detail").textContent = "Nenhuma falha está injetada neste instante da execução.";
  }

  byId("replay-time").textContent = fmtTime(frame.timestamp);
  byId("replay-reading-count").textContent = String(frame.readings.length);
  byId("replay-origin").textContent = activeReplay.run.data_origin === "synthetic" ? "SINTÉTICA" : activeReplay.run.data_origin.toUpperCase();
  byId("replay-progress").textContent = `${replayIndex + 1} / ${replayFrames.length}`;
  byId("replay-slider").value = String(replayIndex);
  renderChart(activeReplay.readings, frame.timestamp);
}

function startReplay() {
  if (!activeReplay || replayFrames.length < 2) return;
  if (replayIndex >= replayFrames.length - 1) renderReplayFrame(0);
  stopReplay();
  const interval = Math.max(50, 1000 / Number(byId("replay-speed").value));
  byId("replay-play").textContent = "Ⅱ";
  byId("replay-play").setAttribute("aria-label", "Pausar replay");
  replayTimer = setInterval(() => {
    if (replayIndex >= replayFrames.length - 1) {
      stopReplay();
      return;
    }
    renderReplayFrame(replayIndex + 1);
  }, interval);
}

byId("load-replay").addEventListener("click", () => loadReplay(byId("replay-select").value));
byId("replay-select").addEventListener("change", () => loadReplay(byId("replay-select").value));
byId("replay-play").addEventListener("click", () => replayTimer ? stopReplay() : startReplay());
byId("replay-slider").addEventListener("input", (event) => { stopReplay(); renderReplayFrame(Number(event.target.value)); });
byId("replay-speed").addEventListener("change", () => { if (replayTimer) startReplay(); });
byId("metric-select").addEventListener("change", () => activeReplay ? renderReplayFrame(replayIndex) : renderChart(liveReadings));
byId("operating-mode").addEventListener("change", (event) => {
  if (!activeReplay) loadOperationalLimits(event.target.value);
});

const satelliteStage = byId("satellite-stage");
let dragOrigin = null;
satelliteStage.addEventListener("pointerdown", (event) => {
  dragOrigin = { x: event.clientX, y: event.clientY, rotationX: satelliteRotation.x, rotationY: satelliteRotation.y };
  satelliteStage.setPointerCapture(event.pointerId);
});
satelliteStage.addEventListener("pointermove", (event) => {
  if (!dragOrigin) return;
  satelliteRotation.y = dragOrigin.rotationY + (event.clientX - dragOrigin.x) * 0.55;
  satelliteRotation.x = Math.max(-75, Math.min(75, dragOrigin.rotationX - (event.clientY - dragOrigin.y) * 0.45));
  byId("satellite-model").style.setProperty("--sat-x", `${satelliteRotation.x}deg`);
  byId("satellite-model").style.setProperty("--sat-y", `${satelliteRotation.y}deg`);
});
satelliteStage.addEventListener("pointerup", () => { dragOrigin = null; });
satelliteStage.addEventListener("pointercancel", () => { dragOrigin = null; });

byId("simulator-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = byId("run-button");
  button.disabled = true;
  button.innerHTML = "<span>◌</span> Gerando telemetria…";
  byId("run-result").classList.add("hidden");
  try {
    const result = await request("/simulator/run", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scenario: byId("scenario").value, operating_mode: byId("operating-mode").value, count: Number(byId("sample-count").value), seed: Number(byId("seed").value) }),
    });
    renderScore(result);
    const info = byId("run-result");
    const latency = result.detection_latency_seconds == null ? "sem detecção durante a falha" : `detecção em ${result.detection_latency_seconds.toFixed(1)} s`;
    info.innerHTML = `<strong>Simulação concluída.</strong> ${result.readings_generated} leituras · ${result.alerts_opened_or_updated} ocorrências de alerta · ${latency}.`;
    info.classList.remove("hidden");
    await refreshReplayRuns(result.run_id);
    await refreshDashboard();
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
    button.innerHTML = "<span>▶</span> Iniciar simulação";
  }
});

function updateClock() { byId("clock").textContent = new Date().toLocaleTimeString("pt-BR", { hour12: false, timeZone: "UTC" }) + " UTC"; }
updateClock();
setInterval(updateClock, 1000);
refreshDashboard();
loadOperationalLimits(byId("operating-mode").value);
refreshReplayRuns().catch((error) => showToast(`Histórico de simulações indisponível: ${error.message}`));
setInterval(refreshDashboard, 8000);
