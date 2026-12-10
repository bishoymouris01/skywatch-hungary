-- The windowed marts hold at most `marts_window_days` local dates. Returns the offending marts.

with dates as (

    select 'fct_flights' as mart, count(distinct flight_date_local) as n_dates
    from {{ ref('fct_flights') }}
    union all
    select 'mart_corridors', count(distinct date_local) from {{ ref('mart_corridors') }}
    union all
    select 'mart_altitude_distribution', count(distinct date_local)
    from {{ ref('mart_altitude_distribution') }}

)

select *
from dates
where n_dates > {{ var('marts_window_days') }}
