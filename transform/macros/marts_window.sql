{#-
  Rolling window for the large marts: true for the last `marts_window_days` local
  (Europe/Budapest) dates of data, counting the latest date. Anchored on the newest ping rather
  than on now(), so a fixed dataset such as data/sample/ always keeps its rows.
-#}
{% macro in_marts_window(local_date) -%}
    {{ local_date }} > (
        select cast(max({{ to_budapest('snapshot_ts') }}) as date)
        from {{ ref('int_flight_phases') }}
    ) - {{ var('marts_window_days') }}
{%- endmacro %}
