"""
Step 7: Export the data the browser game needs, in one compact JSON file.

Everything comes from route_finder.py's own network (the same links and
assumptions), so the game and the analysis can never disagree.

Also builds the daily puzzle pool: city pairs where the fastest route is
not obvious (it takes more than one leg, or mixes modes), at a mix of
departure times.

Output: docs/game-data.json
"""
import json
import random
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import route_finder as rf  # noqa: E402

ids = rf.CITY_IDS
idx = {c: i for i, c in enumerate(ids)}

cities = [[r.city, r.state, round(r.lat, 3), round(r.lon, 3), r.category, r.why_included]
          for r in rf.cities.itertuples()]

fly, train = [], []
drive = [[-1] * len(ids) for _ in ids]
for o, links in rf.edges.items():
    for d, mode, minutes, per_week, detail in links:
        a, b = idx[o], idx[d]
        if mode == "fly":
            fly.append([a, b, round(minutes), round(per_week, 1), detail["airports"], detail["airlines"]])
        elif mode == "train":
            train.append([a, b, round(minutes), per_week, detail["stations"], detail["trains"]])
        else:
            drive[a][b] = round(minutes)

# Daily puzzle pool.
best = pd.read_csv(ROOT / "data" / "clean" / "best_routes.csv")
interesting = best[
    (best.fastest_hours.between(3, 14))
    & ((best.n_legs >= 2) | best.modes.isin(["train"]))
]
departs = ["07:30", "08:00", "08:00", "11:00", "13:00", "17:00"]
rng = random.Random(2026)
pool = [[idx[r.origin], idx[r.destination], rng.choice(departs)] for r in interesting.itertuples()]
rng.shuffle(pool)

data = {
    "source": "BTS T-100 Domestic Segment (Oct 2025-Sep 2026), Amtrak GTFS (Jan 2027 week), OSRM/OpenStreetMap driving",
    "assumptions": rf.A,
    "cities": cities,
    "fly": fly,
    "train": train,
    "drive": drive,
    "puzzles": pool,
    "launch": "2026-12-17",
}
out = ROOT / "docs" / "game-data.json"
out.write_text(json.dumps(data, separators=(",", ":")))
print(f"{len(fly)} flight links, {len(train)} train links, {len(pool)} puzzles, {out.stat().st_size/1e3:.0f} KB")
