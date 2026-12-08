-- Flights over Hungary per airline and local date, with the airline's share of that day.

with daily as (

    select
        flight_date_local                   as date_local,
        airline_name,
        any_value(airline_icao)             as airline_icao,
        count(*)                            as flights,
        count(*) filter (where movement_type = 'overflight')   as overflights
    from {{ ref('fct_flights') }}
    where touched_hungary
    group by all

)

select
    *,
    flights / sum(flights) over (partition by date_local)  as share_of_day
from daily
