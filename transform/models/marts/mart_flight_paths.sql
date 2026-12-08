-- Trails for the animated map (deck.gl TripsLayer), last `flight_path_days` days of data.
--
-- One row per run of consecutive pings in the same phase, so trails can be colored by phase;
-- each run also gets the first point of the next run, so a flight's trail stays connected.
-- path = list of [lon, lat, altitude_m]; timestamps = Unix seconds per point.

with recent as (

    select *
    from {{ ref('int_flight_phases') }}
    where snapshot_ts >= (select max(snapshot_ts) from {{ ref('int_flight_phases') }})
                         - interval '{{ var("flight_path_days") }} days'

),

sequenced as (

    select
        *,
        lead(longitude)   over by_flight as next_longitude,
        lead(latitude)    over by_flight as next_latitude,
        lead(altitude_ft) over by_flight as next_altitude_ft,
        lead(snapshot_ts) over by_flight as next_snapshot_ts,
        lag(phase)        over by_flight as previous_phase
    from recent
    window by_flight as (partition by flight_id order by snapshot_ts)

),

runs as (

    select
        *,
        sum(case when previous_phase is distinct from phase then 1 else 0 end) over (
            partition by flight_id order by snapshot_ts
            rows between unbounded preceding and current row
        ) as run_no
    from sequenced

),

ranked as (

    select
        *,
        row_number() over (partition by flight_id, run_no order by snapshot_ts desc) as rn_desc
    from runs

),

aggregated as (

    select
        flight_id,
        run_no,
        any_value(phase)                                                        as phase,
        list([longitude, latitude, coalesce(altitude_ft, 0) * 0.3048]
             order by snapshot_ts)                                              as points,
        list(epoch(snapshot_ts)::bigint order by snapshot_ts)                   as point_ts,
        max(next_longitude)   filter (where rn_desc = 1)                        as end_longitude,
        max(next_latitude)    filter (where rn_desc = 1)                        as end_latitude,
        max(next_altitude_ft) filter (where rn_desc = 1)                        as end_altitude_ft,
        max(next_snapshot_ts) filter (where rn_desc = 1)                        as end_ts
    from ranked
    group by flight_id, run_no

),

paths as (

    select
        flight_id,
        run_no,
        phase,
        case when end_ts is null then points
             else list_append(points, [end_longitude, end_latitude,
                                       coalesce(end_altitude_ft, 0) * 0.3048])
        end                                                                    as path,
        case when end_ts is null then point_ts
             else list_append(point_ts, epoch(end_ts)::bigint)
        end                                                                    as timestamps
    from aggregated

)

select
    p.flight_id,
    p.run_no,
    p.phase,
    p.path,
    p.timestamps,
    f.icao24,
    f.callsign,
    f.airline_name,
    f.typecode,
    f.type_name,
    f.aircraft_category,
    f.movement_type,
    f.max_altitude_ft,
    f.avg_ground_speed_kt,
    f.first_seen_ts
from paths as p
join {{ ref('fct_flights') }} as f using (flight_id)
where len(p.path) >= 2
