{{
    config(
        materialized='incremental',
        unique_key=['hotel_key', 'stay_date', 'room_type_key'],
        incremental_strategy='merge',
        on_schema_change='append_new_columns',
        tags=['revenue', 'critical-path']
    )
}}

/*
    Agrégat quotidien de revenu au grain (établissement, nuit, type de chambre).

    Deux points essentiels :
      1. On filtre sur is_excluded = false. L'exclusion est LOGIQUE : les lignes
         exclues restent physiquement présentes et auditables (règle R1).
      2. ADR, taux d'occupation et RevPAR sont des mesures NON ADDITIVES. Elles
         sont calculées comme SUM(numérateur)/SUM(dénominateur), jamais comme la
         moyenne d'un ratio. Le test singulier assert_revpar_identity vérifie
         l'égalité RevPAR = ADR × occupation, qui attrape la quasi-totalité des
         erreurs de jointure sur l'inventaire.
*/

with nights as (

    select
        hotel_key,
        stay_date,
        room_type_key,
        channel_key,
        amt_room_revenue_eur,
        amt_net_revenue_eur
    from {{ ref('fct_room_night') }}
    where is_excluded = false
    {% if is_incremental() %}
      and {{ dataplatform.incremental_window('stay_date') }}
    {% endif %}

),

capacity as (

    select
        hotel_key,
        room_type_key,
        stay_date,
        n_rooms_available
    from {{ ref('fct_inventory_daily') }}
    {% if is_incremental() %}
    where {{ dataplatform.incremental_window('stay_date') }}
    {% endif %}

),

aggregated as (

    select
        n.hotel_key,
        n.stay_date,
        n.room_type_key,

        count(*)                            as n_room_nights_sold,
        max(c.n_rooms_available)             as n_rooms_available,
        sum(n.amt_room_revenue_eur)         as amt_room_revenue_eur,
        sum(n.amt_net_revenue_eur)          as amt_net_revenue_eur,
        count(distinct n.channel_key)       as n_active_channels

    from nights as n
    left join capacity as c
        on  n.hotel_key     = c.hotel_key
        and n.room_type_key = c.room_type_key
        and n.stay_date     = c.stay_date
    group by 1, 2, 3

)

select
    hotel_key,
    stay_date,
    room_type_key,
    n_room_nights_sold,
    n_rooms_available,
    amt_room_revenue_eur,
    amt_net_revenue_eur,
    n_active_channels,

    {{ dataplatform.safe_divide('amt_room_revenue_eur', 'n_room_nights_sold', 2) }} as adr_eur,
    {{ dataplatform.safe_divide('n_room_nights_sold', 'n_rooms_available', 4) }}    as occupancy_rate,
    {{ dataplatform.safe_divide('amt_room_revenue_eur', 'n_rooms_available', 2) }}  as revpar_eur,

    {{ dbt.current_timestamp() }} as _transformed_at,
    '{{ invocation_id }}'         as _dbt_invocation_id

from aggregated
