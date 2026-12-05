
from fastapi import APIRouter, HTTPException, Query
import httpx

router = APIRouter(
    prefix="/api/cameras",
    tags=["Cameras"],
)

OVERPASS_URL = "https://overpass-api.de/api/interpreter"


@router.get("/nearby")
async def find_nearby_cameras(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius: int = Query(3000, ge=100, le=10000),
):
    query = f"""
    [out:json][timeout:25];
    (
      node(around:{radius},{latitude},{longitude})
        ["contact:webcam"];
      way(around:{radius},{latitude},{longitude})
        ["contact:webcam"];
      relation(around:{radius},{latitude},{longitude})
        ["contact:webcam"];
    );
    out center tags;
    """

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                OVERPASS_URL,
                data={"data": query},
                headers={
                    "User-Agent": (
                        "NEXUS-AI-Traffic-Intelligence/1.0 "
                        "(contact: lavanyabonagiri37@gmail.com)"
                    )
                },
            )

            response.raise_for_status()
            data = response.json()

    except httpx.HTTPError as exc:
        print("CAMERA SEARCH ERROR:", repr(exc))

        raise HTTPException(
            status_code=502,
            detail=f"Camera search failed: {type(exc).__name__}",
        ) from exc

    cameras = []

    for item in data.get("elements", []):
        tags = item.get("tags", {})

        lat = item.get("lat")
        lon = item.get("lon")

        if "center" in item:
            lat = item["center"].get("lat", lat)
            lon = item["center"].get("lon", lon)

        camera_url = tags.get("contact:webcam")

        if lat is None or lon is None or not camera_url:
            continue

        cameras.append({
            "name": tags.get("name", "Public webcam"),
            "latitude": lat,
            "longitude": lon,
            "camera_url": camera_url,
            "source": "OpenStreetMap",
        })

    return {
        "status": "success",
        "count": len(cameras),
        "radius_meters": radius,
        "cameras": cameras,
        "message": (
            "Camera listings found."
            if cameras
            else "No public webcam listings found nearby."
        ),
    }
