-- Dimensions. dim_room_type combine SCD2 (auditabilité intégrale) et
-- SCD3 (réponse immédiate à « quel était le prix avant ? »).

create table if not exists gold.dim_country (
    country_key   integer generated always as identity primary key,
    country_code  char(2) not null unique,
    country_name  text    not null,
    region        text,
    currency_code char(3) not null,
    vat_rate_pct  numeric(5,2)
);

create table if not exists gold.dim_city (
    city_key     integer generated always as identity primary key,
    country_key  integer not null references gold.dim_country,
    city_name    text    not null,
    population   integer,
    climate_zone text,
    latitude     numeric(9,6),
    longitude    numeric(9,6),
    constraint uq_city unique (country_key, city_name)
);

create table if not exists gold.dim_room_category (
    room_category_key integer generated always as identity primary key,
    category_code     text    not null unique,
    category_name     text    not null,
    tier_rank         smallint not null,
    is_premium        boolean  not null default false
);

create table if not exists gold.dim_hotel (
    hotel_key       bigint generated always as identity primary key,
    hotel_id        text        not null,
    tenant_key      bigint      not null,
    hotel_name      text        not null,
    city_key        integer     references gold.dim_city,
    timezone_iana   text        not null default 'Europe/Paris',
    n_rooms_total   smallint    not null check (n_rooms_total >= 0),
    star_rating     smallint    check (star_rating between 1 and 5),
    currency_code   char(3)     not null default 'EUR',
    pms_system      text,
    valid_from      timestamptz not null,
    valid_to        timestamptz not null default '9999-12-31 00:00:00+00',
    is_current      boolean     not null,
    row_hash        text        not null,
    _loaded_at      timestamptz not null default now(),
    constraint chk_hotel_scd_window check (valid_to > valid_from),
    constraint chk_hotel_current_flag check (
        (is_current and valid_to = '9999-12-31 00:00:00+00') or
        (not is_current and valid_to < '9999-12-31 00:00:00+00')
    )
);
create unique index if not exists uq_dim_hotel_current
    on gold.dim_hotel (hotel_id) where is_current;
create index if not exists idx_dim_hotel_temporal
    on gold.dim_hotel (hotel_id, valid_from desc, valid_to);
alter table gold.dim_hotel drop constraint if exists no_overlapping_hotel_versions;
alter table gold.dim_hotel add constraint no_overlapping_hotel_versions
    exclude using gist (hotel_id with =, tstzrange(valid_from, valid_to) with &&);

create table if not exists gold.dim_room_type (
    room_type_key       bigint generated always as identity primary key,
    hotel_id            text        not null,
    room_type_source_id text        not null,
    room_type_name      text        not null,
    room_category_key   integer     references gold.dim_room_category,
    max_occupancy       smallint    not null check (max_occupancy between 1 and 12),
    n_rooms_of_type     smallint    not null check (n_rooms_of_type >= 0),
    base_price_eur      numeric(10,2) check (base_price_eur >= 0),
    -- Coût marginal par chambre vendue : ménage, blanchisserie, consommables.
    -- Utilisé par optimal_price_constrained() : p*_marge = p*_revenu + c/2.
    marginal_cost_eur   numeric(10,2) not null default 25.00
        check (marginal_cost_eur >= 0),
    has_sea_view        boolean     not null default false,
    -- SCD Type 3
    prev_base_price_eur        numeric(10,2),
    prev_n_rooms_of_type       smallint,
    prev_values_effective_from date,
    -- SCD Type 2
    valid_from  timestamptz not null,
    valid_to    timestamptz not null default '9999-12-31 00:00:00+00',
    is_current  boolean     not null,
    scd_version smallint    not null default 1,
    row_hash    text        not null,
    _loaded_at  timestamptz not null default now(),
    constraint chk_rt_scd_window check (valid_to > valid_from),
    constraint chk_rt_current_flag check (
        (is_current and valid_to = '9999-12-31 00:00:00+00') or
        (not is_current and valid_to < '9999-12-31 00:00:00+00')
    )
);
create unique index if not exists uq_dim_room_type_current
    on gold.dim_room_type (hotel_id, room_type_source_id) where is_current;
alter table gold.dim_room_type drop constraint if exists no_overlapping_versions;
-- Rend STRUCTURELLEMENT impossible l'existence de deux versions valides au
-- même instant : le bug SCD2 le plus fréquent et le plus difficile à diagnostiquer.
alter table gold.dim_room_type add constraint no_overlapping_versions
    exclude using gist (
        hotel_id with =, room_type_source_id with =,
        tstzrange(valid_from, valid_to) with &&
    );

create table if not exists gold.dim_rate_plan (
    rate_plan_key       bigint generated always as identity primary key,
    hotel_id            text not null,
    rate_plan_source_id text not null,
    rate_plan_name      text not null,
    is_refundable       boolean  not null default true,
    includes_breakfast  boolean  not null default false,
    min_length_of_stay  smallint not null default 1,
    advance_purchase_days smallint not null default 0,
    valid_from timestamptz not null,
    valid_to   timestamptz not null default '9999-12-31 00:00:00+00',
    is_current boolean     not null,
    row_hash   text        not null
);
create unique index if not exists uq_dim_rate_plan_current
    on gold.dim_rate_plan (hotel_id, rate_plan_source_id) where is_current;

create table if not exists gold.dim_channel (
    channel_key        bigint generated always as identity primary key,
    channel_code       text not null unique,
    channel_name       text not null,
    channel_group      text not null
        check (channel_group in ('direct','ota','gds','corporate','wholesale','unknown')),
    commission_rate_pct numeric(5,2) not null default 0,
    is_direct          boolean not null default false
);

create table if not exists gold.dim_guest (
    guest_key         bigint generated always as identity primary key,
    guest_pseudo_id   text,                       -- HMAC-SHA256, NULL après crypto-effacement
    country_code      char(2),
    language_code     char(2),
    loyalty_tier      text,
    first_stay_date   date,
    n_lifetime_stays  integer not null default 0,
    amt_lifetime_value_eur numeric(12,2) not null default 0,
    rfm_segment       text,
    is_crypto_erased  boolean not null default false,   -- RGPD art. 17
    valid_from timestamptz not null,
    valid_to   timestamptz not null default '9999-12-31 00:00:00+00',
    is_current boolean     not null
);
create unique index if not exists uq_dim_guest_current
    on gold.dim_guest (guest_pseudo_id) where is_current and guest_pseudo_id is not null;
comment on column gold.dim_guest.is_crypto_erased is
  'true = clé de pseudonymisation détruite. Les faits économiques sont conservés '
  '(obligation comptable) ; la réidentification est devenue impossible.';

create table if not exists gold.dim_competitor (
    competitor_key    bigint generated always as identity primary key,
    competitor_id     text not null unique,
    competitor_name   text not null,
    star_rating       smallint,
    distance_km       numeric(6,2),
    is_primary_compset boolean not null default false
);

create table if not exists gold.dim_event (
    event_key          bigint generated always as identity primary key,
    event_source_id    text not null unique,
    event_name         text not null,
    event_category     text,
    start_date         date not null,
    end_date           date not null,
    predicted_attendance integer,
    impact_rank        smallint check (impact_rank between 0 and 100),
    constraint chk_event_window check (end_date >= start_date)
);

create table if not exists gold.dim_model_version (
    model_version_key bigint generated always as identity primary key,
    model_run_id      text not null unique,
    model_name        text not null default 'gradient_boosting_demand',
    model_library     text not null default 'scikit-learn',
    library_version   text not null,
    git_commit_sha    text not null,
    hyperparameters   jsonb not null default '{}'::jsonb,
    n_train_rows      bigint not null,
    n_segments        integer not null,
    n_segments_reliable integer not null,
    mae_train         numeric(10,4) not null,
    mae_test          numeric(10,4) not null,
    mae_pickup_baseline numeric(10,4),
    training_data_hash text not null,
    artifact_s3_uri   text not null,
    model_card_s3_uri text,
    trained_at        timestamptz not null default now(),
    is_production     boolean not null default false,
    promoted_by       bigint,
    promoted_at       timestamptz
);
-- Un seul modèle en production à la fois.
create unique index if not exists uq_model_production
    on gold.dim_model_version (model_name) where is_production;

-- Membres « Inconnu » (-1) et « Non applicable » (-2) : permettent un INNER JOIN
-- sans perdre de faits. Un LEFT JOIN masquerait le problème au lieu de le montrer.
insert into gold.dim_channel (channel_code, channel_name, channel_group, is_direct)
values ('UNKNOWN', 'Inconnu', 'unknown', false)
on conflict (channel_code) do nothing;

create table if not exists gold.bridge_hotel_competitor (
    hotel_key      bigint not null references gold.dim_hotel,
    competitor_key bigint not null references gold.dim_competitor,
    distance_km    numeric(6,2),
    is_primary_compset boolean not null default true,
    primary key (hotel_key, competitor_key)
);

create table if not exists gold.bridge_hotel_event (
    hotel_key       bigint not null references gold.dim_hotel,
    event_key       bigint not null references gold.dim_event,
    distance_km     numeric(6,2),
    relevance_score numeric(4,3) check (relevance_score between 0 and 1),
    primary key (hotel_key, event_key)
);
