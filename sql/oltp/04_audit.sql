-- Journal d'audit append-only, chaîné par hash.
-- Le chaînage n'empêche pas une altération : il la rend DÉTECTABLE, ce qui est
-- l'exigence réelle d'un journal à valeur probante.

create table if not exists audit.event_log (
    event_id    bigint generated always as identity,
    created_at  timestamptz not null default now(),
    actor_type  text        not null check (actor_type in ('user','service','pipeline','system')),
    actor_id    text        not null,
    action      text        not null,
    reason      text,
    row_ref     text,
    hotel_key   bigint,
    request_id  text,
    trace_id    text,
    extra       jsonb       not null default '{}'::jsonb,
    prev_hash   text,
    entry_hash  text        not null,
    primary key (created_at, event_id)
) partition by range (created_at);

-- Partitions initiales (pg_partman prend le relais en production).
create table if not exists audit.event_log_default partition of audit.event_log default;

create index if not exists idx_audit_action     on audit.event_log (action, created_at desc);
create index if not exists idx_audit_actor      on audit.event_log (actor_id, created_at desc);
create index if not exists idx_audit_hotel      on audit.event_log (hotel_key, created_at desc);
create index if not exists idx_audit_extra_gin  on audit.event_log using gin (extra jsonb_path_ops);

create or replace function audit.compute_entry_hash() returns trigger
language plpgsql as $$
declare last_hash text;
begin
    select entry_hash into last_hash
      from audit.event_log
     order by created_at desc, event_id desc
     limit 1;

    new.prev_hash  := last_hash;
    new.entry_hash := encode(digest(
        coalesce(last_hash, '') || new.created_at::text || new.actor_id ||
        new.action || coalesce(new.row_ref, '') || new.extra::text,
        'sha256'), 'hex');
    return new;
end $$;

drop trigger if exists trg_audit_hash on audit.event_log;
create trigger trg_audit_hash
    before insert on audit.event_log
    for each row execute function audit.compute_entry_hash();

-- Vérification complète de la chaîne. Exécutée chaque semaine par Airflow ;
-- un retour false est une alerte critique.
create or replace function audit.verify_chain(p_from timestamptz default '-infinity')
returns table (is_valid boolean, first_broken_event_id bigint, n_checked bigint)
language plpgsql as $$
declare
    r record;
    expected text;
    prev     text := null;
    cnt      bigint := 0;
begin
    for r in
        select event_id, created_at, actor_id, action, row_ref, extra, prev_hash, entry_hash
          from audit.event_log
         where created_at >= p_from
         order by created_at, event_id
    loop
        cnt := cnt + 1;
        expected := encode(digest(
            coalesce(prev, '') || r.created_at::text || r.actor_id ||
            r.action || coalesce(r.row_ref, '') || r.extra::text,
            'sha256'), 'hex');
        if expected <> r.entry_hash then
            return query select false, r.event_id, cnt;
            return;
        end if;
        prev := r.entry_hash;
    end loop;
    return query select true, null::bigint, cnt;
end $$;

-- Score de qualité par exécution : rend la fiabilité des données mesurable.
create table if not exists audit.data_quality_run (
    run_key         bigint generated always as identity primary key,
    run_id          text        not null,
    dag_id          text        not null,
    executed_at     timestamptz not null default now(),
    score           numeric(4,3) not null check (score between 0 and 1),
    passed          boolean     not null,
    n_rules         smallint    not null,
    n_failed        smallint    not null,
    blocking_failures text[]    not null default '{}',
    details         jsonb       not null default '{}'::jsonb
);
create index if not exists idx_dq_run_time on audit.data_quality_run (executed_at desc);
