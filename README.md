# NEXUS AI – Traffic Intelligence

**AI-Powered Traffic Monitoring, Vehicle Detection and Intelligent Traffic Analysis**

<p align="center">
  <a href="https://traffiq-ai-frontend.onrender.com"><strong>🌐 Live Application</strong></a> •
  <a href="https://traffiq-ai-backend.onrender.com/docs">API Documentation</a> •
  <a href="https://github.com/lavanyabonagiri37-ui/TRAFFIQ-AI">GitHub Repository</a>
</p>

## 🌐 Live Deployment

| Component | Link |
|---|---|
| Live Frontend | [Open NEXUS AI Dashboard](https://traffiq-ai-frontend.onrender.com) |
| Backend API | [Open Backend](https://traffiq-ai-backend.onrender.com) |
| API Documentation | [Explore API Docs](https://traffiq-ai-backend.onrender.com/docs) |
| Backend Health | [Check API Status](https://traffiq-ai-backend.onrender.com/health) |
| GitHub Repository | [View Source Code](https://github.com/lavanyabonagiri37-ui/TRAFFIQ-AI) |

## 1. Project Overview

NEXUS AI is an AI-powered traffic intelligence system designed to support intelligent road monitoring and traffic analysis in Andhra Pradesh.

The system combines computer vision, vehicle detection, traffic data analysis and interactive mapping to provide insights into road traffic conditions.

## 2. Problem Statement

Traditional traffic monitoring systems often depend on manual observation and limited traffic information. This can make it difficult to monitor vehicle density, understand congestion patterns and make informed traffic management decisions.

NEXUS AI explores the use of Artificial Intelligence and computer vision to improve traffic monitoring and analysis.

## 3. Key Features

- **Interactive Traffic Map:** OpenStreetMap integration for location-based traffic exploration.
- **Location Search:** Search places and select geographical coordinates.
- **Vehicle Detection:** YOLOv8-based vehicle detection from road video.
- **Traffic Monitoring:** Analyse vehicle movement and traffic density.
- **Traffic Insights:** Display available traffic speed and congestion information.
- **Traffic Forecasting:** Explore traffic prediction using historical traffic data.
- **Signal Optimization:** Explore intelligent traffic signal optimization.
- **Video Analysis:** Upload and analyse road videos for vehicle detection.

## 4. Technology Stack

| Category | Technologies |
|---|---|
| Programming | Python, JavaScript |
| Frontend | HTML, CSS, JavaScript |
| Backend | FastAPI |
| AI / Deep Learning | YOLOv8 |
| Computer Vision | OpenCV |
| Data Processing | NumPy, Pandas |
| Mapping | Leaflet, OpenStreetMap |
| Traffic Data | METR-LA |
| Development Tools | Google Antigravity, Google Colab, Git, GitHub |

## 5. System Architecture

The project follows a frontend-backend architecture:

1. **Frontend:** Provides the interactive map, location search and traffic dashboard.
2. **Backend:** Handles API requests and traffic-related processing.
3. **AI Processing:** Uses computer vision and YOLOv8 for vehicle detection.
4. **Traffic Analysis:** Processes available traffic information for monitoring and analysis.
5. **Visualization:** Presents traffic information through dashboard components.

## 6. Project Structure

```text
NEXUS_AI/
│
├── backend/
│   ├── main.py
│   ├── camera_api.py
│   ├── nexus_ai_pipeline.py
│   ├── signal_optimizer.py
│   ├── vehicle_analysis_api.py
│   └── requirements.txt
│
├── frontend/
│   ├── index.html
│   ├── app.js
│   ├── styles.css
│   └── README.md
│
├── datasets/
├── models/
├── results/
│
├── test_vehicle_detection.py
├── traffic_count_density.py
├── README.md
└── .gitignore
```

## 7. Installation and Execution

### Prerequisites

- Python 3.10 or compatible version
- Git
- Modern web browser

### Step 1: Clone the Repository

```bash
git clone https://github.com/lavanyabonagiri37-ui/TRAFFIQ-AI.git
cd TRAFFIQ-AI
```

### Step 2: Set Up the Backend

```bash
cd backend
python -m venv venv
```

Activate the environment on Windows:

```bash
venv\Scripts\activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Configure required API credentials using a local `.env` file.

### Step 3: Start the Backend

```bash
uvicorn main:app --reload
```

### Step 4: Run the Frontend

Run the frontend using the development server configured for the project.

## 8. AI and Machine Learning

**YOLOv8 Vehicle Detection**

The project uses YOLOv8 for detecting vehicles in road video inputs.

**Traffic Analysis**

Traffic-related information is processed to explore vehicle density, movement and congestion patterns.

**Traffic Forecasting**

Historical traffic data, including the METR-LA dataset, is part of the project's traffic prediction work.

## 9. API Documentation

The deployed backend provides interactive API documentation:

[Open NEXUS AI API Documentation](https://traffiq-ai-backend.onrender.com/docs)

[Check Backend Health](https://traffiq-ai-backend.onrender.com/health)

## 10. Applications

- Intelligent traffic monitoring
- Vehicle detection and analysis
- Traffic congestion assessment
- Smart city traffic management
- Data-driven transportation planning

## 11. Future Enhancements

- Real-time CCTV camera integration
- Live accident and road hazard detection
- AI-powered alternative route recommendations
- Advanced traffic forecasting
- Intelligent traffic signal control
- Automated traffic incident alerts

## 12. Project Information

| Detail | Information |
|---|---|
| Project | NEXUS AI – Traffic Intelligence |
| Domain | Artificial Intelligence, Machine Learning and Computer Vision |
| Focus | Intelligent Transportation Systems |
| Deployment | Render |
| Source Code | [GitHub Repository](https://github.com/lavanyabonagiri37-ui/TRAFFIQ-AI) |
| Live Application | [Open Project](https://traffiq-ai-frontend.onrender.com) |

---

<p align="center">
  <strong>NEXUS AI – Intelligent Traffic. Safer Roads. Smarter Cities.</strong>
</p>
