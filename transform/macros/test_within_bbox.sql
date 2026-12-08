{#-
  Generic test: every row's coordinates fall inside a bounding box.
  Defaults to the Hungary box the ingest job queries. Fails on rows outside it.
-#}
{% test within_bbox(model, lat_column='latitude', lon_column='longitude',
                    lamin=45.7, lamax=48.6, lomin=16.1, lomax=22.9) %}

select *
from {{ model }}
where {{ lat_column }} not between {{ lamin }} and {{ lamax }}
   or {{ lon_column }} not between {{ lomin }} and {{ lomax }}

{% endtest %}
