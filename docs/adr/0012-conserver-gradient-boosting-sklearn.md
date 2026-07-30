# ADR-0012 — Conserver GradientBoostingRegressor plutôt qu'adopter XGBoost

- **Statut** : accepté
- **Date** : 2026-07-30
- **Décideurs** : architecte data, data scientist, propriétaire du TFM
- **Sections liées** : §9.2 de `ARCHITECTURE.md`

## Contexte

Le cahier des charges de la plateforme mentionne XGBoost et LightGBM en
section 9. Le suivi de projet du moteur existant impose
`sklearn.ensemble.GradientBoostingRegressor` et exclut explicitement XGBoost
(`models/forecast.py` porte le commentaire `REGLA DE ORO`), par continuité avec
le travail académique validé — MAE train 3,12 / test 3,17 sur 15 330
réservations.

Ces deux exigences sont contradictoires. Trancher explicitement vaut mieux que
laisser la contradiction se résoudre au hasard des implémentations.

## Options

1. Conserver `GradientBoostingRegressor` partout.
2. Migrer vers XGBoost pour la performance d'entraînement.
3. Hybride : scikit-learn pour le modèle de demande (chemin critique),
   LightGBM autorisé sur les modèles annexes sans contrainte de continuité.

## Décision

**Option 3.** Le modèle central de demande — celui qui produit les prix — reste
`GradientBoostingRegressor`. Les nouveaux cas d'usage (prédiction d'annulation,
détection de fraude, segmentation client) peuvent utiliser LightGBM,
`IsolationForest` ou `KMeans`.

`HistGradientBoostingRegressor` est identifié comme **première évolution
acceptable** si la durée d'entraînement devient bloquante : 10 à 50× plus rapide,
gestion native des `NaN` et des catégories, **et il reste dans scikit-learn** —
donc conforme à l'esprit de la règle. C'est le compromis à proposer avant
d'envisager XGBoost.

TensorFlow n'est pas retenu : sur des données tabulaires de cette taille, le
gradient boosting domine systématiquement, pour un coût d'entraînement et une
opacité bien moindres.

## Conséquences

**Positif**
- Continuité méthodologique préservée, résultats du TFM reproductibles.
- Une seule bibliothèque ML sur le chemin critique, donc une seule surface de
  maintenance et de sécurité.
- Le test de non-régression sur les données de démonstration reste valide.

**Négatif**
- Entraînement 10 à 50× plus lent qu'une alternative à histogrammes. Atténué par
  un réentraînement **hebdomadaire** et non quotidien (`model_retrain_weekly`).
- Pas de gestion native des valeurs manquantes : elles doivent être traitées en
  amont, ce qui est de toute façon requis par la stratégie par colonne de §2.3.

**À surveiller**
- Si la durée d'entraînement dépasse 2 h, rouvrir cette décision avec
  `HistGradientBoostingRegressor` comme candidat.
