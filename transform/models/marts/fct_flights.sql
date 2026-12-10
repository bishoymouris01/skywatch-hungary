-- One row per flight seen in the Hungary box, for the last `marts_window_days` local days of data.
-- The full history lives in int_flights; summaries that keep it (airline share, rare aircraft)
-- read from there.

select *
from {{ ref('int_flights') }}
where {{ in_marts_window('flight_date_local') }}
