-- Airborne traffic over Hungary (inside the border) per local date and hour.

select
    cast({{ to_budapest('snapshot_ts') }} as date)        as date_local,
    hour({{ to_budapest('snapshot_ts') }})                as hour_local,
    count(distinct flight_id)                             as flights,
    count(distinct icao24)                                as aircraft,
    count(*)                                              as pings,
    count(distinct snapshot_ts)                           as snapshots,
    round(avg(altitude_ft))                               as avg_altitude_ft
from {{ ref('int_flight_phases') }}
where in_hungary
  and not on_ground
group by all
