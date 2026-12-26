#!/usr/bin/env python3
"""Small, deterministic policy for ordinary moving-lead following.

Stop, departure, and model-target decisions remain in longitudinal_planner.
This policy only shapes the non-urgent follow output after MPC has selected a
lead.  Keeping that boundary explicit prevents comfort smoothing from weakening
the raw lead safety path.
"""

from dataclasses import dataclass

import numpy as np

from openpilot.selfdrive.controls.lib.lead_behavior import is_radarless_matched_follow_window
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import desired_follow_distance


FOLLOW_MIN_SPEED = 8.0
FOLLOW_MATCHED_MIN_SPEED = 22.0
FOLLOW_MAX_CLOSING = 3.5
FOLLOW_MAX_LEAD_BRAKE = 0.35
FOLLOW_GAP_BUFFER_MIN = 4.0
FOLLOW_GAP_BUFFER_GAIN = 0.15
FOLLOW_TRANSITION_MIN_STEP = 0.06
FOLLOW_TRANSITION_MAX_STEP = 0.18
FOLLOW_TRANSITION_MIN_TTC = 6.0
FOLLOW_HEADWAY_MARGIN = 0.90
FOLLOW_SIGN_CROSS_STEP = 0.10
FOLLOW_TRANSITION_MAX_BRAKE = 0.25
FOLLOW_STEADY_DEADBAND_MAX_TARGET = 0.28
FOLLOW_STEADY_DEADBAND_MAX_CLOSING = 0.75
FOLLOW_STEADY_DEADBAND_MAX_HEADWAY_MARGIN = 0.90
ASCENT_CREEP_MIN_SPEED = 1.0
ASCENT_CREEP_MAX_SPEED = 3.0
ASCENT_CREEP_MAX_RELATIVE_SPEED = 0.5
ASCENT_CREEP_MAX_LEAD_BRAKE = 0.20
ASCENT_CREEP_MIN_MODEL_PROB = 0.98
ASCENT_CREEP_GAP_ERROR_MIN = -0.5
ASCENT_CREEP_GAP_ERROR_MAX = 2.5
ASCENT_CREEP_ACCEL_CAP = 0.18
ASCENT_PACE_MATCH_MIN_SPEED = 8.0
ASCENT_PACE_MATCH_MIN_MODEL_PROB = 0.95
ASCENT_PACE_MATCH_MAX_LEAD_BRAKE = 0.35
ASCENT_PACE_MATCH_SPEED_GAIN = 0.60
ASCENT_PACE_MATCH_MAX_ACCEL = 0.60
ASCENT_PACE_MATCH_SPEED_DEADBAND = 0.15
ASCENT_MATCHED_MIN_SPEED = 8.0
ASCENT_MATCHED_MIN_MODEL_PROB = 0.95
ASCENT_URBAN_BLEND_START = 3.0
ASCENT_URBAN_BLEND_FULL = 4.0
ASCENT_URBAN_PACE_BLEND_START = 6.5
ASCENT_URBAN_MAX_ACCEL = 0.60
ASCENT_URBAN_REL_SPEED_GAIN = 0.45
ASCENT_URBAN_GAP_GAIN = 0.10


@dataclass(frozen=True)
class FollowResult:
  lead: object | None
  accel_cap: float | None
  brake_floor: float | None
  target: float


def ascent_pace_match_enabled(car_fingerprint: str, openpilot_longitudinal_control: bool) -> bool:
  return str(car_fingerprint) == "SUBARU_ASCENT" and bool(openpilot_longitudinal_control)


def _lead_brake(lead) -> float:
  return max(0.0, -float(getattr(lead, "aLeadK", 0.0)))


def _lead_prob(lead) -> float:
  return float(getattr(lead, "modelProb", 1.0 if bool(getattr(lead, "radar", False)) else 0.0))


def _headway(lead, v_ego: float) -> float:
  return float(lead.dRel) / max(float(v_ego), 1e-3)


def _matched(lead, v_ego: float, t_follow: float, *, min_speed: float = FOLLOW_MATCHED_MIN_SPEED,
             min_model_prob: float | None = None) -> bool:
  if lead is None or not lead.status or float(v_ego) < float(min_speed):
    return False

  relative_speed = float(v_ego) - float(lead.vLead)
  if not (-1.2 <= relative_speed <= 2.2) or _lead_brake(lead) > FOLLOW_MAX_LEAD_BRAKE:
    return False

  if not bool(getattr(lead, "radar", False)):
    lead_prob = _lead_prob(lead)
    if (not np.isfinite(lead_prob) or
        (min_model_prob is not None and lead_prob < float(min_model_prob)) or
        not is_radarless_matched_follow_window(
          v_ego, lead.dRel, lead.vLead, t_follow,
          radar=False, lead_brake=_lead_brake(lead), lead_prob=lead_prob,
          min_speed=min_speed,
        )):
      return False

  headway = _headway(lead, v_ego)
  return max(1.05, float(t_follow) - 0.35) <= headway <= float(t_follow) + 0.90


def select_lead(lead_one, lead_two, source: str, active: bool, v_ego: float, t_follow: float):
  """Return the lead already selected by MPC; never fuse or re-select tracks."""
  if not active:
    return None
  if source == "lead1":
    return lead_two if lead_two is not None and lead_two.status else None
  if source == "lead0":
    return lead_one if lead_one is not None and lead_one.status else None
  if lead_one is not None and lead_one.status:
    return lead_one
  if lead_two is not None and lead_two.status:
    return lead_two
  return None


def is_nonurgent_duplicate_vision_follow(lead_one, lead_two, v_ego: float, t_follow: float, mpc) -> bool:
  """Keep MPC's duplicate-track filter only for clearly non-urgent vision pairs."""
  if (lead_one is None or lead_two is None or not lead_one.status or not lead_two.status or
      bool(getattr(lead_one, "radar", False)) or bool(getattr(lead_two, "radar", False))):
    return False
  if not mpc.leads_are_near_duplicates(lead_one, lead_two, v_ego, vision_min_speed=10.0):
    return False

  closing_speed = max(0.0, float(v_ego) - float(lead_one.vLead))
  ttc = float(lead_one.dRel) / max(closing_speed, 0.1) if closing_speed > 0.1 else float("inf")
  headway = float(lead_one.dRel) / max(float(v_ego), 1e-3)
  return ttc > 6.0 and headway > max(0.85, float(t_follow) - 0.45)


def _catchup_cap(lead, v_ego: float, t_follow: float, *, source: str, tracking: bool,
                 post_departure: bool) -> float | None:
  if lead is None or not lead.status or post_departure:
    return None

  radar = bool(getattr(lead, "radar", False))
  brake = _lead_brake(lead)
  if v_ego < FOLLOW_MIN_SPEED:
    return None

  lead_delta = float(lead.vLead) - float(v_ego)
  minimum_delta = -0.5
  if lead_delta < minimum_delta:
    return None

  gap_error = float(lead.dRel) - float(desired_follow_distance(v_ego, lead.vLead, t_follow))
  buffer = max(FOLLOW_GAP_BUFFER_MIN, FOLLOW_GAP_BUFFER_GAIN * float(v_ego))
  if gap_error > buffer:
    return None

  if radar and tracking and _matched(lead, v_ego, t_follow):
    if gap_error > buffer - 0.75:
      return None
    if source == "cruise" and gap_error <= 0.75 and lead_delta < minimum_delta:
      return 0.04

  edge = np.interp(lead_delta, [-0.5, 0.0, 1.0], [0.16, 0.08, 0.02])
  near = min(float(edge), 0.03)
  gap_factor = float(np.clip(max(gap_error, 0.0) / max(buffer, 0.1), 0.0, 1.0))
  cap = float(np.interp(gap_factor, [0.0, 1.0], [near, float(edge)]))
  allowance = float(np.clip(gap_error / 4.0, 0.0, 1.0))
  if v_ego >= 12.0:
    allowance *= 0.55 * float(np.clip((0.35 - brake) / 0.35, 0.0, 1.0))
  cap += allowance * 0.55
  entry = float(np.clip((v_ego - 8.0) / 4.0, 0.0, 1.0))
  cap = float(np.interp(entry, [0.0, 1.0], [1.5, cap]))
  return min(1.5, cap)


def _matched_brake_floor(lead, v_ego: float, t_follow: float, *, matched: bool | None = None) -> float | None:
  if matched is None:
    matched = _matched(lead, v_ego, t_follow)
  if lead is None or not matched:
    return None

  relative_speed = float(v_ego) - float(lead.vLead)
  decel = float(np.interp(relative_speed, [-1.2, 0.0, 2.2], [0.08, 0.12, 0.32]))
  deficit = float(np.clip((float(t_follow) - _headway(lead, v_ego)) / 0.35, 0.0, 1.0))
  return -min(0.32, decel + 0.05 * deficit)


def _transition_target(lead, v_ego: float, t_follow: float, previous: float, target: float) -> float | None:
  if lead is None or not lead.status:
    return None
  if abs(float(target) - float(previous)) < 0.06:
    return None
  if _lead_brake(lead) > 0.8:
    return None
  # The follow smoother may shape small MPC reversals, but it must never turn
  # an already meaningful braking request into a coast request.
  if float(target) < -FOLLOW_TRANSITION_MAX_BRAKE:
    return None

  closing = max(0.0, float(v_ego) - float(lead.vLead))
  ttc = float(lead.dRel) / max(closing, 0.1) if closing > 0.1 else float("inf")
  margin = _headway(lead, v_ego) - float(t_follow)
  if closing > FOLLOW_MAX_CLOSING or ttc < FOLLOW_TRANSITION_MIN_TTC or margin > FOLLOW_HEADWAY_MARGIN:
    return None

  opening = max(0.0, float(lead.vLead) - float(v_ego))
  up_step = float(np.interp(opening, [0.0, 1.0, 2.25],
                            [FOLLOW_TRANSITION_MIN_STEP, 0.12, FOLLOW_TRANSITION_MAX_STEP]))
  down_step = float(np.interp(closing, [0.0, FOLLOW_MAX_CLOSING], [0.06, 0.18]))
  if float(previous) * float(target) < 0.0:
    up_step = down_step = FOLLOW_SIGN_CROSS_STEP

  limited = float(np.clip(target, float(previous) - down_step, float(previous) + up_step))
  return limited if abs(limited - float(target)) > 1e-6 else None


def _steady_follow_deadband(lead, v_ego: float, t_follow: float, previous: float, target: float,
                            *, matched: bool | None = None) -> float:
  """Remove only small sign reversals in an already matched, non-urgent follow."""
  if matched is None:
    matched = _matched(lead, v_ego, t_follow)
  if not matched:
    return float(target)
  if float(lead.vLead) - float(v_ego) > 0.15:
    return float(target)
  if max(0.0, float(v_ego) - float(lead.vLead)) > FOLLOW_STEADY_DEADBAND_MAX_CLOSING:
    return float(target)
  if _headway(lead, v_ego) - float(t_follow) > FOLLOW_STEADY_DEADBAND_MAX_HEADWAY_MARGIN:
    return float(target)
  if (
    float(previous) * float(target) < 0.0 and
    abs(float(previous)) <= FOLLOW_STEADY_DEADBAND_MAX_TARGET and
    abs(float(target)) <= FOLLOW_STEADY_DEADBAND_MAX_TARGET
  ):
    return 0.0
  return float(target)


def _ascent_creep_accel_cap(lead, v_ego: float, t_follow: float, target: float) -> float | None:
  """Limit only positive Ascent crawl acceleration near a stable lead target."""
  if lead is None or not lead.status or target <= 0.0:
    return None
  if not ASCENT_CREEP_MIN_SPEED <= float(v_ego) <= ASCENT_CREEP_MAX_SPEED:
    return None
  if _lead_brake(lead) > ASCENT_CREEP_MAX_LEAD_BRAKE:
    return None
  if not bool(getattr(lead, "radar", False)) and _lead_prob(lead) < ASCENT_CREEP_MIN_MODEL_PROB:
    return None

  relative_speed = float(v_ego) - float(lead.vLead)
  if abs(relative_speed) > ASCENT_CREEP_MAX_RELATIVE_SPEED:
    return None

  desired_gap = float(desired_follow_distance(float(v_ego), float(lead.vLead), float(t_follow)))
  gap_error = float(lead.dRel) - desired_gap
  if not ASCENT_CREEP_GAP_ERROR_MIN <= gap_error <= ASCENT_CREEP_GAP_ERROR_MAX:
    return None

  return min(float(target), ASCENT_CREEP_ACCEL_CAP)


def _ascent_pace_match_accel_cap(lead, v_ego: float) -> float | None:
  """Cap positive Ascent follow acceleration to the selected lead's pace."""
  if lead is None or not lead.status or float(v_ego) < ASCENT_PACE_MATCH_MIN_SPEED:
    return None
  lead_accel = float(getattr(lead, "aLeadK", 0.0))
  if not np.isfinite(lead_accel) or max(0.0, -lead_accel) > ASCENT_PACE_MATCH_MAX_LEAD_BRAKE:
    return None
  if not bool(getattr(lead, "radar", False)):
    lead_prob = _lead_prob(lead)
    if not np.isfinite(lead_prob) or lead_prob < ASCENT_PACE_MATCH_MIN_MODEL_PROB:
      return None

  relative_speed = float(lead.vLead) - float(v_ego)
  if not np.isfinite(relative_speed):
    return None
  if relative_speed <= ASCENT_PACE_MATCH_SPEED_DEADBAND:
    return 0.0
  return min(ASCENT_PACE_MATCH_MAX_ACCEL, ASCENT_PACE_MATCH_SPEED_GAIN * relative_speed)


def _ascent_urban_follow_cap(lead, v_ego: float, t_follow: float, target: float) -> float | None:
  """Taper positive requests near a moving vision lead. Never relax braking."""
  if lead is None or not lead.status or bool(getattr(lead, "radar", False)) or target <= 0.0:
    return None
  if not ASCENT_URBAN_BLEND_START < v_ego < ASCENT_PACE_MATCH_MIN_SPEED:
    return None
  v_lead = float(lead.vLead)
  distance = float(lead.dRel)
  lead_accel = float(getattr(lead, "aLeadK", 0.0))
  probability = _lead_prob(lead)
  if not all(np.isfinite(x) for x in (v_ego, v_lead, distance, lead_accel, probability, t_follow, target)):
    return None
  if (v_lead < 1.0 or distance <= 0.0 or t_follow <= 0.0 or
      probability < ASCENT_PACE_MATCH_MIN_MODEL_PROB or
      max(0.0, -lead_accel) > ASCENT_PACE_MATCH_MAX_LEAD_BRAKE):
    return None

  gap_error = distance - float(desired_follow_distance(v_ego, v_lead, t_follow))
  relative_speed = v_lead - v_ego
  urban_cap = float(np.clip(ASCENT_URBAN_REL_SPEED_GAIN * relative_speed +
                            ASCENT_URBAN_GAP_GAIN * gap_error, 0.0, ASCENT_URBAN_MAX_ACCEL))
  # Fade the cap when the lead is far beyond the desired gap.
  gap_weight = float(np.clip((8.0 - gap_error) / 4.0, 0.0, 1.0))
  urban_target = target + gap_weight * (min(target, urban_cap) - target)
  # Join the existing pace cap continuously at its 8 m/s entry point.
  pace_cap = 0.0 if relative_speed <= ASCENT_PACE_MATCH_SPEED_DEADBAND else min(
    ASCENT_PACE_MATCH_MAX_ACCEL, ASCENT_PACE_MATCH_SPEED_GAIN * relative_speed)
  pace_weight = float(np.clip((v_ego - ASCENT_URBAN_PACE_BLEND_START) /
                              (ASCENT_PACE_MATCH_MIN_SPEED - ASCENT_URBAN_PACE_BLEND_START), 0.0, 1.0))
  blended = urban_target + pace_weight * (min(target, pace_cap) - urban_target)
  entry = float(np.clip((v_ego - ASCENT_URBAN_BLEND_START) /
                        (ASCENT_URBAN_BLEND_FULL - ASCENT_URBAN_BLEND_START), 0.0, 1.0))
  cap = target + entry * (blended - target)
  return cap if cap < target else None


def apply(lead_one, lead_two, *, source: str, active: bool, v_ego: float, t_follow: float,
          previous_target: float, raw_target: float, tracking: bool, post_departure: bool,
          blocked: bool, panic_bypass: bool, ascent_creep: bool = False,
          ascent_pace_match: bool = False) -> FollowResult:
  if blocked or panic_bypass or post_departure:
    return FollowResult(None, None, None, float(raw_target))

  lead = select_lead(lead_one, lead_two, source, active, v_ego, t_follow)
  if lead is None:
    return FollowResult(None, None, None, float(raw_target))

  cap = _catchup_cap(lead, v_ego, t_follow, source=source, tracking=tracking,
                     post_departure=post_departure)
  if ascent_pace_match:
    pace_match_cap = _ascent_pace_match_accel_cap(lead, v_ego)
    if pace_match_cap is not None:
      cap = pace_match_cap if cap is None else min(cap, pace_match_cap)
    if tracking and source in ("lead0", "lead1"):
      urban_cap = _ascent_urban_follow_cap(lead, v_ego, t_follow, float(raw_target))
      if urban_cap is not None:
        cap = urban_cap if cap is None else min(cap, urban_cap)
  matched = _matched(
    lead, v_ego, t_follow,
    min_speed=ASCENT_MATCHED_MIN_SPEED if ascent_pace_match else FOLLOW_MATCHED_MIN_SPEED,
    min_model_prob=ASCENT_MATCHED_MIN_MODEL_PROB if ascent_pace_match else None,
  )
  floor = _matched_brake_floor(lead, v_ego, t_follow, matched=matched)
  target = float(raw_target)
  if floor is not None:
    target = max(target, floor)
  if cap is not None:
    target = min(target, cap)
  if ascent_creep:
    creep_cap = _ascent_creep_accel_cap(lead, v_ego, t_follow, target)
    if creep_cap is not None:
      cap = creep_cap if cap is None else min(cap, creep_cap)
      target = min(target, creep_cap)
  deadband_target = _steady_follow_deadband(
    lead, v_ego, t_follow, previous_target, target, matched=matched,
  )
  if deadband_target != target:
    target = deadband_target
  else:
    transition = _transition_target(lead, v_ego, t_follow, previous_target, target)
    if transition is not None:
      target = transition
  return FollowResult(lead, cap, floor, target)
