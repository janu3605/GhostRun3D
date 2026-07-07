"""
Generate a realistic sample race payload for frontend development.

Produces a JSON file containing a ~3.5 km run through Central Park
with variable runner speed, heart-rate zones, and a constant-pace
ghost at 5:30 /km.

Usage:
    python generate_sample_data.py
    → writes ../frontend/data/sample-race.json
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np

# ── Route: Central Park loop (~3.5 km) ─────────────────────────────

# Waypoints hand-picked for visual interest on 3D terrain
WAYPOINTS = np.array([
    # [lat, lng, altitude_m]
    [40.7681, -73.9819, 18],   # Central Park South entrance
    [40.7698, -73.9782, 22],   # The Pond overlook
    [40.7720, -73.9745, 30],   # Wollman Rink area
    [40.7742, -73.9718, 38],   # The Mall approach
    [40.7762, -73.9700, 32],   # Bethesda Fountain
    [40.7785, -73.9688, 28],   # Loeb Boathouse
    [40.7810, -73.9672, 42],   # Belvedere Castle climb
    [40.7838, -73.9658, 48],   # Summit / Great Lawn edge
    [40.7855, -73.9640, 40],   # Reservoir approach
    [40.7860, -73.9605, 35],   # Reservoir east turn
    [40.7845, -73.9575, 30],   # East path descent
    [40.7820, -73.9560, 25],   # Engineers' Gate area
    [40.7795, -73.9575, 22],   # South loop
    [40.7770, -73.9600, 20],   # Conservatory Water
    [40.7745, -73.9630, 18],   # Model boat pond
    [40.7718, -73.9665, 22],   # Rumsey Playfield
    [40.7695, -73.9710, 25],   # Literary Walk
    [40.7681, -73.9760, 20],   # Back toward start
    [40.7678, -73.9800, 18],   # Approaching finish
    [40.7681, -73.9819, 18],   # Finish = Start
])


def cubic_interpolate(waypoints: np.ndarray, n_points: int) -> np.ndarray:
    """Interpolate waypoints with cubic spline for smooth curves."""
    from scipy.interpolate import CubicSpline

    t_wp = np.linspace(0, 1, len(waypoints))
    t_out = np.linspace(0, 1, n_points)

    result = np.zeros((n_points, 3))
    for col in range(3):
        cs = CubicSpline(t_wp, waypoints[:, col], bc_type="periodic")
        result[:, col] = cs(t_out)

    return result


def haversine_cumulative(lats: np.ndarray, lngs: np.ndarray) -> np.ndarray:
    """Compute cumulative Haversine distances (metres)."""
    R = 6_371_008.8
    lat_r = np.radians(lats)
    lng_r = np.radians(lngs)
    dlat = np.diff(lat_r)
    dlng = np.diff(lng_r)
    a = np.sin(dlat / 2) ** 2 + np.cos(lat_r[:-1]) * np.cos(lat_r[1:]) * np.sin(dlng / 2) ** 2
    c = 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a))
    cum = np.zeros(len(lats))
    cum[1:] = np.cumsum(R * c)
    return cum


def generate_sample_data() -> dict:
    """Generate a complete race payload."""
    N = 350  # GPS sample count (≈ one per 3 seconds)

    # ── Smooth path ────────────────────────────────────────────
    path = cubic_interpolate(WAYPOINTS, N)
    lats = path[:, 0]
    lngs = path[:, 1]
    alts = path[:, 2]

    # ── Cumulative distance ────────────────────────────────────
    cum_dist = haversine_cumulative(lats, lngs)
    total_dist_m = cum_dist[-1]
    total_dist_km = total_dist_m / 1000.0

    # ── Runner timestamps (variable speed) ─────────────────────
    # Base pace: ~5:00/km (3.33 m/s), with variation
    t_param = np.linspace(0, 1, N)

    # Speed profile: warm up → cruise → hill slowdown → sprint → cool down
    base_speed = 3.33  # m/s (5:00/km)
    speed = np.ones(N) * base_speed
    speed *= 1.0 - 0.15 * np.exp(-t_param * 8)          # warm-up (slower start)
    speed *= 1.0 - 0.20 * np.maximum(0, np.sin(t_param * 2 * np.pi))  # hill effort
    speed *= 1.0 + 0.10 * np.maximum(0, np.sin((t_param - 0.7) * 10))  # sprint burst
    speed = np.clip(speed, 2.5, 4.5)

    # Integrate: time[i] = sum of (segment_dist / speed) up to i
    segment_dists = np.diff(cum_dist)
    segment_times = segment_dists / speed[1:]
    runner_times = np.zeros(N)
    runner_times[1:] = np.cumsum(segment_times)

    # ── Ghost timestamps (constant 5:30/km) ────────────────────
    ghost_speed = 1000.0 / 330.0  # 5:30/km → m/s
    ghost_times = cum_dist / ghost_speed

    # ── Heart rate profile ─────────────────────────────────────
    hr = np.ones(N) * 125.0
    hr += 30 * (1 - np.exp(-t_param * 6))               # ramp up from rest
    hr += 12 * np.sin(t_param * 6 * np.pi)               # oscillation
    hr += 20 * np.maximum(0, np.sin(t_param * 2 * np.pi))  # hill spikes
    hr += 15 * np.maximum(0, np.sin((t_param - 0.7) * 10))  # sprint spike
    hr -= 10 * np.maximum(0, t_param - 0.9) * 10          # cool down
    hr = np.clip(hr, 105, 192).astype(int)

    # ── Assemble payload ───────────────────────────────────────
    runner_total_time = float(runner_times[-1])
    ghost_total_time = float(ghost_times[-1])
    race_duration = max(runner_total_time, ghost_total_time)

    runner_avg_pace_s = runner_total_time / total_dist_km
    runner_pace_m = int(runner_avg_pace_s) // 60
    runner_pace_s = int(runner_avg_pace_s) % 60

    payload = {
        "meta": {
            "total_distance_m": round(total_dist_m, 1),
            "total_distance_km": round(total_dist_km, 3),
            "runner_total_time_s": round(runner_total_time, 1),
            "ghost_total_time_s": round(ghost_total_time, 1),
            "race_duration_s": round(race_duration, 1),
            "target_pace": "5:30 /km",
            "runner_avg_pace": f"{runner_pace_m}:{runner_pace_s:02d} /km",
        },
        "path": [
            [round(float(lng), 7), round(float(lat), 7), round(float(alt), 1)]
            for lat, lng, alt in zip(lats, lngs, alts)
        ],
        "runner_timestamps": [round(float(t), 2) for t in runner_times],
        "ghost_timestamps": [round(float(t), 2) for t in ghost_times],
        "heartrates": hr.tolist(),
    }

    return payload


def main() -> None:
    payload = generate_sample_data()

    out_dir = Path(__file__).resolve().parent.parent.parent / "frontend" / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "sample-race.json"

    with open(out_path, "w") as f:
        json.dump(payload, f, indent=2)

    meta = payload["meta"]
    n = len(payload["path"])
    print(f"[OK] Generated {out_path}")
    print(f"  {n} GPS points, {meta['total_distance_km']} km")
    print(f"  Runner: {meta['runner_total_time_s']}s ({meta['runner_avg_pace']})")
    print(f"  Ghost:  {meta['ghost_total_time_s']}s ({meta['target_pace']})")
    print(f"  Race:   {meta['race_duration_s']}s")


if __name__ == "__main__":
    main()
