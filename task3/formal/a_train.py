"""Formal A0c training and checkpoint inference, using the pinned teacher backbone."""
import argparse
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter
import types
import zipfile

import numpy as np
import torch

from task3.formal.a_data import ENDS, HISTORY, TARGETS, SPLITS, digest, validate_station, write_json

TEACHER = "8067aba87f104f2f1fbe2c002c5c895783f703be27f380e51d93a21df610fba8"
ARMS = ("H", "T", "S", "E", "SE", "O", "C", "N", "Q", "I")
STATION_ARM = {"S": "S", "SE": "S", "N": "N", "Q": "Q", "I": "I"}
EVENT_ARMS = ("E", "SE")
CONFIG = {"seed": 42, "epochs": 60, "stop": 15, "tol": 0.0001,
          "logical_batch": 64, "eval_batch": 32, "lr": .001, "weight_decay": .0001,
          "clip": 1., "lr_factor": .5, "lr_patience": 4, "lr_threshold": .0001,
          "d_model": 64, "nhead": 4, "num_layers": 2, "dropout": .1,
          "order_seed": 1042, "dropout_seed": 2042, "precision": "FP32"}


def utc():
    return datetime.now(timezone.utc).isoformat()


def teacher_backbone(path):
    from hashlib import sha256

    path = Path(path)
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            files = [n for n in archive.namelist() if n.endswith("/models.py") and "__MACOSX" not in n]
            if len(files) != 1:
                raise ValueError("Expected one teacher model member")
            source = archive.read(files[0])
    else:
        source = path.read_bytes()
    if sha256(source).hexdigest() != TEACHER:
        raise ValueError("Unexpected teacher backbone")
    common = types.ModuleType("common")
    common.HISTORY, common.HORIZON, common.NUM_NODES = 12, 6, 302
    previous = sys.modules.get("common")
    sys.modules["common"] = common
    try:
        namespace = {}
        exec(compile(source, "teacher_models.py", "exec"), namespace)
    finally:
        if previous is None:
            del sys.modules["common"]
        else:
            sys.modules["common"] = previous
    return namespace["TransformerForecaster"]


def build(arm, backbone):
    options = {name: CONFIG[name] for name in ("d_model", "nhead", "num_layers", "dropout")}
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(CONFIG["seed"])
        base = backbone(**options, context_dim=0 if arm == "T" else 13)
        if arm not in STATION_ARM and arm not in EVENT_ARMS:
            if arm == "T":
                torch.manual_seed(CONFIG["seed"])
                contextual = backbone(**options, context_dim=13)
                original = contextual.state_dict()
                base.load_state_dict({k: original[k] if original[k].shape == v.shape else v
                                      for k, v in base.state_dict().items()})
            return base
        torch.manual_seed(CONFIG["seed"])
        model = backbone(**options, context_dim=13, station_dim=512 if arm in STATION_ARM else 0,
                         event_dim=512 if arm in EVENT_ARMS else 0)
        original = base.state_dict()
        if arm == "SE":
            # E and SE share the activity MLP. The preceding station projection in
            # the teacher constructor must not move the initialization stream for it.
            torch.manual_seed(CONFIG["seed"])
            event_only = backbone(**options, context_dim=13, event_dim=512)
            original.update({k: v for k, v in event_only.state_dict().items() if k.startswith("event_mlp.")})
        model.load_state_dict({k: original.get(k, v) for k, v in model.state_dict().items()})
        return model


def arrays(path):
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def scales(data, arm):
    flow, work = data["flow"], data["work"]
    # The out-only arm never computes ingress scaling or consumes ingress values.
    values = flow[..., 1:] if arm == "O" else flow
    mean = values.mean(axis=(0, 1, 2), dtype="f8").astype("f")
    std = np.maximum(values.std(axis=(0, 1, 2), dtype="f8"), 1.e-6).astype("f")
    out = {"mean": mean, "std": std}
    if arm != "T":
        y = flow[..., 1]
        out.update(sums=np.stack([y[work == k].sum(axis=0, dtype="f8") for k in (0, 1)]),
                   counts=np.bincount(work, minlength=2))
    return out


def num_tensor(array, device):
    return torch.from_numpy(np.asarray(array, dtype="f")).to(device)


class AInput:
    def __init__(self, data_root, phase, arm, stats, device, text_root):
        data = arrays(data_root / f"{phase}.npz")
        validate_station(data["ids"])
        lo, hi = SPLITS[phase]
        if not np.array_equal(data["days"], np.arange(lo, hi)):
            raise ValueError(f"Unexpected day keys for {phase}")
        self.days, self.stations = data["days"], data["ids"]
        self.device, self.arm = device, arm
        self.mean, self.std = float(stats["mean"][-1]), float(stats["std"][-1])
        if "history" in data:
            raw = data["history"]
        else:
            raw = data["flow"][:, HISTORY]
        if arm == "O":
            x = np.zeros(raw.shape, dtype="f")
            x[..., 1] = (raw[..., 1] - self.mean) / self.std
        else:
            x = (raw - stats["mean"]) / stats["std"]
        self.x = num_tensor(x.reshape(-1, 12, 302, 2), device)
        self.truth = data["flow"][..., 1][:, TARGETS].reshape(-1, 6, 302) if "flow" in data else None
        self.y = num_tensor((self.truth - self.mean) / self.std, device) if self.truth is not None else None
        self.station = self.event = self.gate = self.context = self.ha = None
        if arm != "T":
            work = data["work"]
            count = stats["counts"][work].copy()
            sums = stats["sums"][work].copy()
            if phase == "train":
                count -= 1
                sums -= data["flow"][..., 1]
                miss = count == 0
                sums[miss] = stats["sums"].sum(0) - data["flow"][miss, ..., 1]
                count[miss] = len(work) - 1
            else:
                miss = count == 0
                sums[miss] = stats["sums"].sum(0)
                count[miss] = stats["counts"].sum()
            if np.any(count <= 0):
                raise ValueError("No training prior support")
            prior = sums / count[:, None, None]
            self.ha = num_tensor(((prior[:, TARGETS] - self.mean) / self.std).reshape(-1, 6, 302), device)
            context = np.zeros((hi - lo, 34, 13), dtype="f")
            context[:, :, 4:9] = data["calendar"]
            if arm == "C":
                extra = arrays(data_root / f"{phase}-oracle.npz")
                if not np.array_equal(extra["days"], self.days) or not np.array_equal(extra["ids"], self.stations):
                    raise ValueError("C retrospective context axes differ")
                context[:, :, :4] = (extra["weather"] - stats["wmean"]) / stats["wstd"]
                context[:, :, 9:] = extra["flags"]
            self.context = num_tensor(context[:, TARGETS].reshape(-1, 6, 13), device)
        if arm in STATION_ARM:
            path = text_root / ("station-controls.npz" if arm in ("N", "I") else "station.npz")
            st = arrays(path)
            if not np.array_equal(st["ids"], self.stations):
                raise ValueError("Station embeddings axis differs")
            self.station = num_tensor(st[STATION_ARM[arm]], device)
        if arm in EVENT_ARMS:
            event = arrays(text_root / f"event-{phase}.npz")
            if not np.array_equal(event["ids"], self.stations) or not np.array_equal(event["days"], self.days):
                raise ValueError("Activity embeddings axes differ")
            self.event = num_tensor(np.repeat(event["embedding"], len(ENDS), axis=0), device)
            self.gate = num_tensor(np.repeat(event["gate"], len(ENDS), axis=0), device)

    def forward(self, model, item):
        return model(self.x[item], context=self.context[item] if self.context is not None else None,
                     station_sem=self.station, event=self.event[item] if self.event is not None else None,
                     prox=self.gate[item] if self.gate is not None else None,
                     ha=self.ha[item] if self.ha is not None else None)

    def person_counts(self, prediction):
        # Score full-precision person counts, including unrounded negative predictions.
        return prediction.cpu().numpy().astype("f8") * self.std + self.mean

    def full_prediction(self, model):
        model.eval()
        with torch.inference_mode():
            pieces = [self.person_counts(self.forward(model, slice(i, i + CONFIG["eval_batch"])))
                      for i in range(0, len(self.x), CONFIG["eval_batch"])]
        output = np.concatenate(pieces)
        if not np.isfinite(output).all():
            raise ValueError("Non-finite forecast")
        return output


def save_prediction(path, dataset, values):
    temporary = path.with_suffix(".tmp")
    with temporary.open("wb") as stream:
        np.savez_compressed(stream, day=dataset.days, stations=dataset.stations,
                            prediction=values.reshape(len(dataset.days), 17, 6, 302))
    temporary.replace(path)


def checkpoint(path, value):
    tmp = path.with_suffix(".tmp")
    torch.save(value, tmp)
    tmp.replace(path)


def pin_inputs(arm, data, text):
    paths = [data / "train.npz", data / "val.npz"]
    if arm == "C":
        paths += [data / f"{name}-oracle.npz" for name in ("train", "val")]
    if arm in STATION_ARM:
        paths.append(text / ("station-controls.npz" if arm in ("N", "I") else "station.npz"))
    if arm in EVENT_ARMS:
        paths += [text / f"event-{name}.npz" for name in ("train", "val")]
    return {p.name: digest(p) for p in paths}


def device_guard(device):
    if device != "cuda":
        return
    visible = os.environ.get("CUDA_VISIBLE_DEVICES", "")
    expected = os.environ.get("LAB3_GPU1_UUID")
    if not expected or expected != visible or not visible.startswith("GPU-") or "," in visible:
        raise RuntimeError("Use the verified school GPU1 launcher")
    if torch.cuda.device_count() != 1:
        raise RuntimeError("Expected a single CUDA device")
    cap = torch.cuda.get_device_properties(0)
    if "4090" not in cap.name:
        raise RuntimeError("Unmatched CUDA properties")


def process_gpu_mib():
    try:
        result = subprocess.check_output(["nvidia-smi", "-i", os.environ["LAB3_GPU1_UUID"],
                                         "--query-compute-apps=pid,used_gpu_memory",
                                         "--format=csv,noheader,nounits"], text=True, timeout=6)
        for line in result.splitlines():
            pid, memory = line.split(",", 1)
            if int(pid) == os.getpid():
                return int(memory.strip())
    except (KeyError, OSError, subprocess.SubprocessError, ValueError):
        return None
    return None


def sync(device):
    if device == "cuda":
        torch.cuda.synchronize()


def fit(arm, data, text, source, destination, device="cuda", physical=8):
    device_guard(device)
    if physical not in (8, 4, 2):
        raise ValueError("Invalid physical batch")
    start, start_utc = perf_counter(), utc()
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    state_path, best_path, done_path = (destination / name for name in ("resume.pt", "best.pt", "run.json"))
    inputs = pin_inputs(arm, data, text)
    if done_path.exists():
        done = json.loads(done_path.read_text())
        if (done["inputs"] == inputs and done["checkpoint_sha256"] == digest(best_path)
                and done["validation_sha256"] == digest(destination / "val.npz")):
            return done
        raise ValueError("Finished run identity mismatch")
    cfg = dict(CONFIG, physical_batch=physical, arm=arm)
    training = arrays(data / "train.npz")
    stats = scales(training, arm)
    if arm == "C":
        weather = arrays(data / "train-oracle.npz")["weather"]
        stats.update(wmean=weather.mean((0, 1), dtype="f8").astype("f"),
                     wstd=np.maximum(weather.std((0, 1), dtype="f8"), 1.e-6).astype("f"))
    train = AInput(data, "train", arm, stats, device, text)
    val = AInput(data, "val", arm, stats, device, text)
    model = build(arm, teacher_backbone(source)).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=cfg["lr"], weight_decay=cfg["weight_decay"])
    scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, mode="min", factor=cfg["lr_factor"],
                  patience=cfg["lr_patience"], threshold=cfg["lr_threshold"], threshold_mode="rel")
    order = torch.Generator().manual_seed(cfg["order_seed"])
    torch.manual_seed(cfg["dropout_seed"])
    epoch_start, best, best_epoch, history, elapsed_previous = 1, float("inf"), 0, [], 0.0
    if state_path.is_file():
        old = torch.load(state_path, map_location="cpu", weights_only=False)
        if any(old["config"][k] != cfg[k] for k in cfg if k != "physical_batch") or old["inputs"] != inputs:
            raise ValueError("Resume checkpoint inputs or configuration differ")
        model.load_state_dict(old["weights"])
        opt.load_state_dict(old["optimizer"])
        scheduler.load_state_dict(old["scheduler"])
        order.set_state(old["order_state"])
        torch.set_rng_state(old["torch_rng"])
        if device == "cuda":
            torch.cuda.set_rng_state(old["cuda_rng"])
        epoch_start, best, best_epoch, history = old["epoch"] + 1, old["best"], old["best_epoch"], old["history"]
        elapsed_previous, start_utc = old["wall"], old["started"]
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    if arm in EVENT_ARMS:
        model.eval()
        with torch.inference_mode():
            no_gate = torch.zeros((1, 302), device=device)
            kwargs = dict(context=train.context[:1], station_sem=train.station, prox=no_gate, ha=train.ha[:1])
            z0 = model(train.x[:1], event=torch.zeros((1, 512), device=device), **kwargs)
            z1 = model(train.x[:1], event=torch.ones((1, 512), device=device), **kwargs)
            if not torch.equal(z0, z1):
                raise ValueError("Zero activity gate leaks MLP bias or text")
    for epoch in range(epoch_start, cfg["epochs"] + 1):
        sync(device)
        t0 = perf_counter()
        model.train()
        loss_sum = torch.zeros((), device=device)
        n_updates = 0
        indices = torch.randperm(len(train.x), generator=order)
        for group in indices.split(cfg["logical_batch"]):
            opt.zero_grad(set_to_none=True)
            for part in group.split(physical):
                batch = part.to(device)
                loss = (train.forward(model, batch) - train.y[batch]).abs().sum()
                (loss / (len(group) * 6 * 302)).backward()
                loss_sum += loss.detach()
            torch.nn.utils.clip_grad_norm_(model.parameters(), cfg["clip"], error_if_nonfinite=True)
            opt.step()
            n_updates += 1
        prediction = val.full_prediction(model)
        mae = float(np.mean(np.abs(np.maximum(prediction, 0) - val.truth), dtype="f8"))
        scheduler.step(mae)
        sync(device)
        event = dict(epoch=epoch, train_loss=float(loss_sum.item() / (len(train.x) * 6 * 302)),
                     updates=n_updates, physical_batches=sum((len(g) + physical - 1) // physical
                         for g in indices.split(cfg["logical_batch"])),
                     validation_mae=mae, lr=opt.param_groups[0]["lr"], wall_s=perf_counter() - t0)
        if device == "cuda":
            event.update(allocated_MiB=torch.cuda.max_memory_allocated() / 2**20,
                         reserved_MiB=torch.cuda.max_memory_reserved() / 2**20,
                         process_MiB=process_gpu_mib())
        history.append(event)
        if best - mae > cfg["tol"]:
            best, best_epoch = mae, epoch
            checkpoint(best_path, dict(weights=model.state_dict(), config=cfg, inputs=inputs,
                                       epoch=epoch, val_mae=mae, stats=stats))
            save_prediction(destination / "val.npz", val, prediction)
        checkpoint(state_path, dict(weights=model.state_dict(), config=cfg, inputs=inputs, epoch=epoch,
                   best=best, best_epoch=best_epoch, history=history, optimizer=opt.state_dict(),
                   scheduler=scheduler.state_dict(), order_state=order.get_state(),
                   torch_rng=torch.get_rng_state(), cuda_rng=torch.cuda.get_rng_state() if device == "cuda" else None,
                   started=start_utc, wall=elapsed_previous + perf_counter() - start))
        print(json.dumps(dict(arm=arm, **event, running_best=best), allow_nan=False), flush=True)
        if epoch - best_epoch >= cfg["stop"]:
            break
    record = dict(config=cfg, inputs=inputs, teacher_models_sha256=TEACHER, start=start_utc, finish=utc(),
                  best_epoch=best_epoch, validation_mae=best, epochs=len(history), device=device,
                  wall_s=elapsed_previous + perf_counter() - start, torch=str(torch.__version__),
                  numpy=np.__version__, parameters=sum(p.numel() for p in model.parameters()),
                  exit_code=0, checkpoint_sha256=digest(best_path),
                  validation_sha256=digest(destination / "val.npz"), history=history)
    write_json(done_path, record)
    return record


class Forecast:
    """Checkpoint inference for confirmation and the classroom student tools."""

    def __init__(self, arm, data, text, source, destination, phase="test", device="cpu"):
        device_guard(device)
        best_path = destination / "best.pt"
        run = json.loads((destination / "run.json").read_text())
        if (run["checkpoint_sha256"] != digest(best_path) or
                run["inputs"] != pin_inputs(arm, data, text) or run["config"]["arm"] != arm):
            raise ValueError("Predictor and fitted run identities differ")
        saved = torch.load(best_path, map_location="cpu", weights_only=False)
        if saved["config"] != run["config"] or saved["epoch"] != run["best_epoch"]:
            raise ValueError("Mismatched selected checkpoint")
        self.model = build(arm, teacher_backbone(source)).to(device)
        self.model.load_state_dict(saved["weights"])
        self.model.eval()
        self.dataset = AInput(data, phase, arm, saved["stats"], device, text)

    def __call__(self, d, e):
        lo, hi = self.dataset.days[0], self.dataset.days[-1]
        if not lo <= d <= hi or not 12 <= e <= 28:
            raise ValueError("Origin outside forecast domain")
        idx = int((d - lo) * 17 + e - 12)
        with torch.inference_mode():
            return self.dataset.person_counts(self.dataset.forward(self.model, slice(idx, idx + 1)))[0]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=["fit", "infer"])
    p.add_argument("arm", choices=ARMS)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--text", type=Path, required=True)
    p.add_argument("--teacher", type=Path, required=True)
    p.add_argument("--runs", type=Path, required=True)
    p.add_argument("--physical", type=int, default=8)
    p.add_argument("--device", choices=["cpu", "cuda"], default="cuda")
    p.add_argument("--freeze", type=Path)
    p.add_argument("--resume-student", action="store_true")
    args = p.parse_args()
    arm, data, text, source, run = args.arm, args.data, args.text, args.teacher, args.runs / args.arm
    torch.set_num_threads(min(4, int(os.environ.get("LAB3_THREADS", "2"))))
    if args.stage == "fit":
        def train():
            return fit(arm, data, text, source, run, args.device, args.physical)
        if arm == "H":
            from task3.formal.react_agent_student import ModelRegistry, StudentReActAgent
            ident = json.dumps(pin_inputs(arm, data, text), sort_keys=True)
            registry = ModelRegistry(args.runs, fit_h=train, expected_input=ident,
                                     retry_checkpoint=args.resume_student)
            print(json.dumps(StudentReActAgent(registry).train_if_needed("H")), flush=True)
            hot = ModelRegistry(args.runs, expected_input=ident)
            print(json.dumps(StudentReActAgent(hot).train_if_needed("H")), flush=True)
        else:
            train()
        return
    manifest = json.loads((data / "a-test-data.json").read_text())
    if args.freeze is None or digest(args.freeze) != manifest["freeze"]:
        raise ValueError("Test confirmation requires the same frozen manifest as the view")
    if (run / "test.npz").exists():
        raise FileExistsError("Already wrote this frozen test prediction")
    forecast = Forecast(arm, data, text, source, run, device=args.device)
    save_prediction(run / "test.npz", forecast.dataset, forecast.dataset.full_prediction(forecast.model))


if __name__ == "__main__":
    main()
