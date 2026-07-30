-- Tables applicatives : locataires, utilisateurs, droits, état des pipelines.

create table if not exists app.tenant (
    tenant_key      bigint generated always as identity primary key,
    tenant_id       text        not null unique,
    tenant_name     text        not null,
    pii_salt_ref    text        not null,          -- référence Vault, jamais le sel lui-même
    is_active       boolean     not null default true,
    created_at      timestamptz not null default now()
);

create table if not exists app.user_account (
    user_key        bigint generated always as identity primary key,
    tenant_key      bigint      not null references app.tenant,
    email           text        not null,
    password_hash   text        not null,          -- argon2id
    full_name       text        not null,
    is_active       boolean     not null default true,
    mfa_enabled     boolean     not null default false,
    last_login_at   timestamptz,
    failed_logins   smallint    not null default 0,
    locked_until    timestamptz,
    created_at      timestamptz not null default now(),
    constraint uq_user_email unique (tenant_key, email)
);

create table if not exists app.role (
    role_key    smallint primary key,
    role_code   text not null unique,
    role_name   text not null
);

insert into app.role (role_key, role_code, role_name) values
    (1, 'admin',           'Administrateur'),
    (2, 'revenue_manager', 'Revenue manager'),
    (3, 'analyst',         'Analyste'),
    (4, 'auditor',         'Auditeur'),
    (5, 'service_account', 'Compte de service')
on conflict (role_key) do nothing;

create table if not exists app.user_role (
    user_key  bigint   not null references app.user_account on delete cascade,
    role_key  smallint not null references app.role,
    granted_at timestamptz not null default now(),
    granted_by bigint  references app.user_account,
    primary key (user_key, role_key)
);

-- Cloisonnement : quels établissements un utilisateur peut voir.
create table if not exists app.hotel_access (
    user_key   bigint not null references app.user_account on delete cascade,
    hotel_key  bigint not null,
    primary key (user_key, hotel_key)
);

-- Curseurs d'extraction incrémentale. Le curseur n'avance qu'APRÈS écriture
-- confirmée en Bronze (voir pipelines/extract/base.py).
create table if not exists app.pipeline_state (
    source_name         text        primary key,
    cursor_value        text,
    last_success_at     timestamptz,
    last_run_id         text,
    n_rows_last_run     bigint,
    updated_at          timestamptz not null default now()
);

-- Idempotence des écritures API.
create table if not exists app.idempotency_key (
    idempotency_key text        primary key,
    user_key        bigint      not null references app.user_account,
    request_hash    text        not null,
    response_status smallint,
    response_body   jsonb,
    created_at      timestamptz not null default now(),
    expires_at      timestamptz not null default now() + interval '24 hours'
);
create index if not exists idx_idempotency_expiry on app.idempotency_key (expires_at);

-- Correspondance des colonnes par établissement (constat A19 : COLUMN_MAP
-- n'est plus une constante de module).
create table if not exists app.hotel_column_mapping (
    hotel_key   bigint not null,
    logical_col text   not null,     -- date · room_type · price · sold · otb
    source_col  text   not null,
    primary key (hotel_key, logical_col)
);
