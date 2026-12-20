"""Plot report figures and write TeX table rows from the published summaries."""
import argparse
import csv
import json
import re
from pathlib import Path

import matplotlib as mpl
mpl.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.ticker import MultipleLocator
import numpy as np
from figure_style import use_chinese_font

ROOT = Path(__file__).resolve().parents[1]
FORMAL = ROOT.parents[2] / "task3/formal"
DATA = FORMAL / "results"
OUT = ROOT / "figures"
P = {key: "#" + value for key, value in re.findall(
    r"\\definecolor\{(\w+)\}\{HTML\}\{([A-F0-9]{6})\}",
    (ROOT.parents[2] / "templates/latex/common/p2_cloud_sorbet_colors.tex").read_text(encoding="utf-8"))}

def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def save(fig, name, preview=False):
    for ext in (("png",) if preview else ("pdf", "svg")):
        fig.savefig(OUT / f"{name}.{ext}", dpi=300)
    plt.close(fig)

def write_table(name, data):
    (OUT / f"{name}_rows.tex").write_text(
        "".join(" & ".join(line) + r" \\" + "\n" for line in data) + r"\bottomrule" + "\n", encoding="utf-8")

def main(preview):
    OUT.mkdir(exist_ok=True)
    mpl.rcParams.update({
        "font.size": 10,
        "figure.facecolor": P["Paper"], "axes.facecolor": P["Paper"],
        "text.color": P["Ink"], "axes.labelcolor": P["Ink"],
        "xtick.color": P["Ink"], "ytick.color": P["Ink"],
        "axes.edgecolor": P["Muted"], "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": False, "grid.color": P["Rule"], "grid.linewidth": .7,
        "hatch.linewidth": .8,
        "legend.frameon": False, "axes.unicode_minus": True,
    })

    use_chinese_font()
    b = read_json(DATA / "basic/metrics.json")
    table = []
    methods = {
        "mean": r"\textbf{同工休日型均值（保留）}", "yesterday": "昨日同槽", "week": "七日滞后",
        "median": "同工休日型中位数", "F_COMBO_D6": "XGBoost 组合（深度 6）", "B_DEEP": "双向图模型",
    }
    for arm, label in methods.items():
        dev, conf = b["dev"][arm], b["confirm"][arm]
        table.append([label, *(f"{x:.3f}" for x in [dev["main"], conf["main"], *conf["mae"]])])
    write_table("basic", table)
    write_table("peaks", [[label, *(f"{b['confirm'][arm]['peaks'][key]:.3f}" for key in ("am", "pm"))]
                          for arm, label in methods.items()])

    fig, ax = plt.subplots(figsize=(6.6, 2.55), layout="constrained")
    items = ["F1  多尺度", "F2  近期变化", "F3  周周期", "F4  邻站", "F5  工休与峰形"]
    shift = np.array(b["dev"]["F0"]["mae"]) - [b["dev"][f"F0_F{k}"]["mae"] for k in range(1, 6)]
    y = np.arange(len(items))
    ax.grid(axis="x")
    ax.axvline(0, color=P["Muted"], linewidth=.85)
    ax.scatter(shift[:, 0], y - .13, color=P["C1"], edgecolors=P["Ink"], linewidth=.4, s=40, label="进站", zorder=3)
    ax.scatter(shift[:, 1], y + .13, color=P["C3"], edgecolors=P["Ink"], linewidth=.4, s=41, marker="^", label="出站", zorder=3)
    ax.set(yticks=y, yticklabels=items, ylim=(4.48, -.56), xlabel="F0 MAE − 加特征后 MAE（人次／键）", xlim=(-8, 25))
    ax.legend(loc="lower right", bbox_to_anchor=(1, 1), ncol=2, borderaxespad=0)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    save(fig, "features")

    calendar = rows(FORMAL / "supplement/calendar/pairs.csv")
    fig, axes = plt.subplots(2, 1, sharey=True, figsize=(6.6, 3.15))
    fig.subplots_adjust(left=.104, right=.985, bottom=.101, top=.934, hspace=.70)
    for ax, part, name in zip(axes, ("dev", "confirm"), ("开发周", "确认周")):
        sample = [r for r in calendar if r["split"] == part]
        gaps = [float(r["gap"]) for r in sample]
        ax.set_title(name, loc="left", fontsize=10, pad=2.5, fontweight="bold")
        ax.set(ylim=(-36, 355), xticks=range(7), xticklabels=[f"{r['day'][5:]}\n({r['lag'][5:]})" for r in sample])
        ax.yaxis.set_major_locator(MultipleLocator(100))
        ax.tick_params(axis="both", length=0, pad=2.5, labelsize=9)
        ax.grid(axis="y")
        ax.set_axisbelow(True)
        ax.axhline(0, linewidth=.8, color=P["Ink"])
        for i, (row, gap) in enumerate(zip(sample, gaps)):
            mismatch = row["mismatch"] == "1"
            ax.bar(i, gap, width=.62, color=P["P2"] if mismatch else P["C1"],
                   edgecolor=P["Ink"], linewidth=.5, hatch="///" if mismatch else "")
            if mismatch or gap < -1:
                ax.text(i, gap + 9 if gap > 0 else 12, f"{gap:.1f}", ha="center",
                        va="bottom", fontsize=8.6)
    fig.supylabel("日差（人次／键）", x=.018, fontsize=10)
    save(fig, "calendar")

    if preview:
        fig, axes = plt.subplots(1, 2, sharex=True, figsize=(6.6, 2.85), layout="constrained")
        for ax, part in zip(axes, ("dev", "confirm")):
            sample = [r for r in calendar if r["split"] == part]
            for i, r in enumerate(sample):
                a, c = (float(r[k]) for k in ("mean", "week"))
                ax.plot([a, c], [i, i], color=P["C2"] if r["mismatch"] == "1" else P["Rule"], linewidth=2)
                ax.scatter(a, i, color=P["C1"], marker="o")
                ax.scatter(c, i, color=P["C3"], marker="^")
            ax.set(yticks=range(7), yticklabels=[r["day"][5:] for r in sample], xlabel="MAE（人次／键）")
            ax.set_title(part)
            ax.invert_yaxis()
        save(fig, "candidate_calendar_endpoints", preview=True)

    a = {p: {row["arm"]: row for row in rows(DATA / f"advanced/{p}/metrics.csv")} for p in ("val", "test")}
    roles = {
        "HA86": "同型均值", "HA80": "低采日敏感性", "MED86": "同型中位数", "WEEK7": "七日复制（保留）",
        "RIDGE": "共享岭回归", "T": "纯数值 Transformer", "H": "日历与先验残差", "S": "+站点文本",
        "E": "+活动文本", "SE": "+站点与活动", "O": "仅出站历史", "C": "未来实况诊断",
        "N": "九类数值", "I": "站点独热", "Q": "远站错配",
    }
    table = []
    for arm, label in roles.items():
        cells = [f"{float(a[p][arm][k]) * (100 if k == 'WMAPE' else 1):.3f}"
                 for p in ("val", "test") for k in ("MAE", "RMSE", "WMAPE")]
        code = r"\textbf{WEEK7}" if arm == "WEEK7" else arm
        table.append([code, label, *cells])
    write_table("advanced", table)

    pairs = [("H", "S"), ("H", "E"), ("S", "SE"), ("E", "SE"), ("N", "S"), ("I", "S"), ("Q", "S")]
    labels = [f"{p} → {c}" for p, c in pairs]
    values = {part: [float(a[part][p]["MAE"]) - float(a[part][c]["MAE"]) for p, c in pairs] for part in a}
    fig, ax = plt.subplots(figsize=(6.6, 3.1), layout="constrained")
    y = np.arange(len(labels))
    ax.grid(axis="x")
    ax.axvline(0, color=P["Muted"], linewidth=.9)
    ax.axhline(3.5, color=P["Rule"], linewidth=.9)
    for part, offset, color, marker, label in (
        ("val", -.12, "C1", "o", "验证"), ("test", .12, "C4", "^", "冻结确认")
    ):
        ax.scatter(values[part], y + offset, label=label, s=42, marker=marker, color=P[color],
                   edgecolors=P["Ink"], linewidth=.35, zorder=3)
    ax.set(yticks=y, yticklabels=labels, ylim=(6.49, -.55), xlim=(-4.15, 3.7),
           xlabel="父模型 MAE − 子模型 MAE（人次／键）")
    ax.legend(loc="lower right")
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    save(fig, "text_effects")

    g = {(r["arm"], r["group"]): r for r in rows(DATA / "advanced/test/groups.csv")}
    table = []
    for key, label in {"normal": "常态", "extreme": "极端天气", "rest": "休息日", "both": "极端且休息"}.items():
        parent, child = g["HA86", key], g["WEEK7", key]
        p, c = float(parent["MAE"]), float(child["MAE"])
        table.append([label, f"{int(parent['n']):,}", f"{p:.3f}", f"{c:.3f}", f"{p - c:+.3f}"])
    write_table("scenario", table)
    text_table = []
    for key, label in {"normal": "常态", "extreme": "极端天气", "rest": "休息日", "both": "极端且休息"}.items():
        h, s, se = (float(g[arm, key]["MAE"]) for arm in ("H", "S", "SE"))
        text_table.append([label, *(f"{x:.3f}" for x in (h, s, se)),
                           f"{h - s:+.3f}", f"{s - se:+.3f}"])
    write_table("text_scene", text_table)


    activity = read_json(DATA / "advanced/test/activity.json")["S_to_SE_partition"]
    table = []
    for key, label in {"event_near": "列项日近场", "event_other": "列项日其余站", "event_no_list": "无列项日"}.items():
        record = activity[key]
        table.append([label, f"{record['n']:,}", f"{record['SAE_gain'] / record['n']:+.4f}"])
    n = sum(x["n"] for x in activity.values())
    gain = sum(x["SAE_gain"] for x in activity.values()) / n
    write_table("activity", [*table, ["全域", f"{n:,}", f"{gain:+.4f}"]])

    fig, ax = plt.subplots(figsize=(6.6, 2.35), layout="constrained")
    for arm, color, marker, dash in (("HA86", "C2", "s", "--"), ("WEEK7", "C1", "o", "-"),
                                    ("S", "C4", "^", "-.")):
        ax.plot(range(1, 7), [float(g[arm, f"h{i}"]["MAE"]) for i in range(1, 7)],
                label=arm, color=P[color], marker=marker, linestyle=dash,
                markersize=4.5, markeredgecolor=P["Ink"], markeredgewidth=.4)
    ax.grid(axis="y")
    ax.legend(ncol=4, loc="upper center")
    ax.set(xlabel="起报后步长（每步半小时）", ylabel="出站 MAE（人次／键）",
           xticks=range(1, 7), ylim=(35, 73))
    save(fig, "horizons")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="also draw the calendar alternative for comparison")
    main(parser.parse_args().preview)
