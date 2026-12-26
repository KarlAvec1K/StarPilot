from types import SimpleNamespace

import pytest

from openpilot.selfdrive.controls.lib.lead_follow_policy import apply, ascent_pace_match_enabled


def lead(*, d_rel=40.0, v_lead=20.0, a_lead=0.0, radar=False, model_prob=0.99, y_rel=0.0):
  return SimpleNamespace(
    status=True,
    dRel=d_rel,
    vLead=v_lead,
    aLeadK=a_lead,
    radar=radar,
    modelProb=model_prob,
    yRel=y_rel,
  )


def run(lead_one, *, lead_two=None, source="lead0", active=True, v_ego=20.0,
        previous=0.0, raw=0.0, post_departure=False, blocked=False, panic=False,
        t_follow=1.45, ascent_creep=False, ascent_pace_match=False):
  return apply(
    lead_one,
    lead_two or SimpleNamespace(status=False),
    source=source,
    active=active,
    v_ego=v_ego,
    t_follow=t_follow,
    previous_target=previous,
    raw_target=raw,
    tracking=active,
    post_departure=post_departure,
    blocked=blocked,
    panic_bypass=panic,
    ascent_creep=ascent_creep,
    ascent_pace_match=ascent_pace_match,
  )


def test_follow_policy_never_reselects_or_fuses_leads():
  lead_one = lead(d_rel=80.0, v_lead=20.0)
  lead_two = lead(d_rel=35.0, v_lead=19.5)

  assert run(lead_one, lead_two=lead_two, source="lead0").lead is lead_one
  assert run(lead_one, lead_two=lead_two, source="lead1").lead is lead_two

  inactive = run(lead_one, lead_two=lead_two, source="lead1", active=False, raw=0.3)
  assert inactive.lead is None
  assert inactive.target == pytest.approx(0.3)


@pytest.mark.parametrize("blocked", [True, False])
def test_follow_policy_keeps_stop_and_panic_outputs_outside_comfort_path(blocked):
  result = run(lead(d_rel=8.0, v_lead=0.0), raw=-1.2, blocked=blocked, panic=not blocked)
  assert result.lead is None
  assert result.target == pytest.approx(-1.2)


def test_follow_policy_limits_small_post_lead_reversal():
  result = run(lead(d_rel=36.0, v_lead=20.2), v_ego=20.0, previous=-0.08, raw=0.45)
  assert result.target < 0.45
  assert result.target - (-0.08) <= 0.18


def test_follow_policy_deadbands_small_steady_sign_reversal():
  result = run(lead(d_rel=37.2, v_lead=24.0, radar=True), v_ego=24.0, previous=0.24, raw=-0.24)

  assert result.target == pytest.approx(0.0)


def test_follow_policy_deadband_does_not_mask_closing_lead():
  result = run(lead(d_rel=37.2, v_lead=22.5, a_lead=-1.0, radar=True), v_ego=24.0, previous=0.24, raw=-0.24)

  assert result.target < 0.0


def test_follow_policy_never_relaxes_material_braking():
  result = run(lead(d_rel=25.0, v_lead=18.0), v_ego=25.0, previous=0.30, raw=-1.2)
  assert result.target == pytest.approx(-1.2)


def test_follow_policy_leaves_low_speed_vision_departure_uncapped():
  # This is the range the old vision-only cap affected; below 4.5 m/s the
  # longitudinal planner still has its independent weak-lead safety cap.
  result = run(lead(d_rel=12.0, v_lead=6.0), v_ego=5.0, raw=1.4)
  assert result.accel_cap is None
  assert result.target == pytest.approx(1.4)


@pytest.mark.parametrize("v_ego", [0.0, 2.0, 4.5, 6.0, 7.9])
def test_follow_policy_low_speed_vision_never_relaxes_braking(v_ego):
  result = run(
    lead(d_rel=8.0, v_lead=max(v_ego - 0.8, 0.0), a_lead=-0.8),
    v_ego=v_ego,
    previous=0.3,
    raw=-0.6,
  )

  assert result.target <= -0.6


def test_follow_policy_bypasses_post_departure_handoff():
  result = run(lead(d_rel=46.0, v_lead=22.0), v_ego=20.0, previous=0.0, raw=0.6, post_departure=True)
  assert result.target == pytest.approx(0.6)
  assert result.accel_cap is None


def test_ascent_low_speed_stable_follow_caps_positive_surge_near_target():
  result = run(
    lead(d_rel=9.5, v_lead=2.5, radar=True),
    v_ego=2.5,
    t_follow=1.25,
    raw=0.6,
    ascent_creep=True,
  )

  assert result.accel_cap == pytest.approx(0.18)
  assert result.target == pytest.approx(0.18)


def test_ascent_creep_does_not_cap_departure_from_standstill():
  result = run(
    lead(d_rel=6.24, v_lead=1.27, a_lead=0.99, model_prob=0.9999),
    v_ego=0.0,
    raw=0.53,
    ascent_creep=True,
  )

  assert result.accel_cap is None
  assert result.target == pytest.approx(0.53)


def test_ascent_creep_rejects_relative_speed_above_existing_limit():
  result = run(
    lead(d_rel=5.76, v_lead=2.06, a_lead=0.73, model_prob=0.9999),
    v_ego=1.28,
    raw=0.42,
    ascent_creep=True,
  )

  assert result.accel_cap is None
  assert result.target == pytest.approx(0.42)


def test_ascent_low_speed_creep_does_not_change_braking_or_safety_bypasses():
  urgent_brake = run(
    lead(d_rel=9.5, v_lead=2.5, radar=True),
    v_ego=2.5,
    t_follow=1.25,
    previous=0.2,
    raw=-1.2,
    ascent_creep=True,
  )
  blocked = run(
    lead(d_rel=9.5, v_lead=2.5, radar=True),
    v_ego=2.5,
    t_follow=1.25,
    raw=0.6,
    blocked=True,
    ascent_creep=True,
  )

  assert urgent_brake.target == pytest.approx(-1.2)
  assert blocked.target == pytest.approx(0.6)


def test_ascent_low_speed_creep_is_opt_in_and_rejects_unstable_leads():
  ordinary_car = run(lead(d_rel=9.5, v_lead=2.5, radar=True), v_ego=2.5,
                     t_follow=1.25, raw=0.6)
  braking_lead = run(lead(d_rel=9.5, v_lead=2.5, a_lead=-0.8, radar=True),
                     v_ego=2.5, t_follow=1.25, raw=0.6, ascent_creep=True)

  assert ordinary_car.target == pytest.approx(0.6)
  assert ordinary_car.accel_cap is None
  assert braking_lead.target == pytest.approx(0.6)
  assert braking_lead.accel_cap is None


def test_ascent_pace_match_caps_positive_acceleration_when_lead_is_slower():
  result = run(lead(d_rel=65.0, v_lead=22.0, radar=True), v_ego=24.0,
               raw=0.55, ascent_pace_match=True)

  assert result.accel_cap == pytest.approx(0.0)
  assert result.target == pytest.approx(0.0)


def test_ascent_stable_follow_at_medium_speed_limits_nonurgent_braking():
  result = run(
    lead(d_rel=17.4, v_lead=12.0, model_prob=0.999),
    v_ego=12.0,
    raw=-0.8,
    ascent_pace_match=True,
  )

  assert -0.32 <= result.target < 0.0


def test_ascent_stable_follow_at_medium_speed_deadbands_small_reversal():
  result = run(
    lead(d_rel=17.4, v_lead=12.0, model_prob=0.999),
    v_ego=12.0,
    previous=0.2,
    raw=-0.2,
    ascent_pace_match=True,
  )

  assert result.target == pytest.approx(0.0)


def test_ascent_medium_speed_match_does_not_relax_lead_braking():
  result = run(
    lead(d_rel=17.4, v_lead=12.0, a_lead=-0.8, model_prob=0.999),
    v_ego=12.0,
    raw=-0.8,
    ascent_pace_match=True,
  )

  assert result.target == pytest.approx(-0.8)


def test_ascent_medium_speed_match_requires_confident_vision_lead():
  result = run(
    lead(d_rel=17.4, v_lead=12.0, model_prob=0.90),
    v_ego=12.0,
    raw=-0.8,
    ascent_pace_match=True,
  )

  assert result.target == pytest.approx(-0.8)


def test_medium_speed_match_extension_is_ascent_only():
  result = run(
    lead(d_rel=17.4, v_lead=12.0, model_prob=0.999),
    v_ego=12.0,
    raw=-0.8,
  )

  assert result.target == pytest.approx(-0.8)


def test_ascent_pace_match_scales_acceleration_to_lead_speed_difference():
  result = run(lead(d_rel=100.0, v_lead=25.0, radar=True), v_ego=24.0,
               raw=1.0, ascent_pace_match=True)

  assert result.accel_cap == pytest.approx(0.60)
  assert result.target == pytest.approx(0.60)


def test_ascent_pace_match_never_reduces_braking_or_bypasses_stops():
  braking = run(lead(d_rel=35.0, v_lead=22.0, a_lead=-1.0, radar=True), v_ego=24.0,
                raw=-0.8, ascent_pace_match=True)
  stopped = run(lead(d_rel=35.0, v_lead=22.0, radar=True), v_ego=24.0,
               raw=0.55, ascent_pace_match=True, blocked=True)

  assert braking.target == pytest.approx(-0.8)
  assert stopped.lead is None
  assert stopped.target == pytest.approx(0.55)


def test_ascent_pace_match_is_opt_in():
  unmodified = run(lead(d_rel=65.0, v_lead=22.0, radar=True), v_ego=24.0, raw=0.55)

  assert unmodified.accel_cap is None
  assert unmodified.target == pytest.approx(0.55)


@pytest.mark.parametrize("car_fingerprint, longitudinal, expected", [
  ("SUBARU_ASCENT", True, True),
  ("SUBARU_ASCENT", False, False),
  ("HONDA_CIVIC", True, False),
])
def test_ascent_pace_match_vehicle_gate(car_fingerprint, longitudinal, expected):
  assert ascent_pace_match_enabled(car_fingerprint, longitudinal) is expected


def test_ascent_pace_match_requires_confident_vision_lead_and_street_speed():
  low_confidence = run(lead(d_rel=65.0, v_lead=22.0, model_prob=0.90), v_ego=24.0,
                       raw=0.55, ascent_pace_match=True)
  invalid_confidence = run(lead(d_rel=65.0, v_lead=22.0, model_prob=float("nan")), v_ego=24.0,
                           raw=0.55, ascent_pace_match=True)
  low_speed = run(lead(d_rel=30.0, v_lead=5.0, radar=True), v_ego=7.0,
                  raw=0.55, ascent_pace_match=True)

  assert low_confidence.accel_cap is None
  assert low_confidence.target == pytest.approx(0.55)
  assert invalid_confidence.accel_cap is None
  assert invalid_confidence.target == pytest.approx(0.55)
  assert low_speed.accel_cap is None
  assert low_speed.target == pytest.approx(0.55)


def test_ascent_urban_follow_limits_positive_surge_near_desired_gap():
  result = run(lead(d_rel=13.25, v_lead=5.0), v_ego=5.0, raw=0.6,
               ascent_pace_match=True)
  assert result.accel_cap == pytest.approx(0.0)
  assert result.target == pytest.approx(0.0)


def test_ascent_urban_follow_allows_progressive_acceleration_with_more_gap():
  near = run(lead(d_rel=13.25, v_lead=5.0), v_ego=5.0, raw=0.6, ascent_pace_match=True)
  opening = run(lead(d_rel=17.25, v_lead=5.0), v_ego=5.0, raw=0.6, ascent_pace_match=True)
  assert 0.0 < opening.target <= 0.6
  assert opening.target > near.target


@pytest.mark.parametrize('raw', [-1.2, -0.4, -0.01, 0.0])
def test_ascent_urban_follow_never_relaxes_braking(raw):
  result = run(lead(d_rel=13.25, v_lead=5.0), v_ego=5.0, raw=raw, ascent_pace_match=True)
  assert result.target == pytest.approx(raw)


@pytest.mark.parametrize('kwargs', [
  {'ascent_pace_match': False},
  {'ascent_pace_match': True, 'blocked': True},
  {'ascent_pace_match': True, 'panic': True},
  {'ascent_pace_match': True, 'post_departure': True},
  {'ascent_pace_match': True, 'source': 'cruise'},
])
def test_ascent_urban_follow_respects_existing_bypasses(kwargs):
  result = run(lead(d_rel=13.25, v_lead=5.0), v_ego=5.0, raw=0.6, **kwargs)
  assert result.target == pytest.approx(0.6)
  assert result.accel_cap is None


@pytest.mark.parametrize('lead_kwargs', [
  {'model_prob': 0.90}, {'model_prob': float('nan')}, {'a_lead': -0.8},
  {'v_lead': 0.0}, {'radar': True},
])
def test_ascent_urban_follow_leaves_unqualified_leads_unchanged(lead_kwargs):
  values = {'d_rel': 13.25, 'v_lead': 5.0, **lead_kwargs}
  result = run(lead(**values), v_ego=5.0, raw=0.6, ascent_pace_match=True)
  assert result.target == pytest.approx(0.6)
  assert result.accel_cap is None


def test_ascent_urban_follow_joins_existing_pace_cap_at_eight_mps():
  below = run(lead(d_rel=17.6, v_lead=8.0), v_ego=7.999, raw=0.6, ascent_pace_match=True)
  above = run(lead(d_rel=17.6, v_lead=8.0), v_ego=8.0, raw=0.6, ascent_pace_match=True)
  assert below.target == pytest.approx(above.target, abs=0.002)
