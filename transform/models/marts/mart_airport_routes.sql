-- Origins (for arrivals) and destinations (for departures) of LHBP/LHDC flights per day.

select
    f.query_date                                          as date_utc,
    f.airport,
    f.direction,
    coalesce(f.other_airport, 'unknown')                  as other_airport,
    a.airport_name                                        as other_airport_name,
    a.city                                                as other_city,
    a.country                                             as other_country,
    count(*)                                              as flights
from {{ ref('stg_airport_flights') }} as f
left join {{ ref('airports') }} as a
    on a.icao_code = f.other_airport
group by all
