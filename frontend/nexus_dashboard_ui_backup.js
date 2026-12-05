
/* NEXUS AI - Four Tab Traffic Intelligence Workflow */
(() => {
  const main = document.querySelector("main");
  if (!main || document.getElementById("nexusWorkflowTabs")) return;

  const header = main.querySelector("header");
  const metrics = main.querySelector(".metrics");
  const grid = main.querySelector(".grid");
  const features = main.querySelector(".feature-grid");
  const videoPanel = document.getElementById("nexusVideoPanel");

  if (!header || !grid) {
    console.error("NEXUS AI: Required dashboard sections not found.");
    return;
  }

  const style = document.createElement("style");
  style.textContent = `
    .nx-workflow-tabs {
      display:flex; flex-wrap:wrap; gap:10px;
      margin:20px 0; padding:12px;
      background:#0d1b2d; border:1px solid #20364f;
      border-radius:16px;
    }
    .nx-workflow-tabs button {
      padding:11px 18px; border:1px solid #20364f;
      border-radius:12px; background:#102239;
      color:#a9bfd9; cursor:pointer; font-weight:600;
    }
    .nx-workflow-tabs button.active {
      background:#2864e8; color:white; border-color:#3978ff;
    }
    .nx-workflow-page {
      display:none;
    }
    .nx-workflow-page.active {
      display:block;
    }
    .nx-workflow-heading {
      margin:18px 0; padding:20px;
      background:#0d1b2d; color:#eaf2ff;
      border:1px solid #20364f; border-radius:16px;
    }
    .nx-workflow-heading h2 { margin:0 0 8px; }
    .nx-workflow-heading p { color:#9bb2ce; margin:0; }
    .nx-overview-card {
      padding:18px; margin:12px 0;
      background:#0d1b2d; color:#eaf2ff;
      border:1px solid #20364f; border-radius:14px;
    }
    .nx-overview-card h3 { margin-top:0; }
    .nx-overview-grid {
      display:grid; grid-template-columns:repeat(2,minmax(0,1fr));
      gap:12px;
    }
    .nx-overview-value { font-size:24px; font-weight:700; }
    .nx-overview-label { color:#9bb2ce; font-size:13px; }
    .nx-overview-note { color:#9bb2ce; font-size:13px; }
    @media(max-width:700px) {
      .nx-overview-grid { grid-template-columns:1fr; }
      .nx-workflow-tabs button { flex:1; }
    }
  `;
  document.head.appendChild(style);

  const tabs = document.createElement("nav");
  tabs.id = "nexusWorkflowTabs";
  tabs.className = "nx-workflow-tabs";
  tabs.innerHTML = `
    <button data-tab="location" class="active">1 Location</button>
    <button data-tab="traffic">2 Traffic Results</button>
    <button data-tab="video">3 Video Analysis</button>
    <button data-tab="overview">4 Location Overview</button>
  `;

  header.insertAdjacentElement("afterend", tabs);

  const locationPage = document.createElement("section");
  locationPage.id = "nxLocationPage";
  locationPage.className = "nx-workflow-page active";
  locationPage.innerHTML = `
    <div class="nx-workflow-heading">
      <h2>Tab 1 — Select Location</h2>
      <p>Choose your current location or search for a road or junction in Andhra Pradesh.</p>
    </div>
    <div id="nxLocationContent"></div>
  `;

  const trafficPage = document.createElement("section");
  trafficPage.id = "nxTrafficPage";
  trafficPage.className = "nx-workflow-page";
  trafficPage.innerHTML = `
    <div class="nx-workflow-heading">
      <h2>Tab 2 — Traffic Results</h2>
      <p>Traffic speed, free-flow speed, congestion and available traffic history.</p>
    </div>
    <div id="nxTrafficContent"></div>
  `;

  const videoPage = document.createElement("section");
  videoPage.id = "nxVideoPage";
  videoPage.className = "nx-workflow-page";
  videoPage.innerHTML = `
    <div class="nx-workflow-heading">
      <h2>Tab 3 — Upload & Analyze Video</h2>
      <p>Run vehicle detection and counting on your road video using your trained YOLO model.</p>
    </div>
    <div id="nxVideoContent"></div>
  `;

  const overviewPage = document.createElement("section");
  overviewPage.id = "nxOverviewPage";
  overviewPage.className = "nx-workflow-page";
  overviewPage.innerHTML = `
    <div class="nx-workflow-heading">
      <h2>Tab 4 — Location Overview</h2>
      <p>Summary of the selected location, traffic API results and available video analysis.</p>
    </div>
    <div class="nx-overview-grid">
      <div class="nx-overview-card">
        <div class="nx-overview-label">Selected location</div>
        <div class="nx-overview-value" id="nxOverviewLocation">Not selected</div>
        <p class="nx-overview-note" id="nxOverviewCoordinates">Choose a location first.</p>
      </div>
      <div class="nx-overview-card">
        <div class="nx-overview-label">Current speed</div>
        <div class="nx-overview-value" id="nxOverviewSpeed">—</div>
      </div>
      <div class="nx-overview-card">
        <div class="nx-overview-label">Congestion</div>
        <div class="nx-overview-value" id="nxOverviewCongestion">—</div>
      </div>
      <div class="nx-overview-card">
        <div class="nx-overview-label">Video analysis</div>
        <div class="nx-overview-value" id="nxOverviewVideo">Not available</div>
      </div>
    </div>
    <div class="nx-overview-card">
      <h3>Traffic Summary</h3>
      <p id="nxOverviewSummary">Select a location and check traffic to create your summary.</p>
    </div>
    <div id="nxOverviewMap"></div>
  `;

  const pages = [locationPage, trafficPage, videoPage, overviewPage];
  pages.forEach(page => tabs.insertAdjacentElement("afterend", page));

  // Keep existing dashboard components and move them into the workflow.
  const locationContent = locationPage.querySelector("#nxLocationContent");
  const trafficContent = trafficPage.querySelector("#nxTrafficContent");
  const videoContent = videoPage.querySelector("#nxVideoContent");

  locationContent.appendChild(grid);

  if (metrics) trafficContent.appendChild(metrics);

  if (features) trafficContent.appendChild(features);

  if (videoPanel) videoContent.appendChild(videoPanel);

  // The existing dashboard may create its video panel after this script runs.
  const observer = new MutationObserver(() => {
    const panel = document.getElementById("nexusVideoPanel");
    if (panel && !videoContent.contains(panel)) {
      videoContent.appendChild(panel);
    }
  });
  observer.observe(main, { childList: true, subtree: true });

  function switchTab(tabName) {
    tabs.querySelectorAll("button").forEach(button => {
      const active = button.dataset.tab === tabName;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });

    pages.forEach(page => {
      page.classList.toggle(
        "active",
        page.id === `nx${tabName.charAt(0).toUpperCase()}${tabName.slice(1)}Page`
      );
    });

    if (tabName === "traffic") {
      setTimeout(() => window.dispatchEvent(new Event("resize")), 100);
    }

    if (tabName === "overview") updateOverview();
  }

  tabs.addEventListener("click", event => {
    const button = event.target.closest("button[data-tab]");
    if (button) switchTab(button.dataset.tab);
  });

  function textOf(id, fallback = "—") {
    const element = document.getElementById(id);
    return element ? element.textContent.trim() || fallback : fallback;
  }

  function updateOverview() {
    const name = textOf("selectedPlace", "Location not selected");
    const coords = textOf("coordinates", "Coordinates unavailable");
    const speed = textOf("speedValue", "—");
    const congestion = textOf("congestionValue", "—");

    document.getElementById("nxOverviewLocation").textContent = name;
    document.getElementById("nxOverviewCoordinates").textContent = coords;
    document.getElementById("nxOverviewSpeed").textContent =
      speed === "—" ? "—" : `${speed} km/h`;
    document.getElementById("nxOverviewCongestion").textContent = congestion;

    const videoStatus = document.getElementById("nexusVideoStatus");
    document.getElementById("nxOverviewVideo").textContent =
      videoStatus ? videoStatus.textContent.trim() : "No video analysis loaded";

    document.getElementById("nxOverviewSummary").textContent =
      `At ${name}, current speed is ${speed} km/h and congestion is ${congestion}. ` +
      `Video analysis details are shown only when a saved analysis is available.`;
  }

  // Switch to traffic results after the existing app selects a search result.
  const searchResults = document.getElementById("searchResults");
  if (searchResults) {
    searchResults.addEventListener("click", event => {
      if (event.target.closest("button,[role='option'],.result")) {
        setTimeout(() => switchTab("traffic"), 400);
      }
    });
  }

  // Update the overview when existing traffic fields change.
  const fieldObserver = new MutationObserver(updateOverview);
  ["selectedPlace", "coordinates", "speedValue", "congestionValue"].forEach(id => {
    const element = document.getElementById(id);
    if (element) {
      fieldObserver.observe(element, {
        childList: true,
        subtree: true,
        characterData: true
      });
    }
  });

  switchTab("location");
})();
