
/* NEXUS AI video analysis panel */
(() => {
  const API = "http://127.0.0.1:8000";

  if (document.getElementById("nexusVideoPanel")) return;

  const style = document.createElement("style");
  style.textContent = `
    #nexusVideoPanel {
      margin: 18px 0;
      padding: 18px;
      border: 1px solid #d8e1ee;
      border-radius: 16px;
      background: #ffffff;
      color: #142033;
    }
    #nexusVideoPanel h3 {
      margin: 0 0 8px;
      font-size: 20px;
      color: #142033;
    }
    #nexusVideoPanel p {
      color: #52647a;
      font-size: 13px;
    }
    #nexusVideoPanel .nexus-roads {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 10px;
    }
    #nexusVideoPanel .nexus-road {
      padding: 13px;
      border: 1px solid #d8e1ee;
      border-radius: 12px;
      color: #142033;
    }
    #nexusVideoPanel .nexus-road strong {
      display: block;
      font-size: 20px;
      margin: 6px 0;
    }
    #nexusVideoPanel button {
      margin-top: 12px;
      padding: 9px 14px;
      border-radius: 9px;
      border: 0;
      cursor: pointer;
      background: #214de0;
      color: white;
    }
  `;
  document.head.appendChild(style);

  const panel = document.createElement("section");
  panel.id = "nexusVideoPanel";
  panel.innerHTML = `
    <h3>Video-Based Traffic Analysis</h3>
    <p>Latest sample-video analysis. Signal timings are simulated, not live signal control.</p>
    <div id="nexusVideoStatus">Loading latest analysis...</div>
    <div id="nexusVideoRoads" class="nexus-roads"></div>
    <button type="button" id="nexusVideoRefresh">Refresh Analysis</button>
  `;

  const target = document.querySelector("main")
    || document.querySelector(".main-content")
    || document.body;

  target.appendChild(panel);

  const status = document.getElementById("nexusVideoStatus");
  const roads = document.getElementById("nexusVideoRoads");

  async function loadAnalysis() {
    status.textContent = "Loading latest analysis...";
    roads.replaceChildren();

    try {
      const response = await fetch(
        `${API}/api/vehicle-analysis/latest?t=${Date.now()}`,
        { cache: "no-store" }
      );

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || `HTTP ${response.status}`);
      }

      if (!data.available) {
        status.textContent =
          data.message || "No video analysis uploaded yet.";
        return;
      }

      const analysis = data.analysis;
      status.textContent =
        `Video: ${analysis.video_name} | Frames: ${analysis.frames_processed} | ` +
        `Saved: ${new Date(data.created_at).toLocaleString()}`;

      (analysis.roads || []).forEach((road) => {
        const card = document.createElement("div");
        card.className = "nexus-road";

        const title = document.createElement("b");
        title.textContent = road.road;

        const count = document.createElement("strong");
        count.textContent =
          `${Number(road.average_count).toFixed(2)} avg vehicles/frame`;

        const density = document.createElement("div");
        density.textContent = `Density: ${road.density}`;

        const green = document.createElement("div");
        green.textContent = `Suggested green: ${road.green_seconds} sec`;

        const peak = document.createElement("p");
        peak.textContent = `Peak detections/frame: ${road.max_count}`;

        card.append(title, count, density, green, peak);
        roads.appendChild(card);
      });
    } catch (error) {
      status.textContent =
        `Cannot load analysis: ${error.message}. Check that backend is running.`;
    }
  }

  document
    .getElementById("nexusVideoRefresh")
    .addEventListener("click", loadAnalysis);

  loadAnalysis();
})();
