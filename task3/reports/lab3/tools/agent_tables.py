"""Build three printable tables from the approved classroom summaries."""
import csv
from pathlib import Path

root = Path(__file__).resolve().parents[1]


def rows(name, count, width):
    with (root / "data" / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        header, *body = csv.reader(f)
    if len(body) != count or any(len(r) != width or not all(r) for r in [header, *body]):
        raise ValueError(f"Incomplete {name} summary")
    return body


def table(name, lines):
    text = "".join(" & ".join(cells) + r" \\" + "\n" for cells in lines)
    (root / "figures" / (name + ".tex")).write_text(text + "\\bottomrule\n", encoding="utf-8")


tools = rows("q5", 6, 2)
if [r[0] for r in tools] != ["search_poi", "search_events", "encode_context",
                             "get_weather", "train_model", "predict_outflow"]:
    raise ValueError("Unexpected tool sequence")
table("q5_tools", [(str(i), r"\texttt{" + name.replace("_", r"\_") + "}",
                    receipt.replace("_", r"\_")) for i, (name, receipt) in enumerate(tools, 1)])
times, people = zip(*rows("windows", 6, 2))
table("q5_values", [[t.replace("-", "--") for t in times], [f"{float(p):.1f}" for p in people]])
cases = rows("cases", 8, 7)
if [r[0] for r in cases] != [f"Q{i}" for i in range(1, 9)]:
    raise ValueError("Expected eight classroom cases in order")
table("case_rows", [[q + " " + model, *rest] for q, model, *rest in cases])
