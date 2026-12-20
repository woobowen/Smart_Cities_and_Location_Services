"""Independently reconstruct only the approved Lab 3 projected reference slices."""
import argparse
import csv
from datetime import date, datetime, timedelta
import hashlib
import json
from math import asin, cos, exp, radians, sin, sqrt
from pathlib import Path
from unicodedata import normalize

import numpy as np


def need(check, message):
    if not check:
        raise ValueError(message)


def get_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def get_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compute_gate(point, events, venues):
    lon1, lat1 = map(radians, point)
    largest = 0.0
    for venue, _ in events:
        lon2, lat2 = map(radians, venues[venue])
        fractional = sin((lat2 - lat1) / 2)**2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2)**2
        distance_m = 2 * 6371000 * asin(sqrt(fractional))
        largest = max(largest, exp(-distance_m / 800))
    return largest if largest >= 0.05 else 0.0


def generate(formal, cases, teacher_data, school):
    station_labels = {
        "人民广场": "People's Square", "静安寺": "Jing'an Temple", "迪士尼": "Disney Resort",
        "Jinshajiang Road (2009)": "Jinshajiang Road",
        "West Jinshajiang Road (1322)": "West Jinshajiang Road",
    }
    projection = get_json(formal / "audit/advanced/test-projection.json")
    confirmation = get_json(formal / "audit/advanced/test-predictions.json")
    independent = get_json(formal / "results/advanced/test/independent.json")
    text_ok = get_json(formal / "audit/advanced/text-test.json")
    freeze = file_hash(formal / "audit/advanced/freeze.json")
    need(confirmation["freeze_sha256"] == projection["freeze"] == text_ok["freeze_sha256"] == freeze,
         "freeze differs across published receipts")
    case_sha = file_hash(cases)
    need(case_sha == "39f3ed84679a62b710111f4f2e833f370e544d03fe92a05ba73d7fb901c20e55",
         "case roster digest")
    station_csv = teacher_data / "stationInfo.csv"
    event_json = teacher_data / "event_list.json"
    poi_csv = teacher_data / "poi_features.csv"
    oracle = school / "data/test-oracle.npz"
    encoded = school / "text/event-test.npz"
    station_cache = school / "text/station.npz"
    se_run = get_json(school / "runs/SE/run.json")
    freeze_data = get_json(formal / "audit/advanced/freeze.json")
    need(file_hash(school / "runs/SE/run.json") == freeze_data["assets"]["SE"]["run.json"],
         "station cache pinned in frozen training manifest")
    pins = {
        "station": (station_csv, "a180d4582b696ed5fb70d5d5544bab7a6b6ceecc22bdefb100108c9a15b64fe4"),
        "poi": (poi_csv, "7db040a42f46ab92041cb97fac52cf45fd4cf8ab159e760ba3d2f0d185d6c012"),
        "catalog": (event_json, "6050d5c69b0fb57ee03ad744248d7ad0c40dfeebb5ef1839dd895c8af8d639a1"),
        "weather": (oracle, projection["files"]["test-oracle.npz"]),
        "event_gate": (encoded, text_ok["activities"]["test"]["array_sha256"]),
        "station_encoding": (station_cache, se_run["inputs"]["station.npz"]),
    }
    verified = {"cases": case_sha, "freeze": freeze}
    for label, (path, expected) in pins.items():
        digest = file_hash(path)
        need(digest == expected, f"{label} digest")
        verified[label] = digest

    stations = get_csv(station_csv)
    ids = {int(row["stationID"]) for row in stations}
    need(len(ids) == len(stations) == 302, "unique source station count")
    poi = {int(row["stationID"]): row for row in get_csv(poi_csv)}
    need(set(poi) == ids, "POI station set")
    chronology = get_json(event_json)
    with np.load(oracle, allow_pickle=False) as view:
        need(set(view.files) == {"ids", "days", "weather", "flags"}, "weather archive is input-only")
        oracle_days, oracle_ids, weather = view["days"].tolist(), view["ids"].tolist(), view["weather"]
    with np.load(encoded, allow_pickle=False) as view:
        gate_days, gate_ids, gates = view["days"].tolist(), view["ids"].tolist(), view["gate"]
        event_vectors = view["embedding"]
    with np.load(station_cache, allow_pickle=False) as view:
        station_ids, station_vectors = view["ids"].tolist(), view["S"]
    need(gate_days == oracle_days and gate_ids == oracle_ids == station_ids, "gate/weather/encoding axis match")
    need(station_vectors.shape == (302, 512) and event_vectors.shape == (25, 512), "encoding dimensions")
    need(np.all(np.abs(np.linalg.norm(station_vectors, axis=1) - 1) < 1e-4), "station norms")
    need(set(oracle_ids) == ids, "weather station ID set")
    need(oracle_days == list(range(98, 123)), "date coverage")
    rows = {}
    tests = get_csv(cases)
    need([row["id"] for row in tests] == list("12345678"), "original case order")
    for model in ("H", "SE"):
        path = school / "runs" / model / "test.npz"
        digest = file_hash(path)
        need(digest == confirmation["prediction_sha256"][model] == independent["files"][model],
             f"{model} prediction archive digest")
        verified[model] = digest
        with np.load(path, allow_pickle=False) as view:
            need(set(view.files) == {"prediction", "day", "stations"}, f"{model} is purely a prediction archive")
            day_axis, station_axis = view["day"].tolist(), view["stations"].tolist()
            need(day_axis == oracle_days and station_axis == oracle_ids, f"{model} archive axis identity")
            values = view["prediction"]
            need(values.shape == (25, 17, 6, 302), f"{model} prediction dimensions")
        for case in tests:
            if case["model"] != model:
                continue
            station, = [v for v in stations if v["name"] == station_labels[case["station"]]]
            station_id = int(station["stationID"])
            key_date = date.fromisoformat(case["date"])
            calendar_index = (key_date - date(2017, 5, 1)).days
            archive_day = day_axis.index(calendar_index)
            archive_station = station_axis.index(station_id)
            start = datetime.fromisoformat(f"{case['date']}T{case['start']}")
            origin = (start.hour - 12) * 2 + start.minute // 30
            projection = values[archive_day, origin, :, archive_station].tolist()
            windows = [f"{start + timedelta(minutes=i*30):%H:%M}-{start + timedelta(minutes=(i+1)*30):%H:%M}"
                       for i in range(6)]
            expected_events = sorted({(venue, normalize("NFC", title.strip()))
                                      for since, until, venue, title, _ in chronology["events"]
                                      if date.fromisoformat(since) <= key_date <= date.fromisoformat(until)})
            gate = float(gates[archive_day, archive_station])
            by_distance = compute_gate((float(station["lon"]), float(station["lat"])),
                                       expected_events, chronology["venues"])
            need(abs(gate - by_distance) < 1e-6, f"Q{case['id']} gate exceeds independent tolerance")
            local_weather = weather[archive_day, origin + 12:origin + 18, :].tolist()
            cols = tuple(zip(*local_weather, strict=True))
            expected_weather = [[round(min(column), 2), round(max(column), 2)] for column in cols]
            rows["Q" + case["id"]] = {
                "key": {"station": station_id, "date": case["date"], "start_time": case["start"],
                        "model_name": model},
                "station_name": station["name"], "question": case["question"],
                "poi_counts": {k: int(v) for k, v in poi[station_id].items()
                               if k not in ("stationID", "name")},
                "answer_rows": [[win, round(max(0.0, float(value)), 1)]
                                for win, value in zip(windows, projection, strict=True)],
                "events": expected_events, "gate": gate, "weather": expected_weather,
                "encoding_artifact": {
                    "station": hashlib.sha256(station_vectors[archive_station].tobytes()).hexdigest(),
                    "event": hashlib.sha256(event_vectors[archive_day].tobytes()).hexdigest(),
                },
                "activity_state": ("excluded" if model == "H" else "positive_gate" if gate > 0
                                   else "zero_gate" if expected_events else "unlisted"),
            }
    return {"references": rows, "verified_sha256": verified}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--formal", type=Path, required=True)
    cli.add_argument("--cases", type=Path, required=True)
    cli.add_argument("--teacher-data", type=Path, required=True)
    cli.add_argument("--school", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    refs = generate(args.formal, args.cases, args.teacher_data, args.school)
    args.out.write_text(json.dumps(refs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
