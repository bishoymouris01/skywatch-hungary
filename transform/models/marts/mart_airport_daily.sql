-- Daily arrivals and departures at LHBP and LHDC from OpenSky's batch flight data.

select
    query_date                                            as date_utc,
    airport,
    count(*) filter (where direction = 'arrival')         as arrivals,
    count(*) filter (where direction = 'departure')       as departures,
    count(*)                                              as movements,
    count(distinct other_airport)                         as connected_airports,
    count(distinct icao24)                                as unique_aircraft
from {{ ref('stg_airport_flights') }}
group by all
