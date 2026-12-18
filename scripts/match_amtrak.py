"""
Step 2: Match each game city to the Amtrak train stations near it.

What this does, in plain English:
  1. Loads our city list and Amtrak's official schedule data (GTFS format).
  2. Counts how many trains stop at each station in a typical week.
  3. Finds every train station within 20 miles of each city.
  4. Saves the result to data/clean/city_amtrak_stations.csv.

Most of the logic is SQL, run by DuckDB (a small database that runs
inside Python, with no server to install).
"""
from pathlib import Path
import duckdb

ROOT = Path(__file__).resolve().parent.parent
GTFS = ROOT / "data" / "raw" / "amtrak_gtfs"
OUT = ROOT / "data" / "clean"
OUT.mkdir(parents=True, exist_ok=True)

# A typical mid-winter week, used to count scheduled trains.
SAMPLE_DATE = "20270113"  # Wednesday, Jan 13, 2027
MAX_MILES = 20

con = duckdb.connect()
con.execute(f"CREATE TABLE cities AS SELECT * FROM read_csv_auto('{ROOT / 'cities.csv'}')")
for t in ["stops", "stop_times", "trips", "routes", "calendar"]:
    con.execute(f"CREATE TABLE {t} AS SELECT * FROM read_csv_auto('{GTFS / (t + '.txt')}', all_varchar=true)")

# Trains (not Thruway buses) stopping at each station per week.
con.execute(f"""
CREATE TABLE station_service AS
SELECT
    st.stop_id,
    SUM(CAST(c.monday AS INT) + CAST(c.tuesday AS INT) + CAST(c.wednesday AS INT)
      + CAST(c.thursday AS INT) + CAST(c.friday AS INT) + CAST(c.saturday AS INT)
      + CAST(c.sunday AS INT))                       AS trains_per_week,
    STRING_AGG(DISTINCT r.route_long_name, '; ')   AS train_routes
FROM stop_times st
JOIN trips    t ON t.trip_id = st.trip_id
JOIN routes   r ON r.route_id = t.route_id
JOIN calendar c ON c.service_id = t.service_id
WHERE r.route_type = '2'                           -- 2 = rail, 3 = bus
  AND '{SAMPLE_DATE}' BETWEEN c.start_date AND c.end_date
GROUP BY st.stop_id
""")

# Pair every city with every served station, keep those within MAX_MILES.
# Distance uses the haversine formula (straight-line distance on a sphere).
con.execute(f"""
CREATE TABLE city_stations AS
SELECT
    c.city, c.state,
    s.stop_id AS station_code,
    s.stop_name AS station_name,
    CAST(s.stop_lat AS DOUBLE) AS station_lat,
    CAST(s.stop_lon AS DOUBLE) AS station_lon,
    ROUND(3958.8 * 2 * ASIN(SQRT(
        POWER(SIN(RADIANS(CAST(s.stop_lat AS DOUBLE) - c.lat) / 2), 2)
      + COS(RADIANS(c.lat)) * COS(RADIANS(CAST(s.stop_lat AS DOUBLE)))
      * POWER(SIN(RADIANS(CAST(s.stop_lon AS DOUBLE) - c.lon) / 2), 2)
    )), 1) AS miles_from_city,
    ss.trains_per_week,
    ss.train_routes
FROM cities c
CROSS JOIN stops s
JOIN station_service ss ON ss.stop_id = s.stop_id
WHERE miles_from_city <= {MAX_MILES}
ORDER BY c.city, c.state, miles_from_city
""")

con.execute(f"COPY city_stations TO '{OUT / 'city_amtrak_stations.csv'}' (HEADER)")

# Summary: one row per city, using its busiest nearby station.
summary = con.execute("""
SELECT c.city, c.state, c.category,
       b.station_code, b.station_name, b.miles_from_city, b.trains_per_week
FROM cities c
LEFT JOIN (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY city, state
                                 ORDER BY trains_per_week DESC, miles_from_city) AS rk
    FROM city_stations
) b ON b.city = c.city AND b.state = c.state AND b.rk = 1
ORDER BY b.trains_per_week DESC NULLS LAST
""").df()
summary.to_csv(OUT / "city_rail_summary.csv", index=False)

served = summary["station_code"].notna().sum()
print(f"{served} of {len(summary)} cities have a train station within {MAX_MILES} miles\n")
print("Busiest:")
print(summary.head(12).to_string(index=False))
print("\nNo train station nearby:")
print(", ".join(f"{r.city} {r.state}" for r in summary[summary.station_code.isna()].itertuples()))
