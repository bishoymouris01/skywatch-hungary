-- Aircraft reference with a simple category used across the dashboard.
--
-- Category comes from the typecode seed first. For unknown typecodes we fall back to the ICAO
-- aircraft class from the OpenSky database (H* = helicopter; L1P/L2P/L1T = general aviation).

with aircraft as (

    select * from {{ source('raw', 'aircraft') }}

),

types as (

    select * from {{ ref('aircraft_type_categories') }}

)

select
    a.icao24,
    a.registration,
    upper(a.typecode)                                     as typecode,
    coalesce(t.type_name, nullif(trim(coalesce(a.manufacturer_name, '') || ' ' || coalesce(a.model, '')), ''))
                                                          as type_name,
    a.manufacturer_name,
    a.model,
    a.operator,
    upper(a.operator_icao)                                as operator_icao,
    a.owner,
    a.icao_aircraft_class,
    coalesce(
        t.aircraft_category,
        case
            when a.icao_aircraft_class like 'H%' then 'helicopter'
            when a.icao_aircraft_class in ('L1P', 'L2P', 'L1T', 'A1P') then 'ga'
            when a.category_description ilike '%rotorcraft%' then 'helicopter'
            when a.category_description ilike 'light%' then 'ga'
            when a.typecode is null then 'unknown'
            else 'other'
        end
    )                                                     as aircraft_category

from aircraft as a
left join types as t
    on upper(a.typecode) = t.typecode
qualify row_number() over (partition by a.icao24 order by a.typecode nulls last) = 1
