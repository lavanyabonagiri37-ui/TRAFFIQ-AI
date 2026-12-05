# NEXUS AI Frontend

A responsive camera-free traffic intelligence frontend for Andhra Pradesh:
- Interactive OpenStreetMap
- Place search and click-to-select coordinates
- Traffic speed and congestion cards
- Calls a backend so the TomTom API key stays private

## Add to existing project
Copy the files in this `frontend` folder into your existing `NEXUS_AI/frontend` folder. Merge if prompted:
- `index.html`
- `styles.css`
- `app.js`

## Preview
Install the VS Code **Live Server** extension, open `index.html`, right-click and choose **Open with Live Server**. The map and place search work in preview; traffic checking requires your backend.

## Backend contract
Frontend calls:
`GET /api/traffic?lat=16.5062&lon=80.6480`

Expected JSON:
`{"current_speed":44,"free_flow_speed":44,"speed_ratio":1.0,"congestion":"Low"}`

Your FastAPI endpoint should call TomTom using a server-side environment variable `TOMTOM_API_KEY`. Do not put the API key in frontend files.

## Notes
- The outlined map frame is an approximate Andhra Pradesh view, not an official boundary.
- Map tiles and place search require internet.
- Search uses OpenStreetMap Nominatim; follow its usage policy for production.
- TomTom may not provide traffic for every road.
- Signal timing is a recommendation/simulation only.
