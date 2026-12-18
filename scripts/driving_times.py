"""
Step 3: Driving distance and time between every pair of game cities.

Source: OSRM (Open Source Routing Machine), a free routing engine built on
OpenStreetMap road data. We use its public demo server, which asks for
light use only, so we send a handful of requests with a pause between them.

The times are "free-flow": no traffic, no stops for gas, food or sleep.
How we adjust for that is a modeling decision made later, in the game
logic, so the raw numbers here stay untouched.

Output: data/clean/driving_matrix.csv, one row per (origin, destination).
"""
import json
import time
import subprocess
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "clean"
RAW = ROOT / "data" / "raw" / "osrm"
OUT.mkdir(parents=True, exist_ok=True)
RAW.mkdir(parents=True, exist_ok=True)

BASE = "https://router.project-osrm.org"
HEADERS = {"User-Agent": "multimodal-route-game-student-project"}
CHUNK = 25          # origins per request, to keep each request small
METERS_PER_MILE = 1609.344


def get_json(url):
    # Uses curl: macOS's built-in Python has an old SSL library that this
    # server rejects.
    out = subprocess.run(
        ["curl", "-sS", "-m", "120", "-A", HEADERS["User-Agent"], url],
        capture_output=True, text=True, check=True,
    )
    return json.loads(out.stdout)


cities = pd.read_csv(ROOT / "cities.csv")
cities["city_id"] = cities["city"] + ", " + cities["state"]
coords = ";".join(f"{lon},{lat}" for lat, lon in zip(cities.lat, cities.lon))
n = len(cities)

rows = []
for start in range(0, n, CHUNK):
    src = list(range(start, min(start + CHUNK, n)))
    url = (f"{BASE}/table/v1/driving/{coords}"
           f"?sources={';'.join(map(str, src))}&annotations=duration,distance")
    data = get_json(url)
    assert data["code"] == "Ok", data
    (RAW / f"table_{start:03d}.json").write_text(json.dumps(data))
    for i, s in enumerate(src):
        for d in range(n):
            if s == d:
                continue
            sec = data["durations"][i][d]
            m = data["distances"][i][d]
            rows.append({
                "origin": cities.city_id[s],
                "destination": cities.city_id[d],
                "drive_miles": None if m is None else round(m / METERS_PER_MILE, 1),
                "drive_hours": None if sec is None else round(sec / 3600, 2),
            })
    print(f"  origins {src[0]}-{src[-1]} done")
    time.sleep(2)  # be polite to the free server

matrix = pd.DataFrame(rows)

# Juneau has no road to the rest of North America; OSRM gets there by
# car ferry. Flag any route that uses a ferry so the game can treat it
# honestly (a ferry is not "driving").
def uses_ferry(a, b):
    url = f"{BASE}/route/v1/driving/{a.lon},{a.lat};{b.lon},{b.lat}?steps=true&overview=false"
    legs = get_json(url)["routes"][0]["legs"]
    return any(step["mode"] == "ferry" for leg in legs for step in leg["steps"])

ferry_cities = []
for _, c in cities.iterrows():
    # Check each city against one far-away mainland city; if that route
    # needs a ferry, the city itself is ferry-dependent.
    ref = cities[cities.city_id == ("Seattle, WA" if c.city_id != "Seattle, WA" else "Portland, OR")].iloc[0]
    if c.region == "Non-contiguous" or c.city in ("Key West",):
        if matrix.query("origin == @c.city_id")["drive_hours"].notna().any():
            if uses_ferry(c, ref):
                ferry_cities.append(c.city_id)
        time.sleep(1)

matrix["needs_ferry"] = matrix.origin.isin(ferry_cities) | matrix.destination.isin(ferry_cities)
matrix.to_csv(OUT / "driving_matrix.csv", index=False)

print(f"\n{len(matrix):,} city pairs saved")
print(f"No road route: {matrix.drive_hours.isna().sum():,} pairs")
print(f"Ferry-dependent cities: {ferry_cities}")
