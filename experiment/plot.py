"""Compute the report's metrics from the sweep CSVs and draw its figures.

    python experiment/plot.py              # results/*_board.csv
    python experiment/plot.py --emulated   # results/*_emulated.csv

Encoding accuracy, per SNG and L, over the voltage codes:
    error = measured fraction of 1s - P_switch(V_k) from the switching model
This splits into LUT quantization (T/65535 - P_switch, at most 0.5/65535)
and the stochastic part (measured - T/65535), which falls as 1/sqrt(L).
Statistics are over the transition region, codes with 0.01 <= P_switch <=
0.99, since codes pinned at 0 or 1 have almost no error and would dilute the
mean. The CSV also has the same statistics over all 2048 codes.

Arithmetic error, per operation and L, over the operand pairs:
    multiply:   measured - p_a * p_b
    scaled add: measured - (p_a + p_b) / 2
with p = T/65535, the probability each SNG actually encodes.

"Ideal" is the RMS error of a truly random (Bernoulli) bitstream with the
same probability and length: sqrt(p (1 - p) / L), plus for the adder the
small bias from S encoding 0.4987 rather than exactly 0.5.

Writes results/encoding_metrics_<tag>.csv, results/arithmetic_metrics_<tag>.csv,
and figures in results/figures/<name>_<tag> as PDF (for LaTeX) and PNG. The error
figures show the power-of-two lengths; the full-period L = 65535 runs are in
the tables only.
"""
import argparse
import csv

import numpy as np

from sng_host import FULL_SCALE, NAMES, VOLTAGES, REPO, load_luts, model_probability

RESULTS = REPO / "results"
FIGURES = RESULTS / "figures"
ACTIVE = (0.01, 0.99)

# Reference palette, first three categorical slots (validated all-pairs).
# Markers carry identity too, for grayscale print.
COLORS = {"a": "#2a78d6", "b": "#eb6834", "s": "#1baf7a"}
MARKERS = {"a": "o", "b": "s", "s": "^"}
LABELS = {"a": "SNG A", "b": "SNG B", "s": "SNG S"}
OP_COLORS = {"mul": "#2a78d6", "add": "#eb6834"}
OP_MARKERS = {"mul": "o", "add": "s"}
OP_LABELS = {"mul": "Multiply (AND)", "add": "Scaled add (MUX)"}
INK = "#0b0b0b"
INK_MUTED = "#52514e"
GRID = "#e4e3df"


def read_runs(path):
    with path.open() as file:
        rows = list(csv.DictReader(file))
    return {key: np.array([int(row[key]) for row in rows]) for key in rows[0]}


def stats(error):
    return {"mae": np.mean(np.abs(error)),
            "rmse": np.sqrt(np.mean(error ** 2)),
            "max_abs": np.max(np.abs(error))}


def encoding_metrics(runs, luts):
    rows = []
    for name in NAMES:
        p_model = model_probability(name)
        p_lut = luts[name] / FULL_SCALE
        for length in np.unique(runs["L"]):
            sel = runs["L"] == length
            codes = runs[f"code_{name}"][sel]
            p_meas = runs[f"count_{name}"][sel] / length
            error = p_meas - p_model[codes]
            active = (p_model[codes] >= ACTIVE[0]) & (p_model[codes] <= ACTIVE[1])
            ideal = np.sqrt(p_lut[codes] * (1 - p_lut[codes]) / length)
            row = {"sng": name, "L": int(length), "codes": int(sel.sum()),
                   "active_codes": int(active.sum())}
            for key, value in stats(error[active]).items():
                row[key] = value
            row["rmse_ideal"] = np.sqrt(np.mean(ideal[active] ** 2))
            row["rmse_stochastic"] = np.sqrt(np.mean((p_meas - p_lut[codes])[active] ** 2))
            row["rmse_quantization"] = np.sqrt(np.mean((p_lut - p_model)[codes][active] ** 2))
            for key, value in stats(error).items():
                row[f"{key}_all"] = value
            rows.append(row)
    return rows


def arithmetic_metrics(runs, luts):
    p = {name: luts[name][runs[f"code_{name}"]] / FULL_SCALE for name in NAMES}
    exact = {"mul": p["a"] * p["b"], "add": (p["a"] + p["b"]) / 2}
    # What each gate's output is 1 with, for independent inputs.
    gate = {"mul": exact["mul"], "add": (1 - p["s"]) * p["a"] + p["s"] * p["b"]}
    rows = []
    for op in ("mul", "add"):
        for length in np.unique(runs["L"]):
            sel = runs["L"] == length
            error = runs[f"count_{op}"][sel] / length - exact[op][sel]
            q, bias = gate[op][sel], gate[op][sel] - exact[op][sel]
            row = {"op": op, "L": int(length), "trials": int(sel.sum())}
            row.update(stats(error))
            row["mean_error"] = np.mean(error)
            row["rmse_ideal"] = np.sqrt(np.mean(q * (1 - q) / length + bias ** 2))
            rows.append(row)
    return rows


def write_csv(rows, path):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: f"{v:.6g}" if isinstance(v, float) else v for k, v in row.items()})
    print(f"Wrote {path}")


def print_table(rows, key, title):
    print(f"\n{title}")
    print(f"{key:>4} {'L':>6} {'MAE':>10} {'RMSE':>10} {'max':>10} {'ideal RMSE':>11}")
    for row in rows:
        print(f"{row[key]:>4} {row['L']:>6} {row['mae']:>10.3e} {row['rmse']:>10.3e} "
              f"{row['max_abs']:>10.3e} {row['rmse_ideal']:>11.3e}")


# ---- Figures ----

def setup_matplotlib():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "font.family": "serif",
        "font.serif": ["Times New Roman", "Times", "STIXGeneral", "DejaVu Serif"],
        "mathtext.fontset": "stix",
        "font.size": 8,
        "axes.labelsize": 8,
        "legend.fontsize": 7,
        "xtick.labelsize": 7,
        "ytick.labelsize": 7,
        "text.color": INK,
        "axes.labelcolor": INK,
        "axes.edgecolor": INK_MUTED,
        "axes.linewidth": 0.6,
        "xtick.color": INK_MUTED,
        "ytick.color": INK_MUTED,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.5,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "legend.frameon": False,
        "savefig.dpi": 300,
    })
    return plt


def save(fig, name, tag):
    FIGURES.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(FIGURES / f"{name}_{tag}.{ext}", bbox_inches="tight")
    print(f"Wrote {FIGURES / name}_{tag}.pdf/.png")


def is_power_of_two(length):
    return length & (length - 1) == 0


def log2_ticks(ax, lengths):
    ax.set_xscale("log", base=2)
    ticks = [length for length in lengths if np.log2(length) % 2 == 0]
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"$2^{{{int(np.log2(t))}}}$" for t in ticks])
    ax.minorticks_off()


def plot_transfer(plt, runs, length, tag):
    """Measured fraction of 1s vs. voltage at one L, over each device's model curve."""
    fig, ax = plt.subplots(figsize=(3.5, 2.3))
    sel = runs["L"] == length
    lo, hi = [], []
    for name in NAMES:
        p_model = model_probability(name)
        codes = runs[f"code_{name}"][sel]
        p_meas = runs[f"count_{name}"][sel] / length
        ax.scatter(VOLTAGES[codes], p_meas, s=3, color=COLORS[name], alpha=0.35,
                   linewidths=0, rasterized=True)
        ax.plot(VOLTAGES, p_model, color=COLORS[name], linewidth=1.2, label=LABELS[name])
        active = np.flatnonzero((p_model > 1e-3) & (p_model < 1 - 1e-3))
        lo.append(VOLTAGES[active[0]])
        hi.append(VOLTAGES[active[-1]])
    ax.set_xlim(min(lo) - 0.05, max(hi) + 0.05)
    ax.set_ylim(-0.02, 1.02)
    ax.set_xlabel("Pulse voltage $V$ (V)")
    ax.set_ylabel("Fraction of 1s")
    ax.legend(loc="upper left", title=f"Lines: $P_{{switch}}(V)$\nDots: measured, $L = {length}$",
              title_fontsize=7, alignment="left")
    save(fig, "encoding_transfer", tag)
    plt.close(fig)


def plot_encoding_error(plt, rows, tag):
    # The full-period L = 65535 point is exact up to LUT quantization (~1e-5),
    # which would squash the 1/sqrt(L) trend, so it's left to the tables.
    rows = [row for row in rows if is_power_of_two(row["L"])]
    fig, ax = plt.subplots(figsize=(3.5, 2.3))
    lengths = sorted({row["L"] for row in rows})
    for name in NAMES:
        mine = [row for row in rows if row["sng"] == name]
        ax.plot([r["L"] for r in mine], [r["rmse"] for r in mine], color=COLORS[name],
                marker=MARKERS[name], markersize=4, linewidth=1.2, label=LABELS[name])
    ideal = [np.mean([r["rmse_ideal"] for r in rows if r["L"] == length]) for length in lengths]
    ax.plot(lengths, ideal, color=INK_MUTED, linestyle="--", linewidth=1,
            label="Ideal random, $\\propto 1/\\sqrt{L}$")
    ax.set_yscale("log")
    log2_ticks(ax, lengths)
    ax.set_xlabel("Bitstream length $L$")
    ax.set_ylabel("RMS encoding error")
    ax.legend(loc="lower left")
    save(fig, "encoding_error", tag)
    plt.close(fig)


def plot_arithmetic_error(plt, rows, tag):
    rows = [row for row in rows if is_power_of_two(row["L"])]
    fig, ax = plt.subplots(figsize=(3.5, 2.3))
    lengths = sorted({row["L"] for row in rows})
    for op in ("mul", "add"):
        mine = [row for row in rows if row["op"] == op]
        ax.plot([r["L"] for r in mine], [r["rmse"] for r in mine], color=OP_COLORS[op],
                marker=OP_MARKERS[op], markersize=4, linewidth=1.2, label=OP_LABELS[op])
        ax.plot([r["L"] for r in mine], [r["rmse_ideal"] for r in mine], color=OP_COLORS[op],
                linestyle="--", linewidth=0.9)
    ax.plot([], [], color=INK_MUTED, linestyle="--", linewidth=0.9, label="Ideal random bitstream")
    ax.set_yscale("log")
    log2_ticks(ax, lengths)
    ax.set_xlabel("Bitstream length $L$")
    ax.set_ylabel("RMS arithmetic error")
    ax.legend(loc="lower left")
    save(fig, "arithmetic_error", tag)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--emulated", action="store_true",
                        help="use the emulated sweeps instead of the board's")
    parser.add_argument("--transfer-length", type=int, default=256,
                        help="L for the measured-vs-model transfer plot (default 256)")
    parser.add_argument("--no-plots", action="store_true", help="metrics only, no matplotlib")
    args = parser.parse_args()

    tag = "emulated" if args.emulated else "board"
    luts = load_luts()
    plt = None if args.no_plots else setup_matplotlib()
    found = False

    path = RESULTS / f"encoding_{tag}.csv"
    if path.exists():
        found = True
        runs = read_runs(path)
        rows = encoding_metrics(runs, luts)
        write_csv(rows, RESULTS / f"encoding_metrics_{tag}.csv")
        print_table(rows, "sng", f"Encoding error, codes with {ACTIVE[0]} <= P_switch <= {ACTIVE[1]}")
        quant = max(np.max(np.abs(luts[n] / FULL_SCALE - model_probability(n))) for n in NAMES)
        print(f"LUT quantization error: max {quant:.2e} (bound 0.5/65535 = {0.5 / FULL_SCALE:.2e})")
        if plt:
            if args.transfer_length in runs["L"]:
                plot_transfer(plt, runs, args.transfer_length, tag)
            else:
                print(f"No runs at L={args.transfer_length}; skipping the transfer plot")
            plot_encoding_error(plt, rows, tag)

    path = RESULTS / f"arithmetic_{tag}.csv"
    if path.exists():
        found = True
        rows = arithmetic_metrics(read_runs(path), luts)
        write_csv(rows, RESULTS / f"arithmetic_metrics_{tag}.csv")
        print_table(rows, "op", "Arithmetic error vs. exact p_a*p_b and (p_a+p_b)/2")
        if plt:
            plot_arithmetic_error(plt, rows, tag)

    if not found:
        raise SystemExit(f"No results/*_{tag}.csv yet. Run experiment/sweep.py first.")


if __name__ == "__main__":
    main()
