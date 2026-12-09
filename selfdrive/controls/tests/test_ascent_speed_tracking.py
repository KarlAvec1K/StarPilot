import pytest

from openpilot.selfdrive.controls.lib.ascent_speed_tracking import (
  get_ascent_speed_catchup_floor,
  limit_ascent_lead_accel_rise,
)


BASE = {
  "v_ego": 30.0,
  "v_cruise": 33.333,
  "is_ascent": True,
  "longitudinal_active": True,
  "acc_mode": True,
  "source_is_cruise": True,
  "no_lead": True,
  "allow_throttle": True,
  "turn_limited": False,
  "stop_active": False,
  "red_light": False,
  "brake_pressed": False,
  "gas_pressed": False,
  "force_decel": False,
  "current_accel": 0.0,
  "max_accel": 1.8,
}


def test_catchup_floor_rises_with_speed_error_and_stays_capped():
  floor_near = get_ascent_speed_catchup_floor(**{**BASE, "v_cruise": 30.0 + 1.0 / 3.6})
  floor_far = get_ascent_speed_catchup_floor(**{**BASE, "v_cruise": 30.0 + 2.0 / 3.6})

  assert floor_near is not None
  assert floor_far is not None
  assert floor_near < floor_far <= 0.24
  assert floor_near == pytest.approx(0.064)
  assert floor_far == pytest.approx(0.144)


def test_catchup_floor_is_zero_inside_deadband_and_below_highway_speed():
  assert get_ascent_speed_catchup_floor(**{**BASE, "v_cruise": 30.0 + 0.2 / 3.6}) is None
  assert get_ascent_speed_catchup_floor(**{**BASE, "v_ego": 19.0}) is None


@pytest.mark.parametrize(
  "override",
  [
    {"is_ascent": False},
    {"longitudinal_active": False},
    {"acc_mode": False},
    {"source_is_cruise": False},
    {"no_lead": False},
    {"allow_throttle": False},
    {"turn_limited": True},
    {"stop_active": True},
    {"red_light": True},
    {"brake_pressed": True},
    {"gas_pressed": True},
    {"force_decel": True},
    {"current_accel": -0.01},
  ],
)
def test_catchup_floor_is_disabled_by_each_safety_veto(override):
  assert get_ascent_speed_catchup_floor(**{**BASE, **override}) is None


def test_catchup_floor_never_exceeds_vehicle_acceleration_limit():
  floor = get_ascent_speed_catchup_floor(**{**BASE, "v_ego": 20.0, "max_accel": 0.2})

  assert floor == pytest.approx(0.2)


def test_lead_accel_release_is_ramped_and_braking_is_never_delayed():
  assert limit_ascent_lead_accel_rise(-0.9, 0.35, 0.05, enabled=True) == pytest.approx(-0.825)
  assert limit_ascent_lead_accel_rise(0.3, -0.8, 0.05, enabled=True) == pytest.approx(-0.8)
  assert limit_ascent_lead_accel_rise(-0.9, 0.35, 0.05, enabled=False) == pytest.approx(0.35)


def test_lead_accel_release_has_no_rise_when_stopped_or_dt_is_invalid():
  assert limit_ascent_lead_accel_rise(-0.9, 0.35, 0.05, enabled=False) == pytest.approx(0.35)
  assert limit_ascent_lead_accel_rise(-0.9, 0.35, 0.0, enabled=True) == pytest.approx(0.35)
