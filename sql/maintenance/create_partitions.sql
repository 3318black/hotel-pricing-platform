-- Création des partitions mensuelles à venir et détachement des anciennes.
-- retention_keep_table = true : on DÉTACHE puis on exporte en Parquet.
-- On ne SUPPRIME JAMAIS (règle R1 appliquée au niveau du moteur de stockage).

do $$
declare
    t   text;
    tables text[] := array[
        'gold.fct_reservation', 'gold.fct_room_night', 'gold.fct_inventory_daily',
        'gold.fct_booking_curve', 'gold.fct_competitor_rate',
        'gold.fct_price_recommendation', 'audit.event_log'
    ];
    ctrl text;
begin
    foreach t in array tables loop
        ctrl := case
            when t like '%booking_curve%' or t like '%competitor_rate%' then 'snapshot_date'
            when t = 'gold.fct_reservation'            then 'booked_date'
            when t = 'gold.fct_price_recommendation'   then 'computed_date'
            when t = 'audit.event_log'                 then 'created_at'
            else 'stay_date'
        end;
        begin
            perform partman.create_parent(
                p_parent_table => t,
                p_control      => ctrl,
                p_type         => 'native',
                p_interval     => '1 month',
                p_premake      => 4
            );
            update partman.part_config
               set retention              = '37 months',
                   retention_keep_table   = true,   -- DÉTACHER, jamais SUPPRIMER
                   retention_keep_index   = false
             where parent_table = t;
            raise notice 'partitions configurées : %', t;
        exception when others then
            raise notice 'pg_partman indisponible pour % (%)', t, sqlerrm;
        end;
    end loop;
end $$;
