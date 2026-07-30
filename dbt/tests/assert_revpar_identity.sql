-- L'identité RevPAR = ADR × taux d'occupation doit tenir à 0,01 € près.
-- C'est le premier test à écrire : il attrape la quasi-totalité des erreurs de
-- jointure sur l'inventaire, qui sinon passent inaperçues parce que les chiffres
-- produits restent plausibles.

select
    hotel_key,
    stay_date,
    room_type_key,
    revpar_eur,
    adr_eur,
    occupancy_rate,
    abs(revpar_eur - (adr_eur * occupancy_rate)) as ecart
from {{ ref('mart_revenue__daily') }}
where adr_eur is not null
  and occupancy_rate is not null
  and revpar_eur is not null
  and abs(revpar_eur - (adr_eur * occupancy_rate)) > 0.01
