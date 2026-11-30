"""
Hypothesis experiment (SeQUeNCe 1.3.1).

Hypothesis: using routing focused on fidelity and decoherence rather than
shortest-path-first (SPF) routing on fiber distance, we will be able to reduce
the number of entangled pairs needed to achieve the required fidelity. As such,
the route will be faster at forming and maintaining connections.

Strategies compared on the same topology, hardware, requests and seeds:
  - shortest   : SeQUeNCe's default static routing (Dijkstra on fiber length)
  - bottleneck : the candidate path whose longest link is shortest
  - quantum    : our routing (best candidate by predicted fidelity, then memory wait)

Runs every source/destination pair where the strategies do not all pick the same
path, writes experiment_results.csv, and prints quantum - baseline per measure.

Usage: python experiment.py
"""

import csv
import itertools
import math
import statistics as st
from multiprocessing import Pool

import networkx as nx
from scipy.stats import binomtest, t

from sequence.app.request_app import RequestApp
from sequence.constants import BELL_DIAGONAL_STATE_FORMALISM as BDS, SECOND, SINGLE_HERALDED
from sequence.entanglement_management.swapping import EntanglementSwappingA, EntanglementSwappingB
from sequence.entanglement_management.purification import PurificationProtocol
from sequence.entanglement_management.generation import (
    EntanglementGenerationA, EntanglementGenerationB)
from sequence.topology.router_net_topo import RouterNetTopo
from sequence.utils import metrics

# ---------------------------------------------------------------------------
# 1. Experiment settings
# ---------------------------------------------------------------------------
STRATEGIES = ("shortest", "bottleneck")
COHERENCE_S = (1.3, 0.6)      # memory coherence times tested
TARGET_F = 0.7                # required fidelity of every request
SEEDS = 10                    # paired seeds per pair and strategy
STOP_S = 2.0                  # simulated seconds per run
MEASURES = {  # measure: True if higher is better
    "rate_per_s": True,                  # forming and maintaining: pairs delivered per second
    "bell_pairs_per_delivered": False,   # entangled pairs consumed per delivered pair
    "time_to_first_pair_s": False,       # forming: time to the first delivered pair
    "avg_fidelity": True,
}

# ---------------------------------------------------------------------------
# 2. Topology and hardware: the Dijkstra example graph, weights read as km
# ---------------------------------------------------------------------------
EDGES = [  # (node_a, node_b, km) = Dijkstra example weights x 5
    (0, 1, 20), (0, 7, 40), (1, 2, 40), (1, 7, 55), (2, 3, 35), (2, 8, 10),
    (2, 5, 20), (3, 4, 45), (3, 5, 70), (4, 5, 50), (5, 6, 10), (6, 7, 5),
    (6, 8, 30), (7, 8, 35),
]
NODES = [f"r{i}" for i in range(9)]
GRAPH = nx.Graph()
GRAPH.add_weighted_edges_from((f"r{a}", f"r{b}", km) for a, b, km in EDGES)
SPEED_KM_PER_S = 2e5          # light in fiber
PROCESSING_DELAY_S = 0.1e-3   # ASSUMED

# Hardware (SeQUeNCe-paper style values)
MEMO_SIZE = 20
RAW_FIDELITY = 0.95
MEMORY_EFFICIENCY = 0.75
MEMORY_FREQUENCY = 20000      # Hz (SeQUeNCe paper default)
SWAP_SUCCESS = 0.64

# bell_diagonal formalism needs single-heralded generation and BDS swapping/purification
EntanglementGenerationA.set_global_type(SINGLE_HERALDED)
EntanglementGenerationB.set_global_type(SINGLE_HERALDED)
EntanglementSwappingA.set_formalism(BDS)
EntanglementSwappingB.set_formalism(BDS)
PurificationProtocol.set_formalism(BDS)


def classical_delay_ps(km):
    return int((km / SPEED_KM_PER_S + PROCESSING_DELAY_S) * SECOND)


def build_config(coherence_s, seed):
    template = {
        "MemoryArray": {
            "fidelity": RAW_FIDELITY,
            "efficiency": MEMORY_EFFICIENCY,
            "frequency": MEMORY_FREQUENCY,
            "coherence_time": coherence_s,
        },
        "EntanglementSwapping": {
            "swapping_success_prob": SWAP_SUCCESS,
            # BDS swapping takes no "swapping_degradation"; its noise comes from gate fidelity
        },
        "routing": "routing_static",
    }
    detector = {"efficiency": 0.8, "dark_count": 0, "time_resolution": 150, "count_rate": 5e7}
    bsm_template = {
        "encoding_type": "single_heralded",          # required by bell_diagonal formalism
        "SingleHeraldedBSM": {"detectors": [detector, detector]},
    }
    nodes = [{"name": n, "type": "QuantumRouter", "seed": seed + i,
              "memo_size": MEMO_SIZE, "template": "router"} for i, n in enumerate(NODES)]
    qconns = [{"node1": f"r{a}", "node2": f"r{b}", "attenuation": 0.0002,
               "distance": km * 1000, "type": "meet_in_the_middle",
               "template": "bsm", "seed": seed} for a, b, km in EDGES]

    # Classical channels between every pair: delay from shortest fiber distance.
    dist = dict(nx.all_pairs_dijkstra_path_length(GRAPH))
    cconns = [{"node1": u, "node2": v, "delay": classical_delay_ps(dist[u][v])}
              for i, u in enumerate(NODES) for v in NODES[i + 1:]]

    return {
        "templates": {"router": template, "bsm": bsm_template},
        "nodes": nodes,
        "qconnections": qconns,
        "cconnections": cconns,
        "formalism": "bell_diagonal",      # enables gradual decoherence in memory
        "stop_time": int(STOP_S * SECOND),
        "is_parallel": False,
    }


# ---------------------------------------------------------------------------
# 3. Path selection
# ---------------------------------------------------------------------------
def link_generation_time_s(km):
    """Expected time to herald one pair on a link (simplified Barrett-Kok).
    Meet in the middle: each photon travels km/2. ASSUMED model, calibrate later."""
    eta_half = 10 ** (-0.2 * (km / 2) / 10)
    p = (MEMORY_EFFICIENCY * eta_half) ** 2 / 2   # two-round BK, both photons arrive
    period = max(1 / MEMORY_FREQUENCY, 2 * (km / 2) / SPEED_KM_PER_S)
    return period / p


def predict_path(path, coherence_s):
    """Prledict delivered fidelity and memory wait for one path.
    wait  = slowest link (the others sit in memory waiting for it)
            + classical delay for the swap results along the path
    F     = product of link fidelities, then decay toward 0.25 (random state)
            during the wait. ASSUMED model: caibrate against SeQUeNCe output."""
    links = [GRAPH[u][v]["weight"] for u, v in zip(path, path[1:])]
    wait = max(link_generation_time_s(d) for d in links) \
        + sum(d / SPEED_KM_PER_S + PROCESSING_DELAY_S for d in links)
    f0 = RAW_FIDELITY ** len(links)
    fidelity = 0.25 + (f0 - 0.25) * math.exp(-wait / coherence_s)
    return fidelity, wait


def candidate_paths(src, dst, k=4):
    """The k shortest paths by fiber length (Yen's algorithm)."""
    return [p for _, p in zip(range(k), nx.shortest_simple_paths(GRAPH, src, dst, weight="weight"))]


def choose_bottleneck_path(src, dst):
    """Baseline: of the same candidates, the path whose longest link is shortest.
    Ties go to the shorter path. Tests whether modelling fidelity and decoherence
    adds anything beyond avoiding slow links."""
    return min(candidate_paths(src, dst), key=lambda p: max(GRAPH[u][v]["weight"] for u, v in zip(p, p[1:])))


def choose_quantum_path(src, dst, coherence_s):
    """The five-step decision: candidates, predict F, predict wait, filter, choose."""
    scored = [(p, *predict_path(p, coherence_s)) for p in candidate_paths(src, dst)]
    feasible = [x for x in scored if x[1] >= TARGET_F]
    pool = feasible or scored                       # if none feasible, take the best anyway
    best = max(pool, key=lambda x: (round(x[1], 4), -x[2]))
    return best[0]


def install_path(routers, path):
    """Point every node on `path` toward the destination along that path.
    One request runs at a time, so this per-request route is consistent."""
    dst = path[-1]
    for here, nxt in zip(path, path[1:]):
        routers[here].network_manager.get_routing_protocol().update_forwarding_rule(dst, nxt)


# ---------------------------------------------------------------------------
# 4. One run
# ---------------------------------------------------------------------------
class RecordingApp(RequestApp):
    def __init__(self, node):
        super().__init__(node)
        self.fidelities = []
        self.path = []
        self.approved = None

    def get_reservation_result(self, reservation, result):
        super().get_reservation_result(reservation, result)
        self.approved = result
        self.path = list(reservation.path)

    def get_memory(self, info):
        fidelity = info.fidelity          # read before release resets the memory
        before = self.memory_counter
        super().get_memory(info)
        if self.memory_counter > before:
            self.fidelities.append(fidelity)


def run(job):
    strategy, src, dst, coherence_s, seed = job
    # SeQUeNCe built-in metrics: time to first delivered pair, Bell pairs generated per delivered pair
    metrics.enable([metrics.TIME_TO_SERVE_METRIC, metrics.BELL_PAIR_UTILIZATION_METRIC])
    metrics.configure()                 # fresh storage for this run
    topo = RouterNetTopo(build_config(coherence_s, seed))
    routers = {r.name: r for r in topo.get_nodes_by_type(RouterNetTopo.QUANTUM_ROUTER)}
    if strategy == "quantum":
        install_path(routers, choose_quantum_path(src, dst, coherence_s))
    elif strategy == "bottleneck":
        install_path(routers, choose_bottleneck_path(src, dst))

    apps = {name: RecordingApp(node) for name, node in routers.items()}

    tl = topo.get_timeline()
    tl.init()
    start, end = int(0.1 * SECOND), int((STOP_S - 0.1) * SECOND)
    apps[src].start(dst, start, end, memo_size=5, fidelity=TARGET_F)
    tl.run()

    a = apps[src]
    served = (end - start) / SECOND
    m = metrics.collect_trial_metrics(src)   # NaN when nothing was delivered
    return {
        "strategy": strategy, "seed": seed, "approved": a.approved,
        "path": " > ".join(a.path), "pairs": len(a.fidelities),
        "rate_per_s": len(a.fidelities) / served,
        "avg_fidelity": sum(a.fidelities) / len(a.fidelities) if a.fidelities else 0.0,
        "time_to_first_pair_s": m["time_to_serve"],
        "bell_pairs_per_delivered": m["bell_pair_utilization"],
        "src": src, "dst": dst, "coherence_s": coherence_s,
    }


# ---------------------------------------------------------------------------
# 5. Analysis
# ---------------------------------------------------------------------------
def differing_pairs(coherence_s):
    """Source/destination pairs where at least one strategy leaves the shortest path."""
    pairs = []
    for src, dst in itertools.combinations(NODES, 2):
        shortest = nx.dijkstra_path(GRAPH, src, dst)
        if (choose_quantum_path(src, dst, coherence_s) != shortest
                or choose_bottleneck_path(src, dst) != shortest):
            pairs.append((src, dst))
    return pairs


def pair_means(rows, measure):
    """Mean of a measure over seeds for each pair. Only rate exists for runs that delivered nothing."""
    values = {}
    for x in rows:
        if measure == "rate_per_s" or x["pairs"] > 0:
            values.setdefault((x["src"], x["dst"]), []).append(x[measure])
    return {pair: st.mean(v) for pair, v in values.items()}


def compare(q, b, higher_is_better):
    """Paired difference q - b over the pairs both have: n, mean, 95% CI half-width, wins, sign-test p."""
    d = [q[pair] - b[pair] for pair in q if pair in b]
    wins = sum(1 for x in d if (x > 0 if higher_is_better else x < 0))
    decided = sum(1 for x in d if x != 0)
    p_sign = binomtest(wins, decided).pvalue if decided else float("nan")
    n = len(d)
    if n < 2:
        return n, float("nan"), float("nan"), wins, p_sign
    return n, st.mean(d), t.ppf(0.975, n - 1) * st.stdev(d) / n ** 0.5, wins, p_sign


if __name__ == "__main__":
    pairs = {c: differing_pairs(c) for c in COHERENCE_S}
    jobs = [(s, src, dst, c, seed) for c in COHERENCE_S for src, dst in pairs[c]
            for s in STRATEGIES for seed in range(SEEDS)]
    print(f"{len(jobs)} runs")
    with Pool() as pool:
        results = pool.map(run, jobs)

    with open("experiment_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        w.writeheader()
        w.writerows(results)

    for c in COHERENCE_S:
        rows = {s: [x for x in results if x["coherence_s"] == c and x["strategy"] == s] for s in STRATEGIES}
        used = {s: {(x["src"], x["dst"]): x["path"] for x in rows[s]} for s in STRATEGIES}
        print(f"\ncoherence {c} s: strategies differ on {len(pairs[c])} of 36 pairs, {SEEDS} seeds each")
        for baseline in ("shortest", "bottleneck"):
            differ = {pair for pair in used["quantum"] if used["quantum"][pair] != used[baseline][pair]}
            print(f"  quantum vs {baseline}: different path on {len(differ)} pairs")
            for measure, higher in MEASURES.items():
                q = {pair: v for pair, v in pair_means(rows["quantum"], measure).items() if pair in differ}
                n, mean, ci, wins, p_sign = compare(q, pair_means(rows[baseline], measure), higher)
                print(f"    {measure:25} quantum - {baseline:10} {mean:+10.4f} +/- {ci:8.4f}  "
                      f"quantum better in {wins}/{n} pairs, sign test p={p_sign:.3f}")
