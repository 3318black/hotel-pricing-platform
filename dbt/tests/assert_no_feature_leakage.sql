-- Règle R4 : aucune feature ne peut utiliser d'information postérieure à
-- snapshot_date. Une seule violation suffit à produire un MAE artificiellement
-- excellent en test et catastrophique en production.

select
    hotel_key,
    stay_date,
    room_type_key,
    snapshot_date,
    'competitor_adr_eur relevé après snapshot_date' as violation
from {{ ref('mart_ml_features') }}
where competitor_rate_snapshot_date > snapshot_date

union all

select
    hotel_key,
    stay_date,
    room_type_key,
    snapshot_date,
    'sold_ly issu d''une date >= stay_date - yoy_offset' as violation
from {{ ref('mart_ml_features') }}
where sold_ly_source_date >= stay_date - {{ var('yoy_offset_days') }} + 1
