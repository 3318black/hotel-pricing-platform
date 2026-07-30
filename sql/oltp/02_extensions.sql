create extension if not exists pgcrypto;            -- HMAC, chiffrement de colonnes
create extension if not exists pg_stat_statements;  -- profilage de requêtes
create extension if not exists btree_gist;          -- contrainte EXCLUDE sur les SCD2
create extension if not exists pg_trgm;             -- recherche floue sur libellés
-- pg_partman nécessite une installation système ; ignoré silencieusement en dev.
do $$
begin
    create extension if not exists pg_partman schema public;
exception when others then
    raise notice 'pg_partman indisponible : partitions à créer manuellement (sql/maintenance)';
end $$;
