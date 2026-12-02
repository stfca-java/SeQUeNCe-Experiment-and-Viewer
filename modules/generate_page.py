"""A small window for making a topology json, from an edges .txt file or by adding nodes and edges."""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from sequence.topology.router_net_topo import RouterNetTopo

from env.draw_topo import build_graph
from .canvas import TopologyCanvas
from .topology_generator import build_topology_from_edges, generate_topology_file, generate_topology_from_edges


class GeneratePage(tk.Toplevel):
    def __init__(self, parent, directory: Path, on_generated):
        super().__init__(parent)
        self.directory = directory          # where the json is saved (./topologies)
        self.on_generated = on_generated    # called with the new json path
        self.title("Generate topology")

        self.nodes = []                     # router names, in the order added
        self.edges = []                     # (router1, router2, km)
        self.warned_unlinked = False        # warn once about nodes with no edges

        page = ttk.Frame(self, padding=20)
        page.grid(row=0, column=0, sticky="n")

        # ---- from a text file (unchanged) ----
        ttk.Label(
            page, justify="left",
            text="Choose a text file with one link per line:\n"
                 "router1,router2,km\n\n"
                 "Lines starting with # are skipped.",
        ).grid(sticky="w", pady=(0, 12))
        ttk.Button(page, text="Generate topology", command=self.generate).grid(sticky="w")

        ttk.Separator(page).grid(sticky="ew", pady=14)
        ttk.Label(page, text="Or build one here:").grid(sticky="w", pady=(0, 8))

        # ---- add node ----
        node_row = ttk.Frame(page)
        node_row.grid(sticky="w")
        ttk.Label(node_row, text="Node:").grid(row=0, column=0)
        self.node_name = tk.StringVar(self, value="node0")
        ttk.Entry(node_row, textvariable=self.node_name, width=14).grid(row=0, column=1, padx=6)
        ttk.Button(node_row, text="Add node", command=self.add_node).grid(row=0, column=2)
        self.node_list = tk.StringVar(self, value="Nodes: none yet")
        ttk.Label(page, textvariable=self.node_list, wraplength=380).grid(sticky="w", pady=(4, 10))

        # ---- add edge ----
        edge_row = ttk.Frame(page)
        edge_row.grid(sticky="w")
        ttk.Label(edge_row, text="Edge:").grid(row=0, column=0)
        self.first_router = ttk.Combobox(edge_row, width=10, state="readonly")
        self.first_router.grid(row=0, column=1, padx=(6, 0))
        self.second_router = ttk.Combobox(edge_row, width=10, state="readonly")
        self.second_router.grid(row=0, column=2, padx=6)
        ttk.Label(edge_row, text="km").grid(row=0, column=3)
        self.distance_km = tk.StringVar(self)
        ttk.Entry(edge_row, textvariable=self.distance_km, width=6).grid(row=0, column=4, padx=6)
        ttk.Button(edge_row, text="Add edge", command=self.add_edge).grid(row=0, column=5)

        self.edge_table = ttk.Treeview(page, columns=("router1", "router2", "km"),
                                       show="headings", height=6)
        for column, heading in (("router1", "Router 1"), ("router2", "Router 2"), ("km", "km")):
            self.edge_table.heading(column, text=heading)
            self.edge_table.column(column, width=110)
        self.edge_table.grid(sticky="ew", pady=(8, 4))
        ttk.Button(page, text="Remove selected", command=self.remove_edge).grid(sticky="w")

        # ---- save ----
        save_row = ttk.Frame(page)
        save_row.grid(sticky="w", pady=(14, 0))
        ttk.Label(save_row, text="Name:").grid(row=0, column=0)
        self.topology_name = tk.StringVar(self, value="my_topology")
        ttk.Entry(save_row, textvariable=self.topology_name, width=20).grid(row=0, column=1, padx=6)
        ttk.Button(save_row, text="Save topology", command=self.save).grid(row=0, column=2)

        self.message = tk.StringVar(self)
        ttk.Label(page, textvariable=self.message, wraplength=380).grid(sticky="w", pady=(10, 0))

        # ---- preview, drawn with the viewer's canvas ----
        preview = ttk.Frame(self, padding=(0, 20, 20, 20))
        preview.grid(row=0, column=1, sticky="nsew")
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        preview.columnconfigure(0, weight=1, minsize=420)   # keep the window the same size
        preview.rowconfigure(1, weight=1, minsize=420)      # with or without a drawing
        ttk.Label(preview, text="Preview").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.show_bsm = tk.BooleanVar(self, value=False)
        try:
            self.preview = TopologyCanvas(preview, show_bsm=self.show_bsm)   # newer canvas
        except TypeError:
            self.preview = TopologyCanvas(preview)                           # older canvas
        self.preview.configure(width=420, height=420)
        self.preview_hint = ttk.Label(preview, text="Add an edge to see the preview.")
        self.preview_hint.grid(row=1, column=0, sticky="nw")

    # ---- from a text file ----
    def generate(self) -> None:
        filename = filedialog.askopenfilename(
            parent=self, title="Choose an edges text file",
            initialdir=self.directory, filetypes=[("Text files", "*.txt")],
        )
        if not filename:
            return
        edges_path = Path(filename)
        output_path = self.directory / f"{edges_path.stem}.json"
        try:
            generate_topology_file(edges_path, output_path)
        except Exception as error:
            self.message.set(f"Couldn’t generate from {edges_path.name}: {error}")
            return
        self.destroy()
        self.on_generated(output_path)

    # ---- build one here ----
    def add_node(self) -> None:
        name = self.node_name.get().strip()
        if name == "" or "," in name:
            self.message.set("Enter a node name without commas.")
            return
        if name in self.nodes:
            self.message.set(f"{name} already exists.")
            return
        self.nodes.append(name)
        self.message.set("")
        self.node_list.set("Nodes: " + ", ".join(self.nodes))
        self.first_router["values"] = self.nodes
        self.second_router["values"] = self.nodes
        self.node_name.set(self.next_node_name())   # ready for the next one

    def next_node_name(self) -> str:
        number = 0
        while f"node{number}" in self.nodes:
            number += 1
        return f"node{number}"

    def add_edge(self) -> None:
        first = self.first_router.get()
        second = self.second_router.get()
        if first == "" or second == "":
            self.message.set("Choose two nodes for the edge.")
            return
        if first == second:
            self.message.set("An edge needs two different nodes.")
            return
        try:
            km = float(self.distance_km.get())
        except ValueError:
            self.message.set("Enter the distance in km as a number.")
            return
        if km <= 0:
            self.message.set("The distance must be more than 0 km.")
            return
        for router1, router2, _ in self.edges:
            if {router1, router2} == {first, second}:
                self.message.set(f"{first} and {second} are already linked.")
                return
        if km.is_integer():
            km = int(km)    # write 4000, not 4000.0
        self.edges.append((first, second, km))
        self.edge_table.insert("", "end", values=(first, second, km))
        self.message.set("")
        self.distance_km.set("")
        self.refresh_preview()

    def remove_edge(self) -> None:
        for row in self.edge_table.selection():
            first, second, _ = self.edge_table.item(row, "values")
            self.edges = [edge for edge in self.edges if (edge[0], edge[1]) != (first, second)]
            self.edge_table.delete(row)
        self.refresh_preview()

    def refresh_preview(self) -> None:
        """Redraw the preview from the current edges, the same way the viewer draws a file."""
        if not self.edges:
            self.preview.grid_remove()
            self.preview_hint.grid()
            return
        self.preview_hint.grid_remove()
        self.preview.grid(row=1, column=0, sticky="nsew")
        self.update_idletasks()     # so the canvas knows its size before drawing
        try:
            topology = RouterNetTopo(build_topology_from_edges(self.edges))
            if hasattr(self.preview, "show_topology"):
                self.preview.show_topology(topology)                     # newer canvas
            else:
                self.preview.show_png(build_graph(topology).pipe())      # older canvas
        except Exception as error:
            self.message.set(f"Couldn’t draw the preview: {error}")

    def save(self) -> None:
        name = self.topology_name.get().strip()
        if name == "":
            self.message.set("Enter a name for the topology.")
            return
        if not self.edges:
            self.message.set("Add at least one edge first.")
            return
        linked = {router for edge in self.edges for router in edge[:2]}
        unlinked = [node for node in self.nodes if node not in linked]
        if unlinked and not self.warned_unlinked:
            self.warned_unlinked = True
            self.message.set(f"{', '.join(unlinked)} has no edges and will be left out. "
                             "Click Save topology again to save anyway.")
            return
        output_path = self.directory / f"{name}.json"
        try:
            generate_topology_from_edges(self.edges, output_path)
        except Exception as error:
            self.message.set(f"Couldn’t save {output_path.name}: {error}")
            return
        self.destroy()
        self.on_generated(output_path)