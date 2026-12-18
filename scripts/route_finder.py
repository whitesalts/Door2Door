"""
Step 6: The route-finder. Fastest door-to-door trip between every pair
of game cities, combining flights, trains and driving.

How it works:
  - The network: cities are points; every nonstop flight, train ride and
    drive between two cities is a link with a travel time.
  - Getting on and off costs time: airport security and buffers, station
    buffers, and waiting for the next departure when you connect. All of
    these numbers come from model_assumptions.json.
  - Dijkstra's algorithm (the standard shortest-path method, the same idea
    behind map apps) finds the fastest combination. The search remembers
    how you arrived in each city (plane, train or car), because that
    decides what the next leg costs: flight-to-flight is a connection,
    car-to-flight means going through security.
  - Two drives in a row are not allowed: the direct drive already exists
    and carries the solo-driver rest rules.

Outputs:
  data/clean/best_routes.csv   one row per city pair: fastest time and mode
                               mix, plus the best time with a single mode
  data/clean/best_routes.json  the leg-by-leg itinerary for the game
"""
import heapq
import json
import math
from collections import defaultdict
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CLEAN = ROOT / "data" / "clean"
A = json.load(open(ROOT / "model_assumptions.json"))
FLY, RAIL, CONN, TRAFFIC = A["flying"], A["rail"], A["connections"], A["traffic"]
BIG_METROS = set(TRAFFIC["big_metros"])


def to_min(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


PRIME = [(to_min(a), to_min(b)) for a, b in TRAFFIC["prime_rush_windows"]]
SHOULDER = [(to_min(a), to_min(b)) for a, b in TRAFFIC["shoulder_rush_windows"]]
DEFAULT_DEPART = to_min(TRAFFIC["default_departure_time"])


def rush_penalty(clock_min):
    """Extra minutes for passing through a big metro at this clock time."""
    c = clock_min % 1440
    if any(a <= c < b for a, b in PRIME):
        return TRAFFIC["prime_rush_penalty_min"]
    if any(a <= c < b for a, b in SHOULDER):
        return TRAFFIC["shoulder_rush_penalty_min"]
    return 0


def drive_minutes(origin, dest, base_min, clock_min):
    """Drive time including rush-hour penalties at each big-metro end."""
    pen = rush_penalty(clock_min) if origin in BIG_METROS else 0
    arrive = clock_min + pen + base_min
    if dest in BIG_METROS:
        pen += rush_penalty(arrive)
    return base_min + pen, pen

cities = pd.read_csv(ROOT / "cities.csv")
cities["city_id"] = cities.city + ", " + cities.state
CITY_IDS = list(cities.city_id)

# ---------- 1. Build the links ----------
edges = defaultdict(list)  # city -> list of (dest, mode, minutes, per_week, detail)

# Flights: combine all airport pairs between two cities.
fl = pd.read_csv(CLEAN / "flight_routes_game.csv")
fl["w"] = fl.flights_per_week
for (o, d), g in fl.groupby(["origin_city_id", "dest_city_id"]):
    per_week = g.flights_per_week.sum()
    # Whole minutes, the same as the browser game uses, so a rush-hour
    # boundary (e.g. landing at 2:59:36 vs 3:00 PM) never splits the two.
    minutes = round((g.gate_to_gate_min * g.w).sum() / g.w.sum())
    main = g.sort_values("passengers_year", ascending=False).iloc[0]
    airlines = sorted(set(";".join(g.airlines).split(";")))
    edges[o].append((d, "fly", minutes, per_week,
                     {"airports": f"{main.origin}-{main.dest}", "airlines": airlines}))

# Trains: ride time plus getting to/from the stations.
tr = pd.read_csv(CLEAN / "train_routes_game.csv")
for r in tr.itertuples():
    edges[r.origin_city_id].append((r.dest_city_id, "train",
                                    r.typical_ride_min + r.station_access_min, r.trains_per_week,
                                    {"stations": f"{r.main_from_station}-{r.main_to_station}",
                                     "trains": r.trains.split("; ")}))

# Driving: total trip time including breaks and overnight stops.
dr = pd.read_csv(CLEAN / "driving_matrix.csv").dropna(subset=["trip_hours_solo"])
if A["driving"].get("exclude_ferry_routes"):
    dr = dr[~dr.needs_ferry]
for r in dr.itertuples():
    edges[r.origin].append((r.destination, "drive", round(r.trip_hours_solo * 60), None,
                            {"miles": r.drive_miles, "driving_hours": r.drive_hours_calibrated}))


# ---------- 2. Time costs of getting on and off ----------
DEPART = {"fly": FLY["city_to_airport_min"] + FLY["pre_departure_buffer_min"],
          "train": RAIL["pre_departure_buffer_min"], "drive": 0}
ARRIVE = {"fly": FLY["arrival_to_city_min"], "train": RAIL["arrival_exit_min"], "drive": 0}
MIN_CONN = {"fly": FLY["min_connection_min"], "train": RAIL["min_connection_min"]}


def connection_wait(mode, per_week):
    """Expected wait when connecting onto a leg that runs per_week times."""
    per_day = per_week / 7
    if per_day >= 1:
        gap_h = CONN["service_hours_per_day"] / per_day
    else:
        gap_h = 24 * 7 / per_week
    extra = min(gap_h / 2, CONN["max_extra_wait_hours"]) * 60
    return MIN_CONN[mode] + extra


def transition(prev_mode, mode, per_week):
    """Minutes spent between arriving by prev_mode and leaving by mode."""
    if prev_mode is None:                      # start of the trip
        return DEPART[mode]
    if prev_mode == mode:                      # same-mode connection
        return connection_wait(mode, per_week)
    # Change of mode: leave the station/airport, go through the next one.
    # After a drive you can time your arrival, so there is no schedule wait.
    if mode == "drive" or prev_mode == "drive":
        wait = 0
    else:
        wait = connection_wait(mode, per_week) - MIN_CONN[mode]
    return ARRIVE[prev_mode] + DEPART[mode] + wait


# ---------- 3. Dijkstra over (city, how-you-arrived) ----------
def fastest_from(source, allowed=("fly", "train", "drive"), depart_clock=DEFAULT_DEPART):
    """Elapsed minutes are tracked from departure, so the clock time at any
    point is depart_clock + elapsed (used for rush-hour penalties)."""
    start = (source, None)
    best = {start: 0.0}
    back = {}
    pq = [(0.0, source, None)]
    while pq:
        t, city, how = heapq.heappop(pq)
        if t > best.get((city, how), math.inf):
            continue
        for dest, mode, minutes, per_week, detail in edges[city]:
            if mode not in allowed or (how == "drive" and mode == "drive"):
                continue
            wait = transition(how, mode, per_week)
            leg_detail = detail
            if mode == "drive":
                minutes, pen = drive_minutes(city, dest, minutes, depart_clock + t + wait)
                leg_detail = {**detail, "rush_hour_min": pen}
            nt = t + wait + minutes
            if nt < best.get((dest, mode), math.inf):
                best[(dest, mode)] = nt
                back[(dest, mode)] = ((city, how), mode, minutes, wait, per_week, leg_detail)
                heapq.heappush(pq, (nt, dest, mode))

    results = {}
    for target in CITY_IDS:
        if target == source:
            continue
        options = [(best[(target, m)] + ARRIVE[m], m) for m in allowed if (target, m) in best]
        if not options:
            continue
        total, m = min(options)
        legs, state = [], (target, m)
        while state in back:
            prev, mode, minutes, wait, per_week, detail = back[state]
            legs.append({"from": prev[0], "to": state[0], "mode": mode,
                         "minutes": round(minutes), "before_min": round(wait),
                         "per_week": None if per_week is None else round(per_week, 1),
                         **detail})
            state = prev
        legs.reverse()
        results[target] = {"total_min": round(total), "end_min": ARRIVE[m], "legs": legs}
    return results




def main():
    rows, itineraries = [], {}
    for i, src in enumerate(CITY_IDS):
        best_all = fastest_from(src)
        single = {m: fastest_from(src, (m,)) for m in ("fly", "train", "drive")}
        itineraries[src] = best_all
        for dst, r in best_all.items():
            rows.append({
                "origin": src, "destination": dst,
                "fastest_hours": round(r["total_min"] / 60, 2),
                "modes": " > ".join(l["mode"] for l in r["legs"]),
                "n_legs": len(r["legs"]),
                "fly_only_hours": round(single["fly"][dst]["total_min"] / 60, 2) if dst in single["fly"] else None,
                "train_only_hours": round(single["train"][dst]["total_min"] / 60, 2) if dst in single["train"] else None,
                "drive_only_hours": round(single["drive"][dst]["total_min"] / 60, 2) if dst in single["drive"] else None,
            })
        if i % 25 == 0:
            print(f"  {i + 1}/{len(CITY_IDS)} cities done")

    out = pd.DataFrame(rows)
    out.to_csv(CLEAN / "best_routes.csv", index=False)
    with open(CLEAN / "best_routes.json", "w") as f:
        json.dump(itineraries, f, separators=(",", ":"))

    possible = len(CITY_IDS) * (len(CITY_IDS) - 1)
    print(f"\n{len(out):,} of {possible:,} city pairs have a route")
    print("Fastest-route mode mix:")
    print(out.modes.value_counts().head(10).to_string())


if __name__ == "__main__":
    main()
