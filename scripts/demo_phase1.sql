-- Démonstration locale des garanties de la Phase 1.
--
-- À exécuter sur une base de DÉVELOPPEMENT : le script écrit dans
-- audit.event_log, qui est append-only — ces lignes ne pourront plus être
-- retirées (règle R1). C'est précisément ce que la démonstration montre.
--
-- Usage (PowerShell, depuis la racine du dépôt) :
--   Get-Content scripts/demo_phase1.sql | docker compose -f docker/docker-compose.yml `
--     --env-file .env exec -T postgres psql -U dataplatform -d dataplatform

\echo ''
\echo '=== 1. Le schéma créé par la migration Alembic ==================='
select table_schema, count(*) as n_tables
  from information_schema.tables
 where table_schema in ('app', 'audit')
 group by table_schema
 order by table_schema;

\echo ''
\echo '=== 2. Trois événements métier tracés ==========================='
insert into audit.event_log (actor_type, actor_id, action, reason, row_ref) values
    ('pipeline', 'ingest_mews',    'exclude_row',    'prix hors bornes MAD du segment', 'booking-8891'),
    ('user',     'u42',            'price_override', 'arbitrage direction, soiree evenement', 'reco-2026-08-14'),
    ('service',  'model_registry', 'promote_model',  'MAE test 3.17 conforme au seuil', 'run-2026-07-31');

\echo ''
\echo '=== 3. Chaînage : chaque entree porte le hash de la precedente ==='
select event_id,
       action,
       left(entry_hash, 16)                     as entry_hash,
       left(coalesce(prev_hash, '(racine)'), 16) as prev_hash
  from audit.event_log
 order by event_id desc
 limit 3;

\echo ''
\echo '=== 4. Verification de la chaine complete ======================='
select is_valid, n_checked from audit.verify_chain();

\echo ''
\echo '=== 5. Append-only : un role applicatif ne peut pas modifier ===='
-- La tentative est encapsulée pour que son refus s'affiche comme un résultat
-- lisible, et non comme une erreur en fin de flux qui ferait croire à une panne.
create temporary table demo_append_only (tentative text, resultat text);

do $$
begin
    set local role etl_writer;
    update audit.event_log set reason = 'motif reecrit';
    insert into demo_append_only
        values ('UPDATE par etl_writer', 'ECHEC : la modification a ete ACCEPTEE');
exception when insufficient_privilege then
    insert into demo_append_only
        values ('UPDATE par etl_writer', 'OK : REFUSE par les privileges (regle R5)');
end $$;

do $$
begin
    set local role api_writer;
    delete from audit.event_log;
    insert into demo_append_only
        values ('DELETE par api_writer', 'ECHEC : la suppression a ete ACCEPTEE');
exception when insufficient_privilege then
    insert into demo_append_only
        values ('DELETE par api_writer', 'OK : REFUSE par les privileges (regle R1)');
end $$;

select * from demo_append_only;

\echo ''
\echo '=== 6. La chaine est toujours intacte ==========================='
select is_valid, n_checked from audit.verify_chain();
\echo ''
