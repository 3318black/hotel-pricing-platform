-- Tables de faits. Partitionnées par date : c'est ce qui rend l'élagage de
-- partitions possible et donne les gains de 10 à 50× sur les requêtes filtrées.
-- Rappel de dimensionnement : 99 % du volume vient des faits de SNAPSHOT
-- (fct_booking_curve, fct_inventory_daily, fct_price_recommendation), pas des
-- réservations. Voir §3.2 de ARCHITECTURE.md.

-- ─── Faits transactionnels ────────────────────────────────────────────────
create table if not exists gold.fct_reservation (
    reservation_key   bigint generated always as identity,
    hotel_key         bigint not null,
    guest_key         bigint,                      -- NULL autorisé : groupe ou anonyme
    channel_key       bigint not null default 1,
    rate_plan_key     bigint not null,
    booked_date       date   not null,
    booked_date_key   integer not null,
    check_in_date     date   not null,
    check_out_date    date   not null,
    source_system     text   not null,
    source_booking_id text   not null,             -- dimension dégénérée
    status            text   not null
        check (status in ('confirmed','cancelled','no_show','checked_out','in_house')),
    lead_time_days    integer  not null check (lead_time_days >= 0),
    length_of_stay_nights smallint not null check (length_of_stay_nights >= 1),
    n_adults          smallint not null default 1,
    n_children        smallint not null default 0,
    amt_total_eur     numeric(12,2) not null check (amt_total_eur >= 0),
    amt_commission_eur numeric(12,2) not null default 0,
    is_cancelled      boolean  not null default false,
    cancelled_lead_time_days integer,
    is_excluded       boolean  not null default false,
    exclusion_reason  text,
    _loaded_at        timestamptz not null default now(),
    _lineage_run_id   uuid not null,
    primary key (booked_date, reservation_key),
    constraint chk_stay_window check (check_out_date > check_in_date)
) partition by range (booked_date);
create table if not exists gold.fct_reservation_default
    partition of gold.fct_reservation default;
create unique index if not exists uq_reservation_natural
    on gold.fct_reservation (source_system, source_booking_id, booked_date);
create index if not exists idx_reservation_hotel_checkin
    on gold.fct_reservation (hotel_key, check_in_date) where not is_excluded;

create table if not exists gold.fct_room_night (
    room_night_key    bigint generated always as identity,
    reservation_key   bigint not null,
    hotel_key         bigint not null,
    room_type_key     bigint not null,
    rate_plan_key     bigint not null,
    channel_key       bigint not null default 1,
    guest_key         bigint,
    stay_date         date   not null,
    stay_date_key     integer not null,
    amt_room_revenue_eur   numeric(12,2) not null check (amt_room_revenue_eur >= 0),
    amt_extras_revenue_eur numeric(12,2) not null default 0,
    amt_net_revenue_eur    numeric(12,2) not null,
    night_index_in_stay    smallint not null check (night_index_in_stay >= 1),
    is_excluded       boolean not null default false,
    exclusion_reason  text,
    _loaded_at        timestamptz not null default now(),
    _lineage_run_id   uuid not null,
    primary key (stay_date, room_night_key)
) partition by range (stay_date);
create table if not exists gold.fct_room_night_default
    partition of gold.fct_room_night default;
-- Accès dominant : (établissement, fenêtre de séjour, type). Index couvrant
-- + partiel : index-only scan, et ~7 % de lignes en moins.
create index if not exists idx_frn_hotel_stay_room
    on gold.fct_room_night (hotel_key, stay_date, room_type_key)
    include (amt_room_revenue_eur, amt_net_revenue_eur)
    where not is_excluded;
-- BRIN : ~1000× plus petit qu'un btree, très efficace car les données arrivent
-- naturellement triées par date.
create index if not exists idx_frn_stay_date_brin
    on gold.fct_room_night using brin (stay_date) with (pages_per_range = 32);
create index if not exists idx_frn_reservation on gold.fct_room_night (reservation_key);

-- ─── Faits de snapshot périodique (le volume) ────────────────────────────
create table if not exists gold.fct_inventory_daily (
    hotel_key           bigint not null,
    room_type_key       bigint not null,
    stay_date           date   not null,
    stay_date_key       integer not null,
    n_rooms_available   smallint not null check (n_rooms_available >= 0),
    n_rooms_out_of_order smallint not null default 0,
    n_rooms_sold        smallint not null default 0,
    occupancy_rate      numeric(6,4),
    row_hash            text   not null,          -- écriture sur changement uniquement
    _loaded_at          timestamptz not null default now(),
    primary key (stay_date, hotel_key, room_type_key)
) partition by range (stay_date);
create table if not exists gold.fct_inventory_daily_default
    partition of gold.fct_inventory_daily default;

-- Série COMPLÈTE, y compris les jours sans mouvement : « zéro pickup » est une
-- information. C'est ce qui permet de reconstituer la courbe de réservation.
create table if not exists gold.fct_booking_curve (
    hotel_key            bigint not null,
    room_type_key        bigint not null,
    stay_date            date   not null,
    stay_date_key        integer not null,
    snapshot_date        date   not null,
    snapshot_date_key    integer not null,
    days_before_stay     integer not null,
    n_rooms_on_the_books smallint not null check (n_rooms_on_the_books >= 0),
    n_rooms_picked_up_1d smallint not null default 0,
    n_rooms_picked_up_7d smallint not null default 0,
    amt_otb_revenue_eur  numeric(12,2) not null default 0,
    adr_otb_eur          numeric(10,2),
    n_cancellations_1d   smallint not null default 0,
    _loaded_at           timestamptz not null default now(),
    primary key (snapshot_date, hotel_key, room_type_key, stay_date)
) partition by range (snapshot_date);
create table if not exists gold.fct_booking_curve_default
    partition of gold.fct_booking_curve default;
create index if not exists idx_bc_stay_lookup
    on gold.fct_booking_curve (hotel_key, stay_date, days_before_stay);

create table if not exists gold.fct_competitor_rate (
    hotel_key         bigint not null,
    competitor_key    bigint not null,
    stay_date         date   not null,
    snapshot_date     date   not null,
    days_before_stay  integer not null,
    room_category     text   not null,
    amt_rate_eur      numeric(10,2),
    is_sold_out       boolean not null default false,
    price_index_vs_own numeric(8,4),
    _loaded_at        timestamptz not null default now(),
    primary key (snapshot_date, hotel_key, competitor_key, stay_date, room_category)
) partition by range (snapshot_date);
create table if not exists gold.fct_competitor_rate_default
    partition of gold.fct_competitor_rate default;

-- ─── Recommandations : APPEND-ONLY STRICT ────────────────────────────────
-- Jamais d'UPDATE : une nouvelle exécution insère de nouvelles lignes avec un
-- model_run_id distinct. C'est ce qui permet de répondre, deux ans plus tard,
-- à « pourquoi ce prix a-t-il été proposé le 12 mars ? ».
create table if not exists gold.fct_price_recommendation (
    recommendation_key bigint generated always as identity,
    model_version_key  bigint not null references gold.dim_model_version,
    hotel_key          bigint not null,
    room_type_key      bigint not null,
    stay_date          date   not null,
    stay_date_key      integer not null,
    computed_date      date   not null,
    segment_key        text   not null,
    curve_intercept_a  numeric(14,6),
    curve_slope_b      numeric(14,6),
    curve_r2           numeric(6,4),
    curve_n_obs        integer not null,
    curve_is_reliable  boolean not null,
    amt_price_optimal_eur          numeric(10,2),
    amt_price_revenue_optimum_eur  numeric(10,2),
    amt_price_band_low_eur         numeric(10,2),
    amt_price_band_high_eur        numeric(10,2),
    amt_price_capacity_capped_eur  numeric(10,2),
    amt_marginal_cost_eur          numeric(10,2) not null default 0,
    constraints_applied text[]     not null default '{}',
    n_rooms_predicted  numeric(8,2),
    predicted_revenue_eur numeric(12,2),
    feature_importances jsonb      not null default '{}'::jsonb,
    anova_top_factor   text,
    anova_top_eta_sq   numeric(6,4),
    _loaded_at         timestamptz not null default now(),
    _lineage_run_id    uuid not null,
    primary key (computed_date, recommendation_key)
) partition by range (computed_date);
create table if not exists gold.fct_price_recommendation_default
    partition of gold.fct_price_recommendation default;
create index if not exists idx_fpr_lookup
    on gold.fct_price_recommendation (hotel_key, stay_date, room_type_key, computed_date desc);
create index if not exists idx_fpr_features_gin
    on gold.fct_price_recommendation using gin (feature_importances jsonb_path_ops);

create table if not exists gold.fct_pricing_override (
    override_key       bigint generated always as identity primary key,
    recommendation_key bigint not null,
    computed_date      date   not null,
    user_key           bigint not null,
    amt_price_applied_eur numeric(10,2) not null check (amt_price_applied_eur > 0),
    amt_delta_vs_recommended_eur numeric(10,2) not null,
    override_reason_code text  not null,
    override_comment   text   not null check (length(trim(override_comment)) > 0),
    created_at         timestamptz not null default now()
);
comment on column gold.fct_pricing_override.override_comment is
  'Motif obligatoire. Un taux d''override élevé est le signal le plus fiable '
  'que le modèle rate quelque chose que l''humain voit.';

create table if not exists gold.fct_suspected_duplicate (
    duplicate_key bigint generated always as identity primary key,
    hotel_key     bigint not null,
    reservation_key_a bigint not null,
    reservation_key_b bigint not null,
    similarity_score numeric(4,3) not null,
    detection_rule text not null,
    reviewed_by   bigint,
    review_outcome text check (review_outcome in ('duplicate','distinct','unresolved')),
    detected_at   timestamptz not null default now()
);
