-- Label each ping with a flight phase and whether it is inside Hungary's border.
--
-- Phase rules (thresholds are dbt vars, defaults shown):
--   ground   on_ground flag set by the transponder
--   climb    vertical rate  > +500 ft/min
--   descent  vertical rate  < -500 ft/min
--   cruise   everything else (level flight at any altitude, or unknown vertical rate)
--
-- The query bbox also covers parts of AT, SK, UA, RO, RS, HR and SI (Vienna airport is inside
-- it), so `in_hungary` uses a simplified Natural Earth border polygon (seed hungary_border).

with pings as (

    select * from {{ ref('int_pings_sessionized') }}

),

border as (

    select ST_GeomFromText(border_wkt) as geom
    from {{ ref('hungary_border') }}
    where country_code = 'HU'

)

select
    p.flight_id,
    p.icao24,
    p.flight_seq,
    p.snapshot_ts,
    p.callsign,
    p.latitude,
    p.longitude,
    p.altitude_ft,
    p.ground_speed_kt,
    p.track_deg,
    p.vertical_rate_fpm,
    p.on_ground,
    p.squawk,
    case
        when p.on_ground then 'ground'
        when p.vertical_rate_fpm > {{ var('climb_fpm') }} then 'climb'
        when p.vertical_rate_fpm < {{ var('descent_fpm') }} then 'descent'
        else 'cruise'
    end                                                     as phase,
    ST_Contains(b.geom, ST_Point(p.longitude, p.latitude))  as in_hungary

from pings as p
cross join border as b
