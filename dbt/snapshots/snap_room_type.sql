{% snapshot snap_room_type %}
{{
    config(
        target_schema='snapshots',
        unique_key="hotel_id || '|' || room_type_source_id",
        strategy='check',
        check_cols=[
            'room_type_name', 'room_category_key', 'max_occupancy',
            'n_rooms_of_type', 'base_price_eur', 'marginal_cost_eur', 'has_sea_view'
        ],
        invalidate_hard_deletes=True
    )
}}

/*
    SCD Type 2 sur les types de chambre.

    strategy='check' plutôt que 'timestamp' : la majorité des PMS n'expose pas
    de updated_at fiable sur le référentiel des chambres.

    invalidate_hard_deletes=True : quand un type de chambre disparaît de la
    source, la version courante est FERMÉE — la ligne n'est pas supprimée
    (règle R1).

    Attention à n_rooms_of_type : une rénovation qui change la capacité modifie
    l'interprétation de tous les taux d'occupation historiques. C'est
    précisément pour cela que cet attribut est en SCD2 et non écrasé.
*/

select
    hotel_id,
    room_type_source_id,
    room_type_name,
    room_category_key,
    max_occupancy,
    n_rooms_of_type,
    base_price_eur,
    marginal_cost_eur,
    has_sea_view
from {{ ref('int_room_types__conformed') }}

{% endsnapshot %}
