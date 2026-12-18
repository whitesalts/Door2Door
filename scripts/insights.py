"""
Step 8: The analysis behind the Insights page.

Four questions, all answered with the same network the game uses:
  1. Connectivity: which cities are easiest and hardest to reach?
     (average fastest door-to-door time to every other Lower-48 city)
  2. Hub dependence: if one hub airport lost all its flights, how much
     slower would everyone else's trips get?
  3. Plane vs car vs train: at what distance does flying start to win?
     And how often does rush hour change the best way to go?
  4. Recommendation: for the least-connected cities, which single new
     nonstop flight would help most? Flight time for a route that does
     not exist yet comes from a regression on real T-100 routes.

Output: data/clean/insights.json (plus printed summaries)
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import route_finder as rf  # noqa: E402

CLEAN = ROOT / "data" / "clean"
DEPART = rf.DEFAULT_DEPART  # 8:00 AM
cities = rf.cities.set_index("city_id")
LOWER48 = [c for c in rf.CITY_IDS if cities.loc[c, "region"] != "Non-contiguous"]


def miles(a, b):
    la1, lo1, la2, lo2 = map(math.radians, [cities.loc[a, "lat"], cities.loc[a, "lon"],
                                            cities.loc[b, "lat"], cities.loc[b, "lon"]])
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def all_pairs(origins=None, dests=None, depart=DEPART):
    """Fastest minutes for every origin -> destination among the given cities."""
    origins = origins or LOWER48
    dests = set(dests or LOWER48)
    out = {}
    for o in origins:
        res = rf.fastest_from(o, depart_clock=depart)
        for d, r in res.items():
            if d in dests:
                out[(o, d)] = r
    return out


base = all_pairs()

# ---------- 1. Connectivity index ----------
conn = (pd.Series({k: v["total_min"] for k, v in base.items()})
        .rename_axis(["origin", "dest"]).reset_index(name="minutes"))
city_conn = conn.groupby("origin").minutes.mean().div(60).round(2).sort_values()
print("Best connected:", city_conn.head(5).to_dict())
print("Least connected:", city_conn.tail(5).to_dict())

# ---------- 2. Hub dependence ----------
HUBS = ["Atlanta, GA", "Chicago, IL", "Dallas, TX", "Denver, CO", "Charlotte, NC",
        "Houston, TX", "Minneapolis, MN", "Detroit, MI", "Salt Lake City, UT", "Washington, DC"]
saved = {k: list(v) for k, v in rf.edges.items()}
hub_rows = []
for hub in HUBS:
    for o in rf.edges:
        rf.edges[o] = [e for e in saved[o] if not (e[1] == "fly" and (o == hub or e[0] == hub))]
    others = [c for c in LOWER48 if c != hub]
    after = all_pairs(others, others)
    deltas = pd.Series({k: after[k]["total_min"] - base[k]["total_min"] for k in after})
    by_city = deltas.groupby(level=0).mean()
    hub_rows.append({
        "hub": hub,
        "avg_added_min": round(deltas.mean(), 1),
        "pairs_slower_1h": int((deltas >= 60).sum()),
        "pairs_total": len(deltas),
        "most_hurt_city": by_city.idxmax(),
        "most_hurt_added_min": round(by_city.max(), 1),
    })
for o in rf.edges:
    rf.edges[o] = saved[o]
hubs = pd.DataFrame(hub_rows).sort_values("avg_added_min", ascending=False)
print(hubs.to_string(index=False))

# ---------- 3. Mode crossover and rush hour ----------
modes = pd.DataFrame([{"origin": o, "dest": d, "miles": miles(o, d),
                       "modes": tuple(l["mode"] for l in r["legs"])} for (o, d), r in base.items()])
modes["kind"] = modes.modes.map(lambda m: "drive" if set(m) == {"drive"} else
                                "train" if "train" in m else "fly")
bins = list(range(0, 1001, 50)) + [3000]
modes["band"] = pd.cut(modes.miles, bins, right=False)
cross = (modes.groupby("band", observed=True).kind.value_counts(normalize=True)
         .unstack(fill_value=0).reindex(columns=["drive", "train", "fly"], fill_value=0))
cross_rows = [{"from_mi": int(b.left), "to_mi": int(b.right), **{k: round(v, 3) for k, v in row.items()},
               "pairs": int((modes.band == b).sum())} for b, row in cross.iterrows()]
crossover = next((r["from_mi"] for r in cross_rows if r["drive"] < 0.5), None)
print("Drive stops winning most trips at about", crossover, "miles")
train_wins = modes[modes.kind == "train"][["origin", "dest"]].values.tolist()

midday = all_pairs(depart=11 * 60)
changed = [k for k in base if tuple(l["mode"] for l in base[k]["legs"]) != tuple(l["mode"] for l in midday[k]["legs"])]
rush_cost = pd.Series({k: base[k]["total_min"] - midday[k]["total_min"] for k in base})
print(f"Rush hour changes the best way to go for {len(changed)} of {len(base)} trips")

# ---------- 4. Best single new route ----------
fl = pd.read_csv(CLEAN / "flight_routes_all.csv")
fl = fl[(fl.flights_per_week >= 1) & fl.gate_to_gate_min.notna()]
slope, intercept = np.polyfit(fl.miles, fl.gate_to_gate_min, 1)
pred = intercept + slope * fl.miles
r2 = 1 - ((fl.gate_to_gate_min - pred) ** 2).sum() / ((fl.gate_to_gate_min - fl.gate_to_gate_min.mean()) ** 2).sum()
print(f"Flight time = {intercept:.1f} + {slope:.4f} x miles  (R^2 = {r2:.3f}, n = {len(fl):,})")

NEW_PER_WEEK = 14  # a twice-daily service
weakest = list(city_conn.tail(10).index)
recs = []
for city in weakest:
    before = city_conn[city]
    best = None
    for hub in HUBS:
        if any(e[0] == hub and e[1] == "fly" for e in rf.edges[city]):
            continue  # route already exists
        m = round(intercept + slope * miles(city, hub))
        rf.edges[city].append((hub, "fly", m, NEW_PER_WEEK, {"airports": "new", "airlines": ["new"]}))
        rf.edges[hub].append((city, "fly", m, NEW_PER_WEEK, {"airports": "new", "airlines": ["new"]}))
        res = rf.fastest_from(city, depart_clock=DEPART)
        avg = np.mean([res[d]["total_min"] for d in LOWER48 if d != city]) / 60
        rf.edges[city].pop()
        rf.edges[hub].pop()
        if best is None or avg < best[1]:
            best = (hub, avg, m)
    recs.append({"city": city, "now_hours": round(before, 2), "new_route_to": best[0],
                 "after_hours": round(best[1], 2), "saved_hours": round(before - best[1], 2),
                 "est_flight_min": best[2]})
recs = sorted(recs, key=lambda r: -r["saved_hours"])
print(pd.DataFrame(recs).to_string(index=False))

# ---------- headline facts ----------
fl_game = pd.read_csv(CLEAN / "flight_routes_game.csv")
busiest = (fl_game.groupby(["origin_city_id", "dest_city_id"]).passengers_year.sum()
           .sort_values(ascending=False).head(1))

out = {
    "depart": "08:00",
    "n_cities_lower48": len(LOWER48),
    "n_pairs": len(base),
    "connectivity": [{"city": c, "avg_hours": h} for c, h in city_conn.items()],
    "hubs": hubs.to_dict("records"),
    "crossover_miles": crossover,
    "mode_by_distance": cross_rows,
    "train_wins": train_wins,
    "rush": {"changed_pairs": len(changed), "pairs": len(base),
             "avg_extra_min_at_8am": round(rush_cost.mean(), 1)},
    "regression": {"intercept": round(intercept, 1), "per_mile": round(slope, 4), "r2": round(r2, 3), "n": len(fl)},
    "recommendations": recs,
    "busiest_pair": {"pair": list(busiest.index[0]), "passengers": int(busiest.iloc[0])},
}
(CLEAN / "insights.json").write_text(json.dumps(out, indent=1))
print("saved insights.json")

# ---------- one file per chart for the Insights page ----------
# Each file is {rows, source}; the page at docs/insights/ reads them.
PAGE = ROOT / "docs" / "insights" / "data"
PAGE.mkdir(parents=True, exist_ok=True)
SOURCE = ("BTS T-100 Domestic Segment Oct 2025-Sep 2026; Amtrak GTFS (week of Jan 13, 2027); "
          "OSRM road times; model_assumptions.json; trips leave 8:00 AM on a weekday")


def save(name, rows):
    (PAGE / f"{name}.json").write_text(json.dumps({"rows": rows, "source": SOURCE}))


save("connectivity", [{"rank": i + 1, "city": c, "avg_hours": h}
                      for i, (c, h) in enumerate(city_conn.items())])
save("hubs", hubs.to_dict("records"))
save("modes", [{"band": f"{r['from_mi']}-{r['to_mi'] if r['to_mi'] < 3000 else '+'}".replace("-+", "+"), **r}
               for r in cross_rows])
save("new_routes", recs)
save("flight_times", fl[["origin", "dest", "miles", "gate_to_gate_min"]]
     .assign(gate_to_gate_min=lambda d: d.gate_to_gate_min.astype(int)).to_dict("records"))
best_city, worst_city = city_conn.index[0], city_conn.index[-1]
save("facts", [{
    "pairs": len(base), "cities": len(LOWER48),
    "best_city": best_city, "best_hours": city_conn[best_city],
    "worst_city": worst_city, "worst_hours": city_conn[worst_city],
    "top_hub": hubs.iloc[0].hub, "top_hub_added_min": hubs.iloc[0].avg_added_min,
    "top_hub_pairs_slower_1h": int(hubs.iloc[0].pairs_slower_1h),
    "top_hub_most_hurt": hubs.iloc[0].most_hurt_city, "top_hub_most_hurt_min": hubs.iloc[0].most_hurt_added_min,
    "crossover_miles": crossover,
    "train_wins": len(train_wins),
    "rush_changed": len(changed), "rush_changed_pct": round(100 * len(changed) / len(base), 1),
    "reg_intercept": round(intercept, 1), "reg_per_mile": round(slope, 4),
    "reg_mph": round(60 / slope), "reg_r2": round(r2, 3), "reg_n": len(fl),
    "rec_city": recs[0]["city"], "rec_to": recs[0]["new_route_to"], "rec_saved_min": round(recs[0]["saved_hours"] * 60),
}])
print("page files:", sorted(p.name for p in PAGE.iterdir()))
