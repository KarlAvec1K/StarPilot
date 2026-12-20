from types import SimpleNamespace

import pytest

from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc


def make_lead(d_rel: float, v_lead: float):
  return SimpleNamespace(
    status=True,
    dRel=d_rel,
    vLead=v_lead,
    aLeadK=0.04,
    aLeadTau=1.5,
    radar=False,
    modelProb=0.99,
  )


def make_model_lead():
  return SimpleNamespace(
    prob=0.99,
    x=[76.0, 120.0, 170.0, 225.0, 285.0, 350.0],
    v=[30.5, 30.4, 30.3, 30.2, 30.1, 30.0],
  )


def test_nonurgent_duplicate_vision_filter_damps_model_lead_speed_jump():
  mpc = LongitudinalMpc()
  mpc.set_cur_state(30.3, 0.0)
  mpc.current_filter_time = 1.2
  model_lead = make_model_lead()

  mpc.process_lead(make_lead(76.0, 30.5), model_lead=model_lead, smooth_duplicate_vision=True)
  filtered = mpc.process_lead(make_lead(55.7, 24.4), model_lead=model_lead, smooth_duplicate_vision=True)

  assert filtered[0, 0] == pytest.approx(55.7)
  assert 24.4 < mpc.duplicate_lead_v_filters[0].x < 30.5
  assert filtered[0, 1] > 24.4


def test_model_lead_remains_raw_when_duplicate_vision_filter_is_not_enabled():
  mpc = LongitudinalMpc()
  mpc.set_cur_state(30.3, 0.0)
  model_lead = make_model_lead()

  raw = mpc.process_lead(make_lead(55.7, 24.4), model_lead=model_lead, smooth_duplicate_vision=False)

  assert raw[0, 0] == pytest.approx(55.7)
  assert raw[0, 1] == pytest.approx(24.4)
