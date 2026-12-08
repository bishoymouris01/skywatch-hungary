-- Sessionization: assign every position report to a flight.
--
-- A ping starts a new flight when, for the same icao24,
--   * it is the first ping we have ever seen, or
--   * the previous ping is more than `session_gap_minutes` (default 20) older, or
--   * it is a take-off (previous ping on the ground, this one airborne) after at least
--     `min_ground_minutes` (default 10) on the ground. The minimum stops a flickering
--     on_ground flag during a landing roll from splitting one flight in two.
-- A running SUM over that 0/1 flag numbers the flights per aircraft.

with pings as (

    select * from {{ ref('stg_states') }}

),

with_previous as (

    select
        *,
        lag(snapshot_ts) over by_aircraft as previous_snapshot_ts,
        lag(on_ground)   over by_aircraft as previous_on_ground,
        max(case when not on_ground then snapshot_ts end) over (
            partition by icao24 order by snapshot_ts
            rows between unbounded preceding and 1 preceding
        )                                  as last_airborne_ts
    from pings
    window by_aircraft as (partition by icao24 order by snapshot_ts)

),

flagged as (

    select
        *,
        case
            when previous_snapshot_ts is null then 1
            when snapshot_ts - previous_snapshot_ts
                 > interval '{{ var("session_gap_minutes") }} minutes' then 1
            when previous_on_ground and not on_ground
                 and (last_airborne_ts is null
                      or snapshot_ts - last_airborne_ts
                         > interval '{{ var("min_ground_minutes") }} minutes') then 1
            else 0
        end as is_new_flight
    from with_previous

),

numbered as (

    select
        *,
        sum(is_new_flight) over (
            partition by icao24
            order by snapshot_ts
            rows between unbounded preceding and current row
        ) as flight_seq
    from flagged

)

select
    icao24 || '-' || strftime(
        min(snapshot_ts) over (partition by icao24, flight_seq), '%Y%m%dT%H%M%S'
    )                                             as flight_id,
    *
from numbered
