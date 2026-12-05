"""
NEXUS AI - Prototype Signal Optimizer
Uses average detected vehicles per frame from vehicle detection.
This is a simulation/recommendation only, not a real traffic signal controller.
"""

from math import floor

# Paste the latest average detected vehicles per frame from your density output.
ROAD_DEMAND = {
    "Road A": 9.26,
    "Road B": 1.46,
    "Road C": 0.47,
}

CYCLE_SECONDS = 90
CLEARANCE_SECONDS = 15  # placeholder total for yellow/all-red intervals
MIN_GREEN_SECONDS = 10
MAX_GREEN_SECONDS = 60


def allocate_green_times(demand):
    roads = list(demand.keys())
    if not roads:
        raise ValueError("No road demand values provided.")

    if any(value < 0 for value in demand.values()):
        raise ValueError("Vehicle demand cannot be negative.")

    green_budget = CYCLE_SECONDS - CLEARANCE_SECONDS
    if green_budget < len(roads) * MIN_GREEN_SECONDS:
        raise ValueError("Cycle is too short for minimum green times.")

    # Start each approach at the minimum green time.
    greens = {road: MIN_GREEN_SECONDS for road in roads}
    remaining = green_budget - sum(greens.values())

    total_demand = sum(demand.values())

    if total_demand == 0:
        weights = {road: 1 / len(roads) for road in roads}
    else:
        weights = {
            road: demand[road] / total_demand
            for road in roads
        }

    # Distribute remaining green time according to demand.
    raw_extra = {
        road: remaining * weights[road]
        for road in roads
    }

    extra_whole = {
        road: floor(raw_extra[road])
        for road in roads
    }

    for road in roads:
        greens[road] += extra_whole[road]

    # Assign leftover seconds by largest fractional remainder.
    leftover = green_budget - sum(greens.values())
    order = sorted(
        roads,
        key=lambda road: raw_extra[road] - extra_whole[road],
        reverse=True,
    )

    for road in order[:leftover]:
        greens[road] += 1

    # Cap and re-balance if a road reaches maximum green.
    for road in roads:
        greens[road] = min(greens[road], MAX_GREEN_SECONDS)

    # If capped seconds remain, distribute to uncapped roads.
    remaining = green_budget - sum(greens.values())
    while remaining > 0:
        eligible = [r for r in roads if greens[r] < MAX_GREEN_SECONDS]
        if not eligible:
            break
        road = max(eligible, key=lambda r: demand[r])
        greens[road] += 1
        remaining -= 1

    return greens


def main():
    green_times = allocate_green_times(ROAD_DEMAND)

    print("\n=== NEXUS AI SIGNAL OPTIMIZER (SIMULATION) ===")
    print(f"Cycle length: {CYCLE_SECONDS} seconds")
    print(f"Clearance time: {CLEARANCE_SECONDS} seconds total")
    print(f"Green time available: {CYCLE_SECONDS - CLEARANCE_SECONDS} seconds")
    print("\nDetected average demand and suggested green:")
    for road, demand in ROAD_DEMAND.items():
        print(
            f"{road}: average {demand:.2f} vehicles/frame"
            f" -> suggested green {green_times[road]} seconds"
        )

    print(f"\nTotal suggested green: {sum(green_times.values())} seconds")
    print(
        "\nReminder: This is a simplified prototype using preliminary "
        "vehicle detections. Validate with manual counts and traffic "
        "engineering guidance before any real-world use."
    )


if __name__ == "__main__":
    main()
