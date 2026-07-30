-- Rôles et privilèges. L'append-only est garanti ICI, par REVOKE, et non par
-- la discipline du code : un développeur pressé ne peut pas contourner un REVOKE.

do $$
begin
    create role api_reader nologin;   exception when duplicate_object then null;
end $$;
do $$
begin
    create role api_writer nologin;   exception when duplicate_object then null;
end $$;
do $$
begin
    create role bi_reader  nologin;   exception when duplicate_object then null;
end $$;
do $$
begin
    create role etl_writer nologin;   exception when duplicate_object then null;
end $$;
do $$
begin
    create role auditor    nologin;   exception when duplicate_object then null;
end $$;

grant usage on schema app, gold, marts to api_reader;
grant usage on schema gold, marts             to bi_reader;
grant usage on schema bronze, silver, gold, marts, snapshots, audit to etl_writer;
grant usage on schema audit                   to auditor;

grant select on all tables in schema gold  to api_reader;
grant select on all tables in schema marts to api_reader, bi_reader;
grant select, insert, update, delete on all tables in schema silver, snapshots to etl_writer;
grant select, insert                  on all tables in schema gold             to etl_writer;

-- Un rôle BI n'accède jamais aux données personnelles, même pseudonymisées.
revoke all on all tables in schema gold from bi_reader;
grant select on all tables in schema marts to bi_reader;

-- Append-only strict (règles R1 et R5).
grant insert on audit.event_log to api_writer, etl_writer;
grant select on audit.event_log to auditor, api_reader;
revoke update, delete, truncate on audit.event_log from public, api_writer, etl_writer, api_reader;

alter default privileges in schema marts grant select on tables to bi_reader, api_reader;
alter default privileges in schema gold  grant select on tables to api_reader;
