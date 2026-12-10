-- One row per flight seen in the Hungary box, with airline, aircraft and movement type, over the
-- full history. fct_flights is the published copy, cut to the rolling `marts_window_days` window.
--
-- Movement type uses OpenSky's batch arrival/departure data (available the next day) when it
-- matches; otherwise a proximity heuristic from int_flight_segments. Flights that never came near
-- LHBP/LHDC but were on the ground or below 3,000 ft are `other_low_level` (other airports such
-- as Vienna, airfields, low-level GA); everything else is an `overflight`.
--
-- Ground-only sessions (tugs, fuel trucks, parked aircraft with the transponder on) are not
-- flights and are excluded here; they remain in int_flight_segments.

with segments as (

    select * from {{ ref('int_flight_segments') }}
    where n_airborne_pings > 0

),

aircraft as (

    select * from {{ ref('stg_aircraft') }}

),

airlines as (

    select * from {{ ref('airlines') }}

),

airport_flights as (

    select * from {{ ref('stg_airport_flights') }}

),

-- Match OpenSky's arrival/departure records to our sessions by aircraft and time.
-- Sampling is every ~10 min, so allow slack around the first/last ping.
api_arrival as (

    select
        s.flight_id,
        arg_min(af.airport, abs(epoch(af.movement_ts) - epoch(s.last_seen_ts)))       as airport,
        arg_min(af.other_airport, abs(epoch(af.movement_ts) - epoch(s.last_seen_ts))) as origin
    from segments as s
    join airport_flights as af
        on af.icao24 = s.icao24
       and af.direction = 'arrival'
       and af.movement_ts between s.first_seen_ts - interval 30 minute
                              and s.last_seen_ts + interval 45 minute
    group by s.flight_id

),

api_departure as (

    select
        s.flight_id,
        arg_min(af.airport, abs(epoch(af.movement_ts) - epoch(s.first_seen_ts)))       as airport,
        arg_min(af.other_airport, abs(epoch(af.movement_ts) - epoch(s.first_seen_ts))) as destination
    from segments as s
    join airport_flights as af
        on af.icao24 = s.icao24
       and af.direction = 'departure'
       and af.movement_ts between s.first_seen_ts - interval 45 minute
                              and s.last_seen_ts + interval 30 minute
    group by s.flight_id

),

enriched as (

    select
        s.*,
        regexp_extract(s.callsign, '^([A-Z]{3})[0-9]', 1)          as callsign_prefix,
        a.registration,
        a.typecode,
        a.type_name,
        a.manufacturer_name,
        a.operator,
        a.operator_icao,
        coalesce(a.aircraft_category, 'unknown')                   as aircraft_category,
        arr.airport                                                as api_arrival_airport,
        arr.origin                                                 as origin_airport,
        dep.airport                                                as api_departure_airport,
        dep.destination                                            as destination_airport
    from segments as s
    left join aircraft as a on a.icao24 = s.icao24
    left join api_arrival as arr on arr.flight_id = s.flight_id
    left join api_departure as dep on dep.flight_id = s.flight_id

),

classified as (

    select
        e.*,
        coalesce(e.api_arrival_airport, e.heuristic_arrival_airport)       as arrival_airport,
        coalesce(e.api_departure_airport, e.heuristic_departure_airport)   as departure_airport
    from enriched as e

)

select
    c.flight_id,
    c.icao24,
    c.callsign,
    -- Airline: ICAO callsign prefix (e.g. WZZ1234 -> WZZ), else the registered operator.
    coalesce(al_cs.icao_code, al_op.icao_code, nullif(c.callsign_prefix, ''))   as airline_icao,
    coalesce(al_cs.airline_name, al_op.airline_name, nullif(c.callsign_prefix, ''),
             'Private / other')                                                 as airline_name,
    c.registration,
    c.typecode,
    c.type_name,
    c.manufacturer_name,
    c.operator,
    c.aircraft_category,
    c.first_seen_ts,
    c.last_seen_ts,
    cast(c.first_seen_ts as date)                                  as flight_date_utc,
    cast({{ to_budapest('c.first_seen_ts') }} as date)             as flight_date_local,
    c.duration_min,
    c.n_pings,
    c.entry_latitude,
    c.entry_longitude,
    c.exit_latitude,
    c.exit_longitude,
    c.max_altitude_ft,
    c.min_altitude_ft,
    c.avg_ground_speed_kt,
    c.max_ground_speed_kt,
    c.n_pings_in_hungary > 0                                       as touched_hungary,
    c.n_pings_in_hungary,
    c.hungary_observed_min,
    c.arrival_airport,
    c.departure_airport,
    c.origin_airport,
    c.destination_airport,
    case
        when c.arrival_airport is not null and c.departure_airport is not null
            then 'arrival_departure'
        when c.arrival_airport is not null then 'arrival'
        when c.departure_airport is not null then 'departure'
        when c.was_on_ground or c.min_altitude_ft < 3000 then 'other_low_level'
        else 'overflight'
    end                                                            as movement_type,
    case
        when c.api_arrival_airport is not null or c.api_departure_airport is not null
            then 'opensky_flights'
        when c.heuristic_arrival_airport is not null or c.heuristic_departure_airport is not null
            then 'heuristic'
    end                                                            as movement_source

from classified as c
left join airlines as al_cs on al_cs.icao_code = c.callsign_prefix
left join airlines as al_op on al_op.icao_code = c.operator_icao
