"""
Step 5: City-to-city train trips from Amtrak's schedule (GTFS).

For every train, every pair of stops on it (A before B) is a possible
trip: you board at A and ride to B. We keep the pairs where both stations
belong to game cities, then summarize per city pair:
  - typical (median) ride time
  - fastest ride time
  - trains per week (in a typical mid-January week)

Output: data/clean/train_routes_game.csv
"""
from pathlib import Path
import duckdb

ROOT = Path(__file__).resolve().parent.parent
GTFS = ROOT / "data" / "raw" / "amtrak_gtfs"
OUT = ROOT / "data" / "clean"
SAMPLE_DATE = "20270113"  # same typical week used in match_amtrak.py

con = duckdb.connect(str(ROOT / "data" / "project.duckdb"))
for t in ["stop_times", "trips", "routes", "calendar"]:
    con.execute(f"CREATE OR REPLACE TABLE gtfs_{t} AS SELECT * FROM read_csv_auto('{GTFS / (t + '.txt')}', all_varchar=true)")
con.execute(f"CREATE OR REPLACE TABLE city_stations AS SELECT * FROM read_csv_auto('{OUT / 'city_amtrak_stations.csv'}')")

con.execute(f"""
CREATE OR REPLACE TABLE train_routes_game AS
WITH
-- GTFS times can pass 24:00:00 on overnight trains, so convert to minutes.
raw_stops AS (
    SELECT st.trip_id, st.stop_id, CAST(st.stop_sequence AS INT) AS seq,
           CAST(SPLIT_PART(st.arrival_time, ':', 1) AS INT) * 60 + CAST(SPLIT_PART(st.arrival_time, ':', 2) AS INT)   AS arr_min,
           CAST(SPLIT_PART(st.departure_time, ':', 1) AS INT) * 60 + CAST(SPLIT_PART(st.departure_time, ':', 2) AS INT) AS dep_min,
           r.route_long_name AS train,
           CAST(c.monday AS INT) + CAST(c.tuesday AS INT) + CAST(c.wednesday AS INT) + CAST(c.thursday AS INT)
             + CAST(c.friday AS INT) + CAST(c.saturday AS INT) + CAST(c.sunday AS INT) AS days_per_week
    FROM gtfs_stop_times st
    JOIN gtfs_trips t    ON t.trip_id = st.trip_id
    JOIN gtfs_routes r   ON r.route_id = t.route_id
    JOIN gtfs_calendar c ON c.service_id = t.service_id
    WHERE r.route_type = '2'
      AND '{SAMPLE_DATE}' BETWEEN c.start_date AND c.end_date
),
-- DATA FIX: in 41 of Amtrak's ~2,540 trips, every stop from a certain
-- point on is stamped 24 hours late (e.g. Portland 9:45 -> Seattle
-- "37:10"). Root cause: the Vancouver, WA station (VAN) is tagged with
-- Canada's America/Vancouver time zone, and the jump happens there on all
-- 32 trains that stop at it (the other 9 are Thruway buses, not used).
-- No real train goes 20+ hours between consecutive stops, so a gap that
-- big is treated as this error and 24 hours are subtracted from that stop
-- onward. VAN's own times are also ~1 hour off, so VAN is excluded (it is
-- not a game city; Portland's main station is 7 miles away). Rides that
-- still come out impossible (<= 0 minutes) are dropped further down.
gaps AS (
    SELECT *, CASE WHEN arr_min - LAG(dep_min) OVER (PARTITION BY trip_id ORDER BY seq) >= 1200
                   THEN 1 ELSE 0 END AS day_jump
    FROM raw_stops
),
stops AS (
    SELECT * EXCLUDE (arr_min, dep_min, day_jump),
           arr_min - 1440 * SUM(day_jump) OVER w AS arr_min,
           dep_min - 1440 * SUM(day_jump) OVER w AS dep_min
    FROM gaps
    WINDOW w AS (PARTITION BY trip_id ORDER BY seq ROWS UNBOUNDED PRECEDING)
),
-- Attach the game city (a station near two cities counts for both).
-- access_min: time to get between the city center and the station,
-- assumed at 2 minutes per mile (about 30 mph in city traffic).
city_stops AS (
    SELECT s.*, cs.city || ', ' || cs.state AS city_id,
           ROUND(cs.miles_from_city * 2) AS access_min
    FROM stops s JOIN city_stations cs ON cs.station_code = s.stop_id
    WHERE s.stop_id <> 'VAN'  -- bad time zone in source data, see above
),
-- Every boarding/alighting pair on the same train.
rides AS (
    SELECT a.city_id AS origin_city_id, b.city_id AS dest_city_id,
           a.stop_id AS from_station, b.stop_id AS to_station,
           a.trip_id, a.train, a.days_per_week,
           b.arr_min - a.dep_min AS ride_min,
           a.access_min + b.access_min AS access_min
    FROM city_stops a
    JOIN city_stops b ON a.trip_id = b.trip_id AND a.seq < b.seq
    WHERE a.city_id <> b.city_id
),
-- One ride per train per city pair: the station combination with the
-- shortest center-to-center time (ride + getting to/from the stations).
best_per_trip AS (
    SELECT * FROM rides
    WHERE ride_min > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY origin_city_id, dest_city_id, trip_id
                               ORDER BY ride_min + access_min) = 1
)
SELECT origin_city_id, dest_city_id,
       MEDIAN(ride_min)::INT          AS typical_ride_min,
       MIN(ride_min)                  AS fastest_ride_min,
       MEDIAN(access_min)::INT        AS station_access_min,
       SUM(days_per_week)             AS trains_per_week,
       STRING_AGG(DISTINCT train, '; ') AS trains,
       MODE(from_station) AS main_from_station,
       MODE(to_station)   AS main_to_station
FROM best_per_trip
WHERE ride_min > 0
GROUP BY ALL
ORDER BY origin_city_id, dest_city_id
""")
con.execute(f"COPY train_routes_game TO '{OUT / 'train_routes_game.csv'}' (HEADER)")

print(con.sql("SELECT COUNT(*) AS train_city_pairs FROM train_routes_game"))
print(con.sql("""SELECT origin_city_id, dest_city_id, typical_ride_min, fastest_ride_min, trains_per_week, trains
                 FROM train_routes_game
                 WHERE (origin_city_id, dest_city_id) IN (('New York, NY','Boston, MA'), ('Chicago, IL','Milwaukee, WI'),
                       ('Chicago, IL','Champaign, IL'), ('Chicago, IL','Denver, CO'), ('Seattle, WA','Portland, OR'),
                       ('New York, NY','Washington, DC'))"""))
