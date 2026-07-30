{#
    Macros de portabilité. Le code SQL doit fonctionner sur DuckDB (dev),
    PostgreSQL (prod initiale) et BigQuery/Snowflake (échelle). Toute divergence
    irréductible entre moteurs est isolée ici, jamais dispersée dans les modèles.
#}

{% macro safe_divide(numerator, denominator, precision=4) -%}
    round(cast({{ numerator }} as {{ dbt.type_numeric() }}) / nullif({{ denominator }}, 0), {{ precision }})
{%- endmacro %}


{% macro pi() -%}
    {{ return(adapter.dispatch('pi', 'dataplatform')()) }}
{%- endmacro %}
{% macro default__pi() -%} pi() {%- endmacro %}
{% macro bigquery__pi() -%} acos(-1) {%- endmacro %}


{#
    month_sin / month_cos : la définition DOIT rester identique à
    hotel_pricing_engine/models/forecast.py::build_features, sinon on introduit
    une dérive entre l'entraînement (Python) et le service (SQL) — un bug
    silencieux qui dégrade le modèle sans jamais lever d'erreur.
#}
{% macro month_sin(month_col) -%}
    sin(2 * {{ dataplatform.pi() }} * {{ month_col }} / 12.0)
{%- endmacro %}

{% macro month_cos(month_col) -%}
    cos(2 * {{ dataplatform.pi() }} * {{ month_col }} / 12.0)
{%- endmacro %}


{#  Clé de segment du moteur : type_de_chambre__mois__(Semana|FDS).
    Le vocabulaire est celui du TFM, conservé volontairement pour que les
    segments produits par SQL et par Python soient strictement comparables. #}
{% macro segment_key(room_type_col, month_col, is_weekend_col) -%}
    {{ room_type_col }} || '__' || cast({{ month_col }} as {{ dbt.type_string() }}) || '__'
        || case when {{ is_weekend_col }} then 'FDS' else 'Semana' end
{%- endmacro %}


{#  Fenêtre de recalcul incrémental, portable entre adaptateurs. #}
{% macro incremental_window(date_col, days=none) -%}
    {%- set d = days if days is not none else var('incremental_lookback_days') -%}
    {{ date_col }} >= {{ dbt.dateadd('day', -d, 'current_date') }}
{%- endmacro %}
