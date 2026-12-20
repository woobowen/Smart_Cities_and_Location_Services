"""Render shareable A0c aggregates as editable SVG and print PDF."""
import argparse
import csv
import json
from pathlib import Path
import re

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
PALETTE = ROOT / "templates/latex/common/p2_cloud_sorbet_colors.tex"
ARMS = ("HA86", "MED86", "WEEK7", "RIDGE", "T", "H", "S", "E", "SE", "O", "C", "N", "Q", "I", "HA80")
STAGES = {"val": ("验证", "C1", "o", "--"), "test": ("确认", "C2", "D", "-")}
PAIRS = ("H->S", "H->E", "S->SE", "E->SE", "N->S", "I->S", "Q->S")
SCENES = {"event_near": "活动近场", "event_other": "活动日其余站", "event_no_list": "无清单活动日"}


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def render(source, output, palette=PALETTE):
    colors = {name: f"#{hexcode}" for name, hexcode in
              re.findall(r"\\definecolor\{(\w+)\}\{HTML\}\{([0-9A-Fa-f]+)\}", palette.read_text())}
    available = {entry.name for entry in font_manager.fontManager.ttflist}
    chinese = next((name for name in ("Microsoft YaHei", "Droid Sans Fallback",
                                     "Noto Sans CJK SC", "Noto Sans CJK JP") if name in available), None)
    if not chinese:
        raise RuntimeError("A Chinese font such as Noto Sans CJK is needed to render the charts")
    plt.rcParams.update({"font.family": ["DejaVu Sans", chinese], "font.size": 10.8,
                         "text.color": colors["Ink"], "axes.labelcolor": colors["Ink"],
                         "axes.edgecolor": colors["Rule"], "axes.titlecolor": colors["Ink"],
                         "xtick.color": colors["Ink"], "ytick.color": colors["Ink"],
                         "grid.color": colors["Rule"], "grid.linewidth": .65,
                         "axes.spines.top": False, "axes.spines.right": False,
                         "axes.unicode_minus": False, "figure.facecolor": colors["Paper"],
                         "axes.facecolor": colors["Paper"], "savefig.facecolor": colors["Paper"],
                         "svg.fonttype": "none", "svg.hashsalt": "a0c-public",
                         "pdf.fonttype": 42})
    stage_rows = {s: read(source/s/"metrics.csv") for s in STAGES if (source/s/"metrics.csv").is_file()}
    if not stage_rows:
        raise ValueError("A0c 实际汇总文件缺失")
    groups = {s: read(source/s/"groups.csv") for s in stage_rows}
    output.mkdir(parents=True, exist_ok=True)
    paths = []

    def save(figure, name):
        for ext in ("svg", "pdf", "png"):
            path = output/f"{name}.{ext}"
            kwargs = {"metadata": {"Date": None}} if ext == "svg" else {}
            if ext == "pdf":
                kwargs = {"metadata": {"CreationDate": None, "ModDate": None}}
            figure.savefig(path, dpi=300, **kwargs)
            paths.append(path)
        plt.close(figure)

    fig, (overview, horizon) = plt.subplots(1, 2, figsize=(10.8, 6.03),
                                             gridspec_kw={"width_ratios": [1, 1.07]})
    fig.subplots_adjust(left=.125, right=.957, bottom=.16, top=.79, wspace=.38)
    fig.text(.075, .935, "上海地铁出站误差", fontsize=22, weight="bold")
    split_sample = "  ｜  ".join(f"{STAGES[s][0]} {int(r[0]['n']):,} 键" for s, r in stage_rows.items())
    fig.text(.076, .887, f"A0c · 302 站 · 12 窗历史预测 6 窗   ｜   {split_sample}", color=colors["Muted"])
    fig.text(.075, .042, "C 使用未来天气与旗标，仅用于课堂回顾。HA80 剔除 6 个低采工作日，仅用于诊断。",
             color=colors["Muted"], fontsize=9.5)
    arms = [a for a in ARMS if any(a in {r["arm"] for r in rows} for rows in stage_rows.values())]
    xhigh = max(float(r["MAE"]) for rows in stage_rows.values() for r in rows)
    overview.set(yticks=np.arange(len(arms)),
                 yticklabels=[f"{arm} †" if arm in ("C", "HA80") else arm for arm in arms],
                 xlim=(0, xhigh*1.11), ylim=(len(arms)-.5, -.5), xlabel="MAE（人次／键）")
    overview.set_title("全部配置", loc="left", pad=13, weight="bold")
    overview.grid(axis="x")
    for i, (stage, rows) in enumerate(stage_rows.items()):
        label, color, symbol, _ = STAGES[stage]
        lookup = {r["arm"]: float(r["MAE"]) for r in rows}
        y = [j+(.14 if i else -.14) if len(stage_rows) == 2 else j for j,a in enumerate(arms) if a in lookup]
        overview.scatter([lookup[a] for a in arms if a in lookup], y, s=29, label=label,
                         color=colors[color], marker=symbol, zorder=3, edgecolor=colors["Ink"], linewidth=.35)
    overview.legend(frameon=False, ncols=2, loc="lower right", bbox_to_anchor=(1.0, 1.013))
    primary = "test" if "test" in groups else "val"
    by_step = {(r["arm"], r["group"]): float(r["MAE"]) for r in groups[primary] if r["group"] in
               {f"h{i}" for i in range(1, 7)}}
    for arm, col, mark, ls in (("HA86", "Muted", "s", ":"), ("WEEK7", "C1", "D", "-"),
                                ("T", "C2", "^", "--"), ("H", "C4", "o", "-")):
        series = [by_step.get((arm, f"h{i}")) for i in range(1, 7)]
        if all(v is not None for v in series):
            horizon.plot(range(1, 7), series, label=arm, color=colors[col], marker=mark,
                         markersize=4.5, linewidth=2, linestyle=ls)
    horizon.set(xlabel="预测步长（每步 30 分钟）", ylabel="MAE（人次／键）", xticks=range(1, 7))
    horizon.set_title(f"候选方法的提前量 · {STAGES[primary][0]}", loc="left", pad=13, weight="bold")
    horizon.legend(frameon=False, ncols=2, loc="best")
    horizon.grid(axis="y")
    save(fig, "outflow-performance")

    comparisons = {s: json.loads((source/s/"comparison.json").read_bytes()) for s in stage_rows}
    activities = {s: json.loads((source/s/"activity.json").read_bytes()) for s in stage_rows}
    pairs = [p for p in PAIRS if any(p in values for values in comparisons.values())]
    if pairs:
        fig, (contrasts, scenes) = plt.subplots(1, 2, figsize=(10.8, 5.55),
                                                gridspec_kw={"width_ratios": [1, 1.07]})
        fig.subplots_adjust(left=.13, right=.954, bottom=.23, top=.75, wspace=.42)
        fig.text(.075, .926, "站点与活动文本的增量", fontsize=22, weight="bold")
        fig.text(.075, .872, "同一分区内按完整预测键配对。横轴是参照 MAE 减新配置 MAE，正值表示误差下降。",
                 color=colors["Muted"])
        contrasts.set(yticks=np.arange(len(pairs)), yticklabels=[p.replace("->", " → ") for p in pairs],
                      ylim=(len(pairs)-.5, -.5), xlabel="MAE 差（人次／键）")
        contrasts.set_title("文本与控制臂", loc="left", pad=13, weight="bold")
        for arm in (contrasts, scenes):
            arm.axvline(0, linewidth=.9, color=colors["Muted"], linestyle="--")
            arm.grid(axis="x")
            arm.xaxis.set_major_locator(MaxNLocator(5))
        for i, (stage, values) in enumerate(comparisons.items()):
            label, color, symbol, ls = STAGES[stage]
            offsets = -.13 if i == 0 else .13
            for j,pair in enumerate(pairs):
                if pair in values:
                    value = values[pair]["gain"]["all"]
                    contrasts.plot(value, j+offsets, marker=symbol, color=colors[color], markersize=7,
                                   markeredgecolor=colors["Ink"], markeredgewidth=.35,
                                   label=label if j == 0 else None, zorder=3)
            effects = activities[stage].get("S_to_SE_partition", {})
            for j, group in enumerate(SCENES):
                row = effects.get(group)
                if row and row["n"]:
                    scenes.plot(row["SAE_gain"]/row["n"], j+offsets, marker=symbol, color=colors[color],
                                markersize=7, markeredgecolor=colors["Ink"], markeredgewidth=.35, zorder=3)
        scenes.set(yticks=np.arange(len(SCENES)), yticklabels=list(SCENES.values()),
                   ylim=(len(SCENES)-.5, -.5), xlabel="S → SE 的 MAE 差（人次／键）")
        scenes.set_title("活动门控分区", loc="left", pad=13, weight="bold")
        contrasts.legend(frameon=False, ncols=2, loc="lower right", bbox_to_anchor=(1.0, 1.02))
        if any(data.get("S_to_SE_partition") for data in activities.values()):
            counts = []
            for stage, data in activities.items():
                views = data.get("S_to_SE_partition", {})
                if views:
                    values = " / ".join(f"{views[g]['n']:,}" for g in SCENES)
                    counts.append(f"{STAGES[stage][0]} {values}")
            fig.text(.075, .088, f"右图键数（从上至下）   {'   ｜   '.join(counts)}", color=colors["Muted"], fontsize=9.5)
        else:
            scenes.text(.5, .5, "四格待齐", transform=scenes.transAxes, ha="center", color=colors["Muted"])
        fig.text(.075, .049, "每臂一个种子。活动近场门值 >0.2。N 为同事实计数，I 为站点独热，Q 为远站错配。",
                 color=colors["Muted"], fontsize=9.5)
        save(fig, "text-evidence")
    return paths


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--palette", type=Path, default=PALETTE)
    args = p.parse_args()
    for path in render(args.input, args.output, args.palette):
        print(path)


if __name__ == "__main__":
    main()
