/* TRAFFIQ AI / NEXUS AI - Command Center Modules & Real-Time WebSocket Client */
(() => {
  "use strict";

  function resolveApiBase() {
    const configured =
      typeof window.NEXUS_API_BASE === "string" ? window.NEXUS_API_BASE.trim() : "";
    if (configured) return configured.replace(/\/+$/, "");
    const host = window.location.hostname;
    if (host === "127.0.0.1" || host === "localhost" || window.location.protocol === "file:") {
      return "http://127.0.0.1:8000";
    }
    return "https://traffiq-ai-backend.onrender.com";
  }

  const API_BASE = resolveApiBase();
  const WS_BASE = API_BASE.replace(/^http/i, "ws");
  const THEME_KEY = "nexusAiTheme_v1";
  const CC_PAGES = [
    "incidents",
    "nearmiss",
    "emergency",
    "wrongway",
    "simulation",
    "recommendations",
    "history",
    "analytics",
  ];

  const $ = (id) => document.getElementById(id);

  function apiUrl(path) {
    return `${API_BASE}${path}`;
  }

  function getDataModeApi() {
    return window.NEXUS_DATA_MODE || null;
  }

  function getTabMode(tabId) {
    return getDataModeApi()?.getMode(tabId) || "auto";
  }

  function getSampleBundle() {
    return getDataModeApi()?.SAMPLE_DATA || null;
  }

  function isSampleRecord(item) {
    return Boolean(getDataModeApi()?.isSampleItem(item));
  }

  async function resolveCcCollection(tabId, apiPath, sampleKey, arrayField = "items") {
    const mode = getTabMode(tabId);
    const sample = getSampleBundle()?.[sampleKey] || null;
    if (mode === "sample" && sample) {
      return { ...sample, _modeSource: "sample" };
    }
    try {
      const data = await apiJson(apiPath);
      const rawArr = Array.isArray(data?.[arrayField]) ? data[arrayField] : [];
      if (mode === "live") {
        const filtered = rawArr.filter((item) => !isSampleRecord(item));
        return { ...data, [arrayField]: filtered, total: filtered.length, _modeSource: "live" };
      }
      if (rawArr.length > 0) {
        return { ...data, _modeSource: "live" };
      }
      if (sample) {
        return { ...sample, _modeSource: "sample_fallback" };
      }
      return { ...data, _modeSource: "live" };
    } catch (err) {
      if (mode === "auto" && sample) {
        return { ...sample, _modeSource: "sample_fallback" };
      }
      throw err;
    }
  }

  function esc(val) {
    return String(val ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));
  }

  function fmtTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  async function apiJson(path, options = {}) {
    const res = await fetch(apiUrl(path), {
      headers: {
        ...(options.body && !(options.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
      ...options,
    });
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    if (!res.ok) {
      throw new Error(data.detail || data.message || `HTTP ${res.status}`);
    }
    return data;
  }

  function badgeClass(text) {
    const s = String(text || "").toLowerCase();
    if (s.includes("critical")) return "critical";
    if (s.includes("high")) return "high";
    if (s.includes("moderate") || s.includes("medium") || s.includes("suspected") || s.includes("pending")) return "suspected";
    if (s.includes("verified") || s.includes("low") || s.includes("active") || s.includes("resolved")) return "verified";
    if (s.includes("simulat")) return "simulated";
    return "";
  }

  // ---------------- Theme Switcher (Dark / Light) ----------------
  function applyTheme(theme) {
    const mode = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", mode);
    localStorage.setItem(THEME_KEY, mode);
    const btn = $("themeToggleBtn");
    if (btn) btn.textContent = mode === "light" ? "☾ Dark theme" : "☀ Light theme";
  }

  function initTheme() {
    const stored = localStorage.getItem(THEME_KEY) || "dark";
    applyTheme(stored);
    $("themeToggleBtn")?.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      applyTheme(cur === "light" ? "dark" : "light");
    });
  }

  // ---------------- Navigation ----------------
  let activeCcPage = null;
  let emergencyMap = null;
  let emergencyLayerGroup = null;

  let nearMissChart = null;
  let simCompareChart = null;
  let analyticsSegmentChart = null;
  let analyticsBreakdownChart = null;

  function clearCcNavActive() {
    activeCcPage = null;
    document.querySelectorAll("[data-cc-page]").forEach((b) => b.classList.remove("active"));
  }

  function switchCcPage(pageName) {
    if (!CC_PAGES.includes(pageName)) return;
    activeCcPage = pageName;

    // Deactivate top 4 workflow tabs & pages cleanly
    document.querySelectorAll(".workflow-tabs .tab").forEach((t) => t.classList.remove("active"));
    document.querySelectorAll(".page").forEach((p) => p.classList.remove("active"));
    document.querySelectorAll("[data-cc-page]").forEach((b) => {
      b.classList.toggle("active", b.dataset.ccPage === pageName);
    });

    const target = $(`page-cc-${pageName}`);
    if (target) target.classList.add("active");

    loadCcPageData(pageName);
    if (pageName === "emergency" && emergencyMap) {
      setTimeout(() => emergencyMap.invalidateSize(), 120);
    }
  }

  function bindCcNavigation() {
    document.querySelectorAll("[data-cc-page]").forEach((btn) => {
      btn.addEventListener("click", () => switchCcPage(btn.dataset.ccPage));
    });
    // When user clicks an existing workflow tab, deactivate CC nav highlights
    document.querySelectorAll(".workflow-tabs .tab, [data-goto]").forEach((btn) => {
      btn.addEventListener("click", () => clearCcNavActive());
    });
  }

  // ---------------- WebSocket Real-Time Intelligence ----------------
  let ws = null;
  let wsRetryMs = 3000;

  function setLiveFeed(statusText, tone = "ok") {
    const dot = $("ccWsDot");
    if (dot) {
      dot.className = `live-dot${tone === "error" ? " error" : tone === "warn" ? " warn" : ""}`;
    }
    const msgEl = $("ccWsMessage");
    if (msgEl) msgEl.textContent = statusText;
  }

  function connectWebSocket() {
    try {
      ws = new WebSocket(`${WS_BASE}/ws/intelligence`);
    } catch {
      setLiveFeed("WebSocket unavailable — polling REST endpoints on demand.", "warn");
      return;
    }

    ws.onopen = () => {
      wsRetryMs = 3000;
      setLiveFeed("Real-time intelligence stream connected", "ok");
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        const t = msg.type || "event";
        if (t === "pong") return;
        if (t === "connected") {
          setLiveFeed("Real-time intelligence stream connected", "ok");
          return;
        }
        const label =
          msg.data?.title ||
          msg.data?.what_detected ||
          msg.data?.scenario_name ||
          msg.data?.vehicle_type ||
          t;
        setLiveFeed(`Live ${t.replace(/_/g, " ")}: ${label}`, "ok");
        refreshSidebarCounts();
        if (activeCcPage) loadCcPageData(activeCcPage);
      } catch {
        // ignore malformed frames
      }
    };

    ws.onclose = () => {
      setLiveFeed("Live stream disconnected — reconnecting…", "warn");
      setTimeout(connectWebSocket, wsRetryMs);
      wsRetryMs = Math.min(20000, wsRetryMs * 1.5);
    };

    ws.onerror = () => {
      setLiveFeed("WebSocket connection error — retrying…", "error");
    };
  }

  async function refreshSidebarCounts() {
    try {
      const ov = await apiJson("/api/intelligence/overview");
      const incTotal = Object.values(ov.incidents_by_status || {}).reduce((a, b) => a + b, 0);
      const nmTotal = Object.values(ov.near_misses_by_risk || {}).reduce((a, b) => a + b, 0);
      const emgTotal = Object.values(ov.emergencies_by_status || {}).reduce((a, b) => a + b, 0);
      const setCount = (id, val) => {
        const el = $(id);
        if (el) el.textContent = String(val);
      };
      setCount("ccCountIncidents", incTotal);
      setCount("ccCountNearMiss", nmTotal);
      setCount("ccCountEmergency", emgTotal);
      setCount("ccCountWrongWay", ov.wrong_way_total || 0);
      setCount("ccCountSim", ov.simulations_run || 0);
      setCount("ccCountRecs", (ov.recommendations || []).length);
    } catch {
      // backend might be offline
    }
  }

  // ---------------- Modal for Incident Details & Evidence ----------------
  function openModal(title, htmlBody) {
    const modal = $("ccDetailModal");
    if (!modal) return;
    $("ccModalTitle").textContent = title;
    $("ccModalBody").innerHTML = htmlBody;
    modal.classList.remove("hidden");
  }

  function closeModal() {
    $("ccDetailModal")?.classList.add("hidden");
  }

  // ---------------- MODULE 1: Incident Intelligence ----------------
  async function loadIncidents() {
    const tbody = $("ccIncidentsTableBody");
    if (!tbody) return;
    tbody.innerHTML = '<tr><td colspan="9">Loading incidents…</td></tr>';

    const params = new URLSearchParams({ limit: "50" });
    const status = $("incFilterStatus")?.value;
    const sev = $("incFilterSeverity")?.value;
    const cat = $("incFilterCategory")?.value;
    const search = $("incFilterSearch")?.value.trim();
    if (status) params.set("status", status);
    if (sev) params.set("severity", sev);
    if (cat) params.set("category", cat);
    if (search) params.set("search", search);

    try {
      const data = await resolveCcCollection("incidents", `/api/incidents?${params.toString()}`, "incidents", "items");
      let items = data.items || [];
      if (data._modeSource !== "live") {
        items = items.filter((i) => {
          if (status && i.status !== status) return false;
          if (sev && i.severity !== sev) return false;
          if (cat && i.category !== cat) return false;
          if (search) {
            const hay = `${i.incident_uid} ${i.title} ${i.location_name} ${i.category}`.toLowerCase();
            if (!hay.includes(search)) return false;
          }
          return true;
        });
      }
      const suspected = items.filter((i) => i.status === "suspected").length;
      const verified = items.filter((i) => i.status === "verified").length;
      const highCrit = items.filter((i) => ["High", "Critical"].includes(i.severity)).length;
      $("incStatTotal").textContent = String(data._modeSource === "live" ? (data.total ?? items.length) : items.length);
      $("incStatSuspected").textContent = String(suspected);
      $("incStatVerified").textContent = String(verified);
      $("incStatCritical").textContent = String(highCrit);

      if (!items.length) {
        tbody.innerHTML = '<tr><td colspan="9"><div class="empty-state">No incidents recorded matching current filters. Analyze a road video or telemetry batch in AI Recommendations to evaluate feeds.</div></td></tr>';
        return;
      }

      tbody.innerHTML = items.map((inc) => {
        const evLink = inc.evidence_path
          ? `<button type="button" class="cc-btn-sm" data-view-inc="${esc(inc.incident_uid)}">Inspect</button>`
          : `<button type="button" class="cc-btn-sm" data-view-inc="${esc(inc.incident_uid)}">Details</button>`;
        return `
          <tr>
            <td><b>${esc(inc.incident_uid)}</b><br><small>${esc(fmtTime(inc.detected_at))}</small></td>
            <td>${esc(inc.category.replace(/_/g, " "))}</td>
            <td>${esc(inc.camera_id || "—")}<br><small>${esc(inc.location_name)}</small></td>
            <td><span class="cc-badge ${badgeClass(inc.severity)}">${esc(inc.severity)}</span></td>
            <td>${Math.round(Number(inc.confidence || 0) * 100)}%</td>
            <td><span class="cc-badge ${badgeClass(inc.status)}">${esc(inc.status)}</span></td>
            <td>${esc(inc.recommended_response)}</td>
            <td>${evLink}</td>
            <td>
              <div class="cc-actions-inline">
                <button type="button" class="cc-btn-sm approve" data-verify-inc="${esc(inc.incident_uid)}" data-status="verified">Verify</button>
                <button type="button" class="cc-btn-sm dismiss" data-verify-inc="${esc(inc.incident_uid)}" data-status="dismissed">Dismiss</button>
              </div>
            </td>
          </tr>
        `;
      }).join("");

      tbody.querySelectorAll("[data-verify-inc]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const uid = btn.dataset.verifyInc;
          const nextStatus = btn.dataset.status;
          const incItem = items.find((i) => i.incident_uid === uid);
          if (data._modeSource !== "live") {
            if (incItem) incItem.status = nextStatus;
            await loadIncidents();
            return;
          }
          try {
            await apiJson(`/api/incidents/${encodeURIComponent(uid)}/verify`, {
              method: "POST",
              body: JSON.stringify({ status: nextStatus, verified_by: "command_center_operator" }),
            });
            await loadIncidents();
            refreshSidebarCounts();
          } catch {
            if (incItem) {
              incItem.status = nextStatus;
              await loadIncidents();
            }
          }
        });
      });

      tbody.querySelectorAll("[data-view-inc]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const uid = btn.dataset.viewInc;
          const localInc = items.find((i) => i.incident_uid === uid);
          let detail = localInc;
          if (data._modeSource === "live" || !localInc) {
            try {
              detail = await apiJson(`/api/incidents/${encodeURIComponent(uid)}`);
            } catch {
              detail = localInc;
            }
          }
          if (!detail) return;
          const imgHtml = detail.evidence_path
            ? `<img src="${apiUrl(detail.evidence_path)}" alt="Incident evidence" />`
            : '<div class="empty-state">No snapshot image stored for telemetry-only incident.</div>';
          const verHtml = (detail.verification_history || []).length
            ? detail.verification_history.map((v) => `<div>• ${esc(fmtTime(v.verified_at))}: ${esc(v.previous_status)} → <b>${esc(v.new_status)}</b> (${esc(v.verified_by)})</div>`).join("")
            : "<div>No verification transitions yet.</div>";
          openModal(
            `${detail.incident_uid} — ${detail.title}`,
            `
              <p>${esc(detail.description || "Incident details")}</p>
              ${imgHtml}
              <div class="cc-rec-grid">
                <div class="cc-rec-box"><small>BEFORE EVENT</small><pre>${esc(JSON.stringify(detail.pre_event_summary || {}, null, 2))}</pre></div>
                <div class="cc-rec-box"><small>AFTER EVENT</small><pre>${esc(JSON.stringify(detail.post_event_summary || {}, null, 2))}</pre></div>
              </div>
              <div class="cc-rec-box" style="margin-top:10px;"><small>VERIFICATION AUDIT TRAIL</small>${verHtml}</div>
            `
          );
        });
      });
    } catch (err) {
      tbody.innerHTML = `<tr><td colspan="9"><div class="banner error">${esc(err.message)}</div></td></tr>`;
    }
  }

  // ---------------- MODULE 2: Near-Miss Prediction ----------------
  function drawTrajectoryPreview(events) {
    const canvas = $("ccTrajectoryCanvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width = canvas.clientWidth || 500;
    const h = canvas.height = 220;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#08121f";
    ctx.fillRect(0, 0, w, h);

    if (!events.length || !events[0].trajectory?.track_a_points?.length) {
      ctx.fillStyle = "#7891ae";
      ctx.font = "12px Inter, sans-serif";
      ctx.fillText("Select or analyze a conflict event to visualize object trajectories.", 16, h / 2);
      return;
    }

    const ev = events[0];
    const ptsA = ev.trajectory.track_a_points || [];
    const ptsB = ev.trajectory.track_b_points || [];
    const allPts = [...ptsA, ...ptsB];
    const maxX = Math.max(1280, ...allPts.map((p) => p[0]));
    const maxY = Math.max(720, ...allPts.map((p) => p[1]));

    const drawPath = (pts, color, label) => {
      if (!pts.length) return;
      ctx.strokeStyle = color;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      pts.forEach((p, idx) => {
        const px = (p[0] / maxX) * (w - 40) + 20;
        const py = (p[1] / maxY) * (h - 40) + 20;
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
      const last = pts[pts.length - 1];
      const lx = (last[0] / maxX) * (w - 40) + 20;
      const ly = (last[1] / maxY) * (h - 40) + 20;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(lx, ly, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillText(label, Math.min(w - 90, lx + 8), Math.max(16, ly - 4));
    };

    drawPath(ptsA, "#36c5e8", `#${ev.track_id_a} ${ev.object_type_a}`);
    drawPath(ptsB, "#f06e7a", `#${ev.track_id_b} ${ev.object_type_b}`);
  }

  async function loadNearMisses() {
    const tbody = $("ccNearMissTableBody");
    if (!tbody) return;
    tbody.innerHTML = '<tr><td colspan="8">Loading near-miss risk events…</td></tr>';

    const params = new URLSearchParams({ limit: "50" });
    const risk = $("nmFilterRisk")?.value;
    const itype = $("nmFilterType")?.value;
    if (risk) params.set("risk_category", risk);
    if (itype) params.set("interaction_type", itype);

    try {
      const data = await resolveCcCollection("nearmiss", `/api/safety/near-misses?${params.toString()}`, "nearMisses", "items");
      let items = data.items || [];
      if (data._modeSource !== "live") {
        items = items.filter((nm) => {
          if (risk && nm.risk_category !== risk) return false;
          if (itype && nm.interaction_type !== itype) return false;
          return true;
        });
      }
      const dist = {
        "Low Risk": 0,
        "Moderate Risk": 0,
        "High Risk": 0,
        "Critical Risk": 0,
        ...(data._modeSource === "live" && getTabMode("nearmiss") !== "live" ? (data.risk_distribution || {}) : {}),
      };
      if (getTabMode("nearmiss") === "live" || data._modeSource !== "live" || !data.risk_distribution) {
        items.forEach((nm) => {
          if (nm.risk_category && Object.prototype.hasOwnProperty.call(dist, nm.risk_category)) {
            dist[nm.risk_category] += 1;
          }
        });
      }
      $("nmStatTotal").textContent = String(items.length);
      $("nmStatCritical").textContent = String((dist["Critical Risk"] || 0) + (dist["High Risk"] || 0));
      $("nmStatPed").textContent = String(items.filter((i) => i.interaction_type === "pedestrian_vehicle_conflict").length);

      // Risk distribution chart
      if (window.Chart && $("ccNearMissChart")) {
        const labels = ["Low Risk", "Moderate Risk", "High Risk", "Critical Risk"];
        const vals = labels.map((l) => dist[l] || 0);
        if (nearMissChart) {
          nearMissChart.data.datasets[0].data = vals;
          nearMissChart.update("none");
        } else {
          nearMissChart = new Chart($("ccNearMissChart"), {
            type: "doughnut",
            data: {
              labels,
              datasets: [{ data: vals, backgroundColor: ["#39d6a0", "#36c5e8", "#f3b44c", "#f06e7a"] }],
            },
            options: { responsive: true, maintainAspectRatio: false, animation: false },
          });
        }
      }

      // High-risk road locations
      const hsEl = $("ccNearMissHotspots");
      if (hsEl) {
        let hs = data.high_risk_locations || [];
        if (getTabMode("nearmiss") === "live") {
          hs = hs.filter((h) => !isSampleRecord(h));
        }
        hsEl.innerHTML = hs.length
          ? hs.map((h) => `<div class="road-card"><b>${esc(h.location_name || h.road_segment_id)}</b><b>Avg ${esc(h.avg_risk_score)}/100</b><span>${h.event_count} event(s) • Max risk ${h.max_risk_score}</span></div>`).join("")
          : '<div class="empty-state">No near-miss hotspots recorded yet.</div>';
      }

      drawTrajectoryPreview(items);

      if (!items.length) {
        tbody.innerHTML = '<tr><td colspan="8"><div class="empty-state">No near-miss events recorded yet.</div></td></tr>';
        return;
      }

      tbody.innerHTML = items.map((nm) => {
        const vel = nm.calibrated && nm.relative_velocity_kmh != null
          ? `${nm.relative_velocity_kmh} km/h (cal)`
          : `${nm.relative_velocity_px_s} px/s (uncal)`;
        return `
          <tr>
            <td><b>${esc(nm.event_uid)}</b><br><small>${esc(fmtTime(nm.detected_at))}</small></td>
            <td>${esc(nm.interaction_type.replace(/_/g, " "))}<br><small>#${nm.track_id_a} ${esc(nm.object_type_a)} vs #${nm.track_id_b} ${esc(nm.object_type_b)}</small></td>
            <td>${nm.ttc_seconds != null ? `${nm.ttc_seconds}s` : "—"} / ${nm.pet_seconds != null ? `${nm.pet_seconds}s` : "—"}</td>
            <td>${esc(vel)}</td>
            <td>${Math.round((nm.trajectory_overlap || 0) * 100)}%</td>
            <td><span class="cc-badge ${badgeClass(nm.risk_category)}">${esc(nm.risk_category)} (${nm.risk_score})</span></td>
            <td>${nm.calibrated ? "Calibrated" : "Uncalibrated est."}</td>
            <td>${nm.evidence_path ? `<button type="button" class="cc-btn-sm" data-ev-img="${esc(nm.evidence_path)}" data-ev-title="${esc(nm.event_uid)}">Snapshot</button>` : "—"}</td>
          </tr>
        `;
      }).join("");

      tbody.querySelectorAll("[data-ev-img]").forEach((btn) => {
        btn.addEventListener("click", () => {
          openModal(btn.dataset.evTitle, `<img src="${apiUrl(btn.dataset.evImg)}" alt="Near-miss snapshot" />`);
        });
      });
    } catch (err) {
      tbody.innerHTML = `<tr><td colspan="8"><div class="banner error">${esc(err.message)}</div></td></tr>`;
    }
  }

  // ---------------- MODULE 3: Emergency Vehicle Management ----------------
  function initEmergencyMap() {
    if (!window.L || emergencyMap || !$("ccEmergencyMap")) return;
    emergencyMap = L.map("ccEmergencyMap").setView([16.503, 80.655], 13);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap",
    }).addTo(emergencyMap);
    emergencyLayerGroup = L.layerGroup().addTo(emergencyMap);
  }

  function renderEmergencyCorridorOnMap(event) {
    initEmergencyMap();
    if (!emergencyMap || !emergencyLayerGroup || !event) return;
    emergencyLayerGroup.clearLayers();
    const waypoints = event.suggested_route?.waypoints || [];
    if (waypoints.length >= 2) {
      const poly = L.polyline(waypoints, { color: "#10b981", weight: 5, opacity: 0.9 }).addTo(emergencyLayerGroup);
      L.marker(waypoints[0]).bindPopup(`Emergency Vehicle: ${esc(event.vehicle_type)}`).addTo(emergencyLayerGroup);
      L.marker(waypoints[waypoints.length - 1]).bindPopup(`Destination: ${esc(event.destination_name)}`).addTo(emergencyLayerGroup);
      emergencyMap.fitBounds(poly.getBounds(), { padding: [24, 24] });
    }
  }

  async function loadEmergencyEvents() {
    initEmergencyMap();
    const tbody = $("ccEmergencyTableBody");
    if (!tbody) return;
    tbody.innerHTML = '<tr><td colspan="8">Loading emergency corridor events…</td></tr>';

    try {
      const data = await resolveCcCollection("emergency", "/api/emergency?limit=40", "emergencies", "items");
      const items = data.items || [];
      if (items.length) {
        renderEmergencyCorridorOnMap(items[0]);
        renderSignalRecommendations(items[0]);
      } else {
        if (emergencyLayerGroup) emergencyLayerGroup.clearLayers();
        renderSignalRecommendations(null);
      }

      if (!items.length) {
        tbody.innerHTML = '<tr><td colspan="8"><div class="empty-state">No active emergency corridor events. Use the dispatch form above to compute and simulate a green corridor.</div></td></tr>';
        return;
      }

      tbody.innerHTML = items.map((e) => `
        <tr>
          <td><b>${esc(e.event_uid)}</b><br><small>${esc(e.vehicle_type.replace(/_/g, " "))}</small></td>
          <td>${esc(e.current_location)} → ${esc(e.destination_name)}</td>
          <td><span class="cc-badge ${badgeClass(e.congestion_level)}">${esc(e.congestion_level)}</span></td>
          <td>${e.baseline_eta_min}m → <b>${e.priority_eta_min}m</b> (saves ${e.time_saved_min}m)</td>
          <td><span class="cc-badge ${badgeClass(e.verification_status)}">${esc(e.verification_status)}</span></td>
          <td><span class="cc-badge simulated">${esc(e.route_priority_status.replace(/_/g, " "))}</span></td>
          <td><button type="button" class="cc-btn-sm" data-map-emg="${esc(e.event_uid)}">View Route</button></td>
          <td>
            <div class="cc-actions-inline">
              <button type="button" class="cc-btn-sm approve" data-verify-emg="${esc(e.event_uid)}" data-v="verified">Verify &amp; Simulate</button>
              <button type="button" class="cc-btn-sm dismiss" data-verify-emg="${esc(e.event_uid)}" data-v="cleared">Clear</button>
            </div>
          </td>
        </tr>
      `).join("");

      tbody.querySelectorAll("[data-map-emg]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const found = items.find((i) => i.event_uid === btn.dataset.mapEmg);
          if (found) {
            renderEmergencyCorridorOnMap(found);
            renderSignalRecommendations(found);
          }
        });
      });

      tbody.querySelectorAll("[data-verify-emg]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const uid = btn.dataset.verifyEmg;
          const nextV = btn.dataset.v;
          const emgItem = items.find((i) => i.event_uid === uid);
          if (data._modeSource !== "live") {
            if (emgItem) emgItem.verification_status = nextV;
            await loadEmergencyEvents();
            return;
          }
          try {
            await apiJson(`/api/emergency/${encodeURIComponent(uid)}/verify`, {
              method: "POST",
              body: JSON.stringify({ verification_status: nextV, verified_by: "command_center_operator" }),
            });
            await loadEmergencyEvents();
            refreshSidebarCounts();
          } catch {
            if (emgItem) {
              emgItem.verification_status = nextV;
              await loadEmergencyEvents();
            }
          }
        });
      });
    } catch (err) {
      tbody.innerHTML = `<tr><td colspan="8"><div class="banner error">${esc(err.message)}</div></td></tr>`;
    }
  }

  function renderSignalRecommendations(event) {
    const el = $("ccEmergencySignalRecs");
    if (!el) return;
    const recs = event?.signal_recommendations || [];
    if (!recs.length) {
      el.innerHTML = '<div class="empty-state">No simulated signal recommendations generated yet.</div>';
      return;
    }
    el.innerHTML = recs.map((r) => `
      <div class="road-card">
        <b>${esc(r.intersection)}</b>
        <span class="cc-badge simulated">SIMULATED ONLY</span>
        <span>${esc(r.action)} • +${r.recommended_green_extension_sec}s recommendation (${esc(r.note)})</span>
      </div>
    `).join("");
  }

  async function handleDispatchCorridor(e) {
    e.preventDefault();
    const statusEl = $("ccEmergencyStatusBanner");
    try {
      const payload = {
        vehicle_type: $("emgVehicleType").value,
        current_location: $("emgOriginName").value.trim(),
        current_lat: Number($("emgOriginLat").value),
        current_lon: Number($("emgOriginLon").value),
        destination_name: $("emgDestName").value.trim(),
        destination_lat: Number($("emgDestLat").value),
        destination_lon: Number($("emgDestLon").value),
      };
      const res = await apiJson("/api/emergency/dispatch-corridor", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (statusEl) {
        statusEl.textContent = `Corridor recommendation ${res.event.event_uid} created (awaiting human verification before simulated activation).`;
        statusEl.className = "banner info";
      }
      await loadEmergencyEvents();
      refreshSidebarCounts();
    } catch (err) {
      if (statusEl) {
        statusEl.textContent = `Corridor dispatch failed: ${err.message}`;
        statusEl.className = "banner error";
      }
    }
  }

  // ---------------- MODULE 4: Wrong-Way Detection ----------------
  async function loadWrongWay() {
    const tbody = $("ccWrongWayTableBody");
    const camSel = $("wwCameraSelect");
    const gallery = $("ccWrongWayGallery");
    if (!tbody) return;
    tbody.innerHTML = '<tr><td colspan="7">Loading wrong-way detections…</td></tr>';

    try {
      const wwMode = getTabMode("wrongway");
      const sampleBundle = getSampleBundle();
      const [wwData, camData] = await Promise.all([
        resolveCcCollection("wrongway", "/api/safety/wrong-way?limit=50", "wrongWays", "items"),
        wwMode === "sample" && sampleBundle?.cameras
          ? Promise.resolve(sampleBundle.cameras)
          : apiJson("/api/safety/cameras").catch((err) => {
            if (wwMode === "auto" && sampleBundle?.cameras) return sampleBundle.cameras;
            throw err;
          }),
      ]);
      const cams = camData.cameras || [];
      if (camSel && cams.length) {
        const curVal = camSel.value || cams[0].camera_id;
        camSel.innerHTML = cams.map((c) => `<option value="${esc(c.camera_id)}">${esc(c.camera_id)} — ${esc(c.name)}</option>`).join("");
        camSel.value = curVal;
        const activeCam = cams.find((c) => c.camera_id === camSel.value) || cams[0];
        if (activeCam) {
          $("wwPermittedAngle").value = activeCam.permitted_direction_deg;
          $("wwToleranceAngle").value = activeCam.direction_tolerance_deg;
          $("wwCalibPxM").value = activeCam.calibration_px_per_meter || "";
        }
      }

      const items = wwData.items || [];
      const hsEl = $("ccWrongWayHotspots");
      if (hsEl) {
        let hs = wwData.repeated_hotspots || [];
        if (wwMode === "live") {
          hs = hs.filter((h) => !isSampleRecord(h));
        }
        hsEl.innerHTML = hs.length
          ? hs.map((h) => `<div class="road-card"><b>${esc(h.location_name || h.road_segment_id)}</b><b>${h.incident_count} event(s)</b><span>Type: ${esc(h.violation_type.replace(/_/g, " "))}</span></div>`).join("")
          : '<div class="empty-state">No repeated wrong-way hotspots recorded yet.</div>';
      }

      if (gallery) {
        const withImg = items.filter((i) => i.evidence_path);
        gallery.innerHTML = withImg.length
          ? withImg.slice(0, 8).map((i) => `
            <div class="cc-evidence-card">
              <img src="${apiUrl(i.evidence_path)}" alt="${esc(i.event_uid)}" />
              <div class="cc-evidence-meta">
                <b>${esc(i.event_uid)} • #${i.track_id}</b>
                <div>${esc(i.violation_type.replace(/_/g, " "))} (${i.consistent_frames} frames)</div>
              </div>
            </div>
          `).join("")
          : '<div class="empty-state">No visual wrong-way snapshots saved yet.</div>';
      }

      if (!items.length) {
        tbody.innerHTML = '<tr><td colspan="7"><div class="empty-state">No wrong-way or dangerous movement violations recorded yet.</div></td></tr>';
        return;
      }

      tbody.innerHTML = items.map((w) => `
        <tr>
          <td><b>${esc(w.event_uid)}</b><br><small>${esc(fmtTime(w.detected_at))}</small></td>
          <td>${esc(w.violation_type.replace(/_/g, " "))}</td>
          <td>#${w.track_id} (${w.consistent_frames} frames)</td>
          <td>Obs ${w.observed_direction_deg ?? "—"}° vs Perm ${w.permitted_direction_deg ?? "—"}°</td>
          <td><span class="cc-badge ${badgeClass(w.severity)}">${esc(w.severity)}</span></td>
          <td><span class="cc-badge ${badgeClass(w.status)}">${esc(w.status)}</span></td>
          <td>
            <div class="cc-actions-inline">
              <button type="button" class="cc-btn-sm approve" data-verify-ww="${esc(w.event_uid)}" data-s="verified">Verify</button>
              <button type="button" class="cc-btn-sm dismiss" data-verify-ww="${esc(w.event_uid)}" data-s="dismissed">Dismiss</button>
            </div>
          </td>
        </tr>
      `).join("");

      tbody.querySelectorAll("[data-verify-ww]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const uid = btn.dataset.verifyWw;
          const nextS = btn.dataset.s;
          const wwItem = items.find((i) => i.event_uid === uid);
          if (wwData._modeSource !== "live") {
            if (wwItem) wwItem.status = nextS;
            await loadWrongWay();
            return;
          }
          try {
            await apiJson(`/api/safety/wrong-way/${encodeURIComponent(uid)}/verify`, {
              method: "POST",
              body: JSON.stringify({ status: nextS, verified_by: "command_center_operator" }),
            });
            await loadWrongWay();
          } catch {
            if (wwItem) {
              wwItem.status = nextS;
              await loadWrongWay();
            }
          }
        });
      });
    } catch (err) {
      tbody.innerHTML = `<tr><td colspan="7"><div class="banner error">${esc(err.message)}</div></td></tr>`;
    }
  }

  async function saveCameraDirectionConfig(e) {
    e.preventDefault();
    const camId = $("wwCameraSelect")?.value;
    if (!camId) return;
    const msg = $("wwConfigBanner");
    try {
      const calibRaw = $("wwCalibPxM").value.trim();
      await apiJson(`/api/safety/cameras/${encodeURIComponent(camId)}`, {
        method: "PUT",
        body: JSON.stringify({
          permitted_direction_deg: Number($("wwPermittedAngle").value),
          direction_tolerance_deg: Number($("wwToleranceAngle").value),
          calibration_px_per_meter: calibRaw ? Number(calibRaw) : null,
          calibrated: Boolean(calibRaw),
        }),
      });
      if (msg) {
        msg.textContent = `Updated direction & calibration rules for ${camId}.`;
        msg.className = "banner info";
      }
    } catch (err) {
      if (msg) {
        msg.textContent = `Update failed: ${err.message}`;
        msg.className = "banner error";
      }
    }
  }

  // ---------------- MODULE 5: Digital Twin Simulation ----------------
  async function loadSimulationPage() {
    try {
      const simMode = getTabMode("simulation");
      const sampleSim = getSampleBundle()?.simulations || null;
      let scData;
      let histData;

      if (simMode === "sample" && sampleSim) {
        scData = { scenarios: sampleSim.scenarios || [] };
        histData = { items: sampleSim.history || [] };
      } else {
        try {
          const [scLive, histLive] = await Promise.all([
            apiJson("/api/simulation/scenarios"),
            apiJson("/api/simulation/history?limit=15"),
          ]);
          scData = scLive;
          const liveHist = simMode === "live"
            ? (histLive.items || []).filter((item) => !isSampleRecord(item))
            : (histLive.items || []);
          if (simMode === "auto" && !liveHist.length && sampleSim?.history?.length) {
            histData = { items: sampleSim.history };
          } else {
            histData = { ...histLive, items: liveHist };
          }
        } catch (err) {
          if (simMode === "auto" && sampleSim) {
            scData = { scenarios: sampleSim.scenarios || [] };
            histData = { items: sampleSim.history || [] };
          } else {
            throw err;
          }
        }
      }

      const sel = $("simScenarioSelect");
      if (sel && !sel.options.length) {
        sel.innerHTML = (scData.scenarios || [])
          .map((s) => `<option value="${esc(s.scenario_type)}">${esc(s.label)}</option>`)
          .join("");
      }
      renderSimulationHistory(histData.items || []);
      if ((histData.items || []).length && !$("simWaitVal").dataset.loaded) {
        const latest = histData.items[0];
        renderSimulationResult({
          scenario_name: latest.scenario_name || latest.scenario_type,
          metrics: latest.metrics,
          comparison: latest.comparison,
          intersection_performance: latest.intersection_performance,
          simulation_disclaimer: "Simulated Digital Twin metrics — distinct from live TomTom / CCTV field observations.",
        });
      } else if (!(histData.items || []).length && simMode === "live") {
        $("simDensityVal").textContent = "—";
        $("simWaitVal").textContent = "—";
        delete $("simWaitVal").dataset.loaded;
        $("simQueueVal").textContent = "—";
        $("simTravelVal").textContent = "—";
        const compEl = $("simDeltaSummary");
        if (compEl) compEl.textContent = "Run a simulation to inspect before-and-after signal comparison.";
      }
    } catch (err) {
      const b = $("simBanner");
      if (b) {
        b.textContent = `Could not load simulation scenarios: ${err.message}`;
        b.className = "banner error";
      }
    }
  }

  function renderSimulationResult(res) {
    const m = res.metrics || {};
    $("simDensityVal").textContent = `${m.simulated_vehicle_density_veh_per_km ?? "—"} veh/km`;
    $("simWaitVal").textContent = `${m.average_waiting_time_sec ?? "—"} s`;
    $("simWaitVal").dataset.loaded = "1";
    $("simQueueVal").textContent = `${m.estimated_queue_length_vehicles ?? "—"} veh`;
    $("simTravelVal").textContent = `${m.average_travel_time_min ?? "—"} min`;

    const comp = res.comparison || {};
    const before = comp.before || {};
    const after = comp.after || {};
    const delta = comp.delta || {};
    const compEl = $("simDeltaSummary");
    if (compEl) {
      compEl.textContent =
        `Before (${comp.before_label || "Baseline"}): ${before.average_waiting_time_sec ?? "—"}s wait | ` +
        `After (${comp.after_label || "Adaptive"}): ${after.average_waiting_time_sec ?? "—"}s wait ` +
        `(Wait delta: ${delta.wait_time_change_sec ?? 0}s, Queue delta: ${delta.queue_change_vehicles ?? 0} veh)`;
    }

    if (window.Chart && $("ccSimCompareChart")) {
      const labels = ["Avg Wait (s)", "Queue (veh)", "Travel Time (min)"];
      const bVals = [before.average_waiting_time_sec || 0, before.estimated_queue_length_vehicles || 0, before.average_travel_time_min || 0];
      const aVals = [after.average_waiting_time_sec || 0, after.estimated_queue_length_vehicles || 0, after.average_travel_time_min || 0];
      if (simCompareChart) {
        simCompareChart.data.datasets[0].data = bVals;
        simCompareChart.data.datasets[1].data = aVals;
        simCompareChart.update("none");
      } else {
        simCompareChart = new Chart($("ccSimCompareChart"), {
          type: "bar",
          data: {
            labels,
            datasets: [
              { label: "Baseline Scenario", data: bVals, backgroundColor: "#f3b44c" },
              { label: "Adaptive Comparison", data: aVals, backgroundColor: "#39d6a0" },
            ],
          },
          options: { responsive: true, maintainAspectRatio: false, animation: false },
        });
      }
    }

    const tbody = $("ccSimIntersectionBody");
    if (tbody) {
      const rows = res.intersection_performance || [];
      tbody.innerHTML = rows.length
        ? rows.map((r) => `
          <tr>
            <td><b>${esc(r.intersection)}</b><br><small>${esc(r.name)}</small></td>
            <td><span class="cc-badge simulated">${esc(r.status)}</span></td>
            <td>${r.green_seconds}s</td>
            <td>${r.simulated_density_veh_per_km} veh/km</td>
            <td>${r.avg_wait_seconds}s</td>
            <td>${r.estimated_queue_vehicles} veh</td>
            <td>${r.avg_travel_time_min} min</td>
            <td><b>LOS ${esc(r.level_of_service)}</b></td>
          </tr>
        `).join("")
        : '<tr><td colspan="8"><div class="empty-state">Run a simulation to inspect intersection performance.</div></td></tr>';
    }
  }

  function renderSimulationHistory(items) {
    const el = $("ccSimHistoryList");
    if (!el) return;
    el.innerHTML = items.length
      ? items.map((s) => `
        <div class="history-row">
          <span>${esc(fmtTime(s.created_at))} • ${esc(s.scenario_name || s.scenario_type)}</span>
          <b>Wait ${s.metrics?.average_waiting_time_sec ?? "—"}s • Queue ${s.metrics?.estimated_queue_length_vehicles ?? "—"}</b>
          <span class="cc-badge simulated">SIMULATED</span>
        </div>
      `).join("")
      : '<div class="empty-state">No simulations executed yet.</div>';
  }

  async function handleRunSimulation(e) {
    e.preventDefault();
    const banner = $("simBanner");
    if (banner) {
      banner.textContent = "Running Digital Twin simulation…";
      banner.className = "banner info";
    }
    try {
      const closedVal = $("simClosedSegment").value;
      const accVal = $("simAccidentSegment").value;
      const body = {
        scenario_type: $("simScenarioSelect").value,
        density_multiplier: Number($("simDensityInput").value),
        cycle_seconds: Number($("simCycleInput").value),
        green_split_mode: $("simSplitMode").value,
        closed_segments: closedVal ? [closedVal] : [],
        accident_segment: accVal || null,
        emergency_priority: $("simEmergencyToggle").checked,
      };
      const res = await apiJson("/api/simulation/run", {
        method: "POST",
        body: JSON.stringify(body),
      });
      renderSimulationResult(res);
      const hist = await apiJson("/api/simulation/history?limit=15");
      renderSimulationHistory(hist.items || []);
      refreshSidebarCounts();
      if (banner) {
        banner.textContent = `${res.scenario_name} completed (${res.result_uid}) — ${res.simulation_disclaimer}`;
        banner.className = "banner info";
      }
    } catch (err) {
      if (banner) {
        banner.textContent = `Simulation error: ${err.message}`;
        banner.className = "banner error";
      }
    }
  }

  // ---------------- MODULE 6: AI Recommendations & Unified Intelligence ----------------
  async function loadRecommendations() {
    const listEl = $("ccRecList");
    const mlEl = $("ccMlStatusBox");
    if (!listEl) return;

    try {
      const recMode = getTabMode("recommendations");
      const sampleRec = getSampleBundle()?.recommendations || null;
      let ov;
      let ml;

      if (recMode === "sample" && sampleRec) {
        ov = { recommendations: sampleRec.recommendations || [] };
        ml = sampleRec.mlStatus || {};
      } else {
        try {
          const [ovLive, mlLive] = await Promise.all([
            apiJson("/api/intelligence/overview"),
            apiJson("/api/intelligence/ml/status"),
          ]);
          ml = mlLive;
          const rawRecs = ovLive.recommendations || [];
          const filteredRecs = recMode === "live"
            ? rawRecs.filter((r) => !isSampleRecord(r))
            : rawRecs;
          if (recMode === "auto" && !filteredRecs.length && sampleRec?.recommendations?.length) {
            ov = { ...ovLive, recommendations: sampleRec.recommendations };
          } else {
            ov = { ...ovLive, recommendations: filteredRecs };
          }
        } catch (err) {
          if (recMode === "auto" && sampleRec) {
            ov = { recommendations: sampleRec.recommendations || [] };
            ml = sampleRec.mlStatus || {};
          } else {
            throw err;
          }
        }
      }
      const recs = ov.recommendations || [];
      if (mlEl) {
        const y = ml.existing_yolo || {};
        mlEl.innerHTML = `
          <div><b>YOLOv8 Model:</b> ${y.ready ? "Ready" : "Git LFS Pointer / Not Downloaded"} (${esc(y.note || "")})</div>
          <div style="margin-top:6px;"><b>Supported YOLO Classes:</b> ${esc((y.supported_classes || []).join(", "))}</div>
          <div style="margin-top:6px;"><b>Added Intelligence Layers:</b> ${esc((ml.added_intelligence_layers || []).join(" • "))}</div>
        `;
      }

      if (!recs.length) {
        listEl.innerHTML = '<div class="empty-state">No active AI recommendations yet. Upload a video to the 5-Module AI Pipeline or run a validation evaluation below.</div>';
        return;
      }

      listEl.innerHTML = recs.map((r) => `
        <article class="cc-rec-card">
          <div class="cc-rec-head">
            <div>
              <b>${esc(r.rec_uid)}</b> • <small>${esc(r.source_module.replace(/_/g, " "))} (${esc(r.source_event_id)})</small>
            </div>
            <span class="cc-badge ${badgeClass(r.risk_level)}">${esc(r.risk_level)} • Priority ${r.priority_score}</span>
          </div>
          <div class="cc-rec-grid">
            <div class="cc-rec-box"><small>WHAT WAS DETECTED</small>${esc(r.what_detected)}</div>
            <div class="cc-rec-box"><small>WHY IT WAS DETECTED</small>${esc(r.why_detected)}</div>
            <div class="cc-rec-box"><small>ESTIMATED RISK</small>${esc(r.estimated_risk)}</div>
            <div class="cc-rec-box"><small>RECOMMENDED ACTION</small>${esc(r.recommended_action)}</div>
          </div>
          <div class="cc-rec-box" style="margin-top:8px;"><small>SUPPORTING EVIDENCE</small><code>${esc(JSON.stringify(r.supporting_evidence))}</code></div>
        </article>
      `).join("");
    } catch (err) {
      listEl.innerHTML = `<div class="banner error">${esc(err.message)}</div>`;
    }
  }

  async function handleRunMlEvaluate() {
    const out = $("ccMlEvalOut");
    if (out) out.textContent = "Running deterministic scenario evaluation & temporal prototype validation…";
    try {
      const res = await apiJson("/api/intelligence/ml/evaluate", { method: "POST" });
      if (out) {
        out.textContent = JSON.stringify(res.latest_evaluation, null, 2);
      }
    } catch (err) {
      if (out) out.textContent = `Evaluation failed: ${err.message}`;
    }
  }

  async function handleUnifiedVideoUpload() {
    const input = $("ccIntelVideoFile");
    const camId = $("ccIntelCameraSelect")?.value || "CAM-VJA-01";
    const status = $("ccIntelVideoStatus");
    const file = input?.files?.[0];
    if (!file) {
      if (status) {
        status.textContent = "Select a video file first.";
        status.className = "banner warn";
      }
      return;
    }
    if (status) {
      status.textContent = `Running YOLO + ByteTrack + Modules 1-4 on "${file.name}"…`;
      status.className = "banner info";
    }
    try {
      const form = new FormData();
      form.append("file", file, file.name);
      form.append("camera_id", camId);
      const res = await apiJson("/api/intelligence/analyze-video", { method: "POST", body: form });
      if (status) {
        status.textContent = `Completed (${res.frames_processed} frames, ${res.effective_fps} FPS): ${res.incidents.length} incident(s), ${res.near_misses.length} near-miss(es), ${res.emergencies.length} emergency, ${res.wrong_ways.length} wrong-way.`;
        status.className = "banner info";
      }
      await loadRecommendations();
      refreshSidebarCounts();
    } catch (err) {
      if (status) {
        status.textContent = `Video intelligence failed: ${err.message}`;
        status.className = "banner error";
      }
    }
  }

  // ---------------- MODULE 7: Unified Incident History ----------------
  async function loadUnifiedHistory() {
    const tbody = $("ccHistoryTableBody");
    if (!tbody) return;
    tbody.innerHTML = '<tr><td colspan="6">Loading historical safety records…</td></tr>';
    try {
      const histMode = getTabMode("history");
      const sample = getSampleBundle();
      let incItems = [];
      let nmItems = [];
      let wwItems = [];
      let emgItems = [];

      if (histMode === "sample" && sample) {
        incItems = sample.incidents?.items || [];
        nmItems = sample.nearMisses?.items || [];
        wwItems = sample.wrongWays?.items || [];
        emgItems = sample.emergencies?.items || [];
      } else {
        try {
          const [inc, nm, ww, emg] = await Promise.all([
            apiJson("/api/incidents?limit=30"),
            apiJson("/api/safety/near-misses?limit=30"),
            apiJson("/api/safety/wrong-way?limit=30"),
            apiJson("/api/emergency?limit=30"),
          ]);
          incItems = inc.items || [];
          nmItems = nm.items || [];
          wwItems = ww.items || [];
          emgItems = emg.items || [];
          if (histMode === "live") {
            incItems = incItems.filter((i) => !isSampleRecord(i));
            nmItems = nmItems.filter((i) => !isSampleRecord(i));
            wwItems = wwItems.filter((i) => !isSampleRecord(i));
            emgItems = emgItems.filter((i) => !isSampleRecord(i));
          } else if (
            histMode === "auto" &&
            !incItems.length && !nmItems.length && !wwItems.length && !emgItems.length &&
            sample
          ) {
            incItems = sample.incidents?.items || [];
            nmItems = sample.nearMisses?.items || [];
            wwItems = sample.wrongWays?.items || [];
            emgItems = sample.emergencies?.items || [];
          }
        } catch (err) {
          if (histMode === "auto" && sample) {
            incItems = sample.incidents?.items || [];
            nmItems = sample.nearMisses?.items || [];
            wwItems = sample.wrongWays?.items || [];
            emgItems = sample.emergencies?.items || [];
          } else {
            throw err;
          }
        }
      }

      const combined = [
        ...incItems.map((i) => ({ uid: i.incident_uid, module: "Incident", detail: i.title, loc: i.location_name, risk: i.severity, status: i.status, time: i.detected_at })),
        ...nmItems.map((n) => ({ uid: n.event_uid, module: "Near-Miss", detail: `${n.interaction_type} (#${n.track_id_a} vs #${n.track_id_b})`, loc: n.location_name, risk: n.risk_category, status: n.calibrated ? "calibrated" : "uncalibrated", time: n.detected_at })),
        ...wwItems.map((w) => ({ uid: w.event_uid, module: "Wrong-Way", detail: `${w.violation_type} (#${w.track_id})`, loc: w.location_name, risk: w.severity, status: w.status, time: w.detected_at })),
        ...emgItems.map((e) => ({ uid: e.event_uid, module: "Emergency", detail: `${e.vehicle_type} → ${e.destination_name}`, loc: e.current_location, risk: e.congestion_level, status: e.verification_status, time: e.detected_at })),
      ].sort((a, b) => String(b.time).localeCompare(String(a.time)));

      const q = ($("histSearchInput")?.value || "").trim().toLowerCase();
      const filtered = q
        ? combined.filter((r) => `${r.uid} ${r.module} ${r.detail} ${r.loc} ${r.risk} ${r.status}`.toLowerCase().includes(q))
        : combined;

      if (!filtered.length) {
        tbody.innerHTML = '<tr><td colspan="6"><div class="empty-state">No historical safety events recorded yet.</div></td></tr>';
        return;
      }

      tbody.innerHTML = filtered.map((r) => `
        <tr>
          <td><b>${esc(r.uid)}</b></td>
          <td>${esc(r.module)}</td>
          <td>${esc(r.detail)}</td>
          <td>${esc(r.loc)}</td>
          <td><span class="cc-badge ${badgeClass(r.risk)}">${esc(r.risk)}</span></td>
          <td><span class="cc-badge ${badgeClass(r.status)}">${esc(r.status)}</span><br><small>${esc(fmtTime(r.time))}</small></td>
        </tr>
      `).join("");
    } catch (err) {
      tbody.innerHTML = `<tr><td colspan="6"><div class="banner error">${esc(err.message)}</div></td></tr>`;
    }
  }

  // ---------------- MODULE 8: Road Safety Analytics ----------------
  async function loadSafetyAnalytics() {
    try {
      const anMode = getTabMode("analytics");
      const sampleAn = getSampleBundle()?.safetyAnalytics || null;
      let data;
      if (anMode === "sample" && sampleAn) {
        data = sampleAn;
      } else {
        try {
          data = await apiJson("/api/safety/analytics");
          const rawSegs = data.road_segment_safety || [];
          const hasAnyActivity = rawSegs.some((s) => (s.incidents || 0) + (s.near_misses || 0) + (s.wrong_way || 0) > 0);
          if (anMode === "auto" && !hasAnyActivity && sampleAn) {
            data = sampleAn;
          }
        } catch (err) {
          if (anMode === "auto" && sampleAn) {
            data = sampleAn;
          } else {
            throw err;
          }
        }
      }
      const segs = data.road_segment_safety || [];
      const tbody = $("ccAnalyticsSegmentsBody");
      if (tbody) {
        tbody.innerHTML = segs.map((s) => {
          const total = (s.incidents || 0) + (s.near_misses || 0) + (s.wrong_way || 0);
          return `
            <tr>
              <td><b>${esc(s.segment_id)}</b><br><small>${esc(s.name)}</small></td>
              <td>${esc(s.road_code)}</td>
              <td>${s.permitted_direction_deg}°</td>
              <td>${s.incidents}</td>
              <td>${s.near_misses}</td>
              <td>${s.wrong_way}</td>
              <td><b>${total}</b></td>
            </tr>
          `;
        }).join("");
      }

      if (window.Chart && $("ccAnalyticsSegChart")) {
        const labels = segs.map((s) => s.road_code + " (" + s.segment_id.split("-").pop() + ")");
        const incVals = segs.map((s) => s.incidents || 0);
        const nmVals = segs.map((s) => s.near_misses || 0);
        const wwVals = segs.map((s) => s.wrong_way || 0);
        if (analyticsSegmentChart) {
          analyticsSegmentChart.data.labels = labels;
          analyticsSegmentChart.data.datasets[0].data = incVals;
          analyticsSegmentChart.data.datasets[1].data = nmVals;
          analyticsSegmentChart.data.datasets[2].data = wwVals;
          analyticsSegmentChart.update("none");
        } else {
          analyticsSegmentChart = new Chart($("ccAnalyticsSegChart"), {
            type: "bar",
            data: {
              labels,
              datasets: [
                { label: "Incidents", data: incVals, backgroundColor: "#f06e7a" },
                { label: "Near-Miss", data: nmVals, backgroundColor: "#f3b44c" },
                { label: "Wrong-Way", data: wwVals, backgroundColor: "#9b8cff" },
              ],
            },
            options: { responsive: true, maintainAspectRatio: false, animation: false },
          });
        }
      }

      if (window.Chart && $("ccAnalyticsCatChart")) {
        const cats = data.incidents_by_category || {};
        const labels = Object.keys(cats).length ? Object.keys(cats) : ["No incidents yet"];
        const vals = Object.keys(cats).length ? Object.values(cats) : [0];
        if (analyticsBreakdownChart) {
          analyticsBreakdownChart.data.labels = labels;
          analyticsBreakdownChart.data.datasets[0].data = vals;
          analyticsBreakdownChart.update("none");
        } else {
          analyticsBreakdownChart = new Chart($("ccAnalyticsCatChart"), {
            type: "bar",
            data: { labels, datasets: [{ label: "Count", data: vals, backgroundColor: "#3678f6" }] },
            options: { responsive: true, maintainAspectRatio: false, animation: false },
          });
        }
      }
    } catch (err) {
      const b = $("ccAnalyticsBanner");
      if (b) {
        b.textContent = `Analytics load failed: ${err.message}`;
        b.className = "banner error";
      }
    }
  }

  function loadCcPageData(page) {
    if (page === "incidents") loadIncidents();
    else if (page === "nearmiss") loadNearMisses();
    else if (page === "emergency") loadEmergencyEvents();
    else if (page === "wrongway") loadWrongWay();
    else if (page === "simulation") loadSimulationPage();
    else if (page === "recommendations") loadRecommendations();
    else if (page === "history") loadUnifiedHistory();
    else if (page === "analytics") loadSafetyAnalytics();
  }

  function bindEvents() {
    $("ccModalClose")?.addEventListener("click", closeModal);
    $("ccDetailModal")?.addEventListener("click", (e) => {
      if (e.target.id === "ccDetailModal") closeModal();
    });

    $("incRefreshBtn")?.addEventListener("click", loadIncidents);
    ["incFilterStatus", "incFilterSeverity", "incFilterCategory"].forEach((id) => {
      $(id)?.addEventListener("change", loadIncidents);
    });
    $("incFilterSearch")?.addEventListener("input", loadIncidents);

    ["nmFilterRisk", "nmFilterType"].forEach((id) => $(id)?.addEventListener("change", loadNearMisses));
    $("nmRefreshBtn")?.addEventListener("click", loadNearMisses);

    $("ccEmergencyForm")?.addEventListener("submit", handleDispatchCorridor);
    $("emgRefreshBtn")?.addEventListener("click", loadEmergencyEvents);

    $("wwConfigForm")?.addEventListener("submit", saveCameraDirectionConfig);
    $("wwRefreshBtn")?.addEventListener("click", loadWrongWay);

    $("ccSimForm")?.addEventListener("submit", handleRunSimulation);

    $("ccMlEvalBtn")?.addEventListener("click", handleRunMlEvaluate);
    $("ccIntelUploadBtn")?.addEventListener("click", handleUnifiedVideoUpload);
    $("recRefreshBtn")?.addEventListener("click", loadRecommendations);

    $("histSearchInput")?.addEventListener("input", loadUnifiedHistory);
    $("histRefreshBtn")?.addEventListener("click", loadUnifiedHistory);
    $("analyticsRefreshBtn")?.addEventListener("click", loadSafetyAnalytics);

    window.addEventListener("nexus:datamodechange", (e) => {
      const { tabId } = e.detail || {};
      if (!tabId || !CC_PAGES.includes(tabId)) return;
      if (tabId === "simulation" && $("simWaitVal")) {
        delete $("simWaitVal").dataset.loaded;
      }
      loadCcPageData(tabId);
    });
  }

  function init() {
    getDataModeApi()?.mountSelectors();
    initTheme();
    bindCcNavigation();
    bindEvents();
    connectWebSocket();
    refreshSidebarCounts();
  }

  init();
})();
