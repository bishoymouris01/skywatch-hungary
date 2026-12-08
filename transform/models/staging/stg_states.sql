-- One cleaned position report per aircraft per snapshot, in aviation units.

with source as (

    select * from {{ source('raw', 'states') }}

),

cleaned as (

    select
        lower(trim(icao24))                                    as icao24,
        nullif(upper(trim(callsign)), '')                      as callsign,
        origin_country,
        to_timestamp(snapshot_time)                            as snapshot_ts,
        to_timestamp(time_position)                            as position_ts,
        to_timestamp(last_contact)                             as last_contact_ts,
        snapshot_time - time_position                          as position_age_s,
        latitude,
        longitude,
        round({{ m_to_ft('baro_altitude') }})                  as baro_altitude_ft,
        round({{ m_to_ft('geo_altitude') }})                   as geo_altitude_ft,
        round({{ m_to_ft('coalesce(baro_altitude, geo_altitude)') }}) as altitude_ft,
        round({{ ms_to_knots('velocity') }}, 1)                as ground_speed_kt,
        true_track                                             as track_deg,
        round({{ ms_to_fpm('vertical_rate') }})                as vertical_rate_fpm,
        -- Ground if the transponder says so, or if it reports no altitude at all: surface
        -- vehicles (tugs, engine-run units) often broadcast "airborne" without an altitude.
        coalesce(on_ground, false)
            or coalesce(baro_altitude, geo_altitude) is null   as on_ground,
        squawk,
        coalesce(spi, false)                                   as spi,
        position_source,
        category                                               as adsb_category,
        fetched_at

    from source
    where latitude is not null
      and longitude is not null
      and icao24 is not null
      -- OpenSky can return a position that is minutes old; treat >5 min as stale.
      and coalesce(snapshot_time - time_position, 0) <= 300

)

select *
from cleaned
-- The same snapshot can be written twice (manual rerun); keep the freshest contact.
qualify row_number() over (
    partition by icao24, snapshot_ts
    order by last_contact_ts desc nulls last, fetched_at desc
) = 1
