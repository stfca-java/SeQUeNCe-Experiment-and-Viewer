"""Network statistics: simple bar charts for the results files that Run test saves.

Each chart is one number per trial: Bell pairs delivered, pairs per second, time to
the first pair, average fidelity, link attempts that failed, and link pairs used per
delivered pair. They only need a trial's summary numbers, so they work for any run on
any topology, and Compare all runs puts every saved run side by side.

Open it from the Show stats button, or on its own:
    python -m modules.stats                    newest run in a window
    python -m modules.stats --save charts.png  newest run straight to a PNG
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from textwrap import fill
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk
from typing import Any

from matplotlib.figure import Figure
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator, PercentFormatter

from .appearance import DARK, LIGHT, Palette
from .results import RESULTS, list_runs, load_run

ALL = "All charts"
COMPARE = "Compare all runs"
EXPORT_SIZE = (14, 8.5)  # Inches at 100 dpi. The PNG always uses this size so it looks the same on any screen.
# With more bars than this the numbers crowd each other, so only the table has them.
MOST_VALUE_LABELS = {"one chart": 16, "every chart": 8}

# Categorical colours from the reference data palette (fixed order, light and dark steps).
SERIES_LIGHT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
SERIES_DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]


def trial_colours(labels: list[str], dark: bool) -> dict[str, str]:
    """Give each trial label a colour that stays the same across charts and runs."""
    series = SERIES_DARK if dark else SERIES_LIGHT
    colours: dict[str, str] = {}
    for label in labels:
        if label not in colours:
            colours[label] = series[len(colours) % len(series)]
    return colours


# Each measure reads one number from a trial in a results file, or None when the trial
# doesn't have it. Older or simpler results files may leave fields out, so each one
# falls back to what it can work out from the rest.

def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _delivered(trial: dict[str, Any]) -> float | None:
    if "delivered" in trial:
        return _number(trial["delivered"])
    events = trial.get("events")
    if not isinstance(events, list):
        return None
    return float(sum(1 for e in events if e.get("type") == "DELIVERY" and e.get("node") == trial.get("source")))


def _per_second(trial: dict[str, Any]) -> float | None:
    rate = _number(trial.get("per_second"))
    if rate is not None:
        return rate
    delivered, start, end = _delivered(trial), _number(trial.get("start_s")), _number(trial.get("end_s"))
    if delivered is None or start is None or end is None or end <= start:
        return None
    return delivered / (end - start)


def _first_pair(trial: dict[str, Any]) -> float | None:
    return _number(trial.get("first_delivery_s"))


def _fidelity(trial: dict[str, Any]) -> float | None:
    return _number(trial.get("mean_fidelity"))


def _link_counts(trial: dict[str, Any]) -> tuple[float, float] | None:
    """Link attempts tried and link pairs made, summed over every link."""
    links = trial.get("link_attempts")
    if not isinstance(links, dict) or not links:
        return None
    tried = sum(_number(v.get("attempts")) or 0 for v in links.values())
    made = sum(_number(v.get("successes")) or 0 for v in links.values())
    return tried, made


def _failed_share(trial: dict[str, Any]) -> float | None:
    rate = _number(trial.get("attempt_fail_rate"))
    if rate is None:
        counts = _link_counts(trial)
        if not counts or not counts[0]:
            return None
        rate = (counts[0] - counts[1]) / counts[0]
    return 100 * rate


def _link_pairs_used(trial: dict[str, Any]) -> float | None:
    counts, delivered = _link_counts(trial), _delivered(trial)
    if not counts or not delivered:
        return None
    return counts[1] / delivered


def _short(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 10 else f"{value:.2g}"


def _seconds(value: float) -> str:
    return f"{_short(value)} s" if value >= 1 else f"{_short(value * 1000)} ms"


@dataclass(frozen=True)
class Measure:
    name: str  # Chart title and its entry in Show.
    column: str  # Table heading.
    axis: str
    higher_is_better: bool
    read: Callable[[dict[str, Any]], float | None]
    text: Callable[[float], str]


MEASURES = (
    Measure("Bell pairs delivered", "Bell pairs", "Bell pairs", True, _delivered, lambda v: f"{v:,.0f}"),
    Measure("Pairs per second", "Pairs per second", "Bell pairs per second", True, _per_second, _short),
    Measure("Time to first pair", "First pair", "Seconds", False, _first_pair, _seconds),
    Measure("Average fidelity", "Fidelity", "Fidelity (1 = perfect)", True, _fidelity, lambda v: f"{v:.3f}"),
    Measure("Link attempts that failed", "Attempts failed", "Share of attempts", False, _failed_share,
            lambda v: f"{v:.0f}%"),
    Measure("Link pairs per delivered pair", "Link pairs per pair", "Link pairs used", False, _link_pairs_used,
            _short),
)
CHARTS = (ALL, *(measure.name for measure in MEASURES))


def _read(measure: Measure, trial: dict[str, Any]) -> float | None:
    try:
        return measure.read(trial)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None  # A field in an unexpected shape. Show it as missing rather than fail the whole chart.


def summarize(run: dict[str, Any]) -> dict[str, Any]:
    """The few numbers the charts and table need from one results file. Events are left behind."""
    trials = []
    for number, trial in enumerate(run.get("trials") or [], start=1):
        if not isinstance(trial, dict):
            continue
        path = trial.get("path")
        trials.append({
            "label": str(trial.get("label") or f"Trial {number}"),
            "path": [str(name) for name in path] if isinstance(path, list) else [],
            "km": _number(trial.get("path_km")),
            "target": _number(trial.get("target_fidelity")),
            "ends": tuple(None if trial.get(end) is None else str(trial[end]) for end in ("source", "destination")),
            "values": [_read(measure, trial) for measure in MEASURES],
        })
    created = str(run.get("created", ""))
    topology = Path(str(run.get("topology", "unknown topology"))).stem
    ends = {trial["ends"] for trial in trials}
    only = ends.pop() if len(ends) == 1 else (None,)
    pair = "" if None in only else " → ".join(only)
    return {
        "topology": topology,
        "created": created.replace("T", " ")[:16],
        "pair": pair,
        # Under each group of bars when runs are compared.
        "short": "\n".join(filter(None, (created[5:16].replace("T", " "), fill(topology, 14), fill(pair, 14)))),
        "trials": trials,
    }


def _style(ax, colors: Palette, measure: Measure) -> None:
    ax.set_facecolor(colors.canvas)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(colors.border)
    ax.tick_params(colors=colors.muted, labelsize=9, length=0)
    ax.tick_params(axis="x", colors=colors.text)
    ax.yaxis.label.set_color(colors.muted)
    ax.grid(True, axis="y", color=colors.border, linewidth=0.6)
    ax.set_axisbelow(True)
    # The title, with a small "higher is better" line under it, so the two never collide in a narrow window.
    ax.set_title(measure.name, loc="left", fontsize=11.5, fontweight="bold", color=colors.text, pad=22)
    ax.annotate("higher is better" if measure.higher_is_better else "lower is better", (0, 1),
                xycoords="axes fraction", xytext=(0, 8), textcoords="offset points", fontsize=9, color=colors.muted)
    ax.set_ylabel(measure.axis, fontsize=9)


def _draw_measure(ax, runs: list[dict[str, Any]], index: int, colors: Palette, colour: dict[str, str], *,
                  most_labels: int) -> None:
    """One bar per trial. One run: a bar per trial, named underneath. Several: a group of bars per run."""
    measure = MEASURES[index]
    _style(ax, colors, measure)
    single = len(runs) == 1
    widest = max((len(run["trials"]) for run in runs), default=1)
    width = 0.5 if single else 0.8 / max(widest, 1)
    xs, values, tints = [], [], []
    for group, run in enumerate(runs):
        count = len(run["trials"])
        for position, trial in enumerate(run["trials"]):
            xs.append(position if single else group + (position - (count - 1) / 2) * width)
            values.append(trial["values"][index])
            tints.append(colour[trial["label"]])
    heights = [value or 0 for value in values]
    bars = ax.bar(xs, heights, width=width if single else width * 0.92, color=tints, edgecolor=colors.canvas,
                  linewidth=2)
    if single:
        ax.set_xticks(range(len(xs)), [fill(trial["label"], 16) for trial in runs[0]["trials"]], fontsize=9)
    else:
        ax.set_xticks(range(len(runs)), [run["short"] for run in runs], fontsize=8)

    if len(bars) <= most_labels:
        for bar, value in zip(bars, values):
            # "none" when a trial has no value (no pair arrived, no route). A dash when bars are narrow.
            text = ("none" if single else "–") if value is None else measure.text(value)
            ax.annotate(text, (bar.get_x() + bar.get_width() / 2, bar.get_height()), xytext=(0, 3),
                        textcoords="offset points", ha="center", va="bottom", fontsize=9 if single else 8,
                        color=colors.muted if value is None else colors.text)

    top = max(heights, default=0)
    if measure.read is _failed_share:
        ax.set_ylim(0, 110)
        ax.set_yticks(range(0, 101, 25))
        ax.yaxis.set_major_formatter(PercentFormatter())
    elif measure.read is _fidelity:
        ax.set_ylim(0, 1.1)
        ax.set_yticks([0, 0.25, 0.5, 0.75, 1])
        targets = {trial["target"] for run in runs for trial in run["trials"] if trial["target"] is not None}
        if len(targets) == 1:
            target = targets.pop()
            ax.axhline(target, color=colors.muted, linestyle=(0, (6, 4)), linewidth=1.5, zorder=3)
            ax.annotate(f"target\n{target:g}", (1, target), xycoords=("axes fraction", "data"), xytext=(4, 0),
                        textcoords="offset points", ha="left", va="center", fontsize=8.5, color=colors.muted)
    else:
        ax.set_ylim(0, top * 1.2 if top else 1)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, integer=top >= 5))


def _start(fig: Figure, colors: Palette, header: str | None) -> None:
    fig.clear()
    fig.set_layout_engine("constrained")  # Re-fits everything when the window is resized.
    fig.set_facecolor(colors.canvas)
    if header:
        fig.suptitle(header, x=0.01, ha="left", fontsize=10, color=colors.muted)


def draw(fig: Figure, runs: list[dict[str, Any]], colors: Palette, *, chart: int = 0,
         header: str | None = None) -> None:
    """Every chart (chart 0) or only one, for one run or several summaries side by side, oldest first."""
    _start(fig, colors, header)
    labels = [trial["label"] for run in runs for trial in run["trials"]]
    colour = trial_colours(labels, colors == DARK)
    if chart:
        _draw_measure(fig.subplots(), runs, chart - 1, colors, colour, most_labels=MOST_VALUE_LABELS["one chart"])
    else:
        fig.get_layout_engine().set(h_pad=0.2, w_pad=0.2)
        # Every chart has the same bars in the same places, so only the bottom row names them.
        for index, ax in enumerate(fig.subplots(2, 3, sharex=True).flat):
            _draw_measure(ax, runs, index, colors, colour, most_labels=MOST_VALUE_LABELS["every chart"])
    if len(runs) > 1 and colour:
        # Bars in a group aren't named underneath, so one key says which colour is which trial.
        key = [Patch(color=tint, label=label) for label, tint in colour.items()]
        fig.legend(handles=key, loc="outside upper center", ncols=min(len(key), 6), frameon=False, fontsize=9,
                   labelcolor=colors.text, handlelength=1.2)


def header_for(drawn: dict[str, Any] | list[dict[str, Any]]) -> str:
    if isinstance(drawn, list):
        return f"All {len(drawn)} runs, oldest on the left"
    return "   |   ".join(filter(None, (drawn["topology"], drawn["pair"], drawn["created"])))


def save_png(drawn: dict[str, Any] | list[dict[str, Any]], target: Path, colors: Palette = LIGHT, *,
             chart: int = 0) -> None:
    """Save one run summary (a dict) or several (a list, oldest first) as a PNG with a one-line header."""
    figure = Figure(figsize=EXPORT_SIZE if not chart else (11, 6.5), dpi=100, layout="constrained")
    draw(figure, drawn if isinstance(drawn, list) else [drawn], colors, chart=chart, header=header_for(drawn))
    figure.savefig(target, dpi=150, facecolor=figure.get_facecolor())


def table_rows(summary: dict[str, Any]) -> list[tuple[str, ...]]:
    rows = []
    for trial in summary["trials"]:
        path = " → ".join(name.replace("node", "") for name in trial["path"])
        if path and trial["km"]:
            path += f" ({trial['km']:g} km)"
        values = ["none" if value is None else measure.text(value)
                  for measure, value in zip(MEASURES, trial["values"])]
        run = f"{summary['created'][5:]}  {summary['topology']}"
        rows.append((run, trial["label"], path or "none", *values))
    return rows


COLUMNS = ("Run", "Trial", "Path", *(measure.column for measure in MEASURES))
WIDTHS = {"Run": 210, "Trial": 160, "Path": 190}  # The rest fit their heading.


class StatsWindow(tk.Toplevel):
    def __init__(self, parent, colors: Palette, on_replay: Callable[[Path], None] | None = None,
                 extra: Path | None = None):
        super().__init__(parent)
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

        self.title("Network statistics")
        width, height = min(1280, self.winfo_screenwidth() - 40), min(960, self.winfo_screenheight() - 80)
        self.geometry(f"{width}x{height}")
        self.minsize(820, 620)
        self.colors = colors
        self.on_replay = on_replay
        self.configure(background=colors.workspace)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.runs: list[Path] = []
        self.extra = extra  # A results file from outside results/, opened from the command line.
        self.drawn: dict[str, Any] | list[dict[str, Any]] | None = None
        # Results files hold every simulator event, so each is read once and only its summary kept.
        self.summaries: dict[Path, tuple[float, dict[str, Any]]] = {}

        bar = ttk.Frame(self, padding=(14, 10))
        bar.grid(row=0, column=0, sticky="ew")
        bar.columnconfigure(1, weight=1)
        ttk.Label(bar, text="Run").grid(row=0, column=0, padx=(0, 8))
        self.choice = tk.StringVar(self)
        self.picker = ttk.Combobox(bar, textvariable=self.choice, state="readonly")
        self.picker.grid(row=0, column=1, sticky="ew")
        self.picker.bind("<<ComboboxSelected>>", lambda event: self.show())
        ttk.Button(bar, text="↻", width=2, style="Icon.TButton", command=self.rescan).grid(row=0, column=2, padx=4)
        # One chart at a time is easier to walk an audience through, and bigger on a small screen.
        ttk.Label(bar, text="Show").grid(row=0, column=3, padx=(12, 8))
        self.chart_choice = tk.StringVar(self, value=CHARTS[0])
        self.chart_box = ttk.Combobox(bar, textvariable=self.chart_choice, values=list(CHARTS), state="readonly",
                                      width=28)
        self.chart_box.grid(row=0, column=4)
        self.chart_box.bind("<<ComboboxSelected>>", lambda event: self.show())
        self.replay_button = ttk.Button(bar, text="Replay in viewer", command=self.replay)
        if on_replay is not None:
            self.replay_button.grid(row=0, column=5, padx=(8, 0))
        ttk.Button(bar, text="Save charts as PNG", style="Accent.TButton", command=self.save).grid(
            row=0, column=6, padx=(8, 0))

        self.table = ttk.Treeview(self, columns=COLUMNS, show="headings", height=2, selectmode="none")
        for name in COLUMNS:
            self.table.heading(name, text=name, anchor="w")
            self.table.column(name, anchor="w")
        self.table.grid(row=1, column=0, sticky="ew", padx=14)

        self.figure = Figure(figsize=(12, 7), dpi=100, layout="constrained")
        self.chart = FigureCanvasTkAgg(self.figure, master=self)
        self.chart.get_tk_widget().grid(row=2, column=0, sticky="nsew", padx=14, pady=(8, 12))
        self.rescan()

    def rescan(self) -> None:
        self.runs = list_runs()
        if self.extra is not None and self.extra.resolve() not in [path.resolve() for path in self.runs]:
            self.runs.insert(0, self.extra)
        names = [path.stem for path in self.runs]
        self.picker.configure(values=names + ([COMPARE] if len(names) > 1 else []))
        if self.choice.get() not in names and self.choice.get() != COMPARE:
            self.choice.set(names[0] if names else "")
        self.show()

    def selected(self) -> Path | None:
        for path in self.runs:
            if path.stem == self.choice.get():
                return path
        return None

    def summary(self, path: Path) -> dict[str, Any]:
        stamp = path.stat().st_mtime
        cached = self.summaries.get(path)
        if cached is None or cached[0] != stamp:
            cached = self.summaries[path] = (stamp, summarize(load_run(path)))
        return cached[1]

    def show(self) -> None:
        self.table.delete(*self.table.get_children())
        self.drawn = None
        if not self.runs:
            self.figure.clear()
            self.figure.text(0.5, 0.5, "No results yet. Run a test, then come back.", ha="center", va="center",
                             color=self.colors.muted)
            self.chart.draw_idle()
            return
        try:
            if self.choice.get() == COMPARE:
                summaries = []
                for path in reversed(self.runs):  # Oldest first, so the newest run is on the right.
                    try:
                        summaries.append(self.summary(path))
                    except (OSError, ValueError, KeyError, TypeError):
                        continue  # One unreadable file shouldn't hide every other run.
                for summary in summaries:
                    for row in table_rows(summary):
                        self.table.insert("", "end", values=row)
                self.columns(COLUMNS)  # Which run each row came from.
                runs, self.drawn = summaries, summaries
                self.replay_button.state(["disabled"])
            else:
                path = self.selected()
                if path is None:
                    return
                summary = self.summary(path)
                for row in table_rows(summary):
                    self.table.insert("", "end", values=row)
                self.columns(COLUMNS[1:])  # One run, already named in Run above.
                runs, self.drawn = [summary], summary
                self.replay_button.state(["!disabled"])
            self.table.configure(height=min(6, max(2, len(self.table.get_children()))))
            draw(self.figure, runs, self.colors, chart=self.chart_number())
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror("Couldn’t read the results", str(error), parent=self)
            return
        self.chart.draw_idle()

    def columns(self, names: tuple[str, ...]) -> None:
        # The table stretches its columns to fill the window, so start from the set widths each time
        # or adding the Run column pushes the last one out of sight.
        heading = font.nametofont("TkHeadingFont", root=self)
        for name in names:
            self.table.column(name, width=max(WIDTHS.get(name, 0), heading.measure(name) + 24))
        self.table.configure(displaycolumns=names)

    def chart_number(self) -> int:
        """0 for every chart, otherwise the chart picked in Show."""
        choice = self.chart_choice.get()
        return CHARTS.index(choice) if choice in CHARTS else 0

    def save(self) -> None:
        if self.drawn is None:
            return
        name = "compare all runs" if self.choice.get() == COMPARE else self.choice.get()
        chart = self.chart_number()
        if chart:
            name += f" {CHARTS[chart].lower()}"
        target = filedialog.asksaveasfilename(parent=self, initialdir=RESULTS, initialfile=f"{name} charts.png",
                                              defaultextension=".png", filetypes=[("PNG image", "*.png")])
        if target:
            save_png(self.drawn, Path(target), self.colors, chart=chart)

    def replay(self) -> None:
        path = self.selected()
        if path is not None and self.on_replay is not None:
            self.on_replay(path)


class StatsButton(ttk.Button):
    """Toolbar button that opens one statistics window."""

    def __init__(self, parent, get_colors: Callable[[], Palette], on_replay: Callable[[Path], None] | None = None):
        super().__init__(parent, text="Show stats", command=self.open)
        self.get_colors = get_colors
        self.on_replay = on_replay
        self.window: StatsWindow | None = None

    def open(self) -> None:
        if self.window is not None and self.window.winfo_exists():
            self.window.rescan()
            self.window.lift()
            self.window.focus_set()
            return
        self.window = StatsWindow(self.winfo_toplevel(), self.get_colors(), self.on_replay)

    def refresh(self) -> None:
        """Pick up a new results file if the window is open."""
        if self.window is not None and self.window.winfo_exists():
            self.window.choice.set("")
            self.window.rescan()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", type=Path, nargs="?", help="results JSON (default: newest in results/)")
    parser.add_argument("--save", type=Path, help="write the charts to this PNG instead of opening a window")
    args = parser.parse_args()
    path = args.results or next(iter(list_runs()), None)
    if args.save:
        if path is None:
            raise SystemExit("No results yet. Run a test first.")
        save_png(summarize(load_run(path)), args.save)
        print(f"Saved {args.save}")
        return
    from .appearance import style_widgets

    root = tk.Tk()
    root.withdraw()
    style_widgets(root, LIGHT)
    window = StatsWindow(root, LIGHT, extra=args.results)
    if path is not None:
        window.choice.set(path.stem)
        window.show()
    window.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
