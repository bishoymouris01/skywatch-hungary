{#- Unit conversions used in staging. Raw data keeps OpenSky's SI units. -#}

{% macro m_to_ft(col) -%}
    ({{ col }} * 3.280839895)
{%- endmacro %}

{% macro ms_to_knots(col) -%}
    ({{ col }} * 1.943844492)
{%- endmacro %}

{% macro ms_to_fpm(col) -%}
    ({{ col }} * 196.8503937)
{%- endmacro %}

{#- Great-circle distance in km between two lat/lon points (haversine). -#}
{% macro haversine_km(lat1, lon1, lat2, lon2) -%}
    (2 * 6371.0 * asin(sqrt(
        pow(sin(radians({{ lat2 }} - {{ lat1 }}) / 2), 2)
        + cos(radians({{ lat1 }})) * cos(radians({{ lat2 }}))
          * pow(sin(radians({{ lon2 }} - {{ lon1 }}) / 2), 2)
    )))
{%- endmacro %}

{#- Convert a UTC timestamptz to Hungarian local time (CET/CEST). -#}
{% macro to_budapest(col) -%}
    timezone('Europe/Budapest', {{ col }})
{%- endmacro %}
