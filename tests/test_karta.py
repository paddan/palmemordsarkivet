from karta import (
    build_timestamped_geojson,
    classify_timeline_observations,
    observations_by_person,
    person_color,
    popup_html,
    validate_observation,
)


def _obs(**overrides):
    base = {
        "id": 1,
        "person": "Olof Palme",
        "place_name": "Grand",
        "lat": 59.34057,
        "lon": 18.06024,
        "time": "21:15",
        "uncertainty": "ca",
        "nr": "2055",
        "sida": 1,
        "note": "Biobesök",
    }
    base.update(overrides)
    return base


def test_person_color_is_stable_and_hex():
    assert person_color("Olof Palme") == person_color("Olof Palme")
    assert person_color("Olof Palme").startswith("#")
    assert len(person_color("Olof Palme")) == 7
    assert person_color("Olof Palme") != person_color("Stig Engström")


def test_validate_observation_accepts_complete_source():
    assert validate_observation(_obs()) == []


def test_validate_observation_accepts_empty_string_time_as_missing():
    assert validate_observation(_obs(time="")) == []


def test_validate_observation_accepts_whitespace_time_as_missing():
    assert validate_observation(_obs(time="   ")) == []


def test_validate_observation_reports_missing_required_fields():
    errors = validate_observation(_obs(person=" ", lat=None, nr="", sida=None))
    assert "person saknas" in errors
    assert "lat/lon saknas" in errors
    assert "källa saknas" in errors


def test_validate_observation_reports_bad_time_and_coordinates():
    errors = validate_observation(_obs(lat=120, lon=18, time="25:99"))
    assert "lat måste ligga mellan -90 och 90" in errors
    assert "time måste vara HH:MM" in errors


def test_observations_by_person_sorts_time_and_unknown_last():
    grouped = observations_by_person(
        [
            _obs(id=2, person="Olof Palme", time="23:21"),
            _obs(id=1, person="Olof Palme", time="21:15"),
            _obs(id=3, person="Olof Palme", time=None),
            _obs(id=4, person="Lisbeth Palme", time="21:15"),
        ]
    )
    assert list(grouped) == ["Lisbeth Palme", "Olof Palme"]
    assert [o["id"] for o in grouped["Olof Palme"]] == [1, 2, 3]


def test_popup_html_escapes_text_and_includes_source():
    html = popup_html(_obs(person="<Olof>", place_name="Grand & Svea"))
    assert "&lt;Olof&gt;" in html
    assert "Grand &amp; Svea" in html
    assert "[Nr 2055, sida 1]" in html
    assert "kl 21:15" in html


def test_build_timestamped_geojson_points_and_lines():
    data = build_timestamped_geojson(
        [
            _obs(id=1, person="Olof Palme", time="21:15", lat=59.34057, lon=18.06024),
            _obs(id=2, person="Olof Palme", time="23:21", lat=59.33695, lon=18.06324),
            _obs(id=3, person="Stig Engström", time=None, lat=59.3374, lon=18.0632),
        ]
    )

    features = data["features"]
    points = [f for f in features if f["geometry"]["type"] == "Point"]
    lines = [f for f in features if f["geometry"]["type"] == "LineString"]

    assert data["type"] == "FeatureCollection"
    assert len(points) == 2
    assert len(lines) == 1
    assert points[0]["geometry"]["coordinates"] == [18.06024, 59.34057]
    assert points[0]["properties"]["times"] == ["1986-02-28T21:15:00"]
    assert lines[0]["properties"]["times"] == [
        "1986-02-28T21:15:00",
        "1986-02-28T23:21:00",
    ]


def test_build_timestamped_geojson_rolls_after_midnight_to_next_day():
    # Tider efter midnatt (t.ex. 02:19) hör till dygnet efter mordkvällen och
    # ska sorteras efter 23:xx, inte före.
    data = build_timestamped_geojson(
        [
            _obs(id=1, person="A", time="23:20", lat=59.337, lon=18.063),
            _obs(id=2, person="B", time="02:19", lat=59.339, lon=18.065),
        ]
    )
    times = sorted(f["properties"]["time"] for f in data["features"]
                   if f["geometry"]["type"] == "Point")
    assert times == ["1986-02-28T23:20:00", "1986-03-01T02:19:00"]


def test_build_timestamped_geojson_orders_same_person_across_midnight():
    data = build_timestamped_geojson(
        [
            _obs(id=1, person="A", time="23:20", lat=59.337, lon=18.063),
            _obs(id=2, person="A", time="02:19", lat=59.339, lon=18.065),
        ]
    )
    line = next(f for f in data["features"] if f["geometry"]["type"] == "LineString")

    assert line["properties"]["times"] == [
        "1986-02-28T23:20:00",
        "1986-03-01T02:19:00",
    ]
    assert line["geometry"]["coordinates"] == [
        [18.063, 59.337],
        [18.065, 59.339],
    ]


def test_classify_timeline_observations_separates_missing_time_from_invalid():
    classified = classify_timeline_observations(
        [
            _obs(id=1, time="21:15"),
            _obs(id=2, time=""),
            _obs(id=3, time="25:61"),
            _obs(id=4, nr="", sida=None),
        ]
    )

    assert [obs["id"] for obs in classified["valid_timed"]] == [1]
    assert [obs["id"] for obs in classified["missing_time"]] == [2]
    assert [obs["id"] for obs in classified["invalid"]] == [3, 4]
