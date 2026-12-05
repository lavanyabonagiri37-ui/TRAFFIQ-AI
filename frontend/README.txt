NEXUS AI Fresh Frontend
========================

This is a fresh, standalone frontend. It does not include or modify your backend or trained model.

Run:
1. Keep your existing FastAPI backend running on http://127.0.0.1:8000
2. Open this frontend folder in VS Code.
3. Use Live Server on index.html.

IMPORTANT BACKEND CONNECTION:
Open app.js and check ENDPOINTS near the top.
- traffic: POST /api/traffic (matches the existing request schema latitude/longitude)
- history: GET /api/traffic/history
- latestVideo: GET /api/vehicle-analysis/latest
- videoUpload: currently /api/vehicle-analysis/upload (PLACEHOLDER; change to your actual upload endpoint)

Your existing video-analysis API shown previously accepts a JSON VehicleAnalysis result at POST /api/vehicle-analysis and GETs latest saved analysis. That endpoint does not accept a raw video file. Therefore upload-and-run-YOLO needs an upload endpoint in your existing backend or an existing pipeline route. This frontend does not alter your backend/model.

Charts use Chart.js CDN. Map uses Leaflet + OpenStreetMap. Location search and reverse geocoding use Nominatim. Browser geolocation works on localhost or HTTPS.
