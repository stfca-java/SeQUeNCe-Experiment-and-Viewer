"""
Hypothesis experiment (SeQUeNCe 1.3.1)

Hypothesis: routing on fidelity and decoherence, instead of shortest path,
uses fewer entangled pairs to reach the required fidelity, so connections
form faster.

Compares shortest path vs our quantum routing on every router pair where
their paths differ. Run: python experiment.py
"""

import csv
import itertools
import math
import statistics as st
from multiprocessing import Pool

import networkx as nx
from scipy.stats import binomtest

from sequence.app.request_app import RequestApp
from sequence.constants import BELL_DIAGONAL_STATE_FORMALISM as BDS, SECOND, SINGLE_HERALDED
from sequence.entanglement_management.swapping import EntanglementSwappingA, EntanglementSwappingB
from sequence.entanglement_management.purification import PurificationProtocol
from sequence.entanglement_management.generation import (
    EntanglementGenerationA, EntanglementGenerationB)
from sequence.topology.router_net_topo import RouterNetTopo
from sequence.utils import metrics

# --- Settings ---
STRATEGIES = ("shortest", "quantum")
COHERENCE_S = 1.3     # how fast stored pairs decay (s)
TARGET_F = 0.7        # minimum fidelity to count as delivered
RUNS = 10             # trials per pair and strategy
STOP_S = 2.0          # simulated time per trial (s)
MEASURES = {          # True = higher is better
    "rate_per_s": True,
    "bell_pairs_per_delivered": False,
    "time_to_first_pair_s": False,
    "avg_fidelity": True,
}

# --- Network map ---
EDGES = [  # (node, node, km)
    (0, 1, 20), (0, 7, 40), (1, 2, 40), (1, 7, 55), (2, 3, 35), (2, 8, 10),
    (2, 5, 20), (3, 4, 45), (3, 5, 70), (4, 5, 50), (5, 6, 10), (6, 7, 5),
    (6, 8, 30), (7, 8, 35),
]
NODES = [f"r{i}" for i in range(9)]
GRAPH = nx.Graph()
GRAPH.add_weighted_edges_from((f"r{a}", f"r{b}", km) for a, b, km in EDGES)
SPEED_KM_PER_S = 2e5          # light in fiber
PROCESSING_DELAY_S = 0.1e-3   # assumed

# --- Hardware ---
MEMO_SIZE = 20
RAW_FIDELITY = 0.95
MEMORY_EFFICIENCY = 0.75
MEMORY_FREQUENCY = 20000
SWAP_SUCCESS = 0.64

# Protocol versions that work with gradual decay (bell_diagonal)
EntanglementGenerationA.set_global_type(SINGLE_HERALDED)
EntanglementGenerationB.set_global_type(SINGLE_HERALDED)
EntanglementSwappingA.set_formalism(BDS)
EntanglementSwappingB.set_formalism(BDS)
PurificationProtocol.set_formalism(BDS)


# --- SeQUeNCe config ---
def classical_delay_ps(km):
    return int((km / SPEED_KM_PER_S + PROCESSING_DELAY_S) * SECOND)


def build_config(seed):
    template = {
        "MemoryArray": {
            "fidelity": RAW_FIDELITY,
            "efficiency": MEMORY_EFFICIENCY,
            "frequency": MEMORY_FREQUENCY,
            "coherence_time": COHERENCE_S,
        },
        "EntanglementSwapping": {"swapping_success_prob": SWAP_SUCCESS},
        "routing": "routing_static",   # shortest path baseline
    }
    detector = {"efficiency": 0.8, "dark_count": 0, "time_resolution": 150, "count_rate": 5e7}
    bsm_template = {
        "encoding_type": "single_heralded",
        "SingleHeraldedBSM": {"detectors": [detector, detector]},
    }
    nodes = [{"name": n, "type": "QuantumRouter", "seed": seed + i,
              "memo_size": MEMO_SIZE, "template": "router"} for i, n in enumerate(NODES)]
    qconns = [{"node1": f"r{a}", "node2": f"r{b}", "attenuation": 0.0002,
               "distance": km * 1000, "type": "meet_in_the_middle",
               "template": "bsm", "seed": seed} for a, b, km in EDGES]

    # Classical channels between every router pair
    dist = dict(nx.all_pairs_dijkstra_path_length(GRAPH))
    cconns = [{"node1": u, "node2": v, "delay": classical_delay_ps(dist[u][v])}
              for i, u in enumerate(NODES) for v in NODES[i + 1:]]

    return {
        "templates": {"router": template, "bsm": bsm_template},
        "nodes": nodes,
        "qconnections": qconns,
        "cconnections": cconns,
        "formalism": "bell_diagonal",   # gradual decay
        "stop_time": int(STOP_S * SECOND),
        "is_parallel": False,
    }


# --- Path selection ---
def link_generation_time_s(km):
    """Predicted time to create one pair on a link (not calibrated)."""
    eta_half = 10 ** (-0.2 * (km / 2) / 10)
    p = (MEMORY_EFFICIENCY * eta_half) ** 2 / 2
    period = max(1 / MEMORY_FREQUENCY, 2 * (km / 2) / SPEED_KM_PER_S)
    return period / p


def predict_path(path):
    """Predicted fidelity and wait for a path."""
    links = [GRAPH[u][v]["weight"] for u, v in zip(path, path[1:])]
    wait = max(link_generation_time_s(d) for d in links) \
        + sum(d / SPEED_KM_PER_S + PROCESSING_DELAY_S for d in links)
    f0 = RAW_FIDELITY ** len(links)
    fidelity = 0.25 + (f0 - 0.25) * math.exp(-wait / COHERENCE_S)
    return fidelity, wait


def candidate_paths(src, dst, k=4):
    """The 4 shortest paths by distance."""
    return [p for _, p in zip(range(k), nx.shortest_simple_paths(GRAPH, src, dst, weight="weight"))]


def choose_quantum_path(src, dst):
    """Our routing: highest predicted fidelity, ties go to shortest wait."""
    scored = [(p, *predict_path(p)) for p in candidate_paths(src, dst)]
    feasible = [x for x in scored if x[1] >= TARGET_F]
    pool = feasible or scored
    best = max(pool, key=lambda x: (round(x[1], 4), -x[2]))
    return best[0]


def install_path(routers, path):
    """Make SeQUeNCe use our path."""
    dst = path[-1]
    for here, nxt in zip(path, path[1:]):
        routers[here].network_manager.get_routing_protocol().update_forwarding_rule(dst, nxt)


# --- Trial ---
class RecordingApp(RequestApp):
    """Records the path used and each delivered pair's fidelity."""
    def __init__(self, node):
        super().__init__(node)
        self.fidelities = []
        self.path = []

    def get_reservation_result(self, reservation, result):
        super().get_reservation_result(reservation, result)
        self.path = list(reservation.path)

    def get_memory(self, info):
        fidelity = info.fidelity   # read before SeQUeNCe resets it
        before = self.memory_counter
        super().get_memory(info)
        if self.memory_counter > before:
            self.fidelities.append(fidelity)


def trial(job):
    """One request: one strategy, one pair, one seed."""
    strategy, src, dst, seed = job
    metrics.enable([metrics.TIME_TO_SERVE_METRIC, metrics.BELL_PAIR_UTILIZATION_METRIC])
    metrics.configure()
    topo = RouterNetTopo(build_config(seed))
    routers = {r.name: r for r in topo.get_nodes_by_type(RouterNetTopo.QUANTUM_ROUTER)}
    if strategy == "quantum":
        install_path(routers, choose_quantum_path(src, dst))

    apps = {name: RecordingApp(node) for name, node in routers.items()}

    tl = topo.get_timeline()
    tl.init()
    start, end = int(0.1 * SECOND), int((STOP_S - 0.1) * SECOND)
    apps[src].start(dst, start, end, memo_size=5, fidelity=TARGET_F)
    tl.run()

    a = apps[src]
    m = metrics.collect_trial_metrics(src)
    return {
        "strategy": strategy, "src": src, "dst": dst, "seed": seed,
        "path": " > ".join(a.path), "pairs": len(a.fidelities),
        "rate_per_s": len(a.fidelities) / ((end - start) / SECOND),
        "time_to_first_pair_s": m["time_to_serve"],
        "bell_pairs_per_delivered": m["bell_pair_utilization"],
        "avg_fidelity": sum(a.fidelities) / len(a.fidelities) if a.fidelities else 0.0,
    }


# --- Analysis ---
def differing_pairs():
    """Router pairs where our path differs from shortest."""
    return [(src, dst) for src, dst in itertools.combinations(NODES, 2)
            if choose_quantum_path(src, dst) != nx.dijkstra_path(GRAPH, src, dst)]


def pair_means(rows, measure):
    """Average of a measure per router pair."""
    values = {}
    for x in rows:
        if measure == "rate_per_s" or x["pairs"] > 0:
            values.setdefault((x["src"], x["dst"]), []).append(x[measure])
    return {pair: st.mean(v) for pair, v in values.items()}


def wins(quantum, shortest, higher_is_better):
    """Pairs quantum won, pairs compared, sign test p-value."""
    d = [quantum[pair] - shortest[pair] for pair in quantum if pair in shortest]
    won = sum(1 for x in d if (x > 0 if higher_is_better else x < 0))
    decided = sum(1 for x in d if x != 0)
    return won, decided, binomtest(won, decided).pvalue


# --- Run the experiment ---
if __name__ == "__main__":
    pairs = differing_pairs()
    jobs = [(s, src, dst, seed) for src, dst in pairs for s in STRATEGIES for seed in range(RUNS)]
    print(f"{len(pairs)} of 36 pairs differ, {len(jobs)} trials")
    with Pool() as pool:
        results = pool.map(trial, jobs)

    with open("experiment_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        w.writeheader()
        w.writerows(results)

    rows = {s: [x for x in results if x["strategy"] == s] for s in STRATEGIES}
    for measure, higher in MEASURES.items():
        won, n, p = wins(pair_means(rows["quantum"], measure), pair_means(rows["shortest"], measure), higher)
        print(f"{measure:25} quantum better in {won}/{n} pairs, sign test p={p:.3f}")