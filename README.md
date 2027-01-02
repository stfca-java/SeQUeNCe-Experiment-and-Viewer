# SeQUeNCe topology viewer

A desktop app for viewing SeQUeNCe topology JSON files.

## Quick start

Requires Python 3.12, 3.13 or 3.14 with Tk (included in the python.org installers), plus [Graphviz](https://graphviz.org/download/) with its `bin` folder (where `dot` is) on PATH.

On Windows, double-click `start.cmd`. The first time, it makes a virtual environment in `.venv` in this folder and installs `requirements.txt` into it, which takes a few minutes. After that it opens straight away, and it installs again by itself when `requirements.txt` changes. Choose **Load file** to open a topology.

To set it up by hand instead, or on macOS or Linux:

```
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python app.py
```

On macOS or Linux use `python3 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt` and `.venv/bin/python app.py`.

The topology preview uses the experiment replay’s node layout, link distances in kilometres, and small square markers for Bell-state measurement (BSM) stations. **Show BSM nodes** expands those markers in either view.

## 9 node experiment

Double-click **9 node topology.json** in the sidebar, then click **Run test**. The console shows the route and the number of entangled pairs delivered in three trials:

1. Default hardware, 1 memory per router, 1 s window.
2. Test values (memory fidelity 0.99, swap degradation 0.99), same request.
3. Default hardware again, with 25 memories per router and a 10 s window so it can purify. Any pair under the 0.8 target is purified (two pairs in, one better pair out) until it reaches 0.8. This trial takes about 20 s.

Each run is saved to `results/` as one JSON file: the settings, the path Dijkstra picked, the Bell pairs delivered, how many link attempts, swaps and purifications failed, and SeQUeNCe's event log for every trial.

## Replay

After **Run test** finishes, the viewer replays the run slowly in place of the picture: REQUEST and APPROVE messages booking memory on the Dijkstra path, link attempts at each middle station (failed ones marked), Bell pairs on each link, swaps joining them, and pairs delivered end to end. Bell pairs are made link by link and swaps join them into one end to end pair, so no qubit travels the whole route. Click the picture to pause, or use **Replay**, **Show** and **Speed** above it.

A trial that purifies makes thousands of events, so its replay goes one fidelity level at a time: link pairs, each swap, then each purify round, with a row of fidelity boxes under the network: each swap knocks the fidelity down, and each purify round (2 pairs in, 1 better pair out) builds it back up until the box turns green at 0.8. A card then shows what the first usable pair cost.

## Stats

**Show stats** shows six simple bar charts, one bar per trial: Bell pairs delivered, pairs per second, time to the first pair, average fidelity, link attempts that failed, and link pairs used per delivered pair. They only need each trial's summary numbers, so they work for any run on any topology. **Show** picks one chart at a time, and **Compare all runs** puts every saved run side by side, oldest on the left. A table above the charts lists the same numbers. Save the charts as a PNG, or replay a run in the viewer. It also runs on its own: `python -m modules.stats`, or `python -m modules.stats --save charts.png`.

[SeQUeNCe license](env/LICENSE-SeQUeNCe)
