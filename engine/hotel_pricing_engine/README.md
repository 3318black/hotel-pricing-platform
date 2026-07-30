# Moteur de tarification hôtelière — noyau ML

Module Python professionnel qui reproduit fidèlement la logique du TFM :
segmentation, Gradient Boosting de scikit-learn (jamais XGBoost), ANOVA,
calcul du prix optimal, et journal d'audit append-only.

## Structure

```
hotel_pricing_engine/
├── ingestion/
│   ├── loaders.py      # CSV, Excel, Word (tableaux), PowerPoint (tableaux)
│   └── cleaning.py     # nettoyage, rien n'est supprimé, tout est journalisé
├── models/
│   ├── segmentation.py # tipo_habitacion x mes x semana/fin_de_semana
│   └── forecast.py     # GradientBoostingRegressor, features cycliques
├── pricing/
│   └── demand_curve.py # régression par segment, précio óptimo = -a/(2b)
├── stats/
│   └── anova.py        # ANOVA, valeurs p, tailles d'effet
├── audit/
│   └── log.py          # journal append-only (JSONL) — rien n'est effacé
├── demo/
│   └── generate_demo_data.py
└── pipeline.py          # orchestration bout en bout
```

## Utilisation

```bash
pip install -r requirements.txt

# générer des données de démo (facultatif, sert de test)
python hotel_pricing_engine/demo/generate_demo_data.py

# lancer le pipeline complet sur un fichier réel
python -m hotel_pricing_engine.pipeline chemin/vers/tes_reservations.csv
```

Le fichier d'entrée doit contenir (noms de colonnes adaptables dans
`pipeline.COLUMN_MAP`) :
- une colonne date
- une colonne type de chambre
- une colonne prix
- une colonne chambres vendues
- une colonne réservations en cours (on-the-books)

## Ce qui est réellement implémenté (testé, pas juste écrit)

- Ingestion CSV / Excel / tableaux Word / tableaux PowerPoint
- Nettoyage avec règles statistiques (±3 écarts-type) et métier (capacité),
  chaque exclusion tracée dans `pipeline_audit.jsonl`
- Segmentation automatique avec seuil de fiabilité (< 5 observations → non fiable)
- Régression linéaire par segment + calcul exact du prix optimal + 3 bandes ±1 DT
- `GradientBoostingRegressor` (scikit-learn) avec variables cycliques (mois en
  sinus/cosinus), validation temporelle train/test
- ANOVA (`scipy.stats.f_oneway`) avec taille d'effet (η²) pour classer les
  facteurs qui influencent vraiment les revenus

## API FastAPI

```bash
uvicorn hotel_pricing_engine.api:app --reload --port 8000
# doc interactive : http://localhost:8000/docs
```

Endpoint principal : `POST /analyze` — envoie un fichier (CSV/Excel/Word/PPTX)
en `multipart/form-data`, reçoit un rapport JSON complet (segments, prix
optimaux, MAE du modèle, facteur ANOVA dominant). Testé en conditions
réelles avec `curl -F "file=@..."` → HTTP 200.

## Ce qui reste à faire (prochaines étapes)

- Connexion à une vraie API PMS (Mews, Cloudbeds…) au lieu de fichiers statiques
- Base de données persistante (PostgreSQL) au lieu du CSV/JSONL local
- Réentraînement automatique planifié
- Brancher le dashboard React sur cette API (actuellement il calcule tout
  côté navigateur avec une régression simplifiée)
