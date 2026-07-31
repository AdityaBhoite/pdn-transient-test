"""Driver-through-simulation tests.

These run the *real* drivers against the SCPI-emulating transports, so every
command string — including the UNVERIFIED ones — is parsed by a grammar and
the full waveform readout path (preamble, IEEE block, scaling) is exercised.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from pdn_test.config import load_config
from pdn_test.exceptions import AcquisitionError, InstrumentError
from pdn_test.instruments import Station, build_station


@pytest.fixture()
def station(config_dir: Path) -> Station:
    """Simulated golden-board station, PSU up, e-load on 3V3."""
    cfg = load_config(config_dir)
    st = build_station(cfg, simulate=True, board_name="golden", serial="TB-1", seed=42)
    st.psu.configure_channel(3, 5.0, 4.0)
    st.psu.channel_output(3, True)
    st.psu.master_output(True)
    st.select_rail("3V3")
    return st


class TestIdentification:
    def test_idn_strings_report_expected_models(self, station: Station) -> None:
        assert "2230-30-1" in station.psu.idn()
        assert "2380" in station.eload.idn()
        assert "DSO-X 6004A" in station.scope.idn()
        assert "DMM6500" in station.dmm.idn()

    def test_idn_strings_are_marked_simulated(self, station: Station) -> None:
        for instrument in station.all_instruments():
            assert "simulated" in instrument.idn()


class TestErrorQueue:
    def test_clean_session_has_no_errors(self, station: Station) -> None:
        station.psu.check_errors()
        station.eload.check_errors()
        station.scope.check_errors()
        station.dmm.check_errors()

    def test_unknown_command_is_queued_and_raised(self, station: Station) -> None:
        station.psu.write("BOGUS:COMMAND 1")
        with pytest.raises(InstrumentError, match="BOGUS"):
            station.psu.check_errors()
        station.psu.check_errors()  # queue drained by the failed check

    def test_query_of_unknown_command_reports_error(self, station: Station) -> None:
        with pytest.raises(InstrumentError):
            station.dmm.query_float(":NOT:A:COMMAND?")


class TestPsuAndDmm:
    def test_psu_voltage_readback(self, station: Station) -> None:
        assert station.psu.measure_voltage(3) == pytest.approx(5.0, abs=0.02)

    def test_psu_reports_reflected_input_current(self, station: Station) -> None:
        # Statics only (e-load input off): I_3V6 = 0.15 + 0.556*0.30 + 1.014*0.40
        # minus 3V3's static, replaced by the (off) e-load -> 0.317 A.
        # I_5V = 3.61 * I_3V6 / (0.9 * 5.0).
        expected = 3.610 * (0.15 + 0.556 * 0.30) / (0.9 * 5.0)
        assert station.psu.measure_current(3) == pytest.approx(expected, abs=0.05)

    def test_dmm_reads_rail_dc_voltage(self, station: Station) -> None:
        station.dmm.configure_dc_voltage(range_v=10.0, nplc=1.0)
        assert station.dmm.read() == pytest.approx(3.285, abs=0.03)

    def test_rails_read_zero_with_output_off(self, station: Station) -> None:
        station.psu.master_output(False)
        station.dmm.configure_dc_voltage(range_v=10.0, nplc=1.0)
        assert station.dmm.read() == pytest.approx(0.0, abs=0.001)


class TestScopeReadout:
    def test_waveform_round_trip_scaling(self, station: Station) -> None:
        scope = station.scope
        scope.configure_channel(1, scale_v_per_div=0.05, offset_v=3.285, coupling="DC")
        scope.set_timebase(scale_s_per_div=50e-6, position_s=150e-6)
        # Trigger mid-ripple: the board's trimmed DC level, as a DMM would set it.
        station.dmm.configure_dc_voltage(range_v=10.0, nplc=1.0)
        scope.set_edge_trigger(channel=1, level_v=station.dmm.read(), rising=True)
        scope.digitize(1)
        wave = scope.get_waveform(1)
        assert len(wave.v) == 5000
        # Window: 10 div * 50 us = 500 us, trigger 100 us from the left.
        assert wave.t[0] == pytest.approx(-100e-6, rel=1e-6)
        assert wave.t[-1] == pytest.approx(400e-6, rel=1e-2)
        # DC level survives quantise/dequantise to within an LSB + noise.
        assert float(np.mean(wave.v)) == pytest.approx(3.285, abs=0.01)
        # Representable range is offset +/- 4 divisions.
        assert wave.v_min_representable == pytest.approx(3.285 - 0.2, abs=1e-6)
        assert wave.v_max_representable < 3.285 + 0.2

    def test_waveform_before_digitize_raises(self, station: Station) -> None:
        with pytest.raises(AcquisitionError, match="before any acquisition"):
            station.scope.get_waveform(1)

    def test_trigger_that_cannot_fire_raises(self, station: Station) -> None:
        scope = station.scope
        scope.configure_channel(1, scale_v_per_div=0.05, offset_v=3.285, coupling="DC")
        scope.set_edge_trigger(channel=1, level_v=10.0, rising=True)  # far off screen
        with pytest.raises(AcquisitionError, match="never crosses"):
            scope.digitize(1)

    def test_bw_limit_reduces_switching_spike_vpp(self, station: Station) -> None:
        scope = station.scope
        scope.set_timebase(scale_s_per_div=1e-6, position_s=0.0)
        scope.set_edge_trigger(channel=1, level_v=0.0, rising=True)
        scope.configure_channel(1, 0.01, 0.0, coupling="AC", bw_limit_20mhz=False)
        scope.digitize(1)
        vpp_full = scope.measure_vpp(1)
        scope.configure_channel(1, 0.01, 0.0, coupling="AC", bw_limit_20mhz=True)
        scope.digitize(1)
        vpp_limited = scope.measure_vpp(1)
        # 3V3 switches at 4 MHz: the full-bandwidth capture must contain HF
        # spike energy that the 20 MHz limit removes.
        assert vpp_full > vpp_limited > 0.0


class TestTransientCapture:
    def test_load_step_appears_on_all_four_channels(self, station: Station) -> None:
        eload, scope = station.eload, station.scope
        eload.set_function_current()
        eload.set_level(0.2)
        eload.set_slew_max()
        eload.configure_transient(low_a=0.2, high_a=1.8, rep_rate_hz=100.0, duty=0.5)
        eload.input_on()
        eload.transient_on()

        scope.configure_channel(1, 0.05, 0.0, coupling="AC")
        scope.configure_channel(2, 0.1, 0.0, coupling="AC")
        scope.configure_channel(3, 0.5, 1.0, coupling="DC")
        scope.configure_channel(4, 1.0, 1.5, coupling="DC")
        scope.set_timebase(scale_s_per_div=50e-6, position_s=150e-6)
        scope.set_edge_trigger(channel=3, level_v=1.0, rising=True)  # 1 V/A monitor
        scope.digitize(1, 2, 3, 4)

        current = scope.get_waveform(3)
        pre = current.v[current.t < -20e-6]
        post = current.v[current.t > 50e-6]
        assert float(np.mean(pre)) == pytest.approx(0.2, abs=0.05)
        assert float(np.mean(post)) == pytest.approx(1.8, abs=0.05)

        rail = scope.get_waveform(1)
        baseline = float(np.mean(rail.v[rail.t < -20e-6]))
        dip = baseline - float(np.min(rail.v[rail.t >= 0.0]))
        assert 0.02 < dip < 0.12  # golden board: visible but well inside 164 mV

        pgood = scope.get_waveform(4)
        assert float(np.min(pgood.v)) > 3.0  # never deasserts on golden

        eload.transient_off()
        eload.input_off()
        events = station.bench.event_log
        assert events.index("eload:transient:off") < events.index("eload:input:off")
