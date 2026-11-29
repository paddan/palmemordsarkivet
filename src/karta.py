"""Ren GeoJSON-byggare för Mordnattens karta.

Modulen känner inte till Streamlit eller folium. Den validerar observationer,
bygger popup-HTML och producerar GeoJSON som ``TimestampedGeoJson`` kan
rendera.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections import defaultdict
from datetime import datetime, timedelta

PERSON_PALETTE: list[str] = [
    "#c1121f",
    "#f77f00",
    "#2a9d8f",
    "#457b9d",
    "#6d597a",
    "#588157",
    "#bc6c25",
    "#3a0ca3",
    "#0081a7",
    "#9d0208",
]

_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
# Tider före kl 12 tolkas som efter midnatt (nästa dygn) så att mordkvällens
# 23:xx sorteras före 00:xx–05:xx i tidslinjen trots gemensamt basdatum.
_NEXT_DAY_BEFORE_HOUR = 12


def person_color(name: str) -> str:
    """Returnera en stabil färg för ett personnamn."""
    clean = (name or "").strip().casefold()
    if not clean:
        return "#666666"
    digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()
    return PERSON_PALETTE[int(digest[:8], 16) % len(PERSON_PALETTE)]


def _float_value(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _valid_time(value: str | None) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if not isinstance(value, str) or not _TIME_RE.fullmatch(value):
        return False
    hour, minute = (int(part) for part in value.split(":"))
    return 0 <= hour <= 23 and 0 <= minute <= 59


def validate_observation(obs: dict) -> list[str]:
    """Returnera fellista för en observation; tom lista betyder giltig."""
    errors: list[str] = []

    if not str(obs.get("person") or "").strip():
        errors.append("person saknas")

    lat = _float_value(obs.get("lat"))
    lon = _float_value(obs.get("lon"))
    if lat is None or lon is None:
        errors.append("lat/lon saknas")
    else:
        if not -90 <= lat <= 90:
            errors.append("lat måste ligga mellan -90 och 90")
        if not -180 <= lon <= 180:
            errors.append("lon måste ligga mellan -180 och 180")

    if not _valid_time(obs.get("time")):
        errors.append("time måste vara HH:MM")

    if not str(obs.get("nr") or "").strip() or obs.get("sida") in (None, ""):
        errors.append("källa saknas")

    return errors


def _timeline_minutes(value: str | None) -> int | None:
    time_value = str(value or "").strip()
    if not _TIME_RE.fullmatch(time_value):
        return None
    hour, minute = (int(part) for part in time_value.split(":"))
    if hour < _NEXT_DAY_BEFORE_HOUR:
        hour += 24
    return hour * 60 + minute


def _time_key(obs: dict) -> tuple[int, int, int]:
    time_value = str(obs.get("time") or "").strip()
    minutes = _timeline_minutes(time_value)
    if minutes is None:
        return (1, 0, int(obs.get("id") or 0))
    return (0, minutes, int(obs.get("id") or 0))


def observations_by_person(obs: list[dict]) -> dict[str, list[dict]]:
    """Gruppera observationer per person och sortera varje spår på tid."""
    grouped: dict[str, list[dict]] = defaultdict(list)
    for item in obs:
        person = str(item.get("person") or "").strip()
        if person:
            grouped[person].append(item)

    return {
        person: sorted(items, key=_time_key)
        for person, items in sorted(grouped.items(), key=lambda pair: pair[0].casefold())
    }


def classify_timeline_observations(obs: list[dict]) -> dict[str, list[dict]]:
    """Dela upp observationer i tidsatta, tidlösa och ogiltiga för tidslinjen."""
    classified: dict[str, list[dict]] = {
        "valid_timed": [],
        "missing_time": [],
        "invalid": [],
    }
    for item in obs:
        errors = validate_observation(item)
        if errors:
            classified["invalid"].append(item)
            continue
        if str(item.get("time") or "").strip():
            classified["valid_timed"].append(item)
        else:
            classified["missing_time"].append(item)
    return classified


def popup_html(obs: dict) -> str:
    """Bygg säker popup-HTML med person, plats, tid och källhänvisning."""
    person = html.escape(str(obs.get("person") or "Okänd").strip())
    place = html.escape(str(obs.get("place_name") or "Okänd plats").strip())
    time = html.escape(str(obs.get("time") or "okänd tid").strip())
    uncertainty = html.escape(str(obs.get("uncertainty") or "").strip())
    nr = html.escape(str(obs.get("nr") or "").strip())
    sida = html.escape(str(obs.get("sida") or "").strip())
    note = html.escape(str(obs.get("note") or "").strip())

    source = f"[Nr {nr}, sida {sida}]" if nr and sida else "[källa saknas]"
    time_label = f"kl {time}" + (f" ({uncertainty})" if uncertainty else "")

    parts = [
        f"<strong>{person}</strong>",
        f"<br>{place}",
        f"<br>{time_label}",
        f"<br>{source}",
    ]
    if note:
        parts.append(f"<br><em>{note}</em>")
    return "".join(parts)


def _iso_time(base_date: str, hhmm: str) -> str:
    stamp = datetime.strptime(f"{base_date} {hhmm}", "%Y-%m-%d %H:%M")
    if stamp.hour < _NEXT_DAY_BEFORE_HOUR:
        stamp += timedelta(days=1)
    return stamp.isoformat(timespec="seconds")


def _point_feature(obs: dict, base_date: str) -> dict:
    person = str(obs.get("person") or "").strip()
    color = person_color(person)
    return {
        "type": "Feature",
        "geometry": {
            "type": "Point",
            "coordinates": [float(obs["lon"]), float(obs["lat"])],
        },
        "properties": {
            "time": _iso_time(base_date, str(obs["time"]).strip()),
            "times": [_iso_time(base_date, str(obs["time"]).strip())],
            "popup": popup_html(obs),
            "icon": "circle",
            "iconstyle": {
                "fillColor": color,
                "fillOpacity": 0.9,
                "stroke": True,
                "color": color,
                "radius": 8,
            },
            "style": {"color": color},
        },
    }


def _line_feature(person: str, points: list[dict], base_date: str) -> dict | None:
    if len(points) < 2:
        return None
    color = person_color(person)
    return {
        "type": "Feature",
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [float(obs["lon"]), float(obs["lat"])]
                for obs in points
            ],
        },
        "properties": {
            "times": [_iso_time(base_date, str(obs["time"]).strip()) for obs in points],
            "popup": popup_html(points[-1]),
            "style": {"color": color, "weight": 4, "opacity": 0.7},
        },
    }


def build_timestamped_geojson(
    obs: list[dict], *, base_date: str = "1986-02-28"
) -> dict:
    """Bygg GeoJSON för TimestampedGeoJson från observationer med tid."""
    features: list[dict] = []
    grouped = observations_by_person(classify_timeline_observations(obs)["valid_timed"])

    for person, items in grouped.items():
        for item in items:
            features.append(_point_feature(item, base_date))
        line = _line_feature(person, items, base_date)
        if line is not None:
            features.append(line)

    return {"type": "FeatureCollection", "features": features}
