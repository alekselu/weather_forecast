"""Stable city keys and task identifiers for distributed training."""

from __future__ import annotations


def format_city_key(latitude: float, longitude: float) -> str:
    return f"{float(latitude):.5f},{float(longitude):.5f}"


def parse_city_key(city_key: str) -> tuple[float, float]:
    lat_s, lon_s = city_key.split(",", 1)
    return float(lat_s), float(lon_s)
