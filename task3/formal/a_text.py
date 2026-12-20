"""Build verified station controls and encode real teacher facts with local BGE."""
import argparse
import csv
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import unicodedata
import zipfile

import numpy as np

from task3.advanced.seal import graph
from task3.cpu import facts
from task3.formal.a_data import SPLITS, START, digest, load_archive, validate_station, write_json

SOURCE = "BAAI/bge-small-zh-v1.5"
REVISION = "7999e1d3359715c523056ef9478215996d62a620"
MODEL_SHA = "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"
Q_SHA = "1a35f3c6f26a34b856d36cd0d323a834ed458d216dc40d88a15326d5b73a3ab8"
P1_SHA = "da36afd47ddd5043fde65b1dd7f9d4e5b3419abd990c211cfc96172d02f12ad1"
PROXY_SHA = "3d2c1102f032d3371d50f078d67b468c369c4c578ece27f323fe80baa3976992"


class TeacherFacts:
    def __init__(self, archive):
        self.archive = archive

    def get(self, name):
        with zipfile.ZipFile(self.archive) as source:
            key, = [p for p in source.namelist() if p.endswith("/data/" + name) and "__MACOSX" not in p]
            return source.read(key)

    def table(self, name):
        return list(csv.DictReader(io.StringIO(self.get(name).decode("utf-8-sig"))))

    def events(self, stations, split):
        lo, hi = SPLITS[split]
        daily = [dict() for _ in range(hi - lo)]
        coordinates = [[float(r["lon"]), float(r["lat"])] for r in stations]
        source = json.loads(self.get("event_list.json"))
        gate = np.zeros((len(daily), len(stations)), dtype="f")
        for row, (begin, end, venue, title, *_) in enumerate(source["events"], 1):
            a, b = ((date.fromisoformat(x) - START).days for x in (begin, end))
            if a > b:
                raise ValueError("Activity dates are reversed")
            if a >= hi or b < lo:
                continue
            title = unicodedata.normalize("NFC", title.strip())
            key = (venue, facts.category(row), title)
            gate_row = facts.gate_from_source(coordinates, source["venues"][venue])
            for d in range(max(a, lo), min(b + 1, hi)):
                daily[d - lo].setdefault(key, []).append(row)
                gate[d - lo] = np.maximum(gate[d - lo], gate_row)
        # The teacher's archived proximity is used only to verify the rebuilt geometric gate.
        with np.load(io.BytesIO(self.get("event_sem.npz")), allow_pickle=False) as z:
            original = z["proximity"][lo:hi]
        if (not np.array_equal(original > 0, gate > 0) or not np.array_equal(original > .2, gate > .2)
                or not np.allclose(original, gate, rtol=0, atol=1e-6)):
            raise ValueError("Computed proximity differs from the teacher gate")
        records = []
        for i, items in enumerate(daily):
            text = "".join(f"{category}，{venue}，{title}。" for venue, category, title in sorted(items))
            records.append(dict(date=(START + timedelta(days=lo + i)).isoformat(), text=text,
                                items=[dict(venue=v, category=c, title=t) for v, c, t in sorted(items)],
                                sha256=facts.digest(text), source_rows=sorted({r for v in items.values() for r in v}),
                                evidence="teacher_list_only", advance_notice="unverified"))
        listed = np.array([bool(r["items"]) for r in records])
        if gate[~listed].any():
            raise ValueError("Unlisted events must gate to zero")
        result = dict(listed=int(listed.sum()), blocks=len(facts.date_blocks(np.flatnonzero(listed).tolist())),
                      positive=int((gate > 0).sum()), near=int((gate > .2).sum()),
                      multiple=int(sum(len({r["venue"] for r in x["items"]}) > 1 for x in records)),
                      max_gate_difference=float(np.max(np.abs(gate - original))))
        expected = {"train": (19, 10, 252, 93), "val": (7, 3, 76, 24)}
        if split in expected and tuple(result[k] for k in ("listed", "blocks", "positive", "near")) != expected[split]:
            raise ValueError("Activity support differs from the prior fact audit")
        return records, gate, listed, result


class Encoder:
    def __init__(self, path):
        # Restrict to local weights and model code from the installed library.
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.torch = torch
        torch.set_num_threads(min(4, int(os.getenv("LAB3_THREADS", "2"))))
        if digest(path / "model.safetensors") != MODEL_SHA:
            raise ValueError("BGE model does not match the pinned public snapshot")
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
        self.model = AutoModel.from_pretrained(path, local_files_only=True, trust_remote_code=False,
                                              use_safetensors=True).cpu().eval()
        self.largest = 0
        self.memo = {"": np.zeros(512, dtype="f")}
        self.files = {f.name: digest(f) for f in sorted(path.iterdir()) if f.is_file() and f.name != "SHA256SUMS"}

    def encode(self, texts):
        remaining = list(dict.fromkeys(t for t in texts if t not in self.memo))
        for i in range(0, len(remaining), 32):
            items = remaining[i:i + 32]
            token = self.tokenizer(items, padding=True, truncation=False, return_tensors="pt")
            length = token["input_ids"].shape[1]
            if length > 512:
                raise ValueError("Activity or station text exceeds 512 BGE input tokens")
            self.largest = max(self.largest, length)
            with self.torch.inference_mode():
                vectors = self.torch.nn.functional.normalize(self.model(**token).last_hidden_state[:, 0], dim=1)
            array = vectors.numpy()
            if array.shape != (len(items), 512) or not np.isfinite(array).all():
                raise ValueError("Unexpected BGE vectors")
            if not np.allclose(np.linalg.norm(array, axis=1), 1.0, atol=2e-6, rtol=0):
                raise ValueError("Non-unit BGE vector")
            self.memo.update(zip(items, array, strict=True))
        return np.stack([self.memo[t] for t in texts])


def stations(teacher, ids, station_rows, out, q_path, encoder=None):
    adjacency, info = graph(station_rows, ids)
    graph_sha = facts.sha256((adjacency > 0).tobytes()).hexdigest()
    if graph_sha != PROXY_SHA or info["union"] != 349:
        raise ValueError("Station graph differs from preserved source")
    fact_out = out / "station-facts"
    fact_out.mkdir(mode=0o700, exist_ok=True)
    if (fact_out / "metadata.json").exists():
        info = json.loads((fact_out / "metadata.json").read_text())
    else:
        info = facts.make_station(fact_out, dict(ids=ids.tolist(), graph_sha256=graph_sha,
                                  rows=teacher.table("poi_features.csv"),
                                  texts=json.loads(teacher.get("station_texts.json"))))
    if (info["p1_sha256"] != P1_SHA or info["rank_N"] != 10 or info["rank_I"] != 302
            or info["distinct"] != 301 or info["all_zero"] != 2):
        raise ValueError("Station text or control differs from the prior audit")
    if not (out / "station-controls.npz").exists():
        with np.load(fact_out / "controls.npz", allow_pickle=False) as z:
            np.savez_compressed(out / "station-controls.npz", ids=z["ids"], N=z["N"], I=z["I"])
    if encoder is not None:
        lookup = json.loads((fact_out / "lookup.json").read_text())
        if q_path is None or digest(q_path) != Q_SHA:
            # A missing Q cannot be replaced by another random permutation.
            q = None
        else:
            order = {int(i): j for j, i in enumerate(ids)}
            q = np.full(len(ids), -1, dtype=int)
            with q_path.open(newline="") as stream:
                for row in csv.DictReader(stream):
                    rx, tx = order[int(row["receiver"])], order[int(row["donor"])]
                    if (q[rx] >= 0 or row["receiver_facts"] != lookup[rx]["sha256"]
                            or row["donor_facts"] != lookup[tx]["sha256"] or int(row["hops"]) < 3):
                        raise ValueError("Invalid Q mapping or incompatible station text")
                    q[rx] = tx
            if sorted(q.tolist()) != list(range(len(ids))) or (q == np.arange(len(ids))).any():
                raise ValueError("Q must match each donor exactly once")
        s = encoder.encode([r["text"] for r in lookup])
        vectors = {"S": s}
        if q is not None:
            vectors["Q"] = s[q]
            info.update(q_table_sha256=Q_SHA, q_count=len(q), q_donor_vectors_checked=True,
                        q_vector_sha256=facts.sha256(vectors["Q"].tobytes()).hexdigest())
        np.savez_compressed(out / "station.npz", ids=ids, **vectors)
        info.update(encoded=True, station_vector_sha256=facts.sha256(s.tobytes()).hexdigest())
    return info


def run(a):
    a.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with load_archive(a.cache) as archive:
        ids = archive["station_ids"]
    validate_station(ids)
    teacher = TeacherFacts(a.teacher)
    station_rows = teacher.table("stationInfo.csv")
    if [int(row["stationID"]) for row in station_rows] != ids.tolist():
        raise ValueError("Coordinates are not keyed to the A0c native axis")
    if a.phase == "controls":
        write_json(a.output / "controls.json", stations(teacher, ids, station_rows, a.output, a.q))
        return
    if a.phase == "test":
        if a.freeze is None or not json.loads(a.freeze.read_text()):
            raise ValueError("Freeze before using the test activity dates")
        development = json.loads((a.output / "text-dev.json").read_text())
        splits = ("test",)
    else:
        development = None
        splits = ("train", "val")
    encoder = Encoder(a.model)
    info = dict(model=SOURCE, revision=REVISION, files=encoder.files, device="cpu", precision="FP32",
                pooling="first token / CLS, row L2-normalize, no retrieval prompt",
                dimension=512, batch_max=32, license="MIT", activities={})
    if development is None:
        info["station"] = stations(teacher, ids, station_rows, a.output, a.q, encoder)
    elif development["files"] != info["files"]:
        raise ValueError("BGE snapshot changed before test encoding")
    for split in splits:
        records, gate, listed, support = teacher.events(station_rows, split)
        lo, hi = SPLITS[split]
        values = encoder.encode([r["text"] for r in records])
        if values[~listed].any() or not np.all(np.linalg.norm(values[listed], axis=1) > 0):
            raise ValueError("Missing activity embedding or unlisted embedding not zero")
        path = a.output / f"event-{split}.npz"
        np.savez_compressed(path, ids=ids, days=np.arange(lo, hi), embedding=values, gate=gate, listed=listed)
        write_json(a.output / f"event-{split}.json", records)
        info["activities"][split] = dict(support, array_sha256=digest(path),
                                        corpus_sha256=digest(a.output / f"event-{split}.json"))
    info["max_input_tokens"] = encoder.largest
    if a.freeze:
        info["freeze_sha256"] = digest(a.freeze)
    write_json(a.output / f"text-{a.phase}.json", info)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=["controls", "dev", "test"])
    p.add_argument("--teacher", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--model", type=Path)
    p.add_argument("--q", type=Path)
    p.add_argument("--freeze", type=Path)
    run(p.parse_args())


if __name__ == "__main__":
    main()
