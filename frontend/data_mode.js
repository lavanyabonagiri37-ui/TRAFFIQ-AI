/* TRAFFIQ AI / NEXUS AI - Per-Tab Data Mode Selector (LIVE / SAMPLE / AUTO) */
(() => {
  "use strict";

  const STORAGE_KEY = "nexusAiTabDataModes_v1";
  const VALID_MODES = ["live", "sample", "auto"];

  const MODE_META = {
    live: {
      title: "LIVE DATA",
      subtitle: "Real-time traffic & actual records",
      dotClass: "live",
    },
    sample: {
      title: "SAMPLE DATA",
      subtitle: "Predefined demo data for presentation",
      dotClass: "sample",
    },
    auto: {
      title: "AUTO (DEFAULT)",
      subtitle: "Use available data (Live if online)",
      dotClass: "auto",
    },
  };

  function loadModes() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
      return {};
    }
  }

  const tabModes = loadModes();

  function saveModes() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(tabModes));
    } catch {
      // ignore storage quota failures
    }
  }

  function getMode(tabId) {
    const m = tabModes[tabId];
    return VALID_MODES.includes(m) ? m : "auto";
  }

  function setMode(tabId, mode) {
    const clean = VALID_MODES.includes(mode) ? mode : "auto";
    tabModes[tabId] = clean;
    saveModes();
    updateTriggerVisuals(tabId, clean);
    window.dispatchEvent(new CustomEvent("nexus:datamodechange", { detail: { tabId, mode: clean } }));
  }

  function updateTriggerVisuals(tabId, mode) {
    const wrap = document.querySelector(`.dm-select-wrap[data-dm-tab="${tabId}"]`);
    if (!wrap) return;
    const meta = MODE_META[mode] || MODE_META.auto;
    const dot = wrap.querySelector(".dm-trigger .dm-dot");
    const label = wrap.querySelector(".dm-trigger .dm-label");
    if (dot) dot.className = `dm-dot ${meta.dotClass}`;
    if (label) label.textContent = meta.title;
    wrap.querySelectorAll(".dm-option").forEach((opt) => {
      opt.classList.toggle("selected", opt.dataset.mode === mode);
    });
  }

  function closeAllMenus(exceptWrap = null) {
    document.querySelectorAll(".dm-select-wrap.open").forEach((w) => {
      if (w !== exceptWrap) w.classList.remove("open");
    });
  }

  function createDropdown(tabId) {
    const mode = getMode(tabId);
    const meta = MODE_META[mode];

    const wrap = document.createElement("div");
    wrap.className = "dm-select-wrap";
    wrap.dataset.dmTab = tabId;

    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "dm-trigger";
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    trigger.innerHTML = `
      <span class="dm-dot ${meta.dotClass}"></span>
      <span class="dm-label">${meta.title}</span>
      <span class="dm-chevron">⌄</span>
    `;

    const menu = document.createElement("div");
    menu.className = "dm-menu";
    menu.setAttribute("role", "listbox");

    VALID_MODES.forEach((mKey) => {
      const m = MODE_META[mKey];
      const opt = document.createElement("button");
      opt.type = "button";
      opt.className = `dm-option${mKey === mode ? " selected" : ""}`;
      opt.dataset.mode = mKey;
      opt.innerHTML = `
        <span class="dm-dot ${m.dotClass}"></span>
        <span class="dm-option-text">
          <strong>${m.title}</strong>
          <small>${m.subtitle}</small>
        </span>
      `;
      opt.addEventListener("click", (e) => {
        e.stopPropagation();
        setMode(tabId, mKey);
        wrap.classList.remove("open");
        trigger.setAttribute("aria-expanded", "false");
      });
      menu.appendChild(opt);
    });

    trigger.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = !wrap.classList.contains("open");
      closeAllMenus(wrap);
      wrap.classList.toggle("open", willOpen);
      trigger.setAttribute("aria-expanded", String(willOpen));
    });

    wrap.append(trigger, menu);
    return wrap;
  }

  const TAB_PAGE_MAP = [
    ["location", "page-location"],
    ["traffic", "page-traffic"],
    ["video", "page-video"],
    ["overview", "page-overview"],
    ["incidents", "page-cc-incidents"],
    ["nearmiss", "page-cc-nearmiss"],
    ["emergency", "page-cc-emergency"],
    ["wrongway", "page-cc-wrongway"],
    ["simulation", "page-cc-simulation"],
    ["recommendations", "page-cc-recommendations"],
    ["history", "page-cc-history"],
    ["analytics", "page-cc-analytics"],
  ];

  function mountSelectors() {
    TAB_PAGE_MAP.forEach(([tabId, pageId]) => {
      const page = document.getElementById(pageId);
      if (!page) return;
      const heading = page.querySelector(".page-heading");
      if (!heading || heading.querySelector(`.dm-select-wrap[data-dm-tab="${tabId}"]`)) return;

      let rightBox = heading.querySelector(".dm-heading-actions");
      if (!rightBox) {
        rightBox = document.createElement("div");
        rightBox.className = "dm-heading-actions";
        const children = Array.from(heading.children);
        children.slice(1).forEach((node) => rightBox.appendChild(node));
        heading.appendChild(rightBox);
      }
      rightBox.prepend(createDropdown(tabId));
    });

    document.addEventListener("click", () => closeAllMenus());
  }

  // Predefined realistic demonstration payloads for SAMPLE DATA & AUTO fallback
  const SAMPLE_DATA = {
    location: {
      lat: 16.497,
      lon: 80.654,
      name: "Benz Circle, Vijayawada, Andhra Pradesh (Sample)",
    },
    traffic: {
      latitude: 16.497,
      longitude: 80.654,
      current_speed: 38.0,
      free_flow_speed: 55.0,
      speed_ratio: 0.69,
      congestion: "Moderate",
      source: "Sample Traffic Presentation Data",
      fetched_at: new Date().toISOString(),
    },
    history: [
      { current_speed: 48, free_flow_speed: 55, congestion: "Low", recorded_at: "2026-12-10T10:00:00+05:30" },
      { current_speed: 45, free_flow_speed: 55, congestion: "Low", recorded_at: "2026-12-10T10:05:00+05:30" },
      { current_speed: 41, free_flow_speed: 55, congestion: "Moderate", recorded_at: "2026-12-10T10:10:00+05:30" },
      { current_speed: 39, free_flow_speed: 55, congestion: "Moderate", recorded_at: "2026-12-10T10:15:00+05:30" },
      { current_speed: 36, free_flow_speed: 55, congestion: "Moderate", recorded_at: "2026-12-10T10:20:00+05:30" },
      { current_speed: 38, free_flow_speed: 55, congestion: "Moderate", recorded_at: "2026-12-10T10:25:00+05:30" },
    ],
    forecast: {
      status: "success",
      readings_used: 6,
      forecast_method: "recent_speed_trend (Sample)",
      forecast: [
        { minutes_ahead: 5, predicted_speed: 35.4, speed_ratio: 0.64, predicted_congestion: "Moderate" },
        { minutes_ahead: 10, predicted_speed: 33.1, speed_ratio: 0.60, predicted_congestion: "Moderate" },
      ],
    },
    videoResponse: {
      analysis_id: 17,
      created_at: "2026-12-10T10:25:00+05:30",
      annotated_video_url: "/api/vehicle-analysis/video/17",
      analysis: {
        source: "sample_presentation",
        video_name: "vijayawada_benz_circle_sample.mp4",
        frames_processed: 41,
        total_video_frames: 41,
        video_duration_seconds: 17.1,
        frame_stride: 1,
        confidence_threshold: 0.18,
        tracker_used: "bytetrack",
        average_fps: 3.12,
        processing_time_sec: 13.14,
        total_raw_detections: 244,
        total_detections: 244,
        unique_vehicles: 49,
        vehicle_distribution: { car: 28, bus: 4, truck: 5, motorcycle: 9, bicycle: 3 },
        unique_class_counts: { car: 28, bus: 4, truck: 5, motorcycle: 9, bicycle: 3 },
        raw_class_counts: { car: 148, bus: 18, truck: 22, motorcycle: 44, bicycle: 12 },
        class_counts: { car: 148, bus: 18, truck: 22, motorcycle: 44, bicycle: 12 },
        confidence_stats: { min: 0.19, mean: 0.58, median: 0.61, max: 0.94 },
        tracking_summary: {
          tracker_used: "bytetrack",
          track_fragmentation: 4,
          lost_tracks: 9,
          average_track_duration_sec: 4.85,
          average_detections_per_track: 4.98,
          class_consistency_mode: "confidence_weighted_majority_vote",
          mot_metrics_status: "Sample presentation dataset",
        },
        peak_interval: { frame: 24, time_seconds: 9.6, vehicle_count: 14, density_level: "MODERATE" },
        frame_timeline: [
          { frame: 1, time_seconds: 0.0, count: 6, active_tracks: 6, new_tracks: 6 },
          { frame: 6, time_seconds: 2.1, count: 8, active_tracks: 8, new_tracks: 4 },
          { frame: 12, time_seconds: 4.6, count: 11, active_tracks: 11, new_tracks: 5 },
          { frame: 18, time_seconds: 7.1, count: 12, active_tracks: 12, new_tracks: 4 },
          { frame: 24, time_seconds: 9.6, count: 14, active_tracks: 14, new_tracks: 6 },
          { frame: 30, time_seconds: 12.1, count: 10, active_tracks: 10, new_tracks: 3 },
          { frame: 36, time_seconds: 14.6, count: 9, active_tracks: 9, new_tracks: 2 },
          { frame: 41, time_seconds: 17.1, count: 7, active_tracks: 7, new_tracks: 1 },
        ],
        density_timeline: [
          { frame: 1, time_seconds: 0.0, count: 6, density_level: "MODERATE" },
          { frame: 6, time_seconds: 2.1, count: 8, density_level: "MODERATE" },
          { frame: 12, time_seconds: 4.6, count: 11, density_level: "MODERATE" },
          { frame: 18, time_seconds: 7.1, count: 12, density_level: "MODERATE" },
          { frame: 24, time_seconds: 9.6, count: 14, density_level: "HIGH" },
          { frame: 30, time_seconds: 12.1, count: 10, density_level: "MODERATE" },
          { frame: 36, time_seconds: 14.6, count: 9, density_level: "MODERATE" },
          { frame: 41, time_seconds: 17.1, count: 7, density_level: "MODERATE" },
        ],
        annotated_video_ready: true,
        cycle_seconds: 90,
        clearance_seconds: 15,
        roads: [
          { road: "Road A - Benz Circle West (Sample)", average_count: 8.4, max_count: 14, density: "MODERATE", green_seconds: 42 },
          { road: "Road B - NH-16 North (Sample)", average_count: 4.2, max_count: 7, density: "LOW", green_seconds: 21 },
          { road: "Road C - Bandar Rd (Sample)", average_count: 2.3, max_count: 4, density: "LOW", green_seconds: 12 },
        ],
      },
    },
    incidents: {
      total: 3,
      items: [
        {
          incident_uid: "INC-DEMO-01",
          category: "potential_collision",
          title: "Suspected collision between #101 (car) and #102 (car) [Sample]",
          description: "Bounding box overlap IoU=0.21 followed by 76% deceleration drop at Benz Circle.",
          camera_id: "CAM-VJA-01",
          road_segment_id: "AP-VJA-BENZ-E",
          location_name: "Benz Circle Eastbound (Sample)",
          severity: "High",
          confidence: 0.87,
          status: "suspected",
          recommended_response: "Verify camera snapshot immediately and prepare emergency dispatch.",
          detected_at: new Date().toISOString(),
          evidence_path: null,
          pre_event_summary: { frames: 5, avg_speed_px_s: 148.2 },
          post_event_summary: { frames: 4, avg_speed_px_s: 6.4 },
          verification_history: [],
        },
        {
          incident_uid: "INC-DEMO-02",
          category: "unexpected_stop",
          title: "Vehicle #205 (truck) stopped unexpectedly [Sample]",
          description: "Abrupt stop in active lane while surrounding traffic continued moving.",
          camera_id: "CAM-VJA-02",
          road_segment_id: "AP-VJA-NH16-N",
          location_name: "NH-16 Ramavarappadu Flyover (Sample)",
          severity: "Medium",
          confidence: 0.78,
          status: "verified",
          recommended_response: "Issue upstream lane-blockage advisory and dispatch patrol.",
          detected_at: new Date().toISOString(),
          evidence_path: null,
          pre_event_summary: { frames: 4, avg_speed_px_s: 160.0 },
          post_event_summary: { frames: 6, avg_speed_px_s: 0.0 },
          verification_history: [],
        },
        {
          incident_uid: "INC-DEMO-03",
          category: "road_obstruction",
          title: "Stationary bus obstruction #301 on Bandar Rd [Sample]",
          description: "Vehicle remained stationary across 88% of sampled frames in active lane.",
          camera_id: "CAM-VJA-01",
          road_segment_id: "AP-VJA-BANDAR-S",
          location_name: "Bandar Road - Patamata (Sample)",
          severity: "Medium",
          confidence: 0.72,
          status: "suspected",
          recommended_response: "Confirm stalled bus and deploy recovery unit.",
          detected_at: new Date().toISOString(),
          evidence_path: null,
          pre_event_summary: { frames: 3, avg_speed_px_s: 0.0 },
          post_event_summary: { frames: 3, avg_speed_px_s: 0.0 },
          verification_history: [],
        },
      ],
    },
    nearMisses: {
      total: 3,
      risk_distribution: { "Low Risk": 0, "Moderate Risk": 1, "High Risk": 1, "Critical Risk": 1 },
      high_risk_locations: [
        { road_segment_id: "AP-VJA-BENZ-E", location_name: "Benz Circle Crossing (Sample)", event_count: 2, avg_risk_score: 79.5, max_risk_score: 88.0 },
        { road_segment_id: "AP-VJA-ELURU-NE", location_name: "Eluru Road - Gunadala (Sample)", event_count: 1, avg_risk_score: 54.0, max_risk_score: 54.0 },
      ],
      items: [
        {
          event_uid: "NM-DEMO-01",
          interaction_type: "pedestrian_vehicle_conflict",
          track_id_a: 401,
          track_id_b: 402,
          object_type_a: "car",
          object_type_b: "person",
          ttc_seconds: 0.72,
          pet_seconds: 0.25,
          relative_velocity_px_s: 192.4,
          relative_velocity_kmh: null,
          trajectory_overlap: 0.42,
          risk_score: 88.0,
          risk_category: "Critical Risk",
          calibrated: false,
          detected_at: new Date().toISOString(),
          location_name: "Benz Circle Crossing (Sample)",
          trajectory: {
            track_a_points: [[200, 235, 0], [310, 235, 0.5], [420, 235, 1.0], [490, 235, 1.5]],
            track_b_points: [[470, 120, 0], [470, 165, 0.5], [470, 205, 1.0], [470, 238, 1.5]],
          },
        },
        {
          event_uid: "NM-DEMO-02",
          interaction_type: "vehicle_vehicle_conflict",
          track_id_a: 501,
          track_id_b: 502,
          object_type_a: "bus",
          object_type_b: "motorcycle",
          ttc_seconds: 1.35,
          pet_seconds: 0.50,
          relative_velocity_px_s: 138.0,
          relative_velocity_kmh: null,
          trajectory_overlap: 0.31,
          risk_score: 71.0,
          risk_category: "High Risk",
          calibrated: false,
          detected_at: new Date().toISOString(),
          location_name: "Benz Circle Eastbound (Sample)",
          trajectory: { track_a_points: [[180, 240, 0], [350, 240, 1]], track_b_points: [[240, 150, 0], [360, 225, 1]] },
        },
        {
          event_uid: "NM-DEMO-03",
          interaction_type: "vehicle_vehicle_conflict",
          track_id_a: 511,
          track_id_b: 512,
          object_type_a: "car",
          object_type_b: "car",
          ttc_seconds: 2.15,
          pet_seconds: 1.10,
          relative_velocity_px_s: 95.2,
          relative_velocity_kmh: null,
          trajectory_overlap: 0.18,
          risk_score: 54.0,
          risk_category: "Moderate Risk",
          calibrated: false,
          detected_at: new Date().toISOString(),
          location_name: "Eluru Road - Gunadala (Sample)",
          trajectory: { track_a_points: [[140, 220, 0], [310, 220, 1]], track_b_points: [[200, 190, 0], [330, 215, 1]] },
        },
      ],
    },
    emergencies: {
      total: 2,
      items: [
        {
          event_uid: "EMG-DEMO-01",
          vehicle_type: "ambulance",
          current_location: "Benz Circle Eastbound (Sample)",
          destination_name: "GGH Vijayawada Trauma Center",
          congestion_level: "High",
          baseline_eta_min: 11.4,
          priority_eta_min: 5.8,
          time_saved_min: 5.6,
          verification_status: "pending_verification",
          route_priority_status: "recommended_awaiting_verification",
          detected_at: new Date().toISOString(),
          suggested_route: {
            waypoints: [[16.497, 80.6562], [16.4988, 80.6460], [16.5125, 80.6358]],
          },
          signal_recommendations: [
            {
              intersection: "Benz Circle - MG Road",
              action: "SIMULATED_GREEN_CORRIDOR_HOLD",
              recommended_green_extension_sec: 25,
              note: "Sample simulated recommendation only — live signals are NOT modified.",
            },
            {
              intersection: "BRTS Hospital Approach",
              action: "SIMULATED_GREEN_CORRIDOR_HOLD",
              recommended_green_extension_sec: 15,
              note: "Sample simulated recommendation only — live signals are NOT modified.",
            },
          ],
        },
        {
          event_uid: "EMG-DEMO-02",
          vehicle_type: "fire_truck",
          current_location: "Patamata Bandar Rd (Sample)",
          destination_name: "Ramavarappadu Ring Junction",
          congestion_level: "Moderate",
          baseline_eta_min: 8.9,
          priority_eta_min: 4.9,
          time_saved_min: 4.0,
          verification_status: "verified",
          route_priority_status: "simulated_green_corridor_active",
          detected_at: new Date().toISOString(),
          suggested_route: {
            waypoints: [[16.4835, 80.6708], [16.5162, 80.6745]],
          },
          signal_recommendations: [
            {
              intersection: "Inner Ring Road - Kanuru Link",
              action: "SIMULATED_GREEN_CORRIDOR_HOLD",
              recommended_green_extension_sec: 15,
              note: "Sample simulated recommendation only.",
            },
          ],
        },
      ],
    },
    wrongWays: {
      total: 2,
      repeated_hotspots: [
        { location_name: "Benz Circle Eastbound (Sample)", violation_type: "wrong_way_driving", incident_count: 2 },
      ],
      items: [
        {
          event_uid: "WW-DEMO-01",
          violation_type: "wrong_way_driving",
          track_id: 601,
          consistent_frames: 8,
          observed_direction_deg: 270.0,
          permitted_direction_deg: 90.0,
          severity: "Critical",
          status: "suspected",
          detected_at: new Date().toISOString(),
          location_name: "Benz Circle Eastbound (Sample)",
          evidence_path: null,
        },
        {
          event_uid: "WW-DEMO-02",
          violation_type: "stop_line_crossing",
          track_id: 604,
          consistent_frames: 3,
          observed_direction_deg: 92.0,
          permitted_direction_deg: 90.0,
          severity: "Medium",
          status: "verified",
          detected_at: new Date().toISOString(),
          location_name: "NH-16 Ramavarappadu (Sample)",
          evidence_path: null,
        },
      ],
    },
    cameras: {
      cameras: [
        {
          camera_id: "CAM-VJA-01",
          name: "Benz Circle Eastbound Cam 01",
          permitted_direction_deg: 90,
          direction_tolerance_deg: 110,
          calibration_px_per_meter: null,
        },
        {
          camera_id: "CAM-VJA-02",
          name: "NH-16 Ramavarappadu Flyover Cam 02",
          permitted_direction_deg: 45,
          direction_tolerance_deg: 110,
          calibration_px_per_meter: null,
        },
      ],
    },
    simulations: {
      scenarios: [
        { scenario_type: "normal_traffic", label: "Normal Traffic" },
        { scenario_type: "heavy_congestion", label: "Heavy Congestion" },
        { scenario_type: "road_accident", label: "Road Accident Impact" },
        { scenario_type: "emergency_vehicle_movement", label: "Emergency Vehicle Green Wave" },
        { scenario_type: "road_blockage", label: "Road Closure / Blockage" },
        { scenario_type: "peak_hour_traffic", label: "Peak-Hour Traffic" },
        { scenario_type: "alternative_signal_timing", label: "Alternative Adaptive Signal Timing" },
      ],
      history: [
        {
          result_uid: "SIM-DEMO-01",
          scenario_type: "peak_hour_traffic",
          scenario_name: "Peak-Hour Traffic (Sample)",
          created_at: new Date().toISOString(),
          metrics: {
            simulated_vehicle_density_veh_per_km: 68.4,
            average_waiting_time_sec: 74.2,
            estimated_queue_length_vehicles: 19.5,
            average_travel_time_min: 4.35,
          },
          comparison: {
            before_label: "Peak-Hour Fixed (90s)",
            after_label: "Adaptive Signal Optimization",
            before: { average_waiting_time_sec: 74.2, estimated_queue_length_vehicles: 19.5, average_travel_time_min: 4.35 },
            after: { average_waiting_time_sec: 51.8, estimated_queue_length_vehicles: 12.1, average_travel_time_min: 3.42 },
            delta: { wait_time_change_sec: -22.4, queue_change_vehicles: -7.4, travel_time_change_min: -0.93 },
          },
          intersection_performance: [
            { intersection: "Benz Circle", name: "Benz Circle - MG Road", status: "ACTIVE", green_seconds: 44, simulated_density_veh_per_km: 76.2, avg_wait_seconds: 81.4, estimated_queue_vehicles: 23.0, avg_travel_time_min: 4.80, level_of_service: "E" },
            { intersection: "Ramavarappadu", name: "NH-16 Northbound", status: "ACTIVE", green_seconds: 42, simulated_density_veh_per_km: 62.1, avg_wait_seconds: 64.0, estimated_queue_vehicles: 15.8, avg_travel_time_min: 3.92, level_of_service: "D" },
          ],
        },
      ],
    },
    recommendations: {
      recommendations: [
        {
          rec_uid: "REC-DEMO-01",
          source_module: "cross_module_correlation",
          source_event_id: "INC-DEMO-01",
          priority_score: 91,
          risk_level: "Critical",
          what_detected: "Correlated collision signature + pedestrian near-miss spike on Benz Circle Eastbound [Sample].",
          why_detected: "IoU overlap (0.21) + 76% speed drop co-occurred with a 0.72s TTC pedestrian conflict.",
          estimated_risk: "Critical (91/100) — suspected active lane hazard awaiting human verification.",
          recommended_action: "Verify camera feed, hold ambulance corridor standby, and run Digital Twin accident diversion.",
          supporting_evidence: [{ incident_uid: "INC-DEMO-01", confidence: 0.87 }, { near_miss_uid: "NM-DEMO-01", ttc: 0.72 }],
        },
        {
          rec_uid: "REC-DEMO-02",
          source_module: "wrong_way_detection",
          source_event_id: "WW-DEMO-01",
          priority_score: 84,
          risk_level: "High",
          what_detected: "Multi-frame wrong-way driving by track #601 [Sample].",
          why_detected: "Observed 270° heading vs 90° permitted eastbound direction across 8 consecutive frames.",
          estimated_risk: "High head-on conflict risk at Benz Circle entry.",
          recommended_action: "Verify violation snapshot and alert traffic enforcement unit.",
          supporting_evidence: [{ event_uid: "WW-DEMO-01", consistent_frames: 8 }],
        },
      ],
      mlStatus: {
        existing_yolo: { ready: true, note: "Trained YOLOv8 weights available.", supported_classes: ["bicycle", "bus", "car", "motorcycle", "truck"] },
        added_intelligence_layers: [
          "Tuned ByteTrack (bytetrack_nexus.yaml)",
          "Temporal Incident & Near-Miss Risk Engine",
          "Dijkstra Green Corridor Router",
          "Mesoscopic Digital Twin Simulator",
        ],
      },
    },
    safetyAnalytics: {
      incidents_by_category: { potential_collision: 1, unexpected_stop: 1, road_obstruction: 1 },
      road_segment_safety: [
        { segment_id: "AP-VJA-BENZ-E", name: "Benz Circle - MG Road Eastbound", road_code: "NH-16 / MG Road", permitted_direction_deg: 95, incidents: 2, near_misses: 2, wrong_way: 1 },
        { segment_id: "AP-VJA-NH16-N", name: "NH-16 Ramavarappadu Ring", road_code: "NH-16", permitted_direction_deg: 42, incidents: 1, near_misses: 0, wrong_way: 1 },
        { segment_id: "AP-VJA-BANDAR-S", name: "Bandar Road - Patamata", road_code: "Bandar Rd", permitted_direction_deg: 135, incidents: 1, near_misses: 0, wrong_way: 0 },
        { segment_id: "AP-VJA-ELURU-NE", name: "Eluru Road - Gunadala", road_code: "Eluru Rd", permitted_direction_deg: 84, incidents: 0, near_misses: 1, wrong_way: 0 },
      ],
    },
  };

  window.NEXUS_DATA_MODE = {
    getMode,
    setMode,
    mountSelectors,
    SAMPLE_DATA,
    isSampleItem: (item) => {
      const text = JSON.stringify(item || "");
      return text.includes("(Sample)") || text.includes("[Sample]") || text.includes("sample_");
    },
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountSelectors);
  } else {
    mountSelectors();
  }
})();
