-- Arrivals and departures at the focus airports, one row per (flight, airport, direction).

with source as (

    select * from {{ source('raw', 'airport_flights') }}

),

cleaned as (

    select
        lower(trim(icao24))                       as icao24,
        nullif(upper(trim(callsign)), '')         as callsign,
        upper(query_airport)                      as airport,
        direction,
        to_timestamp(firstSeen)                   as first_seen_ts,
        to_timestamp(lastSeen)                    as last_seen_ts,
        nullif(upper(estDepartureAirport), '')    as departure_airport,
        nullif(upper(estArrivalAirport), '')      as arrival_airport,
        case direction
            when 'arrival' then nullif(upper(estDepartureAirport), '')
            else nullif(upper(estArrivalAirport), '')
        end                                       as other_airport,
        -- The movement time at the focus airport: landing for arrivals, take-off for departures.
        case direction
            when 'arrival' then to_timestamp(lastSeen)
            else to_timestamp(firstSeen)
        end                                       as movement_ts,
        cast("date" as date)                      as query_date,
        fetched_at

    from source
    where icao24 is not null

)

select
    icao24 || '-' || airport || '-' || direction || '-' || epoch(movement_ts)::bigint
        as airport_flight_id,
    *
from cleaned
qualify row_number() over (
    partition by icao24, airport, direction, movement_ts
    order by fetched_at desc
) = 1
