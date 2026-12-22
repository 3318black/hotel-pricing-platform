"""Prix optimal sous contraintes.

Corrige les constats A3, A4 et A24 de l'Annexe A de ARCHITECTURE.md.

`demand_curve.py` calcule `optimal_price = -a/(2b)`, ce qui maximise le CHIFFRE
D'AFFAIRES sous demande linéaire. C'est mathématiquement exact et fidèle au TFM.
Trois raffinements sont nécessaires en production.

1. COÛT MARGINAL — maximiser la marge, pas le chiffre d'affaires.
   Avec un coût marginal `c` par chambre vendue (ménage, blanchisserie,
   consommables), la marge vaut `(p - c)(a + b·p)`. En annulant la dérivée :

       d/dp [(p - c)(a + bp)] = a + 2bp - cb = 0
       => p* = c/2 - a/(2b) = (prix optimal en revenu) + c/2

   Le prix optimal en marge est donc SUPÉRIEUR de c/2. Avec c = 25 €, cela
   représente 12,50 € par nuit — sur 1,6 M nuit-chambres recommandées par jour,
   l'écart n'est pas anecdotique.

2. PLAFOND DE CAPACITÉ — la parabole ignore l'inventaire. Si le prix optimal
   théorique implique de vendre plus de chambres qu'il n'en existe, il faut
   remonter le prix jusqu'à saturer exactement la capacité.

3. BORNES MÉTIER — parité tarifaire, variation journalière maximale, cohérence
   de la grille. Sans elles, une courbe mal estimée produit une recommandation
   absurde qui détruit la confiance du revenue manager.

Chaque contrainte activée est TRACÉE dans la décision : un revenue manager doit
pouvoir lire pourquoi le prix proposé diffère de l'optimum théorique, sinon il
l'écartera par défaut.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hotel_pricing_engine.pricing.demand_curve import DemandCurve

# Au-delà de ±15 % d'un jour à l'autre, la volatilité tarifaire détruit la
# confiance du client et déclenche des demandes de remboursement.
DEFAULT_MAX_DAILY_CHANGE_PCT = 0.15

# En dessous de 20 observations, une droite à deux paramètres donne un R2
# optimiste et une élasticité très instable. On affiche alors une bande, pas un
# prix ponctuel.
MIN_OBS_RELIABLE = 20

_EPSILON = 1e-9


@dataclass(frozen=True)
class PriceDecision:
    """Décision tarifaire, avec la trace de ce qui l'a façonnée."""

    price: float | None
    price_revenue_optimum: float | None = None
    price_margin_optimum: float | None = None
    predicted_rooms: float | None = None
    predicted_revenue: float | None = None
    predicted_margin: float | None = None
    constraints_applied: tuple[str, ...] = field(default_factory=tuple)
    reliability: str = "unknown"
    reason: str | None = None


def optimal_price_constrained(
    curve: DemandCurve,
    n_rooms_available: int,
    marginal_cost: float = 0.0,
    price_floor: float | None = None,
    price_ceiling: float | None = None,
    prev_day_price: float | None = None,
    max_daily_change_pct: float = DEFAULT_MAX_DAILY_CHANGE_PCT,
) -> PriceDecision:
    """Calcule le prix optimal sous contraintes de capacité et de bornes métier.

    Args:
        curve: Courbe de demande ajustée pour le segment (`rooms = a + b·price`).
        n_rooms_available: Chambres réellement disponibles pour cette nuit.
        marginal_cost: Coût marginal par chambre vendue, en euros.
        price_floor: Prix minimum contractuel (parité tarifaire OTA).
        price_ceiling: Prix maximum autorisé.
        prev_day_price: Prix appliqué la veille, pour borner la variation.
        max_daily_change_pct: Variation journalière maximale autorisée.

    Returns:
        La décision tarifaire, avec la liste ordonnée des contraintes appliquées.

    Note:
        Une pente `b >= 0` signifie que la demande augmente avec le prix, ce qui
        est soit un artefact de confusion par la demande latente (voir §9.5 de
        ARCHITECTURE.md sur l'endogénéité), soit un segment trop bruité. Dans les
        deux cas, on refuse de recommander un prix plutôt que d'en inventer un.
    """
    if curve.b >= -_EPSILON:
        return PriceDecision(
            price=None,
            reliability="unusable",
            reason="pente_non_negative_courbe_invalide",
        )
    if n_rooms_available <= 0:
        return PriceDecision(price=None, reliability="unusable", reason="capacite_nulle")
    if marginal_cost < 0:
        raise ValueError("marginal_cost ne peut pas être négatif")

    applied: list[str] = ["margin_optimum"]

    # (1) Optimum de revenu, puis optimum de marge.
    price_revenue = -curve.a / (2 * curve.b)
    price_margin = price_revenue + marginal_cost / 2
    price = price_margin

    # (2) Plafond de capacité. b < 0 : augmenter le prix réduit la quantité.
    rooms_at_price = curve.a + curve.b * price
    if rooms_at_price > n_rooms_available:
        price = (n_rooms_available - curve.a) / curve.b
        applied.append("capacity_cap")

    # (3) Bornes métier, dans un ordre déterministe.
    if price_floor is not None and price < price_floor:
        price = price_floor
        applied.append("price_floor")
    if price_ceiling is not None and price > price_ceiling:
        price = price_ceiling
        applied.append("price_ceiling")

    if prev_day_price is not None and prev_day_price > 0:
        low = prev_day_price * (1 - max_daily_change_pct)
        high = prev_day_price * (1 + max_daily_change_pct)
        if not low <= price <= high:
            price = min(max(price, low), high)
            applied.append("daily_change_limit")

    rooms = max(curve.a + curve.b * price, 0.0)
    revenue = price * rooms
    margin = (price - marginal_cost) * rooms

    return PriceDecision(
        price=round(price, 2),
        price_revenue_optimum=round(price_revenue, 2),
        price_margin_optimum=round(price_margin, 2),
        predicted_rooms=round(rooms, 1),
        predicted_revenue=round(revenue, 2),
        predicted_margin=round(margin, 2),
        constraints_applied=tuple(applied),
        reliability="reliable" if curve.n >= MIN_OBS_RELIABLE else "low_confidence",
    )


def enforce_grid_coherence(
    decisions: dict[str, PriceDecision],
    tier_rank_by_segment: dict[str, int],
    min_gap_eur: float = 5.0,
) -> dict[str, PriceDecision]:
    """Garantit que la hiérarchie tarifaire par catégorie reste cohérente.

    Une Suite doit rester plus chère qu'une Superior, elle-même plus chère qu'une
    Standard, pour une même nuit. Une inversion est immédiatement perçue comme
    une erreur par le client comme par le revenue manager, quelle que soit sa
    justification statistique.

    Args:
        decisions: Décisions par clé de segment.
        tier_rank_by_segment: Rang de catégorie par segment (1 = entrée de gamme).
        min_gap_eur: Écart minimal imposé entre deux rangs consécutifs.

    Returns:
        Les décisions ajustées, avec `grid_coherence` ajouté aux contraintes
        appliquées pour celles qui ont été relevées.
    """
    ranked = sorted(
        (k for k in decisions if decisions[k].price is not None),
        key=lambda k: tier_rank_by_segment.get(k, 0),
    )

    out = dict(decisions)
    for lower, upper in pairwise(ranked):
        p_low = out[lower].price
        p_up = out[upper].price
        if p_low is None or p_up is None:
            continue
        if p_up < p_low + min_gap_eur:
            adjusted = round(p_low + min_gap_eur, 2)
            d = out[upper]
            out[upper] = PriceDecision(
                price=adjusted,
                price_revenue_optimum=d.price_revenue_optimum,
                price_margin_optimum=d.price_margin_optimum,
                predicted_rooms=d.predicted_rooms,
                predicted_revenue=d.predicted_revenue,
                predicted_margin=d.predicted_margin,
                constraints_applied=(*d.constraints_applied, "grid_coherence"),
                reliability=d.reliability,
                reason=d.reason,
            )
    return out
