-- Every trail must have one timestamp per point, in increasing order (deck.gl requirement).

select flight_id, run_no
from {{ ref('mart_flight_paths') }}
where len(path) <> len(timestamps)
   or timestamps <> list_sort(timestamps)
