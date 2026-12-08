-- Airborne pings over Hungary per 1,000 ft altitude band and flight phase.

select
    cast({{ to_budapest('snapshot_ts') }} as date)        as date_local,
    phase,
    cast(floor(altitude_ft / 1000) * 1000 as integer)     as altitude_band_ft,
    count(*)                                              as pings,
    count(distinct flight_id)                             as flights
from {{ ref('int_flight_phases') }}
where in_hungary
  and not on_ground
  and altitude_ft is not null
group by all
