-- Schémas de la plateforme. Séparation stricte des couches medallion.
create schema if not exists app;        -- OLTP applicatif
create schema if not exists audit;      -- journal append-only
create schema if not exists bronze;     -- vues externes sur le lac (brut)
create schema if not exists silver;     -- nettoyé, conformé
create schema if not exists gold;       -- modèle en étoile
create schema if not exists marts;      -- agrégats de service
create schema if not exists snapshots;  -- snapshots dbt (SCD2)

comment on schema audit is
  'Journal append-only. UPDATE et DELETE sont révoqués : voir 05_roles.sql';
