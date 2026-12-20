"""Register a Chinese TrueType face with reliable Unicode PDF embedding."""
import subprocess

from matplotlib import font_manager, rcParams


def use_chinese_font():
    match = subprocess.run(
        ["fc-match", "-f", "%{file}\n%{family}\n", "Droid Sans Fallback"],
        check=True, capture_output=True, text=True,
    )
    path, family = match.stdout.splitlines()
    if "Droid Sans Fallback" not in family:
        raise RuntimeError("Install Droid Sans Fallback for chart and diagram exports.")
    font_manager.fontManager.addfont(path)
    face = font_manager.FontProperties(fname=path).get_name()
    rcParams.update({"font.family": ["DejaVu Sans", face], "pdf.fonttype": 42,
                     "svg.hashsalt": "lab3-report"})
