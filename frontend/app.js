/* NEXUS AI Traffic Intelligence Dashboard */
(() => {
  "use strict";

  function resolveApiBase() {
    const configured =
      typeof window.NEXUS_API_BASE === "string" ? window.NEXUS_API_BASE.trim() : "";
    if (configured) {
      return configured.replace(/\/+$/, "");
    }
    const host = window.location.hostname;
    if (host === "127.0.0.1" || host === "localhost" || window.location.protocol === "file:") {
      return "http://127.0.0.1:8000";
    }
    return "https://traffiq-ai-backend.onrender.com";
  }

  const API_BASE = resolveApiBase();
  const ENDPOINTS = {
    health: "/health",
    openapi: "/openapi.json",
    traffic: "/api/traffic",
    history: "/api/traffic/history",
    forecast: "/api/traffic/forecast",
    latestVideo: "/api/vehicle-analysis/latest",
    videoHistory: "/api/vehicle-analysis/history",
    videoUpload: "/api/vehicle-analysis/upload"
  };

  const REQUEST_TIMEOUT_MS = 15000;
  const VALID_TABS = ["location", "traffic", "video", "overview"];
  const AP_BOUNDS = [[12.55, 76.75], [19.15, 84.85]];
  const AP_CENTER = [16.5, 80.6];
  const STORAGE_KEY = "nexusAiTrafficDashboardState_v1";

  const $ = (id) => document.getElementById(id);

  function loadPersistedState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
      return {};
    }
  }

  const saved = loadPersistedState();

  const state = {
    location: isValidLocation(saved.location) ? saved.location : null,
    activeTab: VALID_TABS.includes(saved.activeTab) ? saved.activeTab : "location",
    traffic: saved.traffic && typeof saved.traffic === "object" ? saved.traffic : null,
    history: Array.isArray(saved.history) ? saved.history : [],
    forecast: saved.forecast && typeof saved.forecast === "object" ? saved.forecast : null,
    video: saved.video && typeof saved.video === "object" ? saved.video : null,
    videoCreatedAt: typeof saved.videoCreatedAt === "string" ? saved.videoCreatedAt : null,
    videoAnalysisId: saved.videoAnalysisId ?? null,
    videoFile: null,
    videoPreviewUrl: null,
    backend: {
      healthy: false,
      tomtomConfigured: false,
      uploadRoute: null,
      checkedOpenApi: false
    }
  };

  function persistState() {
    try {
      const snapshot = {
        location: state.location,
        activeTab: state.activeTab,
        traffic: state.traffic,
        history: state.history,
        forecast: state.forecast,
        video: state.video,
        videoCreatedAt: state.videoCreatedAt,
        videoAnalysisId: state.videoAnalysisId
      };
      localStorage.setItem(STORAGE_KEY, JSON.stringify(snapshot));
    } catch {
      // Ignore storage quota or private-mode failures.
    }
  }

  let map = null;
  let marker = null;
  let overviewMap = null;
  let overviewMarker = null;

  let speedChart = null;
  let historyChart = null;
  let vehicleChart = null;
  let vehicleBarChart = null;
  let trafficDensityChart = null;
  let vehicleTimelineChart = null;
  let videoHistoryItems = [];
  let showingOriginalPreview = false;

  let trafficRequestSeq = 0;
  let inFlightTrafficPromise = null;
  let inFlightTrafficKey = null;
  let inFlightTrafficController = null;
  let isSearching = false;
  let isGeolocating = false;

  function setText(id, value) {
    const el = $(id);
    if (el) el.textContent = value ?? "—";
  }

  function fmt(value, digits = 1) {
    const num = Number(value);
    return Number.isFinite(num) ? num.toFixed(digits) : "—";
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;"
    }[ch]));
  }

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

  function insideAP(lat, lon) {
    return (
      Number.isFinite(lat) &&
      Number.isFinite(lon) &&
      lat >= AP_BOUNDS[0][0] &&
      lat <= AP_BOUNDS[1][0] &&
      lon >= AP_BOUNDS[0][1] &&
      lon <= AP_BOUNDS[1][1]
    );
  }

  function isValidLocation(loc) {
    return (
      loc &&
      typeof loc === "object" &&
      insideAP(Number(loc.lat), Number(loc.lon))
    );
  }

  function locationKey(loc) {
    if (!loc) return "";
    return `${Number(loc.lat).toFixed(4)},${Number(loc.lon).toFixed(4)}`;
  }

  function isSameLocation(a, bLat, bLon) {
    if (!a) return false;
    return (
      Math.abs(Number(a.lat) - Number(bLat)) < 0.00005 &&
      Math.abs(Number(a.lon) - Number(bLon)) < 0.00005
    );
  }

  function showBanner(id, message, tone = "info") {
    const el = $(id);
    if (!el) return;
    if (!message) {
      el.textContent = "";
      el.className = "banner hidden";
      return;
    }
    const isSmall = id === "historyStatusBanner";
    el.textContent = message;
    el.className = `banner ${tone}${isSmall ? " small-banner" : ""}`;
  }

  function formatTimestamp(isoString) {
    if (!isoString) return "—";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return String(isoString);
    return d.toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit"
    });
  }

  function formatChartTime(isoString) {
    if (!isoString) return "";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return String(isoString);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  async function fetchJsonWithTimeout(url, options = {}, timeoutMs = REQUEST_TIMEOUT_MS) {
    const controller = new AbortController();
    const externalSignal = options.signal;
    let timedOut = false;

    const onExternalAbort = () => controller.abort();
    if (externalSignal) {
      if (externalSignal.aborted) {
        controller.abort();
      } else {
        externalSignal.addEventListener("abort", onExternalAbort, { once: true });
      }
    }

    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);

    try {
      const response = await fetch(url, { ...options, signal: controller.signal });
      let data = null;
      const contentType = response.headers.get("content-type") || "";
      if (contentType.includes("application/json")) {
        data = await response.json();
      } else {
        const text = await response.text();
        try {
          data = JSON.parse(text);
        } catch {
          data = { detail: text || `HTTP ${response.status}` };
        }
      }

      if (!response.ok) {
        const detail = (data && (data.detail || data.message)) || `HTTP ${response.status}`;
        const err = new Error(detail);
        err.status = response.status;
        throw err;
      }
      return data;
    } catch (err) {
      if (err.name === "AbortError") {
        if (timedOut) {
          throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s`);
        }
        const abortErr = new Error("Request cancelled");
        abortErr.isAborted = true;
        throw abortErr;
      }
      throw err;
    } finally {
      clearTimeout(timer);
      if (externalSignal) {
        externalSignal.removeEventListener("abort", onExternalAbort);
      }
    }
  }

  function switchTab(name) {
    const target = VALID_TABS.includes(name) ? name : "location";
    if (state.activeTab !== target) {
      state.activeTab = target;
      persistState();
    }

    document.querySelectorAll(".tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === target);
    });
    document.querySelectorAll(".page").forEach((page) => {
      page.classList.toggle("active", page.id === `page-${target}`);
    });
    document.querySelectorAll(".guide-step").forEach((step) => {
      step.classList.toggle("active", step.dataset.guide === target);
    });

    if (target === "location" && map) {
      setTimeout(() => map.invalidateSize(), 100);
    }
    if (target === "overview") {
      renderOverview();
      if (overviewMap) {
        setTimeout(() => {
          overviewMap.invalidateSize();
          if (state.location) {
            overviewMap.setView([state.location.lat, state.location.lon], 13, { animate: false });
          }
        }, 100);
      }
    }
  }

  function bindNavigation() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.querySelectorAll("[data-goto]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.goto));
    });
  }

  async function checkBackend() {
    const dot = $("backendStatusDot");
    try {
      const health = await fetchJsonWithTimeout(apiUrl(ENDPOINTS.health), { cache: "no-store" }, 45000);
      state.backend.healthy = health?.status === "ok";
      state.backend.tomtomConfigured = Boolean(health?.tomtom_key_configured);

      if (state.backend.healthy && state.backend.tomtomConfigured) {
        setText("connectionStatus", "Backend connected • TomTom ready");
        if (dot) dot.className = "live-dot";
      } else if (state.backend.healthy) {
        setText("connectionStatus", "Backend connected • TomTom key missing");
        if (dot) dot.className = "live-dot warn";
      } else {
        setText("connectionStatus", "Backend status unknown");
        if (dot) dot.className = "live-dot warn";
      }
    } catch (err) {
      state.backend.healthy = false;
      console.error("Backend health check failed:", err);
      setText("connectionStatus", "Backend connection failed. Check network or CORS.");
      if (dot) dot.className = "live-dot error";
    }

    await inspectBackendCapabilities();
  }

  async function inspectBackendCapabilities() {
    if (state.backend.checkedOpenApi) return;
    state.backend.checkedOpenApi = true;

    try {
      const schema = await fetchJsonWithTimeout(apiUrl(ENDPOINTS.openapi), { cache: "no-store" }, 15000);
      const paths = schema && schema.paths ? Object.keys(schema.paths) : [];
      const uploadCandidate = paths.find(
        (p) =>
          (p === ENDPOINTS.videoUpload || (p.includes("upload") && (p.includes("vehicle") || p.includes("video")))) &&
          schema.paths[p]?.post
      );
      state.backend.uploadRoute = uploadCandidate || null;
    } catch {
      state.backend.uploadRoute = null;
    }

    updateVideoIntegrationBanner();
    renderOverview();
  }

  function updateVideoIntegrationBanner() {
    if (state.backend.uploadRoute) {
      showBanner(
        "videoIntegrationNotice",
        `YOLO video upload endpoint active (${state.backend.uploadRoute}). Select a road video and click Upload & Analyze Video to run your trained YOLO model on that clip.`,
        "info"
      );
      setText("reportUploadStatus", `Available (${state.backend.uploadRoute})`);
    } else {
      showBanner(
        "videoIntegrationNotice",
        "Video upload endpoint (/api/vehicle-analysis/upload) is currently unreachable. Check that the FastAPI backend is running.",
        "warn"
      );
      setText("reportUploadStatus", "Unavailable (backend unreachable)");
    }
  }

  function initMaps() {
    if (!window.L) {
      showBanner("locationMessage", "Leaflet map library failed to load. Check internet connection.", "error");
      return;
    }

    map = L.map("map", {
      zoomControl: true,
      maxBounds: AP_BOUNDS,
      maxBoundsViscosity: 0.75
    }).setView(AP_CENTER, 7);

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap contributors"
    }).addTo(map);

    map.on("click", async (e) => {
      const lat = Number(e.latlng.lat);
      const lon = Number(e.latlng.lng);
      if (!insideAP(lat, lon)) {
        showBanner("locationMessage", "Please select a point inside Andhra Pradesh.", "warn");
        return;
      }
      showBanner("locationMessage", "Resolving selected road name…", "info");
      const name = await reverseGeocode(lat, lon);
      showBanner("locationMessage", "");
      chooseLocation(lat, lon, name, { autoAdvance: true });
    });

    overviewMap = L.map("overviewMap", {
      zoomControl: true,
      attributionControl: false
    }).setView(AP_CENTER, 7);

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap"
    }).addTo(overviewMap);
  }

  async function reverseGeocode(lat, lon) {
    try {
      const url = `https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${lat}&lon=${lon}`;
      const data = await fetchJsonWithTimeout(url, {}, 8000);
      const a = data.address || {};
      return (
        a.road ||
        a.suburb ||
        a.neighbourhood ||
        a.city ||
        a.town ||
        a.village ||
        data.name ||
        data.display_name ||
        `Location (${lat.toFixed(4)}, ${lon.toFixed(4)})`
      );
    } catch {
      return `Location (${lat.toFixed(4)}, ${lon.toFixed(4)})`;
    }
  }

  function syncLocationUI(loc) {
    const hasLoc = Boolean(loc);
    const coords = hasLoc ? `${Number(loc.lat).toFixed(5)}, ${Number(loc.lon).toFixed(5)}` : "—";
    setText("selectedPlace", hasLoc ? loc.name : "No location selected");
    setText("selectedCoordinates", hasLoc ? coords : "Choose a location on the map or search above");
    setText("trafficPlace", hasLoc ? loc.name : "No location selected");
    setText("trafficCoords", coords);
    setText("overviewPlace", hasLoc ? loc.name : "No location selected");
    setText("overviewCoords", hasLoc ? coords : "Coordinates will appear here.");

    const continueBtn = $("locationContinue");
    if (continueBtn) continueBtn.disabled = !hasLoc;

    if (hasLoc && map) {
      if (marker) {
        marker.setLatLng([loc.lat, loc.lon]);
      } else {
        marker = L.marker([loc.lat, loc.lon]).addTo(map);
      }
      marker.bindPopup(`<b>${escapeHtml(loc.name)}</b><br>${coords}`).openPopup();
      map.setView([loc.lat, loc.lon], 14, { animate: false });
    }

    if (hasLoc && overviewMap) {
      if (overviewMarker) {
        overviewMarker.setLatLng([loc.lat, loc.lon]);
      } else {
        overviewMarker = L.marker([loc.lat, loc.lon]).addTo(overviewMap);
      }
      overviewMarker.bindPopup(escapeHtml(loc.name));
      overviewMap.setView([loc.lat, loc.lon], 13, { animate: false });
    }
  }

  function resetTrafficDisplayForNewLocation() {
    setText("currentSpeed", "—");
    setText("freeFlowSpeed", "—");
    setText("speedRatio", "—");
    setText("congestionLevel", "—");
    setText("speedNote", "Loading traffic data…");
    setText("trafficUpdated", "Requesting TomTom flow…");
    setText("trafficInsight", "Fetching traffic data for the newly selected location…");
    showBanner("trafficStatusBanner", "");
    showBanner("historyStatusBanner", "");
    $("speedChartEmpty")?.classList.remove("hidden");
    $("historyChartEmpty")?.classList.remove("hidden");
    setText("historyCountTag", "0 readings");
    const histList = $("historyList");
    if (histList) {
      histList.replaceChildren();
      histList.classList.add("hidden");
    }
    setText("forecastStatusTag", "Checking");
    setText("forecastBody", "Checking saved readings for forecast…");
    setText("reportTrafficStatus", "Loading…");
    setText("reportHistoryStatus", "Loading…");
    setText("reportForecastStatus", "Checking…");
  }

  function chooseLocation(rawLat, rawLon, rawName, options = {}) {
    const lat = Number(rawLat);
    const lon = Number(rawLon);
    if (!insideAP(lat, lon)) {
      showBanner("locationMessage", "Selected coordinates are outside Andhra Pradesh bounds.", "warn");
      return;
    }

    const name = (rawName && String(rawName).trim()) || `Location (${lat.toFixed(4)}, ${lon.toFixed(4)})`;
    const locationChanged = !isSameLocation(state.location, lat, lon);

    state.location = { lat, lon, name };

    if (locationChanged) {
      if (inFlightTrafficController) {
        inFlightTrafficController.abort();
        inFlightTrafficController = null;
        inFlightTrafficPromise = null;
        inFlightTrafficKey = null;
      }
      state.traffic = null;
      state.history = [];
      state.forecast = null;
      resetTrafficDisplayForNewLocation();
    }

    persistState();
    const searchInput = $("placeSearch");
    if (searchInput && document.activeElement !== searchInput) {
      searchInput.value = name;
    }
    syncLocationUI(state.location);
    renderOverview();

    const shouldAutoAdvance = Boolean(options.autoAdvance) && state.activeTab === "location";
    if (shouldAutoAdvance) {
      switchTab("traffic");
      loadTraffic();
    }
  }

  async function searchPlaces() {
    const query = $("placeSearch").value.trim();
    const results = $("searchResults");
    results.replaceChildren();
    if (!query || isSearching) return;

    isSearching = true;
    $("searchButton").disabled = true;
    showBanner("locationMessage", "");

    const hint = document.createElement("div");
    hint.className = "chart-empty";
    hint.textContent = "Searching Andhra Pradesh…";
    results.appendChild(hint);

    try {
      const url = new URL("https://nominatim.openstreetmap.org/search");
      url.search = new URLSearchParams({
        q: `${query}, Andhra Pradesh, India`,
        format: "jsonv2",
        limit: "6",
        viewbox: "76.75,19.15,84.85,12.55",
        bounded: "1"
      });
      const data = await fetchJsonWithTimeout(url.toString(), {}, 10000);
      results.replaceChildren();

      if (!Array.isArray(data) || !data.length) {
        const empty = document.createElement("div");
        empty.className = "chart-empty";
        empty.textContent = "No Andhra Pradesh results found. Try a nearby city, highway, or junction.";
        results.appendChild(empty);
        return;
      }

      data.forEach((item) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "search-result";
        btn.textContent = item.display_name;
        btn.addEventListener("click", () => {
          results.replaceChildren();
          chooseLocation(item.lat, item.lon, item.display_name, { autoAdvance: true });
        });
        results.appendChild(btn);
      });
    } catch (err) {
      results.replaceChildren();
      showBanner("locationMessage", `Place search failed: ${err.message}`, "error");
    } finally {
      isSearching = false;
      $("searchButton").disabled = false;
    }
  }

  function handleCurrentLocation() {
    if (isGeolocating) return;
    if (!navigator.geolocation) {
      showBanner("locationMessage", "Your browser does not support geolocation.", "error");
      return;
    }

    const button = $("currentLocationButton");
    isGeolocating = true;
    button.disabled = true;
    button.textContent = "Getting current location…";
    showBanner("locationMessage", "Requesting device coordinates…", "info");

    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        isGeolocating = false;
        button.disabled = false;
        button.textContent = "⌖ Use Current Location";
        const { latitude: lat, longitude: lon } = pos.coords;
        if (!insideAP(lat, lon)) {
          showBanner(
            "locationMessage",
            `Your current position (${lat.toFixed(4)}, ${lon.toFixed(4)}) is outside Andhra Pradesh. Search or click the AP map instead.`,
            "warn"
          );
          return;
        }
        const name = await reverseGeocode(lat, lon);
        showBanner("locationMessage", "");
        chooseLocation(lat, lon, name, { autoAdvance: true });
      },
      (err) => {
        isGeolocating = false;
        button.disabled = false;
        button.textContent = "⌖ Use Current Location";
        const msg =
          err.code === 1
            ? "Location permission was denied. Please allow permission or select a point on the map."
            : "Unable to determine your location. Please search or click the map.";
        showBanner("locationMessage", msg, "warn");
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 30000 }
    );
  }

  function deriveCongestion(ratio) {
    if (!Number.isFinite(ratio)) return "Unavailable";
    if (ratio >= 0.75) return "Low";
    if (ratio >= 0.4) return "Moderate";
    return "High";
  }

  function makeInsight(current, free, ratio, congestion) {
    if (!Number.isFinite(current) || !Number.isFinite(free)) {
      return "Traffic speed values were not returned by the connected API.";
    }
    if (Number.isFinite(ratio) && ratio >= 0.75) {
      return `Traffic is flowing smoothly near free-flow speed (${fmt(current, 0)} km/h vs ${fmt(free, 0)} km/h free-flow). Congestion is ${congestion}.`;
    }
    if (Number.isFinite(ratio) && ratio >= 0.4) {
      return `Moderate slowdown detected (${fmt(current, 0)} km/h vs ${fmt(free, 0)} km/h free-flow). Congestion is ${congestion}.`;
    }
    return `Heavy slowdown detected (${fmt(current, 0)} km/h vs ${fmt(free, 0)} km/h free-flow). Congestion is ${congestion}.`;
  }

  function baseChartOptions(yAxisLabel) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      transitions: {
        active: {
          animation: { duration: 0 }
        }
      },
      plugins: {
        legend: { display: false },
        tooltip: { enabled: true }
      },
      scales: {
        x: {
          ticks: { color: "#7891ae", font: { size: 10 }, maxRotation: 0, autoSkip: true },
          grid: { color: "#1b2e43" }
        },
        y: {
          beginAtZero: true,
          title: { display: Boolean(yAxisLabel), text: yAxisLabel, color: "#7891ae" },
          ticks: { color: "#7891ae", font: { size: 10 } },
          grid: { color: "#1b2e43" }
        }
      }
    };
  }

  function updateSpeedChart(current, free) {
    const emptyEl = $("speedChartEmpty");
    if (!window.Chart || !Number.isFinite(current) || !Number.isFinite(free)) {
      emptyEl?.classList.remove("hidden");
      return;
    }

    emptyEl?.classList.add("hidden");
    const values = [current, free];

    if (speedChart) {
      speedChart.data.datasets[0].data = values;
      speedChart.update("none");
      return;
    }

    const canvas = $("speedChart");
    if (!canvas) return;
    speedChart = new Chart(canvas, {
      type: "bar",
      data: {
        labels: ["Current speed", "Free-flow speed"],
        datasets: [
          {
            label: "Speed (km/h)",
            data: values,
            backgroundColor: ["#3678f6", "#36c5e8"],
            borderRadius: 8,
            maxBarThickness: 54
          }
        ]
      },
      options: baseChartOptions("km/h")
    });
  }

  function renderTrafficData(data) {
    if (!data) return;
    const current = Number(data.current_speed);
    const free = Number(data.free_flow_speed);
    const ratio =
      data.speed_ratio != null && Number.isFinite(Number(data.speed_ratio))
        ? Number(data.speed_ratio)
        : free > 0
          ? current / free
          : NaN;

    const currentEl = $("currentSpeed");
    if (currentEl) {
      currentEl.innerHTML = Number.isFinite(current)
        ? `${fmt(current, 0)} <small>km/h</small>`
        : "—";
    }
    const freeEl = $("freeFlowSpeed");
    if (freeEl) {
      freeEl.innerHTML = Number.isFinite(free)
        ? `${fmt(free, 0)} <small>km/h</small>`
        : "—";
    }

    setText("speedRatio", Number.isFinite(ratio) ? `${fmt(ratio * 100, 0)}%` : "—");
    const congestion = data.congestion || deriveCongestion(ratio);
    setText("congestionLevel", congestion);

    const sourceLabel = data.source || "TomTom Traffic Flow API";
    const updatedLabel = data.fetched_at ? ` • ${formatChartTime(data.fetched_at)}` : "";
    setText("trafficUpdated", `${sourceLabel}${updatedLabel}`);
    setText("speedNote", Number.isFinite(ratio) ? `${fmt(ratio * 100, 0)}% of free-flow speed` : "Current traffic speed");
    setText("trafficInsight", makeInsight(current, free, ratio, congestion));

    updateVehicleVolumeNote(data);
    updateSpeedChart(current, free);
    setText("reportTrafficStatus", `Loaded (${sourceLabel})`);
    renderOverview();
  }

  function updateVehicleVolumeNote(trafficData = state.traffic) {
    const video = state.video || {};
    const roads = Array.isArray(video.roads) ? video.roads : [];
    const count = video.total_detections ?? video.vehicle_count;

    if (trafficData && trafficData.vehicle_volume != null) {
      setText(
        "volumeNote",
        `Traffic source volume: ${trafficData.vehicle_volume} (${trafficData.volume_source || trafficData.source || "API"}).`
      );
    } else if (count != null && Number.isFinite(Number(count))) {
      setText(
        "volumeNote",
        `Latest processed YOLO clip reports ${fmt(Number(count), 0)} detections (video analysis only, not live TomTom road volume).`
      );
    } else if (roads.length) {
      const avgSum = roads.reduce((sum, r) => sum + (Number(r.average_count) || 0), 0);
      setText(
        "volumeNote",
        `TomTom does not supply vehicle counts. Latest YOLO clip (${video.video_name || "processed video"}) averages ${fmt(avgSum, 1)} vehicles/frame across ${roads.length} road approach(es).`
      );
    } else {
      setText(
        "volumeNote",
        "TomTom speed endpoints do not provide vehicle counts. Genuine counts appear only when a verified source provides them."
      );
    }
  }

  function renderHistoryData(rows) {
    const list = Array.isArray(rows) ? rows : [];
    setText("historyCountTag", `${list.length} reading${list.length === 1 ? "" : "s"}`);

    const recent = list.slice(-20);
    const validRows = recent.filter((item) => Number.isFinite(Number(item.current_speed ?? item.speed)));
    const labels = validRows.map((item) =>
      formatChartTime(item.recorded_at || item.created_at || item.timestamp || item.time)
    );
    const values = validRows.map((item) => Number(item.current_speed ?? item.speed));

    const emptyEl = $("historyChartEmpty");
    if (values.length && window.Chart) {
      emptyEl?.classList.add("hidden");
      if (historyChart) {
        historyChart.data.labels = labels;
        historyChart.data.datasets[0].data = values;
        historyChart.update("none");
      } else {
        const canvas = $("historyChart");
        if (canvas) {
          historyChart = new Chart(canvas, {
            type: "line",
            data: {
              labels,
              datasets: [
                {
                  label: "Current speed (km/h)",
                  data: values,
                  borderColor: "#36c5e8",
                  backgroundColor: "#36c5e822",
                  fill: true,
                  tension: 0.3,
                  pointRadius: 3
                }
              ]
            },
            options: baseChartOptions("km/h")
          });
        }
      }
    } else {
      emptyEl?.classList.remove("hidden");
    }

    const histListEl = $("historyList");
    if (histListEl) {
      histListEl.replaceChildren();
      if (list.length) {
        const latestSix = [...list].reverse().slice(0, 6);
        latestSix.forEach((row) => {
          const itemEl = document.createElement("div");
          itemEl.className = "history-row";

          const timeSpan = document.createElement("span");
          timeSpan.textContent = formatTimestamp(
            row.recorded_at || row.created_at || row.timestamp || row.time
          );

          const speedBold = document.createElement("b");
          const cur = fmt(row.current_speed ?? row.speed, 0);
          const free = row.free_flow_speed != null ? ` / ${fmt(row.free_flow_speed, 0)}` : "";
          speedBold.textContent = `${cur}${free} km/h`;

          const pill = document.createElement("span");
          const cong = String(row.congestion || "—");
          const cls = cong.toLowerCase();
          pill.className = `history-pill${cls === "moderate" ? " moderate" : cls === "high" ? " high" : ""}`;
          pill.textContent = cong;

          itemEl.append(timeSpan, speedBold, pill);
          histListEl.appendChild(itemEl);
        });
        histListEl.classList.remove("hidden");
      } else {
        histListEl.classList.add("hidden");
      }
    }

    setText(
      "reportHistoryStatus",
      list.length ? `${list.length} saved reading${list.length === 1 ? "" : "s"}` : "No readings saved for this point"
    );
    renderOverview();
  }

  function renderForecastData(data) {
    const tag = $("forecastStatusTag");
    const body = $("forecastBody");
    if (!body) return;

    if (!data) {
      if (tag) tag.textContent = "Waiting";
      body.textContent = "Select a location to check forecast availability.";
      setText("reportForecastStatus", "Not loaded");
      return;
    }

    if (data.status === "success" && Array.isArray(data.forecast) && data.forecast.length) {
      if (tag) tag.textContent = `${data.readings_used || "3+"} readings`;
      body.replaceChildren();
      data.forecast.forEach((pt) => {
        const card = document.createElement("div");
        card.className = "forecast-card";

        const title = document.createElement("small");
        title.textContent = `In ${pt.minutes_ahead} minutes`;

        const val = document.createElement("b");
        val.textContent = `${fmt(pt.predicted_speed, 1)} km/h`;

        const meta = document.createElement("span");
        const pct = pt.speed_ratio != null ? `${fmt(Number(pt.speed_ratio) * 100, 0)}% ratio • ` : "";
        meta.textContent = `${pct}${pt.predicted_congestion || "—"} congestion`;

        card.append(title, val, meta);
        body.appendChild(card);
      });
      setText("reportForecastStatus", "Available (5 & 10 min trend)");
      return;
    }

    const avail = data.readings_available ?? 0;
    const req = data.required_readings ?? 3;
    if (tag) tag.textContent = `${avail}/${req} readings`;
    body.textContent = data.message || `Collecting readings (${avail}/${req} needed for speed trend forecast).`;
    setText("reportForecastStatus", `Collecting data (${avail}/${req} readings)`);
  }

  async function loadHistory(loc, seq) {
    try {
      const data = await fetchJsonWithTimeout(apiUrl(ENDPOINTS.history), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ latitude: loc.lat, longitude: loc.lon })
      });

      if (seq !== trafficRequestSeq || locationKey(state.location) !== locationKey(loc)) return;

      const rows = Array.isArray(data)
        ? data
        : Array.isArray(data?.readings)
          ? data.readings
          : Array.isArray(data?.history)
            ? data.history
            : [];

      state.history = rows;
      persistState();
      showBanner("historyStatusBanner", "");
      renderHistoryData(rows);
    } catch (err) {
      if (err.isAborted || seq !== trafficRequestSeq) return;
      if (state.history.length) {
        showBanner(
          "historyStatusBanner",
          `History refresh failed (${err.message}). Keeping previously loaded readings.`,
          "warn"
        );
      } else {
        showBanner("historyStatusBanner", `Could not load history: ${err.message}`, "error");
        setText("reportHistoryStatus", "Unavailable");
      }
    }
  }

  async function loadForecast(loc, seq) {
    try {
      const data = await fetchJsonWithTimeout(apiUrl(ENDPOINTS.forecast), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ latitude: loc.lat, longitude: loc.lon })
      });

      if (seq !== trafficRequestSeq || locationKey(state.location) !== locationKey(loc)) return;

      state.forecast = data;
      persistState();
      renderForecastData(data);
    } catch (err) {
      if (err.isAborted || seq !== trafficRequestSeq) return;
      if (!state.forecast) {
        setText("forecastStatusTag", "Unavailable");
        setText("forecastBody", `Forecast unavailable: ${err.message}`);
        setText("reportForecastStatus", "Unavailable");
      }
    }
  }

  async function loadTraffic() {
    const mode = getTabMode("traffic");
    const sample = getSampleBundle();

    if (mode === "sample" && sample) {
      if (inFlightTrafficController) {
        inFlightTrafficController.abort();
        inFlightTrafficController = null;
        inFlightTrafficPromise = null;
        inFlightTrafficKey = null;
      }
      trafficRequestSeq += 1;
      if (!state.location && sample.location) {
        syncLocationUI(sample.location);
      }
      showBanner(
        "trafficStatusBanner",
        "Sample Data Mode active — showing predefined Vijayawada demonstration telemetry.",
        "info"
      );
      showBanner("historyStatusBanner", "");
      renderTrafficData({ ...sample.traffic, fetched_at: new Date().toISOString() });
      renderHistoryData(sample.history || []);
      renderForecastData(sample.forecast);
      return;
    }

    if (!state.location) {
      if (mode === "auto" && sample) {
        renderTrafficData({ ...sample.traffic, fetched_at: new Date().toISOString() });
        renderHistoryData(sample.history || []);
        renderForecastData(sample.forecast);
        return;
      }
      showBanner(
        "trafficStatusBanner",
        "No location selected yet. Choose a road or junction on Tab 1 first.",
        "warn"
      );
      return;
    }

    const loc = { ...state.location };
    const key = locationKey(loc);

    if (inFlightTrafficPromise && inFlightTrafficKey === key) {
      return inFlightTrafficPromise;
    }

    if (inFlightTrafficController) {
      inFlightTrafficController.abort();
    }

    const controller = new AbortController();
    inFlightTrafficController = controller;
    inFlightTrafficKey = key;
    const seq = ++trafficRequestSeq;

    const refreshBtn = $("refreshTraffic");
    if (refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "↻ Refreshing…";
    }

    if (!state.traffic) {
      setText("trafficInsight", "Fetching live traffic data from FastAPI/TomTom…");
    } else {
      showBanner("trafficStatusBanner", "Refreshing traffic data while keeping last saved result…", "info");
    }

    const task = (async () => {
      try {
        const data = await fetchJsonWithTimeout(
          apiUrl(ENDPOINTS.traffic),
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ latitude: loc.lat, longitude: loc.lon }),
            signal: controller.signal
          },
          REQUEST_TIMEOUT_MS
        );

        if (seq !== trafficRequestSeq || locationKey(state.location) !== key || getTabMode("traffic") === "sample") return;

        state.traffic = { ...data, fetched_at: new Date().toISOString() };
        persistState();
        showBanner("trafficStatusBanner", "");
        renderTrafficData(state.traffic);

        await Promise.allSettled([
          loadHistory(loc, seq),
          loadForecast(loc, seq)
        ]);
      } catch (err) {
        if (err.isAborted || seq !== trafficRequestSeq || getTabMode("traffic") === "sample") return;

        if (mode === "auto" && !state.traffic && sample) {
          showBanner(
            "trafficStatusBanner",
            `Live traffic unavailable (${err.message}). Auto mode is displaying sample demonstration data.`,
            "warn"
          );
          renderTrafficData({ ...sample.traffic, fetched_at: new Date().toISOString() });
          renderHistoryData(sample.history || []);
          renderForecastData(sample.forecast);
          setText("reportTrafficStatus", "Sample fallback (auto)");
        } else if (state.traffic) {
          showBanner(
            "trafficStatusBanner",
            `Refresh failed (${err.message}). Keeping last successful traffic reading.`,
            "warn"
          );
          setText("reportTrafficStatus", "Showing last successful data");
        } else {
          showBanner("trafficStatusBanner", `Traffic request failed: ${err.message}`, "error");
          setText("trafficInsight", `Traffic data unavailable: ${err.message}`);
          setText("reportTrafficStatus", "Unavailable");
        }
      } finally {
        if (inFlightTrafficController === controller) {
          inFlightTrafficController = null;
          inFlightTrafficPromise = null;
          inFlightTrafficKey = null;
        }
        if (refreshBtn) {
          refreshBtn.disabled = false;
          refreshBtn.textContent = "↻ Refresh traffic";
        }
      }
    })();

    inFlightTrafficPromise = task;
    return task;
  }

  function showMessage(text, id = "videoMessage") {
    const el = $(id);
    if (el) el.textContent = text;
  }

  function clearSelectedVideo() {
    state.videoFile = null;
    if (state.videoPreviewUrl) {
      URL.revokeObjectURL(state.videoPreviewUrl);
      state.videoPreviewUrl = null;
    }
    const input = $("videoFile");
    if (input) input.value = "";
    $("videoSelected")?.classList.add("hidden");
    const preview = $("videoPreview");
    if (preview) {
      preview.classList.add("hidden");
      preview.removeAttribute("src");
      preview.load();
    }
    hideAnnotatedPlayer();
    $("uploadProgress")?.classList.add("hidden");
    const btn = $("analyzeVideoButton");
    if (btn) btn.disabled = true;
    showMessage("No video selected.", "videoMessage");
  }

  function selectVideo(file) {
    if (!file) return;
    const allowed = /\.(mp4|avi|mov|mkv|webm)$/i.test(file.name);
    if (!allowed) {
      showMessage("Please select an MP4, AVI, MOV, MKV, or WEBM video file.", "videoMessage");
      return;
    }

    if (state.videoPreviewUrl) {
      URL.revokeObjectURL(state.videoPreviewUrl);
      state.videoPreviewUrl = null;
    }

    // Clear previous video results so old saved results are never shown as the new video's output.
    state.video = null;
    state.videoCreatedAt = null;
    state.videoAnalysisId = null;
    persistState();
    renderVideo(null);
    $("uploadProgress")?.classList.add("hidden");

    state.videoFile = file;
    $("videoSelected")?.classList.remove("hidden");
    setText("videoFilename", file.name);
    setText("videoFilesize", `${(file.size / 1024 / 1024).toFixed(2)} MB`);
    $("analyzeVideoButton").disabled = false;

    const preview = $("videoPreview");
    if (preview) {
      const url = URL.createObjectURL(file);
      state.videoPreviewUrl = url;
      preview.src = url;
      preview.classList.remove("hidden");
      preview.onerror = () => {
        showMessage(
          `Selected "${file.name}". Your browser cannot natively decode this codec for inline playback (common for .avi files), but clicking Upload & Analyze Video will run YOLO on the backend.`,
          "videoMessage"
        );
      };
    }

    showMessage(
      `Selected "${file.name}". Click Upload & Analyze Video to run your trained YOLO model on this video.`,
      "videoMessage"
    );
  }

  function setProgress(percent, label) {
    const bar = $("progressBar");
    if (bar) bar.style.width = `${percent}%`;
    setText("progressPercent", `${percent}%`);
    setText("progressText", label);
  }

  function formatUploadHttpError(status, detail) {
    if (detail) return detail;
    if (status === 502 || status === 503) {
      return `Server unavailable (HTTP ${status}) — backend may have restarted or exceeded memory limits. Try a shorter or lower-resolution clip.`;
    }
    if (status === 504) {
      return "Gateway timeout (HTTP 504) — server took too long to finish YOLO video analysis. Try a shorter clip.";
    }
    if (status >= 500) {
      return `Backend server error (HTTP ${status}) during YOLO analysis.`;
    }
    return `Upload failed (HTTP ${status}).`;
  }

  function uploadVideoToRoute(file, route) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", apiUrl(route));
      xhr.timeout = 300000;
      let elapsedTimer = null;
      const stopTimer = () => {
        if (elapsedTimer) {
          clearInterval(elapsedTimer);
          elapsedTimer = null;
        }
      };
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          const pct = Math.min(90, Math.round((e.loaded / e.total) * 90));
          setProgress(pct, `Uploading video (${pct}%)…`);
        }
      };
      xhr.upload.onload = () => {
        const startedAt = Date.now();
        setProgress(
          95,
          "Upload complete — server is analyzing sampled frames with YOLO & ByteTrack… (0s)"
        );
        showMessage(
          `Uploaded "${file.name}". Backend is running YOLO detection, ByteTrack tracking, and annotated video encoding — please keep this tab open.`,
          "videoMessage"
        );
        stopTimer();
        elapsedTimer = setInterval(() => {
          const secs = Math.floor((Date.now() - startedAt) / 1000);
          const phaseMsg =
            secs >= 20
              ? `Still analyzing on server (CPU inference + video encoding on free tier can take 1–3 min)… (${secs}s)`
              : `Upload complete — server is analyzing sampled frames with YOLO & ByteTrack… (${secs}s)`;
          setProgress(95, phaseMsg);
        }, 1000);
      };
      xhr.onload = () => {
        stopTimer();
        let data = {};
        try {
          data = JSON.parse(xhr.responseText);
        } catch {
          data = {};
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(data);
        } else {
          reject(new Error(formatUploadHttpError(xhr.status, data.detail || data.message)));
        }
      };
      xhr.onerror = () => {
        stopTimer();
        reject(
          new Error(
            `Connection lost while waiting for ${API_BASE}. The server may have restarted or hit memory limits — try a shorter video clip.`
          )
        );
      };
      xhr.ontimeout = () => {
        stopTimer();
        reject(
          new Error(
            `Video analysis timed out after ${Math.round(xhr.timeout / 1000)}s while waiting for server processing. Try a shorter or lower-resolution video.`
          )
        );
      };
      const form = new FormData();
      form.append("file", file, file.name);
      xhr.send(form);
    });
  }

  async function handleAnalyzeVideoClick() {
    if (!state.videoFile) return;

    const route = state.backend.uploadRoute || ENDPOINTS.videoUpload;
    const button = $("analyzeVideoButton");
    button.disabled = true;

    // Ensure old saved results cannot appear while running analysis on the new video.
    state.video = null;
    state.videoCreatedAt = null;
    state.videoAnalysisId = null;
    persistState();
    renderVideo(null);

    $("uploadProgress")?.classList.remove("hidden");
    setProgress(0, "Preparing upload…");
    showMessage(`Uploading "${state.videoFile.name}" and running YOLO detection…`, "videoMessage");

    try {
      const result = await uploadVideoToRoute(state.videoFile, route);
      if (!result || !result.analysis) {
        throw new Error("Backend did not return an analysis payload for the uploaded video.");
      }
      state.video = result.analysis;
      state.videoCreatedAt = result.created_at || new Date().toISOString();
      state.videoAnalysisId = result.analysis_id ?? null;
      persistState();
      renderVideo(result);
      loadVideoHistoryList();
      setProgress(100, "YOLO analysis completed");
      const idLabel = state.videoAnalysisId != null ? ` (Analysis #${state.videoAnalysisId})` : "";
      showMessage(
        `YOLO analysis completed for "${result.analysis.video_name || state.videoFile.name}"${idLabel}.`,
        "videoMessage"
      );
    } catch (err) {
      setProgress(0, "Analysis failed");
      showMessage(`Video analysis failed: ${err.message}. Old saved results were not loaded.`, "videoMessage");
    } finally {
      button.disabled = false;
    }
  }

  function hideAnnotatedPlayer() {
    showingOriginalPreview = false;
    $("annotatedPlayerWrap")?.classList.add("hidden");
    const ann = $("annotatedVideo");
    if (ann) {
      ann.pause();
      delete ann.dataset.baseUrl;
      ann.removeAttribute("src");
      ann.load();
    }
    const toggleBtn = $("toggleSourceVideo");
    if (toggleBtn) toggleBtn.textContent = "View original";
  }

  function updateAnnotatedVideoPlayer(annotatedPath) {
    const wrap = $("annotatedPlayerWrap");
    const ann = $("annotatedVideo");
    const rawPreview = $("videoPreview");
    const toggleBtn = $("toggleSourceVideo");

    if (!annotatedPath || !wrap || !ann) {
      hideAnnotatedPlayer();
      return;
    }

    showingOriginalPreview = false;
    wrap.classList.remove("hidden");
    if (rawPreview) {
      rawPreview.pause();
      rawPreview.classList.add("hidden");
    }
    if (toggleBtn) {
      toggleBtn.classList.toggle("hidden", !state.videoPreviewUrl);
      toggleBtn.textContent = "View original";
    }

    const fullUrl = `${apiUrl(annotatedPath)}?t=${Date.now()}`;
    if (ann.dataset.baseUrl !== annotatedPath) {
      ann.dataset.baseUrl = annotatedPath;
      ann.src = fullUrl;
      ann.load();
    }
  }

  function updateVehicleTimelineChart(timeline) {
    const emptyEl = $("vehicleTimelineEmpty");
    const rows = Array.isArray(timeline) ? timeline : [];
    if (!rows.length || !window.Chart) {
      emptyEl?.classList.remove("hidden");
      return;
    }

    emptyEl?.classList.add("hidden");
    const labels = rows.map((r) => `${Number(r.time_seconds ?? 0).toFixed(1)}s`);
    const values = rows.map((r) => Number(r.count) || 0);
    const hasNewTracks = rows.some((r) => r.new_tracks != null);
    const newTrackVals = rows.map((r) => Number(r.new_tracks) || 0);

    if (vehicleTimelineChart) {
      vehicleTimelineChart.data.labels = labels;
      vehicleTimelineChart.data.datasets[0].data = values;
      if (hasNewTracks) {
        if (vehicleTimelineChart.data.datasets[1]) {
          vehicleTimelineChart.data.datasets[1].data = newTrackVals;
        } else {
          vehicleTimelineChart.data.datasets.push({
            label: "New track entries",
            data: newTrackVals,
            borderColor: "#39d6a0",
            backgroundColor: "#39d6a022",
            fill: false,
            tension: 0.25,
            pointRadius: 2
          });
        }
      } else if (vehicleTimelineChart.data.datasets.length > 1) {
        vehicleTimelineChart.data.datasets.splice(1);
      }
      vehicleTimelineChart.update("none");
      return;
    }

    const canvas = $("vehicleTimelineChart");
    if (!canvas) return;
    const datasets = [
      {
        label: "Active tracked vehicles",
        data: values,
        borderColor: "#9b8cff",
        backgroundColor: "#9b8cff22",
        fill: true,
        tension: 0.25,
        pointRadius: 2
      }
    ];
    if (hasNewTracks) {
      datasets.push({
        label: "New track entries",
        data: newTrackVals,
        borderColor: "#39d6a0",
        backgroundColor: "#39d6a022",
        fill: false,
        tension: 0.25,
        pointRadius: 2
      });
    }
    const opts = baseChartOptions("Vehicles");
    opts.plugins.legend = { display: true, labels: { color: "#9bb2ce", font: { size: 10 } } };
    vehicleTimelineChart = new Chart(canvas, {
      type: "line",
      data: { labels, datasets },
      options: opts
    });
  }

  const STANDARD_VEHICLE_CLASSES = ["car", "bus", "truck", "motorcycle", "bicycle"];
  const CLASS_PALETTE = {
    car: "#3678f6",
    bus: "#36c5e8",
    truck: "#9b8cff",
    motorcycle: "#f3b44c",
    bicycle: "#39d6a0"
  };

  function normalizeFiveClasses(countsObj) {
    const out = { car: 0, bus: 0, truck: 0, motorcycle: 0, bicycle: 0 };
    if (!countsObj || typeof countsObj !== "object") return out;
    Object.entries(countsObj).forEach(([k, v]) => {
      const key = String(k).trim().toLowerCase();
      if (key in out) out[key] += Number(v) || 0;
    });
    return out;
  }

  function updateVehicleBarChart(distCounts) {
    const emptyEl = $("vehicleBarEmpty");
    const tagEl = $("vaBarTotalTag");
    if (!distCounts || !window.Chart) {
      emptyEl?.classList.remove("hidden");
      setText("vaBarTotalTag", "Total: —");
      return;
    }
    const norm = normalizeFiveClasses(distCounts);
    const vals = STANDARD_VEHICLE_CLASSES.map((c) => norm[c]);
    const total = vals.reduce((s, x) => s + x, 0);
    if (total === 0) {
      emptyEl?.classList.remove("hidden");
      setText("vaBarTotalTag", "Total: 0");
      return;
    }
    emptyEl?.classList.add("hidden");
    if (tagEl) tagEl.textContent = `Total: ${total}`;
    const labels = STANDARD_VEHICLE_CLASSES.map((c) => c.charAt(0).toUpperCase() + c.slice(1));
    const colors = STANDARD_VEHICLE_CLASSES.map((c) => CLASS_PALETTE[c]);

    if (vehicleBarChart) {
      vehicleBarChart.data.labels = labels;
      vehicleBarChart.data.datasets[0].data = vals;
      vehicleBarChart.update("none");
      return;
    }
    const canvas = $("vehicleBarChart");
    if (!canvas) return;
    vehicleBarChart = new Chart(canvas, {
      type: "bar",
      data: {
        labels,
        datasets: [{ label: "Unique vehicles", data: vals, backgroundColor: colors, borderRadius: 6 }]
      },
      options: baseChartOptions("Count")
    });
  }

  function updateTrafficDensityChart(densityTimeline, fallbackTimeline) {
    const emptyEl = $("trafficDensityEmpty");
    const rows = Array.isArray(densityTimeline) && densityTimeline.length
      ? densityTimeline
      : (Array.isArray(fallbackTimeline) ? fallbackTimeline : []);
    if (!rows.length || !window.Chart) {
      emptyEl?.classList.remove("hidden");
      setText("vaDensityTag", "Peak: —");
      return;
    }
    emptyEl?.classList.add("hidden");
    const labels = rows.map((r) => `${Number(r.time_seconds ?? 0).toFixed(1)}s`);
    const values = rows.map((r) => Number(r.count) || 0);
    const peak = Math.max(...values);
    setText("vaDensityTag", `Peak: ${peak} veh/frame`);

    if (trafficDensityChart) {
      trafficDensityChart.data.labels = labels;
      trafficDensityChart.data.datasets[0].data = values;
      trafficDensityChart.update("none");
      return;
    }
    const canvas = $("trafficDensityChart");
    if (!canvas) return;
    const opts = baseChartOptions("Vehicles / Frame");
    opts.plugins.legend = { display: true, labels: { color: "#9bb2ce", font: { size: 10 } } };
    opts.plugins.tooltip = {
      callbacks: {
        afterLabel: (ctx) => {
          const row = rows[ctx.dataIndex];
          return row?.density_level ? `Density: ${row.density_level}` : "";
        }
      }
    };
    trafficDensityChart = new Chart(canvas, {
      type: "line",
      data: {
        labels,
        datasets: [
          {
            label: "Traffic density (vehicles in frame)",
            data: values,
            borderColor: "#36c5e8",
            backgroundColor: "#36c5e824",
            fill: true,
            tension: 0.25,
            pointRadius: 2.5
          }
        ]
      },
      options: opts
    });
  }

  function renderAdvancedVideoAnalytics(a) {
    const trackerBadge = $("vaTrackerBadge");
    if (!a) {
      setText("vaKpiUnique", "—");
      setText("vaKpiRawDet", "Raw detections: —");
      setText("vaKpiHeavyLight", "—");
      setText("vaKpiTwoWheel", "Motorcycles / Bicycles: —");
      setText("vaKpiFps", "—");
      setText("vaKpiDuration", "Duration / Frames: —");
      setText("vaKpiPeak", "—");
      setText("vaKpiFrag", "Track fragmentation: —");
      if (trackerBadge) {
        trackerBadge.textContent = "Tracker: —";
        trackerBadge.className = "va-tracker-pill";
      }
      const tbody = $("vaCategoryTableBody");
      if (tbody) tbody.innerHTML = '<tr><td colspan="4"><div class="empty-state">No video analysis loaded yet.</div></td></tr>';
      const detail = $("vaTrackingDetailBox");
      if (detail) detail.innerHTML = '<div class="empty-state">Tracking metrics will appear after analyzing or loading a video.</div>';
      updateVehicleBarChart(null);
      updateTrafficDensityChart(null, null);
      return;
    }

    const ts = a.tracking_summary || {};
    const trackerUsed = a.tracker_used || ts.tracker_used || "legacy_iou";
    if (trackerBadge) {
      const isBt = trackerUsed === "bytetrack";
      trackerBadge.textContent = isBt
        ? "Tracker: ByteTrack (Kalman + 2-Stage)"
        : `Tracker: ${trackerUsed}`;
      trackerBadge.className = `va-tracker-pill${isBt ? "" : " fallback"}`;
    }

    const uniqueCounts = a.vehicle_distribution || a.unique_class_counts || a.class_counts || {};
    const rawCounts = a.raw_class_counts || a.class_counts || {};
    const uNorm = normalizeFiveClasses(uniqueCounts);
    const rNorm = normalizeFiveClasses(rawCounts);
    const uniqueSum = a.unique_vehicles != null
      ? Number(a.unique_vehicles)
      : Object.values(uNorm).reduce((s, v) => s + v, 0);

    setText("vaKpiUnique", a.unique_vehicles != null ? fmt(a.unique_vehicles, 0) : "Not available");
    setText("vaKpiRawDet", `Raw detections: ${a.total_detections != null ? fmt(a.total_detections, 0) : "Not available"}`);
    setText("vaKpiHeavyLight", `${uNorm.car} / ${uNorm.bus} / ${uNorm.truck}`);
    setText("vaKpiTwoWheel", `Motorcycles: ${uNorm.motorcycle} • Bicycles: ${uNorm.bicycle}`);
    setText("vaKpiFps", a.average_fps != null ? `${fmt(a.average_fps, 2)} FPS` : "Not available");
    setText(
      "vaKpiDuration",
      `${a.video_duration_seconds != null ? fmt(a.video_duration_seconds, 1) + "s" : "—"} • ${a.frames_processed ?? "—"} frames`
    );

    if (a.peak_interval) {
      setText("vaKpiPeak", `${a.peak_interval.vehicle_count} veh @ ${a.peak_interval.time_seconds}s`);
    } else if (Array.isArray(a.frame_timeline) && a.frame_timeline.length) {
      const peakPt = a.frame_timeline.reduce((best, cur) => (cur.count > best.count ? cur : best), a.frame_timeline[0]);
      setText("vaKpiPeak", `${peakPt.count} veh @ ${peakPt.time_seconds}s`);
    } else {
      setText("vaKpiPeak", "Not available");
    }

    setText(
      "vaKpiFrag",
      ts.track_fragmentation != null
        ? `Fragmented: ${ts.track_fragmentation} • Lost: ${ts.lost_tracks ?? 0}`
        : "Not available (legacy run)"
    );

    const tbody = $("vaCategoryTableBody");
    if (tbody) {
      tbody.innerHTML = STANDARD_VEHICLE_CLASSES.map((cls) => {
        const uVal = uNorm[cls];
        const pct = uniqueSum > 0 ? ((uVal / uniqueSum) * 100).toFixed(1) : "0.0";
        const rVal = rNorm[cls];
        const label = cls.charAt(0).toUpperCase() + cls.slice(1);
        return `<tr><td><b>${label}</b></td><td>${uVal}</td><td>${pct}%</td><td>${rVal}</td></tr>`;
      }).join("");
    }

    const detail = $("vaTrackingDetailBox");
    if (detail) {
      const cs = a.confidence_stats || ts.confidence_stats;
      const confLine = cs
        ? `Min ${cs.min} • Mean ${cs.mean} • Median ${cs.median} • Max ${cs.max}`
        : (a.confidence_threshold != null ? `Threshold ≥ ${a.confidence_threshold}` : "Not available");
      detail.innerHTML = `
        <div class="subblock">
          <small>TRACKING CONTINUITY</small>
          <p>Engine: <b>${escapeHtml(trackerUsed)}</b> • Avg duration: <b>${ts.average_track_duration_sec ?? "Not available"}s</b> • Avg detections/track: <b>${ts.average_detections_per_track ?? "Not available"}</b></p>
        </div>
        <div class="subblock">
          <small>DETECTION CONFIDENCE SUMMARY</small>
          <p>${escapeHtml(confLine)}</p>
        </div>
        <div class="subblock">
          <small>CLASS CONSISTENCY &amp; EVALUATION STATUS</small>
          <p>${escapeHtml(ts.class_consistency_mode || "Per-frame assignment")} • ${escapeHtml(ts.mot_metrics_status || "MOT metrics not evaluated (no ground truth)")}</p>
        </div>
      `;
    }

    updateVehicleBarChart(uNorm);
    updateTrafficDensityChart(a.density_timeline, a.frame_timeline);
  }

  async function loadVideoHistoryList() {
    const sel = $("videoHistorySelect");
    if (!sel) return;
    const mode = getTabMode("video");
    const sample = getSampleBundle();
    if (mode === "sample" && sample?.videoResponse) {
      const sv = sample.videoResponse;
      sel.innerHTML = `<option value="sample">[Sample] — ${escapeHtml(sv.analysis?.video_name || "demo.mp4")} (${sv.analysis?.unique_vehicles ?? "—"} unique • Sample Mode)</option>`;
      return;
    }
    try {
      const data = await fetchJsonWithTimeout(apiUrl(ENDPOINTS.videoHistory), { cache: "no-store" }, 10000);
      videoHistoryItems = Array.isArray(data.items) ? data.items : [];
      if (!videoHistoryItems.length) {
        if (mode === "auto" && sample?.videoResponse) {
          const sv = sample.videoResponse;
          sel.innerHTML = `<option value="sample">[Sample Auto] — ${escapeHtml(sv.analysis?.video_name || "demo.mp4")}</option>`;
          return;
        }
        sel.innerHTML = '<option value="">No saved video analyses yet</option>';
        return;
      }
      sel.innerHTML = videoHistoryItems.map((item, idx) => {
        const latestTag = idx === 0 ? " [Latest]" : "";
        const uniq = item.unique_vehicles != null ? `${item.unique_vehicles} unique` : `${item.total_detections ?? "—"} dets`;
        const trk = item.tracker_used ? ` • ${item.tracker_used}` : "";
        return `<option value="${item.analysis_id}">#${item.analysis_id}${latestTag} — ${escapeHtml(item.video_name)} (${uniq}${trk})</option>`;
      }).join("");
      if (state.videoAnalysisId != null) {
        sel.value = String(state.videoAnalysisId);
      }
    } catch {
      if (mode === "auto" && sample?.videoResponse) {
        const sv = sample.videoResponse;
        sel.innerHTML = `<option value="sample">[Sample Auto] — ${escapeHtml(sv.analysis?.video_name || "demo.mp4")}</option>`;
      } else {
        sel.innerHTML = '<option value="">History unavailable (backend offline)</option>';
      }
    }
  }

  async function loadSelectedHistoryVideo() {
    const sel = $("videoHistorySelect");
    const chosenId = sel?.value;
    if (!chosenId) return;
    if (chosenId === "sample") {
      const sample = getSampleBundle();
      if (sample?.videoResponse) {
        renderVideo(sample.videoResponse);
        showMessage("Loaded sample video analysis dataset.", "videoMessage");
      }
      return;
    }
    try {
      const data = await fetchJsonWithTimeout(
        apiUrl(`${ENDPOINTS.videoHistory}/${encodeURIComponent(chosenId)}`),
        { cache: "no-store" },
        10000
      );
      state.video = data.analysis;
      state.videoCreatedAt = data.created_at || null;
      state.videoAnalysisId = data.analysis_id ?? null;
      persistState();
      renderVideo(data);
      showMessage(`Loaded historical analysis #${data.analysis_id} (${data.analysis?.video_name || "unknown"}).`, "videoMessage");

      const banner = $("vaComparisonBanner");
      const latestItem = videoHistoryItems[0];
      if (banner && latestItem && Number(latestItem.analysis_id) !== Number(data.analysis_id)) {
        const curUniq = data.analysis?.unique_vehicles ?? "—";
        const latUniq = latestItem.unique_vehicles ?? "—";
        banner.textContent = `Viewing historical session #${data.analysis_id} (${data.analysis?.video_name}: ${curUniq} unique vehicles) vs latest #${latestItem.analysis_id} (${latestItem.video_name}: ${latUniq} unique vehicles). Separate videos are never merged.`;
        banner.className = "banner info";
      } else if (banner) {
        banner.className = "banner hidden";
      }
    } catch (err) {
      showMessage(`Could not load analysis #${chosenId}: ${err.message}`, "videoMessage");
    }
  }

  function exportCurrentVideoJson() {
    if (!state.video) return;
    const blob = new Blob([JSON.stringify({
      analysis_id: state.videoAnalysisId,
      created_at: state.videoCreatedAt,
      analysis: state.video
    }, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `traffiq_video_analysis_${state.videoAnalysisId || "session"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  function renderClassCountList(classCounts, uniqueTotal) {
    const listEl = $("classCountList");
    const badge = $("uniqueCountBadge");
    if (!classCounts) {
      if (badge) badge.textContent = "Count: —";
      if (listEl) {
        listEl.replaceChildren();
        listEl.classList.add("hidden");
      }
      return;
    }

    const entries = Array.isArray(classCounts)
      ? classCounts.map((x) => [String(x.class || x.name || "Unknown"), Number(x.count) || 0])
      : Object.entries(classCounts).map(([k, v]) => [k, Number(v) || 0]);

    const nonEmpty = entries
      .filter(([, count]) => count > 0)
      .sort((a, b) => b[1] - a[1]);

    if (!nonEmpty.length) {
      if (badge) badge.textContent = "Count: 0";
      if (listEl) {
        listEl.replaceChildren();
        listEl.classList.add("hidden");
      }
      return;
    }

    const total = uniqueTotal != null
      ? Number(uniqueTotal)
      : nonEmpty.reduce((sum, [, c]) => sum + c, 0);
    if (badge) badge.textContent = `Count: ${fmt(total, 0)}`;

    if (listEl) {
      listEl.replaceChildren();
      nonEmpty.forEach(([name, count]) => {
        const row = document.createElement("div");
        row.className = "class-count-row";
        const label = document.createElement("span");
        const clean = String(name).trim();
        label.textContent = clean.charAt(0).toUpperCase() + clean.slice(1);
        const val = document.createElement("b");
        val.textContent = String(count);
        row.append(label, val);
        listEl.appendChild(row);
      });
      listEl.classList.remove("hidden");
    }
  }

  function updateVehicleClassChart(classCounts) {
    const emptyEl = $("vehicleChartEmpty");
    if (!classCounts || !window.Chart) {
      if (emptyEl) {
        emptyEl.textContent = "Vehicle class breakdown unavailable";
        emptyEl.classList.remove("hidden");
      }
      return;
    }

    const formatLabel = (raw) => {
      const s = String(raw || "Unknown").trim();
      return s ? s.charAt(0).toUpperCase() + s.slice(1) : "Unknown";
    };

    const entries = Array.isArray(classCounts)
      ? classCounts.map((x) => [formatLabel(x.class || x.name), Number(x.count) || 0])
      : Object.entries(classCounts).map(([k, v]) => [formatLabel(k), Number(v) || 0]);

    const nonEmpty = entries.filter(([, count]) => count > 0);
    if (!nonEmpty.length) {
      if (emptyEl) {
        emptyEl.textContent = "Vehicle class breakdown unavailable";
        emptyEl.classList.remove("hidden");
      }
      return;
    }

    emptyEl?.classList.add("hidden");
    const labels = nonEmpty.map((x) => x[0]);
    const counts = nonEmpty.map((x) => x[1]);

    if (vehicleChart) {
      vehicleChart.data.labels = labels;
      vehicleChart.data.datasets[0].data = counts;
      vehicleChart.update("none");
      return;
    }

    const totalForPct = counts.reduce((s, x) => s + x, 0);
    const canvas = $("vehicleChart");
    if (!canvas) return;
    vehicleChart = new Chart(canvas, {
      type: "pie",
      data: {
        labels,
        datasets: [
          {
            data: counts,
            backgroundColor: ["#3678f6", "#36c5e8", "#9b8cff", "#f3b44c", "#39d6a0", "#e879a9"]
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: {
          legend: {
            position: "bottom",
            labels: { color: "#9bb2ce", font: { size: 10 } }
          },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const v = Number(ctx.parsed) || 0;
                const pct = totalForPct > 0 ? ((v / totalForPct) * 100).toFixed(1) : "0.0";
                return `${ctx.label}: ${v} (${pct}%)`;
              }
            }
          }
        }
      }
    });
  }

  function renderVideo(responseOrAnalysis, createdAtOverride = null, analysisIdOverride = null) {
    const a =
      responseOrAnalysis && responseOrAnalysis.analysis
        ? responseOrAnalysis.analysis
        : responseOrAnalysis || null;
    const createdAt = responseOrAnalysis?.created_at || createdAtOverride || state.videoCreatedAt;
    const analysisId = responseOrAnalysis?.analysis_id ?? analysisIdOverride ?? state.videoAnalysisId;

    updateVehicleVolumeNote();

    if (!a) {
      setText("videoMeta", "Upload a road video and click Upload & Analyze Video to run YOLO.");
      setText("framesProcessed", "—");
      setText("totalDetectionsLabel", "Unique vehicles");
      setText("totalDetections", "—");
      setText("roadSegments", "—");
      const roadEl = $("roadResults");
      if (roadEl) {
        roadEl.innerHTML = '<div class="empty-state">No analysis run for the current video yet.</div>';
      }
      hideAnnotatedPlayer();
      updateVehicleTimelineChart(null);
      renderClassCountList(null, null);
      updateVehicleClassChart(null);
      renderAdvancedVideoAnalytics(null);
      setText("reportVideoStatus", "Not analyzed yet");
      renderOverview();
      return;
    }

    const roads = Array.isArray(a.roads) ? a.roads : [];
    const isSingleEstimate =
      a.road_segmentation_available === false || a.scene_mode === "single_road_estimate";
    const clipName = a.video_name || "processed video";
    const idStr = analysisId != null ? ` • #${analysisId}` : "";
    const savedStr = createdAt ? ` • ${formatTimestamp(createdAt)}` : "";
    const confStr =
      a.confidence_threshold != null ? ` • conf ≥ ${Number(a.confidence_threshold).toFixed(2)}` : "";
    const cycleInfo =
      a.cycle_seconds != null ? ` • Signal sim: ${a.cycle_seconds}s cycle / ${a.clearance_seconds ?? 0}s clearance` : "";
    setText("videoMeta", `${clipName} (${a.source || "processed_video"}${idStr})${savedStr}${confStr}${cycleInfo}`);

    setText("framesProcessed", a.frames_processed ?? "—");

    const uniqueTotal = a.unique_vehicles;
    const explicitTotal = a.total_detections ?? a.vehicle_count;
    if (uniqueTotal != null && Number.isFinite(Number(uniqueTotal))) {
      setText("totalDetectionsLabel", "Unique vehicles");
      setText("totalDetections", fmt(uniqueTotal, 0));
    } else if (explicitTotal != null && Number.isFinite(Number(explicitTotal))) {
      setText("totalDetectionsLabel", "Video detections");
      setText("totalDetections", fmt(explicitTotal, 0));
    } else if (roads.length) {
      const avgSum = roads.reduce((sum, r) => sum + (Number(r.average_count) || 0), 0);
      setText("totalDetectionsLabel", "Avg vehicles / frame");
      setText("totalDetections", fmt(avgSum, 2));
    } else {
      setText("totalDetectionsLabel", "Unique vehicles");
      setText("totalDetections", "—");
    }

    setText(
      "roadSegments",
      roads.length ? (isSingleEstimate ? `${roads.length} (estimate)` : String(roads.length)) : "—"
    );

    const roadResults = $("roadResults");
    if (roadResults) {
      roadResults.replaceChildren();
      if (!roads.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        empty.textContent = "No road density details were returned.";
        roadResults.appendChild(empty);
      } else {
        roads.forEach((road) => {
          const card = document.createElement("div");
          card.className = "road-card";

          const left = document.createElement("b");
          left.textContent = road.road || "Road segment";

          const right = document.createElement("b");
          right.textContent = road.density || "Density unavailable";

          const detail = document.createElement("span");
          const estimateNote = isSingleEstimate
            ? "Single-scene estimate (no multi-road segmentation) • "
            : "";
          detail.textContent = `${estimateNote}Average: ${road.average_count ?? "—"} vehicles/frame • Peak: ${road.max_count ?? "—"} • Estimated green: ${road.green_seconds ?? "—"} sec`;

          card.append(left, right, detail);
          roadResults.appendChild(card);
        });
      }
    }

    const annotatedPath =
      responseOrAnalysis?.annotated_video_url ||
      a.annotated_video_url ||
      (analysisId != null && a.annotated_video_ready ? `/api/vehicle-analysis/video/${analysisId}` : null);
    updateAnnotatedVideoPlayer(annotatedPath);
    updateVehicleTimelineChart(a.frame_timeline);

    const classCounts =
      a.vehicle_distribution || a.unique_class_counts || a.class_counts || a.vehicle_class_counts || a.counts_by_class || null;
    renderClassCountList(classCounts, uniqueTotal);
    updateVehicleClassChart(classCounts);
    renderAdvancedVideoAnalytics(a);
    setText("reportVideoStatus", `Loaded (${clipName})`);
    renderOverview();
  }

  async function loadLatestVideo() {
    const mode = getTabMode("video");
    const sample = getSampleBundle();
    if (mode === "sample" && sample?.videoResponse) {
      renderVideo(sample.videoResponse);
      loadVideoHistoryList();
      showMessage(
        "Sample Data Mode active — showing predefined YOLO + ByteTrack demonstration analysis.",
        "videoMessage"
      );
      return;
    }

    try {
      const data = await fetchJsonWithTimeout(apiUrl(ENDPOINTS.latestVideo), { cache: "no-store" }, 10000);
      if (getTabMode("video") === "sample") return;
      if (!data.available) {
        state.video = null;
        state.videoCreatedAt = null;
        state.videoAnalysisId = null;
        persistState();
        if (mode === "auto" && sample?.videoResponse) {
          renderVideo(sample.videoResponse);
          loadVideoHistoryList();
          showMessage(
            "No saved live video analysis in database yet. Auto mode is displaying sample YOLO analytics.",
            "videoMessage"
          );
          return;
        }
        renderVideo(null);
        showMessage(data.message || "No saved video analysis exists in the database yet.", "videoMessage");
        return;
      }
      state.video = data.analysis;
      state.videoCreatedAt = data.created_at || null;
      state.videoAnalysisId = data.analysis_id ?? null;
      persistState();
      renderVideo(data);
      loadVideoHistoryList();
      const idStr = state.videoAnalysisId != null ? ` #${state.videoAnalysisId}` : "";
      showMessage(
        `Loaded saved analysis${idStr} (${data.analysis?.video_name || "unknown"}).`,
        "videoMessage"
      );
    } catch (err) {
      if (getTabMode("video") === "sample") return;
      if (mode === "auto" && !state.video && sample?.videoResponse) {
        renderVideo(sample.videoResponse);
        loadVideoHistoryList();
        showMessage(
          `Could not reach backend (${err.message}). Auto mode is displaying sample YOLO analytics.`,
          "videoMessage"
        );
        return;
      }
      if (mode === "live" && !state.video) {
        renderVideo(null);
      }
      if (!state.video) {
        setText("reportVideoStatus", `Unavailable (${err.message})`);
      }
      showMessage(`Could not load saved video analysis: ${err.message}`, "videoMessage");
    }
  }

  function renderOverview() {
    const mode = getTabMode("overview");
    const sample = getSampleBundle();
    const useSampleAll = mode === "sample" && Boolean(sample);
    const allowFallback = mode === "auto" && Boolean(sample);

    const loc = useSampleAll ? sample.location : (state.location || (allowFallback ? sample.location : null));
    const t = useSampleAll ? sample.traffic : (state.traffic || (allowFallback ? sample.traffic : null));
    const hist = useSampleAll
      ? (sample.history || [])
      : (state.history.length ? state.history : (allowFallback ? (sample.history || []) : []));
    const fc = useSampleAll ? sample.forecast : (state.forecast || (allowFallback ? sample.forecast : null));
    const v = useSampleAll
      ? (sample.videoResponse?.analysis || null)
      : (state.video || (allowFallback ? (sample.videoResponse?.analysis || null) : null));
    const roads = Array.isArray(v?.roads) ? v.roads : [];

    if (loc && overviewMap) {
      if (overviewMarker) {
        overviewMarker.setLatLng([loc.lat, loc.lon]);
      } else {
        overviewMarker = L.marker([loc.lat, loc.lon]).addTo(overviewMap);
      }
      overviewMarker.bindPopup(escapeHtml(loc.name || "Selected location"));
      overviewMap.setView([loc.lat, loc.lon], 13, { animate: false });
    }

    setText("overviewPlace", loc?.name || "No location selected");
    setText(
      "overviewCoords",
      loc ? `${Number(loc.lat).toFixed(5)}, ${Number(loc.lon).toFixed(5)}` : "Coordinates will appear here."
    );

    if (t && t.current_speed != null) {
      const ratio =
        t.speed_ratio != null
          ? Number(t.speed_ratio)
          : Number(t.free_flow_speed) > 0
            ? Number(t.current_speed) / Number(t.free_flow_speed)
            : NaN;
      setText("overviewSpeed", `${fmt(t.current_speed, 0)} km/h`);
      setText("overviewFreeFlow", `Free-flow: ${t.free_flow_speed != null ? fmt(t.free_flow_speed, 0) + " km/h" : "—"}`);
      setText("overviewCongestion", t.congestion || deriveCongestion(ratio));
      setText("overviewRatio", Number.isFinite(ratio) ? `Speed ratio: ${fmt(ratio * 100, 0)}%` : "Speed ratio: —");
    } else {
      setText("overviewSpeed", "—");
      setText("overviewFreeFlow", "Free-flow: —");
      setText("overviewCongestion", "—");
      setText("overviewRatio", "Speed ratio: —");
    }

    const uniqueTotal = v?.unique_vehicles;
    const explicitTotal = v?.total_detections ?? v?.vehicle_count;
    if (uniqueTotal != null && Number.isFinite(Number(uniqueTotal))) {
      setText("overviewVehiclesLabel", "Unique vehicles");
      setText("overviewVehicles", fmt(uniqueTotal, 0));
    } else if (explicitTotal != null && Number.isFinite(Number(explicitTotal))) {
      setText("overviewVehiclesLabel", "Video detections");
      setText("overviewVehicles", fmt(explicitTotal, 0));
    } else if (roads.length) {
      const avgSum = roads.reduce((sum, r) => sum + (Number(r.average_count) || 0), 0);
      setText("overviewVehiclesLabel", "Avg vehicles / frame");
      setText("overviewVehicles", fmt(avgSum, 2));
    } else {
      setText("overviewVehiclesLabel", "Unique vehicles");
      setText("overviewVehicles", "—");
    }
    const isSingleEstimate =
      v?.road_segmentation_available === false || v?.scene_mode === "single_road_estimate";
    setText(
      "overviewRoadCount",
      roads.length
        ? isSingleEstimate
          ? `Road segments: ${roads.length} (single-scene estimate)`
          : `Road segments: ${roads.length}`
        : "Road segments: —"
    );
    setText("overviewFrames", v?.frames_processed != null ? String(v.frames_processed) : "—");
    setText("overviewVideoName", v?.video_name ? `Clip: ${v.video_name}` : "Clip: —");

    const trafficSummary =
      t && t.current_speed != null
        ? `${loc?.name || "Selected point"} reports ${fmt(t.current_speed, 0)} km/h current speed vs ${fmt(t.free_flow_speed, 0)} km/h free-flow speed (${t.congestion || "unclassified"} congestion, source: ${t.source || "TomTom"}).`
        : loc
          ? `Location "${loc.name}" is selected, but live traffic speed data has not been loaded yet.`
          : "Select a location on Tab 1 and load traffic data to populate this overview.";

    setText("finalSummary", trafficSummary);

    if (hist.length) {
      const speeds = hist.map((r) => Number(r.current_speed)).filter(Number.isFinite);
      const minSpd = speeds.length ? Math.min(...speeds) : NaN;
      const maxSpd = speeds.length ? Math.max(...speeds) : NaN;
      const forecastText =
        fc?.status === "success" && Array.isArray(fc.forecast) && fc.forecast.length
          ? ` Forecast: ${fc.forecast.map((f) => `${f.minutes_ahead}m → ${fmt(f.predicted_speed, 1)} km/h (${f.predicted_congestion})`).join(", ")}.`
          : "";
      setText(
        "overviewHistorySummary",
        `${hist.length} historical reading(s) (${useSampleAll ? "sample dataset" : "saved for this location"}, range: ${fmt(minSpd, 0)}–${fmt(maxSpd, 0)} km/h).${forecastText}`
      );
    } else {
      setText("overviewHistorySummary", "No historical speed readings saved for this location yet.");
    }

    if (v && v.frames_processed != null) {
      const roadSummary = roads
        .map((r) => `${r.road}: avg ${r.average_count}, max ${r.max_count} (${r.density}, ${r.green_seconds}s sim green)`)
        .join(" | ");
      setText(
        "overviewVideoSummary",
        `Processed clip "${v.video_name || "unknown"}" (${v.frames_processed} frames). ${roadSummary || "No road segments reported."}`
      );
    } else {
      setText("overviewVideoSummary", "No saved YOLO video analysis is currently available.");
    }

    const hasClassCounts = Boolean(v && (v.unique_class_counts || v.class_counts || v.vehicle_class_counts || v.counts_by_class));
    const hasVolume = Boolean(t && t.vehicle_volume != null);
    setText(
      "reportVolumeStatus",
      hasClassCounts || hasVolume
        ? "Available from backend response"
        : "Unavailable (TomTom & current pipeline omit class breakdown / live counts)"
    );
  }

  function exportSummaryReport() {
    const report = {
      project: "NEXUS AI Traffic Intelligence",
      generated_at: new Date().toISOString(),
      location: state.location,
      traffic: state.traffic,
      history_count: state.history.length,
      history: state.history,
      forecast: state.forecast,
      video_analysis: state.video,
      video_analysis_created_at: state.videoCreatedAt,
      data_availability: {
        traffic_api: Boolean(state.traffic),
        history_readings: state.history.length,
        forecast_status: state.forecast?.status || "unavailable",
        saved_yolo_analysis: Boolean(state.video),
        direct_browser_video_upload: Boolean(state.backend.uploadRoute)
      }
    };

    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "nexus_traffic_report.json";
    a.click();
    URL.revokeObjectURL(url);
  }

  function bindEvents() {
    bindNavigation();

    $("searchButton")?.addEventListener("click", searchPlaces);
    $("placeSearch")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") searchPlaces();
    });
    $("currentLocationButton")?.addEventListener("click", handleCurrentLocation);
    $("locationContinue")?.addEventListener("click", () => {
      if (!state.location) return;
      switchTab("traffic");
      loadTraffic();
    });
    $("refreshTraffic")?.addEventListener("click", () => loadTraffic());

    const fileInput = $("videoFile");
    fileInput?.addEventListener("change", () => selectVideo(fileInput.files[0]));
    const dropzone = $("dropzone");
    dropzone?.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.style.borderColor = "#4d91ff";
    });
    dropzone?.addEventListener("dragleave", () => {
      dropzone.style.borderColor = "";
    });
    dropzone?.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.style.borderColor = "";
      selectVideo(e.dataTransfer.files[0]);
    });
    $("removeVideo")?.addEventListener("click", clearSelectedVideo);
    $("analyzeVideoButton")?.addEventListener("click", handleAnalyzeVideoClick);
    $("refreshVideo")?.addEventListener("click", loadLatestVideo);
    $("loadSelectedHistoryBtn")?.addEventListener("click", loadSelectedHistoryVideo);
    $("refreshVideoHistoryBtn")?.addEventListener("click", loadVideoHistoryList);
    $("exportVideoJsonBtn")?.addEventListener("click", exportCurrentVideoJson);
    $("toggleSourceVideo")?.addEventListener("click", () => {
      const ann = $("annotatedVideo");
      const raw = $("videoPreview");
      const btn = $("toggleSourceVideo");
      if (!ann || !raw || !state.videoPreviewUrl) return;
      showingOriginalPreview = !showingOriginalPreview;
      if (showingOriginalPreview) {
        ann.pause();
        ann.classList.add("hidden");
        raw.classList.remove("hidden");
        if (btn) btn.textContent = "View YOLO feed";
      } else {
        raw.pause();
        raw.classList.add("hidden");
        ann.classList.remove("hidden");
        if (btn) btn.textContent = "View original";
      }
    });
    $("stepBackVideo")?.addEventListener("click", () => {
      const v = showingOriginalPreview ? $("videoPreview") : $("annotatedVideo");
      if (v) {
        v.pause();
        v.currentTime = Math.max(0, (v.currentTime || 0) - 0.5);
      }
    });
    $("stepForwardVideo")?.addEventListener("click", () => {
      const v = showingOriginalPreview ? $("videoPreview") : $("annotatedVideo");
      if (v) {
        v.pause();
        v.currentTime = Math.min(v.duration || 9999, (v.currentTime || 0) + 0.5);
      }
    });
    $("playPauseAnnotated")?.addEventListener("click", () => {
      const v = showingOriginalPreview ? $("videoPreview") : $("annotatedVideo");
      if (!v) return;
      if (v.paused) v.play().catch(() => { });
      else v.pause();
    });
    $("exportReport")?.addEventListener("click", exportSummaryReport);

    window.addEventListener("nexus:datamodechange", (e) => {
      const { tabId, mode } = e.detail || {};
      const sample = getSampleBundle();
      if (tabId === "location") {
        if (mode === "sample" && sample?.location) {
          syncLocationUI(sample.location);
          const ps = $("placeSearch");
          if (ps) ps.value = sample.location.name || "";
          showBanner("locationMessage", "Sample Data Mode active — showing default Vijayawada junction coordinates.", "info");
        } else {
          const targetLoc = state.location || (mode === "auto" ? sample?.location : null);
          syncLocationUI(targetLoc);
          const ps = $("placeSearch");
          if (ps) ps.value = targetLoc?.name || "";
          showBanner("locationMessage", "");
        }
      } else if (tabId === "traffic") {
        loadTraffic();
      } else if (tabId === "video") {
        if (mode === "sample") {
          loadLatestVideo();
        } else if (mode === "live") {
          loadLatestVideo();
          loadVideoHistoryList();
        } else {
          if (state.video) {
            renderVideo(state.video, state.videoCreatedAt, state.videoAnalysisId);
            loadVideoHistoryList();
          } else {
            loadLatestVideo();
          }
        }
      } else if (tabId === "overview") {
        renderOverview();
      }
    });
  }

  function init() {
    getDataModeApi()?.mountSelectors();
    initMaps();
    bindEvents();

    const sample = getSampleBundle();
    const locMode = getTabMode("location");
    const trafficMode = getTabMode("traffic");
    const videoMode = getTabMode("video");

    if (locMode === "sample" && sample?.location) {
      $("placeSearch").value = sample.location.name || "";
      syncLocationUI(sample.location);
      showBanner("locationMessage", "Sample Data Mode active — showing default Vijayawada junction coordinates.", "info");
    }

    if (state.location && insideAP(Number(state.location.lat), Number(state.location.lon))) {
      if (locMode !== "sample") {
        $("placeSearch").value = state.location.name || "";
        syncLocationUI(state.location);
      }
      if (trafficMode === "sample") {
        loadTraffic();
      } else {
        if (state.traffic) renderTrafficData(state.traffic);
        if (state.history.length) renderHistoryData(state.history);
        if (state.forecast) renderForecastData(state.forecast);
      }

      switchTab(state.activeTab);
      if (trafficMode !== "sample" && state.activeTab === "traffic") {
        loadTraffic();
      }
      if (videoMode === "sample" || !state.video) {
        loadLatestVideo();
      } else {
        renderVideo(state.video, state.videoCreatedAt, state.videoAnalysisId);
      }
    } else {
      state.location = {
        lat: 16.497,
        lon: 80.654,
        name: "Benz Circle, Vijayawada, Andhra Pradesh"
      };
      state.activeTab = "location";
      persistState();
      if (locMode !== "sample") {
        $("placeSearch").value = state.location.name;
        syncLocationUI(state.location);
      }
      switchTab("location");
      loadTraffic();
      if (videoMode !== "sample" && state.video) {
        renderVideo(state.video, state.videoCreatedAt, state.videoAnalysisId);
      } else {
        loadLatestVideo();
      }
    }

    renderOverview();
    checkBackend();
    loadVideoHistoryList();
  }

  init();
})();
