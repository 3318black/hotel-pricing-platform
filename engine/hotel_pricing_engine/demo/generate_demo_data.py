"""Genere un CSV de reservations synthetiques mais realistes pour tester
tout le pipeline avant de recevoir de vraies donnees hotel."""

from datetime import date, timedelta

import numpy as np
import pandas as pd

# Regle R10 : les dates de sejour sont locales a l'etablissement, donc des
# dates civiles sans fuseau -- jamais des horodatages.
SATURDAY = 5


def generate(n_years: int = 3, seed: int = 42, out_path: str = "demo_bookings.csv"):
    rng = np.random.default_rng(seed)
    room_types = ["Vista al mar", "Interior"]
    start = date(2022, 1, 1)
    n_days = 365 * n_years
    rows = []
    for d in range(n_days):
        stay_date = start + timedelta(days=d)
        month = stay_date.month
        is_weekend = stay_date.weekday() >= SATURDAY
        weekend_factor = 1.15 if is_weekend else 1.0
        seasonal = 1 + 0.45 * np.sin((month / 12) * 2 * np.pi + 1)
        for rt in room_types:
            base_demand = 34 if rt == "Vista al mar" else 22
            base_price = (260 if rt == "Vista al mar" else 160) * seasonal * weekend_factor
            elasticity = -0.09 if rt == "Vista al mar" else -0.07
            for offset in range(-3, 4):
                price = round(base_price + offset * 18 + rng.normal(0, 6), 2)
                otb = max(0, round(base_demand * 0.6 + rng.normal(0, 3)))
                noise = rng.normal(0, 2.5)
                rooms_sold = max(
                    0,
                    round(
                        base_demand * seasonal * weekend_factor
                        + elasticity * (price - base_price)
                        + noise
                    ),
                )
                rows.append(
                    {
                        "fecha": stay_date.strftime("%Y-%m-%d"),
                        "tipo_habitacion": rt,
                        "precio": price,
                        "habitaciones_vendidas": rooms_sold,
                        "reservas_en_libros": otb,
                    }
                )
    df = pd.DataFrame(rows)
    df.to_csv(out_path, index=False)
    return df


if __name__ == "__main__":
    df = generate()
    print(f"Generadas {len(df)} filas -> demo_bookings.csv")
    print(df.head())
