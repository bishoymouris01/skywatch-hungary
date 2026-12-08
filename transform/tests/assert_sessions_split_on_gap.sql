-- Sessionization invariant: inside one flight, consecutive pings are never more than
-- `session_gap_minutes` apart. Returns offending pings.

select flight_id, snapshot_ts, previous_snapshot_ts
from {{ ref('int_pings_sessionized') }}
where is_new_flight = 0
  and snapshot_ts - previous_snapshot_ts > interval '{{ var("session_gap_minutes") }} minutes'
