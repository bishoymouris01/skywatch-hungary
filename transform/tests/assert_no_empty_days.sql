-- Row-count sanity check: once data exists, every UTC day between the first and the last
-- snapshot must have at least one position report. Returns the missing days.
-- Severity warn: a multi-hour OpenSky or GitHub outage should be visible, but should not stop
-- the marts from refreshing.
{{ config(severity='warn') }}

with days as (

    select distinct cast(snapshot_ts as date) as day
    from {{ ref('stg_states') }}

),

expected as (

    select cast(unnest(generate_series(min(day), max(day), interval 1 day)) as date) as day
    from days

)

select e.day as missing_day
from expected as e
left join days as d using (day)
where d.day is null
