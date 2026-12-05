# NEXUS AI – Traffic Intelligence

**AI-Powered Traffic Monitoring, Vehicle Detection and Intelligent Traffic Analysis**

## 1. Project Overview

NEXUS AI is an AI-powered traffic intelligence system designed to support intelligent road monitoring and traffic analysis in Andhra Pradesh.

The system combines computer vision, vehicle detection, traffic data analysis and interactive mapping to provide insights into road traffic conditions.

It aims to support smarter traffic management through data-driven monitoring and intelligent analysis.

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

*Feature availability depends on the implemented backend, configured APIs and available model files.*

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
| Development Tools | VS Code, Google Colab, Git, GitHub |

## 5. System Architecture

The project follows a frontend-backend architecture.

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
- VS Code
- Git
- Modern web browser

### Step 1: Clone the repository

```bash
git clone https://github.com/lavanyabonagiri37-ui/TRAFFIQ-AI.git
cd TRAFFIQ-AI
```

### Step 2: Set up the backend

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

Start the backend:

```bash
uvicorn main:app --reload
```

### Step 3: Run the frontend

Open the `frontend/index.html` file using the VS Code Live Server extension.

The frontend communicates with the backend for supported traffic operations.

## 8. AI and Machine Learning

**YOLOv8 Vehicle Detection**

The project uses YOLOv8 for detecting vehicles in road video inputs.

**Traffic Analysis**

Traffic-related information is processed to explore vehicle density, movement and congestion patterns.

**Traffic Forecasting**

Historical traffic data, including the METR-LA dataset, is part of the project's traffic prediction work.

## 9. Applications

- Intelligent traffic monitoring
- Vehicle detection and analysis
- Traffic congestion assessment
- Smart city traffic management
- Data-driven transportation planning

## 10. Future Enhancements

- Real-time CCTV camera integration
- Live accident and road hazard detection
- AI-powered alternative route recommendations
- Advanced traffic forecasting
- Intelligent traffic signal control
- Automated traffic incident alerts

## 11. Project Information

**Project:** NEXUS AI – Traffic Intelligence  
**Domain:** Artificial Intelligence, Machine Learning and Computer Vision  
**Focus:** Intelligent Transportation Systems  
**Repository:** [GitHub – TRAFFIQ AI](https://github.com/lavanyabonagiri37-ui/TRAFFIQ-AI)

---

*Developed as an academic AI and Machine Learning project exploring intelligent traffic monitoring and analysis.*
