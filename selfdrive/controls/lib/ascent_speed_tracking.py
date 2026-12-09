import math


MIN_CATCHUP_SPEED_MPS = 70.0 / 3.6
MIN_SPEED_ERROR_KPH = 0.2
CATCHUP_ACCEL_PER_KPH = 0.08
MAX_CATCHUP_ACCEL_MPS2 = 0.24
ASCENT_LEAD_ACCEL_RISE_RATE = 1.5


def get_ascent_speed_catchup_floor(
  v_ego: float,
  v_cruise: float,
  *,
  is_ascent: bool,
  longitudinal_active: bool,
  acc_mode: bool,
  source_is_cruise: bool,
  no_lead: bool,
  allow_throttle: bool,
  turn_limited: bool,
  stop_active: bool,
  red_light: bool,
  brake_pressed: bool,
  gas_pressed: bool,
  force_decel: bool,
  current_accel: float,
  max_accel: float,
) -> float | None:
  """Return a small cruise catch-up floor when every safety gate is clear."""
  values = (v_ego, v_cruise, current_accel, max_accel)
  if not all(math.isfinite(float(value)) for value in values):
    return None
  if current_accel < 0.0:
    return None

  eligible = (
    is_ascent
    and longitudinal_active
    and acc_mode
    and source_is_cruise
    and no_lead
    and allow_throttle
    and not turn_limited
    and not stop_active
    and not red_light
    and not brake_pressed
    and not gas_pressed
    and not force_decel
    and v_ego >= MIN_CATCHUP_SPEED_MPS
    and max_accel > 0.0
  )
  if not eligible:
    return None

  speed_error_kph = (v_cruise - v_ego) * 3.6
  if speed_error_kph <= MIN_SPEED_ERROR_KPH + 1e-6:
    return None

  floor = min(
    CATCHUP_ACCEL_PER_KPH * (speed_error_kph - MIN_SPEED_ERROR_KPH),
    MAX_CATCHUP_ACCEL_MPS2,
    max_accel,
  )
  return floor if floor > 0.0 else None


def limit_ascent_lead_accel_rise(previous_accel: float, target_accel: float, dt: float, enabled: bool) -> float:
  """Limit only acceleration release in follow; stronger braking always passes through."""
  values = (previous_accel, target_accel, dt)
  if not all(math.isfinite(float(value)) for value in values):
    return target_accel
  if not enabled or dt <= 0.0 or target_accel <= previous_accel:
    return target_accel

  max_target = previous_accel + ASCENT_LEAD_ACCEL_RISE_RATE * dt
  return min(target_accel, max_target)
