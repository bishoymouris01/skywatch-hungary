-- One row per sessionized flight: when and where it entered/left the box, altitude, duration,
-- and a proximity-based guess at a take-off from / landing at LHBP or LHDC.

with pings as (

    select * from {{ ref('int_flight_phases') }}

),

focus_airports as (

    select icao_code, latitude, longitude
    from {{ ref('airports') }}
    where is_focus

),

flights as (

    select
        flight_id,
        any_value(icao24)                                         as icao24,
        mode(callsign)                                            as callsign,
        min(snapshot_ts)                                          as first_seen_ts,
        max(snapshot_ts)                                          as last_seen_ts,
        count(*)                                                  as n_pings,
        arg_min(latitude, snapshot_ts)                            as entry_latitude,
        arg_min(longitude, snapshot_ts)                           as entry_longitude,
        arg_min(altitude_ft, snapshot_ts)                         as entry_altitude_ft,
        arg_min(phase, snapshot_ts)                               as entry_phase,
        arg_max(latitude, snapshot_ts)                            as exit_latitude,
        arg_max(longitude, snapshot_ts)                           as exit_longitude,
        arg_max(altitude_ft, snapshot_ts)                         as exit_altitude_ft,
        arg_max(phase, snapshot_ts)                               as exit_phase,
        max(altitude_ft)                                          as max_altitude_ft,
        min(altitude_ft)                                          as min_altitude_ft,
        avg(ground_speed_kt)                                      as avg_ground_speed_kt,
        max(ground_speed_kt)                                      as max_ground_speed_kt,
        bool_or(on_ground)                                        as was_on_ground,
        count(*) filter (where not on_ground)                     as n_airborne_pings,
        count(*) filter (where in_hungary)                        as n_pings_in_hungary,
        min(snapshot_ts) filter (where in_hungary)                as first_seen_in_hungary_ts,
        max(snapshot_ts) filter (where in_hungary)                as last_seen_in_hungary_ts
    from pings
    group by flight_id

),

-- Nearest focus airport to the first and last ping, if close and low enough.
endpoints as (

    select
        f.flight_id,
        a.icao_code,
        {{ haversine_km('f.entry_latitude', 'f.entry_longitude', 'a.latitude', 'a.longitude') }}
            as entry_distance_km,
        {{ haversine_km('f.exit_latitude', 'f.exit_longitude', 'a.latitude', 'a.longitude') }}
            as exit_distance_km,
        f.entry_altitude_ft,
        f.exit_altitude_ft,
        f.entry_phase,
        f.exit_phase
    from flights as f
    cross join focus_airports as a

),

heuristic as (

    select
        flight_id,
        arg_min(icao_code, entry_distance_km) filter (
            where entry_distance_km <= {{ var('airport_radius_km') }}
              and (entry_phase = 'ground'
                   or (entry_phase in ('climb', 'cruise')
                       and entry_altitude_ft <= {{ var('airport_max_altitude_ft') }}))
        ) as heuristic_departure_airport,
        arg_min(icao_code, exit_distance_km) filter (
            where exit_distance_km <= {{ var('airport_radius_km') }}
              and (exit_phase = 'ground'
                   or (exit_phase in ('descent', 'cruise')
                       and exit_altitude_ft <= {{ var('airport_max_altitude_ft') }}))
        ) as heuristic_arrival_airport
    from endpoints
    group by flight_id

)

select
    f.*,
    date_diff('second', f.first_seen_ts, f.last_seen_ts) / 60.0     as duration_min,
    date_diff('second', f.first_seen_in_hungary_ts, f.last_seen_in_hungary_ts) / 60.0
                                                                    as hungary_observed_min,
    h.heuristic_departure_airport,
    h.heuristic_arrival_airport
from flights as f
left join heuristic as h using (flight_id)
