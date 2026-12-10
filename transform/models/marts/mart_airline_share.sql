-- Flights over Hungary per airline and local date, with the airline's share of that day.
-- Full history (from int_flights, not the windowed fct_flights): it is small and shows trends.

with daily as (

    select
        flight_date_local                   as date_local,
        airline_name,
        any_value(airline_icao)             as airline_icao,
        count(*)                            as flights,
        count(*) filter (where movement_type = 'overflight')   as overflights
    from {{ ref('int_flights') }}
    where touched_hungary
    group by all

)

select
    *,
    flights / sum(flights) over (partition by date_local)  as share_of_day
from daily
