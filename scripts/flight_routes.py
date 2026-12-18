"""
Step 4: Build the nonstop flight network from BTS T-100 Domestic Segment data.

Source: BTS Data Bank 28DS (T-100 Domestic Segment, World Area Code),
file covering Oct 2025 - Sep 2026, downloaded from bts.gov.
Each row = one airline, one nonstop route, one aircraft type, one month.

What this does:
  1. Loads the pipe-separated file into DuckDB with named columns.
  2. Keeps scheduled passenger service only (service class F).
  3. Rolls it up to one row per airport pair: flights per week,
     average gate-to-gate time, seats, passengers, airlines.
  4. Saves every US route (for analysis) and the routes between our
     game cities (for the game).
"""
from pathlib import Path
import duckdb

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "bts" / "db28seg.dd.wac.202510.202609.asc"
OUT = ROOT / "data" / "clean"
WEEKS_IN_FILE = 365 / 7  # the file covers 12 months

# A route counts as "real" in the game if it averages at least this many
# scheduled flights per week across the year (keeps one-off charters out,
# keeps seasonal routes in).
MIN_FLIGHTS_PER_WEEK = 1

# Column order of Data Bank 28DS (verified against known routes such as
# ATL-LGA at ~131 gate-to-gate minutes and LAX-JFK at ~317).
NAMES = ("year,month,origin,origin_city_market,origin_wac,origin_city,dest,"
         "dest_city_market,dest_wac,dest_city,carrier,carrier_entity,carrier_group,"
         "distance,service_class,aircraft_group,aircraft_type,aircraft_config,"
         "departures_performed,departures_scheduled,payload_lbs,seats,passengers,"
         "freight_lbs,mail_lbs,ramp_minutes,air_minutes,carrier_wac,_blank").split(",")
TEXT = {"origin", "origin_city", "dest", "dest_city", "carrier", "carrier_entity",
        "service_class", "aircraft_type", "_blank"}
TYPES = {n: ("VARCHAR" if n in TEXT else "BIGINT") for n in NAMES}

con = duckdb.connect(str(ROOT / "data" / "project.duckdb"))
con.execute(f"""
CREATE OR REPLACE TABLE t100_segment AS
SELECT * EXCLUDE (_blank)
FROM read_csv('{RAW}', delim='|', header=false, columns={TYPES}, quote='')
""")

con.execute(f"""
CREATE OR REPLACE TABLE routes_all AS
SELECT
    origin, dest,
    ANY_VALUE(origin_city) AS origin_city,
    ANY_VALUE(dest_city)   AS dest_city,
    ANY_VALUE(distance)    AS miles,
    ROUND(SUM(departures_scheduled) / {WEEKS_IN_FILE}, 1)            AS flights_per_week,
    ROUND(SUM(ramp_minutes) / NULLIF(SUM(departures_performed), 0))  AS gate_to_gate_min,
    ROUND(SUM(air_minutes)  / NULLIF(SUM(departures_performed), 0))  AS air_min,
    SUM(seats)       AS seats_year,
    SUM(passengers)  AS passengers_year,
    ROUND(SUM(passengers) / NULLIF(SUM(seats), 0), 3)                AS load_factor,
    COUNT(DISTINCT carrier) AS n_airlines,
    STRING_AGG(DISTINCT carrier, ';' ORDER BY carrier) AS airlines,
    COUNT(DISTINCT month)   AS months_served
FROM t100_segment
WHERE service_class = 'F'          -- scheduled passenger service
  AND departures_performed > 0
GROUP BY origin, dest
""")

# Map airports to game cities using the airports column in cities.csv.
con.execute(f"""
CREATE OR REPLACE TABLE city_airports AS
SELECT city || ', ' || state AS city_id, UNNEST(STRING_SPLIT(airports, ';')) AS airport
FROM read_csv_auto('{ROOT / 'cities.csv'}')
""")

con.execute(f"""
CREATE OR REPLACE TABLE routes_game AS
SELECT o.city_id AS origin_city_id, d.city_id AS dest_city_id, r.*
FROM routes_all r
JOIN city_airports o ON o.airport = r.origin
JOIN city_airports d ON d.airport = r.dest
WHERE r.flights_per_week >= {MIN_FLIGHTS_PER_WEEK}
  AND o.city_id <> d.city_id
ORDER BY origin_city_id, dest_city_id
""")

con.execute(f"COPY routes_all  TO '{OUT / 'flight_routes_all.csv'}'  (HEADER)")
con.execute(f"COPY routes_game TO '{OUT / 'flight_routes_game.csv'}' (HEADER)")

print(con.sql("SELECT COUNT(*) AS all_us_routes FROM routes_all"))
print(con.sql("""SELECT COUNT(*) AS game_routes,
                        COUNT(DISTINCT origin_city_id || '>' || dest_city_id) AS game_city_pairs
                 FROM routes_game"""))
