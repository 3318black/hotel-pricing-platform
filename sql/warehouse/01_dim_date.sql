-- dim_date : dimension conformée.
-- Les variables cycliques sont PRÉ-CALCULÉES ici pour garantir une définition
-- identique entre l'entraînement et le service (pas de dérive train/serve).
-- Elles doivent rester alignées sur hotel_pricing_engine/models/forecast.py.

create table if not exists gold.dim_date (
    date_key             integer     primary key,          -- yyyymmdd
    full_date            date        not null unique,
    year                 smallint    not null,
    quarter              smallint    not null check (quarter between 1 and 4),
    month                smallint    not null check (month between 1 and 12),
    month_name           text        not null,
    day_of_month         smallint    not null check (day_of_month between 1 and 31),
    day_of_week          smallint    not null check (day_of_week between 0 and 6),
    day_name             text        not null,
    day_of_year          smallint    not null,
    iso_week             smallint    not null check (iso_week between 1 and 53),
    is_weekend           boolean     not null,
    is_public_holiday    boolean     not null default false,
    holiday_name         text,
    holiday_country_code char(2),
    season_northern      text        not null
        check (season_northern in ('winter','spring','summer','autumn')),
    days_to_christmas    smallint    not null,
    month_sin            numeric(12,10) not null,
    month_cos            numeric(12,10) not null,
    dow_sin              numeric(12,10) not null,
    dow_cos              numeric(12,10) not null
);

comment on column gold.dim_date.day_of_week is
  '0 = lundi … 6 = dimanche, aligné sur pandas Series.dt.dayofweek';
comment on column gold.dim_date.month_sin is
  'sin(2*pi*month/12) — DOIT rester identique à build_features() du moteur';

-- Génération 2015-2035.
insert into gold.dim_date
select
    to_char(d, 'YYYYMMDD')::int,
    d::date,
    extract(year from d)::smallint,
    extract(quarter from d)::smallint,
    extract(month from d)::smallint,
    to_char(d, 'TMMonth'),
    extract(day from d)::smallint,
    (extract(isodow from d) - 1)::smallint,
    to_char(d, 'TMDay'),
    extract(doy from d)::smallint,
    extract(week from d)::smallint,
    extract(isodow from d) >= 6,
    false,
    null,
    null,
    case
        when extract(month from d) in (12, 1, 2) then 'winter'
        when extract(month from d) in (3, 4, 5)  then 'spring'
        when extract(month from d) in (6, 7, 8)  then 'summer'
        else 'autumn'
    end,
    least(abs((make_date(extract(year from d)::int, 12, 25) - d::date)),
          abs((make_date(extract(year from d)::int + 1, 12, 25) - d::date)))::smallint,
    round(sin(2 * pi() * extract(month from d) / 12.0)::numeric, 10),
    round(cos(2 * pi() * extract(month from d) / 12.0)::numeric, 10),
    round(sin(2 * pi() * (extract(isodow from d) - 1) / 7.0)::numeric, 10),
    round(cos(2 * pi() * (extract(isodow from d) - 1) / 7.0)::numeric, 10)
from generate_series('2015-01-01'::date, '2035-12-31'::date, interval '1 day') as d
on conflict (date_key) do nothing;
