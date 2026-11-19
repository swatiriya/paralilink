"""CO2e impact estimate for stubble that is sold instead of being burned in the field.

Every constant below is an ASSUMPTION; see docs/CO2_METHODOLOGY.md for sources, limits and
how to change them. The result is an order-of-magnitude estimate, NOT a certified figure.

    avoided   = dry_tonnes * (EF_CH4 * GWP_CH4 + EF_N2O * GWP_N2O) / 1000
    transport = tonne_km * ROAD_DETOUR_FACTOR * TRANSPORT_KG_CO2E_PER_TONNE_KM / 1000
    net       = avoided - transport                      (all in tonnes CO2e)

Biogenic CO2 from burning straw is deliberately NOT counted as avoided: it is the same carbon the
crop absorbed that season, so inventories treat it as net zero. Only the CH4 and N2O released by
open burning are counted.
"""
MOISTURE_FRACTION = 0.10          # straw sold "as collected" is ~10 % water (matches the burn trials used)
EF_CH4_G_PER_KG_DRY = 4.51        # Romasanta et al. 2017, rice straw, 10 % moisture (estimate)
EF_N2O_G_PER_KG_DRY = 0.069       # same study
EF_CH4_LOW_G_PER_KG_DRY = 0.75    # Hayashi et al. 2014, rice straw, dry burn (lower bound; CH4 only)
GWP100_CH4 = 28                   # IPCC AR5
GWP100_N2O = 265                  # IPCC AR5
TRANSPORT_KG_CO2E_PER_TONNE_KM = 0.11   # typical diesel HGV, well-to-wheel (GLEC/DEFRA-type factors 0.04-0.22)
ROAD_DETOUR_FACTOR = 1.3          # road km ~ 1.3 x straight-line km (pickup distance is straight-line)


def avoided_co2e_t(tonnes, ch4_g_per_kg=EF_CH4_G_PER_KG_DRY):
    """Tonnes CO2e of CH4 + N2O that open burning of `tonnes` of collected stubble would have emitted."""
    dry = max(float(tonnes), 0.0) * (1 - MOISTURE_FRACTION)
    return dry * (ch4_g_per_kg * GWP100_CH4 + EF_N2O_G_PER_KG_DRY * GWP100_N2O) / 1000.0


def transport_co2e_t(tonne_km):
    """Tonnes CO2e of hauling `tonne_km` (tonnes x straight-line km) by road."""
    return max(float(tonne_km), 0.0) * ROAD_DETOUR_FACTOR * TRANSPORT_KG_CO2E_PER_TONNE_KM / 1000.0


def estimate(collected_t, committed_t, collected_tonne_km):
    """Impact summary. Only COLLECTED stubble counts as avoided (booked-but-not-collected is 'committed')."""
    gross, low = avoided_co2e_t(collected_t), avoided_co2e_t(collected_t, EF_CH4_LOW_G_PER_KG_DRY)
    transport = transport_co2e_t(collected_tonne_km)
    r = lambda x: round(x, 2)
    return {
        "collected_tonnes": r(collected_t), "committed_tonnes": r(committed_t),
        "co2e_avoided_gross_t": r(gross), "transport_co2e_t": r(transport),
        "co2e_avoided_t": r(gross - transport),
        "co2e_avoided_low_t": r(low - transport),
        "committed_co2e_avoided_t": r(avoided_co2e_t(committed_t)),
        "assumptions": {
            "moisture_fraction": MOISTURE_FRACTION, "ef_ch4_g_per_kg_dry": EF_CH4_G_PER_KG_DRY,
            "ef_n2o_g_per_kg_dry": EF_N2O_G_PER_KG_DRY, "gwp100_ch4": GWP100_CH4, "gwp100_n2o": GWP100_N2O,
            "transport_kg_co2e_per_tonne_km": TRANSPORT_KG_CO2E_PER_TONNE_KM, "road_detour_factor": ROAD_DETOUR_FACTOR,
            "biogenic_co2_counted": False, "end_use_emissions_counted": False,
            "note": "Order-of-magnitude estimate; see docs/CO2_METHODOLOGY.md"},
    }
