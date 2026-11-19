# CO₂e impact estimate: review and methodology

The dashboard tile **"CO₂e avoided (estimate, tonnes)"** is computed by `emissions.py` and served by
`GET /api/impact`. This document records what the old formula did, why it was replaced, and every
assumption behind the new one.

> **This is an order-of-magnitude estimate, not a certified carbon credit or audited figure.**
> Do not publish it as a verified result without an expert review of the assumptions below.

## 1. Review of the original formula

The original code (in `static/app.js`) was a single line:

```js
countUp($('#tC'), P * 1.5);      // P = "placed" tonnes (matched + collected)
```

| # | Finding | Effect |
|---|---|---|
| 1 | **Undocumented magic number**, computed in the browser. No source, no way to audit or test it. | Not reproducible. |
| 2 | **1.5 t CO₂ per t of straw is a gross-combustion figure.** Reported CO₂ emission factors for open-burning rice straw span roughly 0.8 to 1.5 t per tonne of dry straw; 1.5 is the top of that range. | Overstates even the CO₂ released. |
| 3 | **Counted biogenic CO₂ as "avoided".** The CO₂ from burning straw is the carbon the crop absorbed that season, so greenhouse-gas inventories treat it as net zero. The climate-relevant emissions of open burning are **methane (CH₄) and nitrous oxide (N₂O)**. | Overstated the climate benefit by roughly 10× (see section 4). |
| 4 | **Counted stubble that had not been collected yet.** `placed` includes bookings still `scheduled`. | Counted avoidance before it happened. |
| 5 | **Ignored transport emissions**, although every pickup stores its distance. | Overstated the net benefit. |
| 6 | **Label said "CO₂"** while the quantity is a greenhouse-gas equivalent. | Misleading unit. |

## 2. Current formula

All quantities in tonnes. Only **collected** pickups count as avoided (`scheduled` ones are reported
separately as `committed_*`).

```
dry_t       = collected_t × (1 − MOISTURE_FRACTION)
avoided     = dry_t × (EF_CH4 × GWP_CH4 + EF_N2O × GWP_N2O) / 1000      # EF in g per kg dry = kg per t
transport   = Σ(tonnes × distance_km) × ROAD_DETOUR_FACTOR × TRANSPORT_EF / 1000
co2e_avoided_t = avoided − transport
```

### Worked example (100 t collected, average 40 km haul)

| Step | Calculation | Result |
|---|---|---|
| Dry mass | 100 × (1 − 0.10) | 90 t |
| CH₄ + N₂O avoided | 90 × (4.51 × 28 + 0.069 × 265) / 1000 = 90 × 144.565 / 1000 | 13.01 t CO₂e |
| Transport | 100 × 40 = 4 000 t·km × 1.3 × 0.11 / 1000 | 0.57 t CO₂e |
| **Net estimate** | 13.01 − 0.57 | **12.44 t CO₂e** |
| Lower estimate | 90 × (0.75 × 28 + 18.285) / 1000 − 0.57 | 2.96 t CO₂e |
| *Old code* | *100 × 1.5* | *150 t "CO₂"* |

## 3. Assumptions

| Constant (in `emissions.py`) | Value | Basis | Confidence |
|---|---|---|---|
| `MOISTURE_FRACTION` | 0.10 | Straw sold "as collected" is assumed ~10 % water, matching the burn trials the factors come from. | Medium |
| `EF_CH4_G_PER_KG_DRY` | 4.51 | Romasanta et al. (2017): rice straw at 10 % moisture. | Medium. Studies differ several-fold. |
| `EF_N2O_G_PER_KG_DRY` | 0.069 | Same study. | Medium |
| `EF_CH4_LOW_G_PER_KG_DRY` | 0.75 | Hayashi et al. (2014): rice straw, dry burn (CH₄ only). Used for the lower estimate. | Medium |
| `GWP100_CH4` / `GWP100_N2O` | 28 / 265 | IPCC AR5, 100-year horizon. (AR6 uses 27.9 / 273; for this formula the result changes by under 1 %.) | High |
| `TRANSPORT_KG_CO2E_PER_TONNE_KM` | 0.11 | Typical diesel heavy-goods-vehicle freight factors; published values range about 0.04 to 0.22 kg CO₂e per tonne-km depending on vehicle size and load. | Low for tractor-trolleys; straw is bulky, so real loads are lighter and the true factor is probably higher. |
| `ROAD_DETOUR_FACTOR` | 1.3 | Road distance is typically 20 to 40 % longer than straight-line. Pickup `distance_km` is straight-line. | Low |

Other assumptions:

* The rice-straw factors are applied to **all crops** (paddy, wheat, cotton, sugarcane). Measured factors for
  wheat and others differ (wheat CH₄ was reported higher than rice in one study); cotton and sugarcane
  factors were not found, so they are assumed equal to paddy.
* Every collected tonne is assumed to **replace field burning**. If the farmer would have ploughed it in
  anyway, the avoided emissions are lower (the *additionality* question).
* Quantities in the app are assumed to be **tonnes as collected**, not oven-dry tonnes.

## 4. Why the number dropped so much

CO₂ from burning straw is roughly 1.2 to 1.5 t per tonne of dry straw, but it is biogenic, so it is
excluded. CH₄ and N₂O are only about 0.14 t CO₂e per tonne of dry straw. The new estimate is therefore
about **10× smaller** than the old one, and it is smaller still with the lower methane factor. That gap is
the main finding of this review.

## 5. What is deliberately NOT included

* **Biogenic CO₂**, which is net zero under standard inventory conventions.
* **Emissions at the buyer.** Biomass power and brick kilns release the carbon again; biogas plants leak
  some methane. These could cancel or add to the benefit, depending on the end use.
* **Fossil fuel displaced** by the stubble (a possible additional benefit; excluded to stay conservative).
* **Baling and loading machinery fuel**, storage, and the farmer's travel.
* **Non-GHG harms avoided**: PM2.5, black carbon, CO and the health effects of smoke. For open burning
  these are arguably the most important benefit; they are not CO₂e and are not estimated here.
* Soil effects of removing residue (nutrients, organic matter).

## 6. Simulated locations affect the transport term

Distances come from stored locations. Users who do not share GPS get a **simulated** point within about
15 km of their district centre (see README, "Simulated data"). The `/api/impact` response therefore
includes `distances_approximate: true` when any collected pickup used a simulated distance. The effect on
the result is modest (transport is about 4 % of the avoided amount at a 40 km average haul and about 11 % at 100 km) but it is not exact.

## 7. Changing the assumptions

Edit the constants at the top of `emissions.py`. The tests in `tests/test_emissions.py` and
`tests/test_analytics.py` check the formula against hand-calculated values and will fail if the arithmetic
changes, so update the expected numbers deliberately. `GET /api/impact` returns the assumptions used,
under `assumptions`.

## 8. Sources

Figures were taken from published abstracts and summaries available online. Verify against the full papers
before citing them externally.

* Romasanta, R. R. et al. (2017). *How does burning of rice straw affect CH₄ and N₂O emissions? A
  comparative experiment of different on-field straw management practices.* https://hub.ifdc.org/handle/20.500.14297/2411
  (4.51 g CH₄ and 0.069 g N₂O per kg dry straw at 10 % moisture; notes that burning-related CO₂ is not net
  GHG emission and that full accounting depends on the later use of the straw.)
* Hayashi, K. et al. (2014). *Trace gas and particle emissions from open burning of three cereal crop
  residues: increase in residue moistness enhances emissions of carbon monoxide, methane, and particulate
  organic carbon.* https://agris.fao.org/search/en/records/65df41a163b8185d9cabc46f
  (CH₄ 0.75 g/kg dry for rice straw, 2.01 for wheat straw, 1.47 for barley straw; emissions rise with moisture.)
* Gadde, B. et al. (2009). *Air pollutant emissions from rice straw open field burning in India, Thailand
  and the Philippines.* Environmental Pollution. https://www.cmuccdc.org/research/213
* *Rice straw open burning: Emissions, effects and multiple benefits.* Vietnam Journal of Science,
  Technology and Engineering. (Table of reported CO₂ factors, about 790 to 1 520 g per kg dry rice straw.)
* Road-freight emission factors: GLEC Framework / UK DEFRA conversion factors as republished at
  https://www.climatiq.io (HGV well-to-wheel about 0.11 kg CO₂e per tonne-km; range about 0.04 to 0.22).
* IPCC Fifth Assessment Report, Working Group I, Chapter 8: 100-year global warming potentials.
