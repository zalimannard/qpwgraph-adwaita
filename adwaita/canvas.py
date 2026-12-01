# SPDX-License-Identifier: GPL-2.0-or-later
import json
import math
from pathlib import Path

from gi.repository import Adw, Gdk, GLib, Gtk, Pango, PangoCairo

WIDTH = 222
HEADER = 43
ROW = 26
COLORS = {"audio": "#26a269", "midi": "#9141ac", "video": "#3584e4", "other": "#77767b"}


def paint(cr, color, alpha=1):
    rgba = Gdk.RGBA()
    rgba.parse(color)
    cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, alpha)


def rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    for cx, cy, angle in (
        (x + w - r, y + r, -90),
        (x + w - r, y + h - r, 0),
        (x + r, y + h - r, 90),
        (x + r, y + r, 180),
    ):
        cr.arc(cx, cy, r, math.radians(angle), math.radians(angle + 90))
    cr.close_path()


def label(cr, text, x, y, width, bold=False, right=False):
    layout = PangoCairo.create_layout(cr)
    desc = Pango.FontDescription.from_string(
        "Adwaita Sans Bold 10" if bold else "Adwaita Sans 10"
    )
    layout.set_font_description(desc)
    layout.set_width(int(width * Pango.SCALE))
    layout.set_ellipsize(Pango.EllipsizeMode.END)
    layout.set_single_paragraph_mode(True)
    layout.set_alignment(Pango.Alignment.RIGHT if right else Pango.Alignment.LEFT)
    layout.set_text(text, -1)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)


class Graph(Gtk.DrawingArea):
    def __init__(self, toggle, notify):
        super().__init__(hexpand=True, vexpand=True, focusable=True, has_tooltip=True)
        self.toggle = toggle
        self.notify = notify
        self.nodes = []
        self.edges = set()
        self.ports = {}
        self.coords = {}
        self.zoom = 1.0
        self.pan = (24, 24)
        self.selected = None
        self.drag = None
        self.pointer = None
        self.query = ""
        self.file = Path(GLib.get_user_state_dir()) / "qpwgraph-adwaita" / "layout.json"
        try:
            self.saved = json.loads(self.file.read_text())
            if not isinstance(self.saved, dict):
                self.saved = {}
        except (OSError, ValueError):
            self.saved = {}
        self.set_draw_func(self.draw_graph)
        gesture = Gtk.GestureDrag(button=1)
        gesture.connect("drag-begin", self.begin)
        gesture.connect("drag-update", self.move)
        gesture.connect("drag-end", self.end)
        self.add_controller(gesture)
        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self.scroll)
        self.add_controller(scroll)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.keypress)
        self.add_controller(keys)
        self.connect("query-tooltip", self.tooltip)
        Adw.StyleManager.get_default().connect(
            "notify::dark", lambda *_: self.queue_draw()
        )

    def update_graph(self, nodes, links):
        previous = {n["key"]: list(n["pos"]) for n in self.nodes}
        self.nodes = sorted(nodes, key=lambda n: (n["name"].casefold(), n["key"]))
        self.ports = {}
        for node in self.nodes:
            node["ports"].sort(key=lambda p: (p["out"], p["name"].casefold(), p["key"]))
            for p in node["ports"]:
                self.ports[p["key"]] = p
        self.edges = set(map(tuple, links))
        self.layout(previous=previous)
        if self.drag and self.drag[0] == "node":
            key = self.drag[1]["key"]
            current = next((node for node in self.nodes if node["key"] == key), None)
            self.drag = ("node", current, self.drag[2]) if current else None
        if self.selected not in self.ports:
            self.selected = None
        self.queue_draw()

    def layout(self, reset=False, previous=None):
        # Layer connected nodes by signal flow. Bound cycles (feedback is valid).
        owner = {p["key"]: n["key"] for n in self.nodes for p in n["ports"]}
        incoming = {n["key"]: set() for n in self.nodes}
        outgoing = {n["key"]: set() for n in self.nodes}
        for a, b in self.edges:
            src, dst = owner.get(a), owner.get(b)
            if src and dst and src != dst:
                outgoing[src].add(dst)
                incoming[dst].add(src)
        layers = {}
        frontier = sorted(k for k in incoming if outgoing[k] and not incoming[k])
        depth = 0
        while frontier:
            layers.update((k, depth) for k in frontier)
            frontier = sorted(
                {
                    child
                    for k in frontier
                    for child in outgoing[k]
                    if child not in layers
                }
            )
            depth += 1
        bottoms = {}
        for n in self.nodes:
            ports = n["ports"]
            sends = any(p["out"] for p in ports)
            receives = any(not p["out"] for p in ports)
            col = layers.get(n["key"], 1 if sends and receives else (0 if sends else 2))
            bottoms.setdefault(col, 12)
            n["persist"] = json.dumps(
                [n["name"], n["mode"], ports[0]["type"].split("-")[0] if ports else ""]
            )
            pos = (previous or {}).get(n["key"], self.saved.get(n["persist"]))
            if reset or not (
                isinstance(pos, list)
                and len(pos) == 2
                and all(isinstance(v, (float, int)) and math.isfinite(v) for v in pos)
            ):
                pos = [col * 300 + 12, bottoms[col]]
            n["pos"] = tuple(pos)
            n["height"] = HEADER + max(1, len(ports)) * ROW + 9
            bottoms[col] = max(bottoms[col], pos[1] + n["height"] + 30)
        self.place_ports()

    def place_ports(self):
        self.coords.clear()
        for n in self.nodes:
            x, y = n["pos"]
            for i, p in enumerate(n["ports"]):
                self.coords[p["key"]] = (
                    x + (WIDTH if p["out"] else 0),
                    y + HEADER + (i + 0.5) * ROW,
                )

    def save_positions(self):
        self.saved.update({n["persist"]: list(n["pos"]) for n in self.nodes})
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            GLib.file_set_contents(
                str(self.file), json.dumps(self.saved, ensure_ascii=False).encode()
            )
        except (OSError, GLib.Error) as err:
            self.notify(str(err))

    def fit(self):
        if not self.nodes:
            return
        left = min(n["pos"][0] for n in self.nodes)
        top = min(n["pos"][1] for n in self.nodes)
        w = max(n["pos"][0] + WIDTH for n in self.nodes) - left
        h = max(n["pos"][1] + n["height"] for n in self.nodes) - top
        self.zoom = max(
            0.14, min(1.35, (self.get_width() - 48) / w, (self.get_height() - 48) / h)
        )
        self.pan = (
            (self.get_width() - w * self.zoom) / 2 - left * self.zoom,
            (self.get_height() - h * self.zoom) / 2 - top * self.zoom,
        )
        self.queue_draw()

    def magnify(self, factor, x=None, y=None):
        if x is None:
            x, y = self.get_width() / 2, self.get_height() / 2
        wx, wy = self.world(x, y)
        self.zoom = max(0.14, min(3, self.zoom * factor))
        self.pan = (x - wx * self.zoom, y - wy * self.zoom)
        self.queue_draw()

    def world(self, x, y):
        return ((x - self.pan[0]) / self.zoom, (y - self.pan[1]) / self.zoom)

    def hit(self, x, y):
        for k, (px, py) in self.coords.items():
            if math.hypot(x - px, y - py) < 12:
                return k
        return None

    def begin(self, gesture, x, y):
        self.grab_focus()
        wx, wy = self.world(x, y)
        port = self.hit(wx, wy)
        if port:
            self.drag = ("port", port)
            self.pointer = (wx, wy)
        else:
            for n in reversed(self.nodes):
                nx, ny = n["pos"]
                if nx <= wx <= nx + WIDTH and ny <= wy <= ny + n["height"]:
                    self.drag = ("node", n, n["pos"])
                    return
            self.drag = ("pan", self.pan)
        self.queue_draw()

    def move(self, gesture, dx, dy):
        if not self.drag:
            return
        mode, *args = self.drag
        if mode == "pan":
            self.pan = (args[0][0] + dx, args[0][1] + dy)
        elif mode == "node":
            args[0]["pos"] = (args[1][0] + dx / self.zoom, args[1][1] + dy / self.zoom)
            self.place_ports()
        else:
            ok, x, y = gesture.get_start_point()
            if ok:
                self.pointer = self.world(x + dx, y + dy)
        self.queue_draw()

    def end(self, gesture, dx, dy):
        if not self.drag:
            return
        mode, *args = self.drag
        if mode == "node" and math.hypot(dx, dy) > 2:
            self.save_positions()
        elif mode == "port":
            ok, x, y = gesture.get_start_point()
            target = self.hit(*self.world(x + dx, y + dy)) if ok else None
            if target and target != args[0]:
                self.toggle(args[0], target)
                self.selected = None
            elif target and self.selected and self.selected != target:
                self.toggle(self.selected, target)
                self.selected = None
            else:
                self.selected = target if self.selected != target else None
        elif mode == "pan" and math.hypot(dx, dy) < 3:
            self.selected = None
        self.drag = self.pointer = None
        self.queue_draw()

    def scroll(self, controller, dx, dy):
        if controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            self.magnify(1.13 ** (-dy))
        else:
            self.pan = (self.pan[0] - dx * 30, self.pan[1] - dy * 30)
            self.queue_draw()
        return True

    def keypress(self, controller, key, code, state):
        if key == Gdk.KEY_Escape:
            self.selected = self.drag = self.pointer = None
            self.queue_draw()
            return True
        return False

    def tooltip(self, w, x, y, keyboard, tip):
        wx, wy = self.world(x, y)
        port = self.hit(wx, wy)
        if port:
            tip.set_text(self.ports[port]["name"])
            return True
        for n in self.nodes:
            nx, ny = n["pos"]
            if nx <= wx <= nx + WIDTH and ny <= wy <= ny + n["height"]:
                row = int((wy - ny - HEADER) // ROW)
                tip.set_text(
                    n["ports"][row]["name"] if 0 <= row < len(n["ports"]) else n["name"]
                )
                return True
        return False

    def color(self, key):
        return COLORS.get(self.ports[key]["type"].split("-")[-1], COLORS["other"])

    def cable(self, cr, a, b, color):
        x, y = a
        u, v = b
        reach = max(54, min(170, abs(u - x) / 2))
        cr.move_to(x, y)
        cr.curve_to(x + reach, y, u - reach, v, u, v)
        paint(cr, color, 0.85)
        cr.set_line_width(2.6)
        cr.stroke()

    def draw_graph(self, widget, cr, w, h):
        dark = Adw.StyleManager.get_default().get_dark()
        paint(cr, "#222226" if dark else "#f5f5f7")
        cr.paint()
        cr.translate(*self.pan)
        cr.scale(self.zoom, self.zoom)
        for a, b in self.edges:
            if a in self.coords and b in self.coords:
                self.cable(cr, self.coords[a], self.coords[b], self.color(a))
        if (
            self.drag
            and self.drag[0] == "port"
            and self.drag[1] in self.coords
            and self.pointer
        ):
            key = self.drag[1]
            a, b = self.coords[key], self.pointer
            self.cable(
                cr,
                a if self.ports[key]["out"] else b,
                b if self.ports[key]["out"] else a,
                self.color(key),
            )
        fg = "#fafafa" if dark else "#29292d"
        for n in self.nodes:
            x, y = n["pos"]
            rounded(cr, x, y + 2, WIDTH, n["height"], 12)
            paint(cr, "#000000", 0.10)
            cr.fill()
            rounded(cr, x, y, WIDTH, n["height"], 12)
            paint(cr, "#39393d" if dark else "#ffffff")
            cr.fill_preserve()
            highlight = (
                self.query
                and self.query
                in (
                    n["name"] + " " + " ".join(p["name"] for p in n["ports"])
                ).casefold()
            )
            paint(cr, "#3584e4" if highlight else ("#505054" if dark else "#d7d7dc"))
            cr.set_line_width(2 if highlight else 1)
            cr.stroke()
            paint(cr, fg)
            label(cr, n["name"], x + 14, y + 12, WIDTH - 28, True)
            cr.move_to(x + 1, y + HEADER)
            cr.line_to(x + WIDTH - 1, y + HEADER)
            paint(cr, fg, 0.12)
            cr.stroke()
            for p in n["ports"]:
                px, py = self.coords[p["key"]]
                paint(cr, fg)
                label(
                    cr,
                    p["name"].split(":")[-1].strip() or p["name"],
                    x + 15,
                    py - 9,
                    WIDTH - 30,
                    right=p["out"],
                )
                cr.new_sub_path()
                cr.arc(px, py, 6, 0, 2 * math.pi)
                paint(cr, self.color(p["key"]))
                cr.fill_preserve()
                paint(
                    cr,
                    fg
                    if self.selected == p["key"]
                    else ("#39393d" if dark else "#ffffff"),
                )
                cr.set_line_width(3 if self.selected == p["key"] else 1.5)
                cr.stroke()
