"""Describe workday-pair mismatch using only the published B_SH30 daily SAE."""
import argparse
import csv
from datetime import date, timedelta
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import re

DAILY_SHA = "f255e6e1bf55d208bb8e51e07b3277b82cec8376475bb83b74b7ac921b6c410c"
SUBSET_SHA = "d19c17e634368ae2b7a458cddaebe5124399ec6a5eb9bf04c63cb63c07fdca95"
CALENDAR_SHA = "03cea88ff6f42e6fb61a8cdaa4c84be8689afd25c2e5a77b59a8ca3e08d35b8e"
ROOT = Path(__file__).resolve().parents[3]
FORMAL = Path(__file__).resolve().parents[1]
DIRECTIONS = "in", "out"
ARMS = "mean", "week"
START = date(2017, 5, 27)
DAY = timedelta(days=1)
PARTS = ("dev", "confirm")
METRICS = "mean", "week", "mean_in", "mean_out", "week_in", "week_out", "gap"


def lookup(path, *expected):
    if sha256(path.read_bytes()).hexdigest() not in expected:
        raise ValueError(f"Unexpected source bytes for {path.name}")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def calculate(daily, calendar):
    days = {START + i * DAY: PARTS[i // 7] for i in range(14)}
    flags = {}
    for row in lookup(calendar, CALENDAR_SHA):
        stamp = date.fromisoformat(row["day"])
        if stamp in flags or row["is_workday"] not in ("0", "1"):
            raise ValueError("Invalid teacher calendar")
        flags[stamp] = int(row["is_workday"])
    if set(flags) != set(days) | {START - i * DAY for i in range(1, 8)}:
        raise ValueError("Expected 21 day-type records")

    errors = {}
    for row in lookup(daily, DAILY_SHA, SUBSET_SHA):
        if "task" in row and (row["task"], row["route"]) != ("B", "B_SH30"):
            raise ValueError("Expected published B_SH30 only")
        if row["arm"] not in ARMS:
            continue
        stamp = date.fromisoformat(row["day"])
        key = stamp, row["arm"], row["direction"]
        if row["split"] != days.get(stamp) or key in errors or int(row["n"]) != 302 * 34:
            raise ValueError("Invalid day, arm, direction or denominator")
        absolute_error = Fraction(row["sae"])
        if absolute_error < 0:
            raise ValueError("Negative SAE")
        errors[key] = absolute_error / int(row["n"])
    if set(errors) != {(d, a, c) for d in days for a in ARMS for c in DIRECTIONS}:
        raise ValueError("The daily table does not contain the 56 required keys")

    pairs = []
    for day, split in days.items():
        lag = day - 7 * DAY
        info = dict(split=split, day=day.isoformat(), lag=lag.isoformat(),
                    work=flags[day], lag_work=flags[lag], mismatch=int(flags[day] != flags[lag]))
        info["relation"] = ("aligned" if not info["mismatch"] else
                            "work_from_rest" if flags[day] else "rest_from_work")
        for arm in ARMS:
            samples = [errors[day, arm, direction] for direction in DIRECTIONS]
            info.update({f"{arm}_{c}": v for c, v in zip(DIRECTIONS, samples, strict=True)})
            info[arm] = sum(samples) / len(samples)
        info["gap"] = info["week"] - info["mean"]
        pairs.append(info)

    groups = []
    for split in PARTS:
        week = [r for r in pairs if r["split"] == split]
        total = sum(r["gap"] for r in week)
        total_positive = sum(max(0, r["gap"]) for r in week)
        for group, rows in (("all", week), ("aligned", [r for r in week if not r["mismatch"]]),
                            ("mismatch", [r for r in week if r["mismatch"]])):
            diff = sum(r["gap"] for r in rows)
            positive = sum(max(0, r["gap"]) for r in rows)
            means = {metric: sum(r[metric] for r in rows) / len(rows) for metric in METRICS}
            groups.append(dict(split=split, group=group, days=len(rows), **means,
                               sum_gap=diff, positive_sum=positive, net_denominator=total,
                               positive_denominator=total_positive, net_ratio=diff / total if total else None,
                               positive_ratio=positive / total_positive if total_positive else None))
        all_days, aligned, mismatch = groups[-3:]
        if any(all_days[k] * 7 != aligned[k] * aligned["days"] + mismatch[k] * mismatch["days"]
               for k in METRICS):
            raise ValueError("Group day weights do not reconcile")
    return pairs, groups


def emit(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        out = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        out.writeheader()
        for row in rows:
            out.writerow({k: float(v) if isinstance(v, Fraction) else v for k, v in row.items()})


def draw(pairs, groups, output):
    from matplotlib import font_manager, rcParams, use

    use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    from matplotlib.ticker import MultipleLocator

    palette = ROOT / "templates/latex/common/p2_cloud_sorbet_colors.tex"
    colors = {k: "#" + v for k, v in re.findall(
        r"\\definecolor\{(\w+)\}\{HTML\}\{([0-9A-Fa-f]+)\}", palette.read_text())}
    available = {entry.name for entry in font_manager.fontManager.ttflist}
    chinese = next((name for name in ("Microsoft YaHei", "Droid Sans Fallback", "Noto Sans CJK SC",
                                     "Noto Sans CJK JP") if name in available), None)
    if chinese is None:
        raise RuntimeError("A Chinese font is required")
    rcParams.update({"font.family": ["DejaVu Sans", chinese], "font.size": 11,
                     "axes.unicode_minus": False, "svg.fonttype": "none",
                     "svg.hashsalt": "lab3-calendar", "text.color": colors["Ink"],
                     "axes.labelcolor": colors["Ink"], "xtick.color": colors["Ink"],
                     "ytick.color": colors["Ink"], "hatch.linewidth": .85,
                     "figure.facecolor": colors["Paper"], "axes.facecolor": colors["Paper"]})
    fig, axes = plt.subplots(1, 2, figsize=(11.7, 6.05), sharey=True)
    fig.subplots_adjust(left=.091, right=.97, bottom=.23, top=.71, wspace=.13)
    fig.text(.083, .92, "周滞后的额外误差集中在工休错位日", fontsize=24, fontweight="bold")
    fig.text(.085, .862, "上海 B_SH30 次日双向预测  ·  周滞后 MAE 减同日型均值 MAE", fontsize=12,
             color=colors["Muted"])
    legend = [Patch(facecolor=colors["P2"], edgecolor=colors["Ink"], hatch="///", label="目标日与上周日型错位"),
              Patch(facecolor=colors["P1"], edgecolor=colors["C1"], label="与上周同日型")]
    fig.legend(handles=legend, loc="upper left", bbox_to_anchor=(.079, .824), frameon=False, ncol=2)

    for split, ax, title in zip(PARTS, axes, ("开发周", "确认周"), strict=True):
        panel = [r for r in pairs if r["split"] == split]
        group = next(r for r in groups if r["split"] == split and r["group"] == "mismatch")
        ax.set_title(f"{title}   |   3 天错位，占净差 {float(group['net_ratio']):.1%}", loc="left", pad=10)
        ax.set_axisbelow(True)
        ax.yaxis.set_major_locator(MultipleLocator(100))
        ax.grid(axis="y", color=colors["Rule"], linewidth=.8)
        ax.axhline(0, color=colors["Ink"], linewidth=.85)
        ax.set_ylim(-51, 355)
        ax.set_xlim(-.55, 6.55)
        for i, row in enumerate(panel):
            gap = float(row["gap"])
            altered = bool(row["mismatch"])
            ax.bar(i, gap, width=.63, color=colors["P2"] if altered else colors["P1"],
                   edgecolor=colors["Ink"] if altered else colors["C1"],
                   linewidth=.8, hatch="///" if altered else "")
            if altered or gap < -1:
                ax.annotate(f"{gap:+.1f}", (i, gap), xytext=(0, 4 if gap >= 0 else -4),
                            textcoords="offset points", ha="center", va="bottom" if gap >= 0 else "top",
                            fontsize=9.4)
        for edge in ("top", "right", "left", "bottom"):
            ax.spines[edge].set_visible(False)
        ax.tick_params(axis="both", length=0)
        ax.set_xticks(range(7), [r["day"][5:].replace("-", "/") for r in panel])
    axes[0].set_ylabel("MAE 差（人次／站时方向键）", labelpad=8)
    fig.text(.085, .142, "净差分母是该周 7 天日差的有符号合计。进出站在各日等权，每方向每天 10,268 键。",
             fontsize=10.4, color=colors["Muted"])
    fig.text(.085, .097, "05/27 周六调休上班。确认周三个错位日引用开发周同一组三天。06/09 的周滞后误差更低。",
             fontsize=10.4, color=colors["Muted"])
    fig.savefig(output / "calendar-gap.png", dpi=180)
    fig.savefig(output / "calendar-gap.svg", metadata={"Date": None})
    plt.close(fig)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--daily", type=Path, default=FORMAL / "results/basic/daily.csv")
    cli.add_argument("--calendar", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--tables-only", action="store_true")
    args = cli.parse_args()
    pairs, groups = calculate(args.daily, args.calendar)
    args.out.mkdir(parents=True, exist_ok=True)
    emit(args.out / "pairs.csv", pairs)
    emit(args.out / "groups.csv", groups)
    if not args.tables_only:
        draw(pairs, groups, args.out)


if __name__ == "__main__":
    main()
