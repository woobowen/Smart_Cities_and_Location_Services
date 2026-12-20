"""Render native editable draw.io diagrams as vector PDF/SVG.

Node dimensions, plain-text line breaks and edge routing come from the same
mxGraph cells that are editable in draw.io. Coordinates use a simple canvas
unit for the rectangle and point geometry.
"""
import argparse
import xml.etree.ElementTree as ET
from matplotlib import pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
from charts import OUT, P, save
from figure_style import use_chinese_font


def pairs(style):
    return dict(part.split("=", 1) for part in style.split(";") if "=" in part)


def render(path):
    model = ET.parse(path).find("./diagram/mxGraphModel")
    width, height = (float(model.get(key)) for key in ("pageWidth", "pageHeight"))
    fig = plt.figure(figsize=(6.6, 6.6 * height / width), facecolor=P["Paper"])
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set(xlim=(0, width), ylim=(height, 0))
    ax.axis("off")
    nodes = {}
    cells = model.findall("./root/mxCell")
    for cell in cells:
        if cell.get("vertex") != "1":
            continue
        xy = cell.find("mxGeometry")
        x, y, w, h = (float(xy.get(k)) for k in ("x", "y", "width", "height"))
        nodes[cell.get("id")] = x, y, w, h
        style = pairs(cell.get("style", ""))
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=8",
                                    facecolor=style["fillColor"], edgecolor=style["strokeColor"],
                                    linewidth=.75, zorder=3))
        ax.text(x+w/2, y+h/2, cell.get("value"), ha="center", va="center", color=P["Ink"],
                fontsize=float(style["fontSize"]) * 475.2/width, zorder=4)
    for cell in cells:
        if cell.get("edge") != "1":
            continue
        style = pairs(cell.get("style"))
        x, y, w, h = nodes[cell.get("source")]
        u, v, a, b = nodes[cell.get("target")]
        start = (x+w*float(style["exitX"]), y+h*float(style["exitY"]))
        end = (u+a*float(style["entryX"]), v+b*float(style["entryY"]))
        bends = [(float(p.get("x")), float(p.get("y"))) for p in cell.findall("./mxGeometry/Array/mxPoint")]
        points = [start, *bends, end]
        color = style["strokeColor"]
        for i, (p, q) in enumerate(zip(points, points[1:])):
            ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>" if i == len(points)-2 else "-",
                                         mutation_scale=9, color=color, linewidth=.95,
                                         linestyle="--" if style.get("dashed") == "1" else "-",
                                         shrinkA=0, shrinkB=0, zorder=2))
    save(fig, path.stem)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="+")
    args = parser.parse_args()
    use_chinese_font()
    for name in args.names:
        render(OUT / f"{name}.drawio")
