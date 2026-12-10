-- Position density per H3 cell and local date: the busiest airways show up as hot cells.
-- Covers the whole query box (not just Hungary) so corridors are not cut at the border.
-- Last `marts_window_days` local days only (see the in_marts_window macro).

select
    cast({{ to_budapest('snapshot_ts') }} as date)                          as date_local,
    h3_latlng_to_cell_string(latitude, longitude, {{ var('h3_resolution') }}) as h3_cell,
    count(*)                                                               as pings,
    count(distinct flight_id)                                              as flights,
    avg(altitude_ft)                                                       as avg_altitude_ft,
    bool_or(in_hungary)                                                    as in_hungary
from {{ ref('int_flight_phases') }}
where not on_ground
  and {{ in_marts_window("cast(" ~ to_budapest('snapshot_ts') ~ " as date)") }}
group by all
