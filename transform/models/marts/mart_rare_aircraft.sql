-- Notable aircraft: types on the rare list, plus any type seen on 2 or fewer flights in the
-- 30 days before the latest data.

with flights as (

    -- int_flights, not fct_flights: the 30-day count needs more than the 21-day window.
    select * from {{ ref('int_flights') }}
    where typecode is not null

),

window_bounds as (

    select max(first_seen_ts) - interval 30 day as since from flights

),

type_counts as (

    select typecode, count(*) as flights_30d
    from flights
    where first_seen_ts >= (select since from window_bounds)
    group by typecode

)

select
    f.flight_id,
    f.first_seen_ts,
    f.flight_date_local,
    f.icao24,
    f.registration,
    f.callsign,
    f.airline_name,
    f.operator,
    f.typecode,
    f.type_name,
    f.aircraft_category,
    f.movement_type,
    f.max_altitude_ft,
    tc.flights_30d                                            as type_flights_30d,
    coalesce(r.rare_reason, 'Seen on only ' || tc.flights_30d || ' flight(s) in 30 days')
                                                              as rare_reason,
    r.typecode is not null                                    as on_rare_list
from flights as f
join type_counts as tc using (typecode)
left join {{ ref('rare_types') }} as r using (typecode)
where f.first_seen_ts >= (select since from window_bounds)
  and (r.typecode is not null or tc.flights_30d <= 2)
