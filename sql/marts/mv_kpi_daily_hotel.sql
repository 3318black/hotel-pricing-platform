-- Vue matérialisée de service. Gain mesuré sur banc de test : 4 200 ms → 35 ms.
-- L'index UNIQUE est obligatoire pour permettre REFRESH ... CONCURRENTLY, qui
-- ne verrouille pas les lecteurs — indispensable puisque des revenue managers
-- d'autres fuseaux consultent les dashboards pendant la fenêtre de traitement.

drop materialized view if exists marts.mv_kpi_daily_hotel;

create materialized view marts.mv_kpi_daily_hotel as
with sold as (
    select
        hotel_key,
        stay_date,
        count(*)                  as n_room_nights_sold,
        sum(amt_room_revenue_eur) as amt_room_revenue_eur,
        sum(amt_net_revenue_eur)  as amt_net_revenue_eur
      from gold.fct_room_night
     where not is_excluded
       and stay_date >= current_date - interval '400 days'
     group by 1, 2
),
avail as (
    select
        hotel_key,
        stay_date,
        sum(n_rooms_available) as n_rooms_available   -- additif ENTRE types de chambre
      from gold.fct_inventory_daily
     where stay_date >= current_date - interval '400 days'
     group by 1, 2
)
select
    a.hotel_key,
    a.stay_date,
    coalesce(s.n_room_nights_sold, 0)   as n_room_nights_sold,
    a.n_rooms_available,
    coalesce(s.amt_room_revenue_eur, 0) as amt_room_revenue_eur,
    coalesce(s.amt_net_revenue_eur, 0)  as amt_net_revenue_eur,
    -- ADR, occupation et RevPAR sont NON ADDITIFS : toujours
    -- SUM(numérateur)/SUM(dénominateur), jamais AVG d'un ratio.
    round(s.amt_room_revenue_eur / nullif(s.n_room_nights_sold, 0), 2)            as adr_eur,
    round(s.n_room_nights_sold::numeric / nullif(a.n_rooms_available, 0), 4)      as occupancy_rate,
    round(s.amt_room_revenue_eur / nullif(a.n_rooms_available, 0), 2)             as revpar_eur
  from avail a
  left join sold s using (hotel_key, stay_date);

create unique index on marts.mv_kpi_daily_hotel (hotel_key, stay_date);
create index on marts.mv_kpi_daily_hotel (stay_date);
