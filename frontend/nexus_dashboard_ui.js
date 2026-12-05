
/* NEXUS AI - Four Tab Traffic Intelligence Workflow */
(() => {
  "use strict";

  const main = document.querySelector("main");

  if (!main || document.getElementById("nexusWorkflowTabs")) return;

  const header = main.querySelector("header");
  const grid = main.querySelector(".grid");
  const metrics = main.querySelector(".metrics");
  const features = main.querySelector(".feature-grid");

  if (!header || !grid) {
    console.error("NEXUS AI: Could not find main dashboard elements.");
    return;
  }

  /* ---------- Dark workflow styling ---------- */

  const style = document.createElement("style");

  style.textContent = `
    .nx-workflow-tabs {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin: 20px 0;
      padding: 12px;
      background: #0d1b2d;
      border: 1px solid #20364f;
      border-radius: 16px;
    }

    .nx-workflow-tabs button {
      padding: 11px 18px;
      border: 1px solid #20364f;
      border-radius: 12px;
      background: #102239;
      color: #a9bfd9;
      cursor: pointer;
      font-weight: 600;
    }

    .nx-workflow-tabs button.active {
      background: #2864e8;
      color: #ffffff;
      border-color: #3978ff;
    }

    .nx-workflow-page {
      display: none;
    }

    .nx-workflow-page.active {
      display: block;
    }

    .nx-workflow-heading {
      margin: 18px 0;
      padding: 20px;
      background: #0d1b2d;
      color: #eaf2ff;
      border: 1px solid #20364f;
      border-radius: 16px;
    }

    .nx-workflow-heading h2 {
      margin: 0 0 8px;
      color: #eaf2ff;
    }

    .nx-workflow-heading p {
      margin: 0;
      color: #9bb2ce;
    }

    .nx-overview-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
    }

    .nx-overview-card {
      margin: 12px 0;
      padding: 18px;
      background: #0d1b2d;
      color: #eaf2ff;
      border: 1px solid #20364f;
      border-radius: 14px;
    }

    .nx-overview-card h3 {
      margin-top: 0;
      color: #eaf2ff;
    }

    .nx-overview-label {
      color: #9bb2ce;
      font-size: 13px;
    }

    .nx-overview-value {
      margin-top: 8px;
      font-size: 24px;
      font-weight: 700;
      overflow-wrap: anywhere;
    }

    .nx-overview-note {
      color: #9bb2ce;
      font-size: 13px;
    }

    @media (max-width: 700px) {
      .nx-overview-grid {
        grid-template-columns: 1fr;
      }

      .nx-workflow-tabs button {
        flex: 1;
      }
    }
  `;

  document.head.appendChild(style);

  /* ---------- Create navigation ---------- */

  const tabs = document.createElement("nav");
  tabs.id = "nexusWorkflowTabs";
  tabs.className = "nx-workflow-tabs";

  tabs.innerHTML = `
    <button type="button" data-tab="location" class="active">
      1 Location
    </button>

    <button type="button" data-tab="traffic">
      2 Traffic Results
    </button>

    <button type="button" data-tab="video">
      3 Video Analysis
    </button>

    <button type="button" data-tab="overview">
      4 Location Overview
    </button>
  `;

  header.insertAdjacentElement("afterend", tabs);

  /* ---------- Create the four pages ---------- */

  const locationPage = document.createElement("section");
  locationPage.id = "nxPageLocation";
  locationPage.className = "nx-workflow-page active";

  locationPage.innerHTML = `
    <div class="nx-workflow-heading">
      <h2>Tab 1 — Select Location</h2>
      <p>
        Use your current location or search for a road or junction
        on the Andhra Pradesh map.
      </p>
    </div>

    <div id="nxLocationContent"></div>
  `;

  const trafficPage = document.createElement("section");
  trafficPage.id = "nxPageTraffic";
  trafficPage.className = "nx-workflow-page";

  trafficPage.innerHTML = `
    <div class="nx-workflow-heading">
      <h2>Tab 2 — Traffic Results</h2>
      <p>
        Current speed, free-flow speed, congestion and available
        traffic history.
      </p>
    </div>

    <div id="nxTrafficContent"></div>
  `;

  const videoPage = document.createElement("section");
  videoPage.id = "nxPageVideo";
  videoPage.className = "nx-workflow-page";

  videoPage.innerHTML = `
    <div class="nx-workflow-heading">
      <h2>Tab 3 — Upload & Analyze Video</h2>
      <p>
        Analyze an uploaded road video using your trained YOLO model.
      </p>
    </div>

    <div id="nxVideoContent"></div>
  `;

  const overviewPage = document.createElement("section");
  overviewPage.id = "nxPageOverview";
  overviewPage.className = "nx-workflow-page";

  overviewPage.innerHTML = `
    <div class="nx-workflow-heading">
      <h2>Tab 4 — Location Overview</h2>
      <p>
        Final summary of the selected location, traffic data
        and available video analysis.
      </p>
    </div>

    <div class="nx-overview-grid">
      <div class="nx-overview-card">
        <div class="nx-overview-label">Selected location</div>
        <div class="nx-overview-value" id="nxOverviewLocation">
          Not selected
        </div>
        <p class="nx-overview-note" id="nxOverviewCoordinates">
          Choose a location first.
        </p>
      </div>

      <div class="nx-overview-card">
        <div class="nx-overview-label">Current speed</div>
        <div class="nx-overview-value" id="nxOverviewSpeed">
          —
        </div>
      </div>

      <div class="nx-overview-card">
        <div class="nx-overview-label">Congestion</div>
        <div class="nx-overview-value" id="nxOverviewCongestion">
          —
        </div>
      </div>

      <div class="nx-overview-card">
        <div class="nx-overview-label">Video analysis</div>
        <div class="nx-overview-value" id="nxOverviewVideo">
          Not available
        </div>
      </div>
    </div>

    <div class="nx-overview-card">
      <h3>Traffic Summary</h3>
      <p id="nxOverviewSummary">
        Select a location and check traffic to create your summary.
      </p>
    </div>

    <div id="nxOverviewMap"></div>
  `;

  const pages = [
    locationPage,
    trafficPage,
    videoPage,
    overviewPage
  ];

  pages.forEach(page => {
    tabs.insertAdjacentElement("afterend", page);
  });

  /* ---------- Move existing dashboard components ---------- */

  const locationContent =
    locationPage.querySelector("#nxLocationContent");

  const trafficContent =
    trafficPage.querySelector("#nxTrafficContent");

  const videoContent =
    videoPage.querySelector("#nxVideoContent");

  // Existing search and map stay intact.
  locationContent.appendChild(grid);

  // Existing traffic metrics and feature cards.
  if (metrics) {
    trafficContent.appendChild(metrics);
  }

  if (features) {
    trafficContent.appendChild(features);
  }

  // Move the video panel if it already exists.
  const existingVideoPanel =
    document.getElementById("nexusVideoPanel");

  if (existingVideoPanel) {
    videoContent.appendChild(existingVideoPanel);
  }

  /* ---------- Switch tabs ---------- */

  function switchTab(tabName) {
    tabs.querySelectorAll("button[data-tab]").forEach(button => {
      const selected = button.dataset.tab === tabName;

      button.classList.toggle("active", selected);
      button.setAttribute("aria-pressed", String(selected));
    });

    const pageIds = {
      location: "nxPageLocation",
      traffic: "nxPageTraffic",
      video: "nxPageVideo",
      overview: "nxPageOverview"
    };

    pages.forEach(page => {
      page.classList.toggle(
        "active",
        page.id === pageIds[tabName]
      );
    });

    if (tabName === "traffic") {
      setTimeout(() => {
        window.dispatchEvent(new Event("resize"));
      }, 150);
    }

    if (tabName === "overview") {
      updateOverview();
    }
  }

  tabs.addEventListener("click", event => {
    const button = event.target.closest("button[data-tab]");

    if (button) {
      switchTab(button.dataset.tab);
    }
  });

  /* ---------- Read existing dashboard values ---------- */

  function getText(id, fallback = "—") {
    const element = document.getElementById(id);

    if (!element) return fallback;

    return element.textContent.trim() || fallback;
  }

  function updateOverview() {
    const location = getText(
      "selectedPlace",
      "Location not selected"
    );

    const coordinates = getText(
      "coordinates",
      "Coordinates unavailable"
    );

    const speed = getText("speedValue");
    const congestion = getText("congestionValue");

    document.getElementById(
      "nxOverviewLocation"
    ).textContent = location;

    document.getElementById(
      "nxOverviewCoordinates"
    ).textContent = coordinates;

    document.getElementById(
      "nxOverviewSpeed"
    ).textContent =
      speed === "—" ? "—" : `${speed} km/h`;

    document.getElementById(
      "nxOverviewCongestion"
    ).textContent = congestion;

    const videoStatus =
      document.getElementById("nexusVideoStatus");

    document.getElementById(
      "nxOverviewVideo"
    ).textContent = videoStatus
      ? videoStatus.textContent.trim()
      : "No video analysis loaded";

    document.getElementById(
      "nxOverviewSummary"
    ).textContent =
      `At ${location}, current speed is ${speed} km/h ` +
      `and congestion is ${congestion}. ` +
      `Video details are shown when saved analysis is available.`;
  }

  /* ---------- Auto-open traffic after selecting a place ---------- */

  const searchResults =
    document.getElementById("searchResults");

  if (searchResults) {
    searchResults.addEventListener("click", event => {
      const selected = event.target.closest(
        "button, [role='option'], .result"
      );

      if (selected) {
        setTimeout(() => {
          switchTab("traffic");
        }, 500);
      }
    });
  }

  /* ---------- Keep overview updated ---------- */

  const fieldObserver = new MutationObserver(updateOverview);

  [
    "selectedPlace",
    "coordinates",
    "speedValue",
    "congestionValue",
    "nexusVideoStatus"
  ].forEach(id => {
    const element = document.getElementById(id);

    if (element) {
      fieldObserver.observe(element, {
        childList: true,
        subtree: true,
        characterData: true
      });
    }
  });

  /* ---------- Initial tab ---------- */

  switchTab("location");

  console.log("NEXUS AI: Four-tab workflow loaded.");
})();
