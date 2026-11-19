import pytest
import emissions as E


def test_hand_calculated_example():
    # 100 t as collected -> 90 t dry; per dry tonne: 4.51 kg CH4 * 28 + 0.069 kg N2O * 265 = 144.565 kg CO2e
    assert E.avoided_co2e_t(100) == pytest.approx(90 * 144.565 / 1000)
    assert E.transport_co2e_t(4000) == pytest.approx(4000 * 1.3 * 0.11 / 1000)          # 0.572 t


def test_scales_linearly_and_handles_zero_and_negative():
    assert E.avoided_co2e_t(0) == 0 and E.avoided_co2e_t(-5) == 0 and E.transport_co2e_t(-1) == 0
    assert E.avoided_co2e_t(200) == pytest.approx(2 * E.avoided_co2e_t(100))


def test_low_estimate_is_below_central_and_central_is_far_below_old_flat_factor():
    r = E.estimate(100, 100, 0)
    assert 0 < r["co2e_avoided_low_t"] < r["co2e_avoided_t"] < 15      # the old code claimed 100 t * 1.5 = 150 t


def test_net_is_gross_minus_transport_and_stays_positive_within_max_radius():
    r = E.estimate(100, 100, 100 * 500)                                # every tonne hauled the maximum 500 km
    assert r["co2e_avoided_t"] == pytest.approx(r["co2e_avoided_gross_t"] - r["transport_co2e_t"], abs=0.01)
    assert r["co2e_avoided_t"] > 0


def test_committed_is_reported_separately():
    r = E.estimate(10, 40, 0)
    assert r["collected_tonnes"] == 10 and r["committed_tonnes"] == 40 and r["committed_co2e_avoided_t"] > r["co2e_avoided_gross_t"]


def test_assumptions_are_published_with_the_result():
    a = E.estimate(1, 1, 0)["assumptions"]
    assert a["gwp100_ch4"] == 28 and a["moisture_fraction"] == 0.1 and a["end_use_emissions_counted"] is False
