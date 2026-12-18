# Door to Door

A daily travel puzzle and data analysis project. Get between two US cities as fast as possible by chaining flights, Amtrak trains and drives, one leg at a time. Your route is scored against the fastest possible door-to-door route, found by a multimodal shortest-path model built from public transportation data.

- **Play:** `docs/index.html`
- **Insights:** `docs/insights/`, which covers what 15,000 city-to-city trips reveal about hubs, mode choice and flight times.

## What's inside

| Folder or file | What it is |
|---|---|
| `cities.csv` | The 129 game cities (every state plus DC), with airports and why each was included |
| `model_assumptions.json` | Every modeling assumption in one place: airport buffers, connection times, driver rest, rush hour |
| `scripts/` | The data pipeline, in Python with SQL run by DuckDB |
| `data/clean/` | Cleaned outputs: flight routes, train routes, driving times, fastest routes |
| `docs/` | The website: the game (MapLibre map) and the Insights page (D3.js charts) |

## The pipeline

Run in order from the project folder:

1. `scripts/match_amtrak.py`: matches each city to Amtrak stations within 20 miles
2. `scripts/driving_times.py`: driving times for every city pair from OSRM, calibrated to real-world times
3. `scripts/flight_routes.py`: the nonstop flight network from BTS T-100 data
4. `scripts/train_routes.py`: city-to-city train trips from Amtrak's schedule
5. `scripts/route_finder.py`: Dijkstra's algorithm over flights, trains and drives for all 16,512 city pairs
6. `scripts/export_game_data.py`: writes `docs/game-data.json` for the game
7. `scripts/insights.py`: the network analysis behind the Insights page

Setup:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/route_finder.py
```

## Data sources

- **Flights:** U.S. Bureau of Transportation Statistics, T-100 Domestic Segment (Data Bank 28DS, World Area Code), Oct 2025 to Sep 2026. Download it from bts.gov and place it in `data/raw/bts/`.
- **Trains:** Amtrak GTFS feed. Unzip it into `data/raw/amtrak_gtfs/`.
- **Driving:** OSRM on OpenStreetMap data (© OpenStreetMap contributors). Cached responses are in `data/raw/osrm/`.
- **Map:** OpenFreeMap "Dark" style with OpenStreetMap data, drawn with MapLibre GL JS.

The raw BTS and Amtrak files are left out of this repository because of their size.

## Known simplifications

Times are typical averages, not live schedules. Time zones are ignored on the clock, and multi-airport cities are treated as one airport. The Gold Runner, Brightline and Alaska Railroad aren't in Amtrak's feed.
