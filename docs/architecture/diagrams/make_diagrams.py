"""PDDT architecture diagrams: the facts of ../model.yaml, laid out by hand, emitted as .drawio, .svg and .png.

The facts (names, technologies, descriptions, binds, relations, host job classes, decision statuses, each view's
version and date) are read from docs/architecture/model.yaml; a fact is never typed here. What this script holds is
the layout: every coordinate is placed by hand on a grid of 10 (canvas 1600 x 900), with the line routes and the
house style. A relation is refused unless the shapes at its ends draw the model's `from` and `to`.
tests/unit/test_architecture_model.py checks the model against the compose files and the committed views against a
fresh render. The .drawio files are the editable source; this script regenerates them with the .svg and .png.

Run:  python make_diagrams.py            -> writes <name>.drawio and <name>.svg, prints lint
      python make_diagrams.py --png      -> also renders <name>.png (Edge headless)
"""
from __future__ import annotations

import html
import itertools
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

import yaml
from PIL import ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1600, 900

# ---------------------------------------------------------------- palette
NAVY = "#16304F"
SLATE = "#4A6380"
GREY = "#7F8C9A"
LIGHTGREY = "#C9D1DA"
WHITE = "#FFFFFF"
F_SRC = "#EEF2F7"
F_PROC = "#E8F1FB"
F_STORE = "#EAF5EE"
F_SERVE = "#FFF4E0"
F_USER = "#F3ECFA"
F_BAND = "#F4F6F8"
RED = "#C0392B"
AMBER = "#D68910"
GREEN = "#1E8449"
P_RED = "#FBEAE8"
P_AMBER = "#FDF3E1"
P_GREEN = "#E8F5EC"
TARGET = "#6C3483"       # target-state overlay (not a status colour)
P_TARGET = "#F6EFFA"
DOCKER = "#2E6AA6"
WINPROC = "#8A6D3B"
WALL = "#A93226"

FONT_FAMILY = "Helvetica"
SVG_FONT = "Helvetica, Arial, sans-serif"
def _font(bold):
    """Arial where Windows has it; else a metric-compatible or bundled face, so the import works anywhere."""
    names = (["C:/Windows/Fonts/arialbd.ttf", "arialbd.ttf", "LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf"]
             if bold else ["C:/Windows/Fonts/arial.ttf", "arial.ttf", "LiberationSans-Regular.ttf",
                           "DejaVuSans.ttf"])
    for n in names:
        try:
            return ImageFont.truetype(n, 200)
        except OSError:
            continue
    return ImageFont.load_default(size=200)


_F = {False: _font(False), True: _font(True)}
LH = 1.25  # line height factor


def tw(s: str, size: float, bold: bool = False) -> float:
    return _F[bold].getlength(s) * size / 200.0


def wrap(text: str, size: float, bold: bool, width: float) -> list[str]:
    out: list[str] = []
    for hard in text.split("\n"):
        words = hard.split(" ")
        cur = ""
        for w in words:
            cand = (cur + " " + w).strip()
            if cur and tw(cand, size, bold) > width:
                out.append(cur)
                cur = w
            else:
                cur = cand
        out.append(cur)
    return out


# ---------------------------------------------------------------- model
class P:
    """A paragraph of a label."""

    def __init__(self, text, size=11, bold=False, color=NAVY, italic=False, gap=0, strike=False):
        self.text, self.size, self.bold, self.color, self.italic, self.gap = text, size, bold, color, italic, gap
        self.strike = strike


def T(text, size=13, color=NAVY, gap=0):
    return P(text, size, True, color, gap=gap)


def S(text, size=11, gap=0):  # technology line
    return P(text, size, False, SLATE, gap=gap)


def B(text, size=11, color=NAVY, gap=0, bold=False):
    return P(text, size, bold, color, gap=gap)


class Shape:
    def __init__(self, d, sid, kind, x, y, w, h, label=None, fill=WHITE, stroke=NAVY, sw=1.25,
                 dash=None, rounded=True, align="center", valign="middle", pad=8, solid=True,
                 header=None, header_fill=None, header_h=30, header_color=NAVY, arc=6,
                 text_bg=None, header_align="center"):
        self.id, self.kind = sid, kind
        self.x, self.y, self.w, self.h = x, y, w, h
        self.label = label or []
        self.fill, self.stroke, self.sw, self.dash = fill, stroke, sw, dash
        self.rounded, self.align, self.valign, self.pad = rounded, align, valign, pad
        self.solid = solid
        self.header, self.header_fill, self.header_h, self.header_color = header, header_fill, header_h, header_color
        self.header_align = header_align
        self.arc = arc
        self.text_bg = text_bg
        self.lines = []  # computed: (text, P)
        d.items.append(self)
        d.byid[sid] = self

    # inner text box
    def text_box(self):
        x, y, w, h = self.x, self.y, self.w, self.h
        if self.kind == "cyl":
            return x + self.pad, y + 14, w - 2 * self.pad, h - 20
        if self.kind == "lane" and self.header:
            y, h = y + self.header_h, h - self.header_h
        if self.kind == "zone":
            return x + self.pad, y + 3, w - 2 * self.pad, h - 6
        return x + self.pad, y + self.pad * (0.5 if self.kind == "text" else 1), w - 2 * self.pad, h - self.pad * (1 if self.kind == "text" else 2)

    def layout(self):
        tx, ty, twd, th = self.text_box()
        self.lines = []
        for p in self.label:
            for i, ln in enumerate(wrap(p.text, p.size, p.bold, twd - 2)):
                self.lines.append((ln, p, p.gap if i == 0 else 0))
        return tx, ty, twd, th

    def block_h(self):
        return sum(p.size * LH + g for _, p, g in self.lines)


class Edge:
    def __init__(self, d, eid, src, tgt, pts, color=NAVY, sw=1.5, dash=None, end=True, start=False,
                 jump=True):
        self.id, self.src, self.tgt, self.pts = eid, src, tgt, pts
        self.color, self.sw, self.dash, self.end, self.start, self.jump = color, sw, dash, end, start, jump
        d.items.append(self)
        d.edges.append(self)


class Diagram:
    def __init__(self, name, title, subtitle):
        self.name, self.title, self.subtitle = name, title, subtitle
        self.items: list = []
        self.byid: dict = {}
        self.edges: list[Edge] = []
        self._n = 0
        self.text("title", 40, 20, 1520, 36, [P(title, 24, True, NAVY)], align="left", solid=False)
        self.text("subtitle", 40, 56, 1520, 24, [P(subtitle, 13, False, SLATE)], align="left", solid=False)

    def nid(self, p="c"):
        self._n += 1
        return f"{p}{self._n}"

    # -- shape helpers
    def box(self, sid, x, y, w, h, label, **kw):
        return Shape(self, sid, "rect", x, y, w, h, label, **kw)

    def db(self, sid, x, y, w, h, label, **kw):
        kw.setdefault("fill", WHITE)
        return Shape(self, sid, "cyl", x, y, w, h, label, **kw)

    def lane(self, sid, x, y, w, h, header, fill, header_fill=None, **kw):
        kw.setdefault("solid", False)
        kw.setdefault("stroke", LIGHTGREY)
        kw.setdefault("sw", 1)
        return Shape(self, sid, "lane", x, y, w, h, [], fill=fill, header=header,
                     header_fill=header_fill or fill, **kw)

    def zone(self, sid, x, y, w, h, label, stroke, dash="6 4", sw=1.25, fill="none", color=None, size=11):
        return Shape(self, sid, "zone", x, y, w, h, [P(label, size, True, color or stroke)], fill=fill,
                     stroke=stroke, sw=sw, dash=dash, rounded=True, align="left", valign="top", pad=8,
                     solid=False, arc=8)

    def text(self, sid, x, y, w, h, label, align="center", valign="middle", solid=True, bg=None, pad=2):
        return Shape(self, sid, "text", x, y, w, h, label, fill=bg or "none", stroke="none", sw=0,
                     align=align, valign=valign, pad=pad, solid=solid)

    def badge(self, cx, cy, n, fill=NAVY, r=11, color=WHITE):
        sid = self.nid("b")
        return Shape(self, sid, "badge", cx - r, cy - r, 2 * r, 2 * r, [P(str(n), 11, True, color)],
                     fill=fill, stroke=fill, sw=1, pad=0, solid=False)

    def actor(self, sid, x, y, w=30, h=50, color=NAVY):
        return Shape(self, sid, "actor", x, y, w, h, [], fill=WHITE, stroke=color, sw=1.5, solid=True)

    def edge(self, src, tgt, pts, **kw):
        return Edge(self, self.nid("e"), src, tgt, pts, **kw)

    def elabel(self, x, y, w, h, text, size=10, color=SLATE, bold=False, align="center", on=None):
        """edge label on a white ground; w is the room offered, the ground is shrunk to the text.
        on: the edge the label sits on (so the lint does not count it as a crossing)."""
        need = tw(text, size, bold) + 8
        if need < w:
            if align == "center":
                x = x + (w - need) / 2
            elif align == "right":
                x = x + w - need
            w = need
        s = self.text(self.nid("l"), x, y, w, h, [P(text, size, bold, color)], align="center", bg=WHITE,
                      solid=True)
        s.owner = on.id if on is not None else None
        return s

    def swatch(self, x, y, kind, fill, stroke, label, w=30, h=18, dash=None, sw=1.25, lw=150):
        """legend row: a sample and its words."""
        if kind == "line":
            Edge(self, self.nid("e"), None, None, [(x, y + h / 2), (x + w, y + h / 2)], color=stroke,
                 sw=sw, dash=dash, jump=False)
        else:
            Shape(self, self.nid("sw"), kind if kind != "box" else "rect", x, y, w, h, [], fill=fill,
                  stroke=stroke, sw=sw, dash=dash, solid=False, arc=4)
        self.text(self.nid("t"), x + w + 8, y - 2, lw, h + 4, [P(label, 11, False, NAVY)], align="left",
                  solid=False)

    # ------------------------------------------------------------ lint
    def lint(self):
        warn = []
        for it in self.items:
            if isinstance(it, Shape):
                tx, ty, twd, th = it.layout()
                for ln, p, _ in it.lines:
                    if tw(ln, p.size, p.bold) > twd + 0.5:
                        warn.append(f"text too wide in {it.id}: {ln!r}")
                if it.lines and it.block_h() > th + 1:
                    warn.append(f"text too tall in {it.id}: {it.block_h():.0f} > {th:.0f}")
                if it.x < 0 or it.y < 0 or it.x + it.w > W or it.y + it.h > H:
                    warn.append(f"outside canvas: {it.id}")
                if it.kind in ("rect", "cyl", "lane", "zone") and not it.id.startswith(("sw", "chip", "tech", "eg")) and any(
                        round(v) % 10 for v in (it.x, it.y, it.w, it.h)):
                    warn.append(f"off grid: {it.id} {(it.x, it.y, it.w, it.h)}")
                for _ln, p, _ in it.lines:
                    if p.size < 10:
                        warn.append(f"font < 10 in {it.id}")
        solids = [s for s in self.items if isinstance(s, Shape) and s.solid]
        for a, b in itertools.combinations(solids, 2):
            if a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h:
                warn.append(f"overlap: {a.id} / {b.id}")
        segs = []
        for e in self.edges:
            for (x1, y1), (x2, y2) in zip(e.pts, e.pts[1:], strict=False):
                if x1 != x2 and y1 != y2:
                    warn.append(f"diagonal segment in {e.id} ({e.src}->{e.tgt})")
                segs.append((e, x1, y1, x2, y2))
            for s in solids:
                if s.id in (e.src, e.tgt) or getattr(s, "owner", None) == e.id:
                    continue
                for (x1, y1), (x2, y2) in zip(e.pts, e.pts[1:], strict=False):
                    lx, hx, ly, hy = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
                    if lx < s.x + s.w - 1 and hx > s.x + 1 and ly < s.y + s.h - 1 and hy > s.y + 1:
                        warn.append(f"edge {e.id} ({e.src}->{e.tgt}) crosses {s.id}")
                        break
        cross = 0
        for (e1, *a), (e2, *b) in itertools.combinations(segs, 2):
            if e1 is e2 or e1.src is None or e2.src is None:
                continue
            if _cross(a, b):
                cross += 1
        return warn, cross


def _cross(a, b):
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ah, bh = ay1 == ay2, by1 == by2
    if ah == bh:
        return False
    if not ah:
        ax1, ay1, ax2, ay2, bx1, by1, bx2, by2 = bx1, by1, bx2, by2, ax1, ay1, ax2, ay2
    # a horizontal, b vertical
    return (min(ax1, ax2) < bx1 < max(ax1, ax2)) and (min(by1, by2) < ay1 < max(by1, by2))


# ---------------------------------------------------------------- drawio
def layered(d):
    """draw order: containers and backgrounds, then boxes, then edges, then labels and badges."""
    def layer(it):
        if isinstance(it, Edge):
            return 2
        if getattr(it, "z", None) is not None:
            return it.z
        if it.kind in ("lane", "zone") or (it.kind == "rect" and not it.solid and not it.id.startswith("sw")):
            return 0
        if it.kind in ("text", "badge"):
            return 3
        return 1
    return sorted(d.items, key=layer)


def _html_label(s: Shape) -> str:
    parts = []
    for ln, p, g in s.lines:
        st = f"font-size:{p.size}px;color:{p.color};"
        if p.bold:
            st += "font-weight:bold;"
        if p.italic:
            st += "font-style:italic;"
        if p.strike:
            st += "text-decoration:line-through;"
        if g:
            st += f"display:inline-block;margin-top:{g}px;"
        parts.append(f'<span style="{st}">{html.escape(ln)}</span>')
    return "<br>".join(parts)


def to_drawio(d: Diagram) -> str:
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    for it in layered(d):
        if isinstance(it, Shape):
            it.layout()
            common = (f"html=1;whiteSpace=wrap;fontFamily={FONT_FAMILY};fontSize=11;fontColor={NAVY};"
                      f"align={it.align};verticalAlign={'top' if it.valign == 'top' else 'middle'};")
            dash = f"dashed=1;dashPattern={it.dash.replace(' ', ' ')};" if it.dash else "dashed=0;"
            sk = f"strokeColor={it.stroke};strokeWidth={it.sw};" if it.stroke != "none" else "strokeColor=none;"
            fill = f"fillColor={it.fill};" if it.fill != "none" else "fillColor=none;"
            if it.kind == "rect":
                style = (f"rounded={1 if it.rounded else 0};arcSize={it.arc};absoluteArcSize=1;" + fill + sk + dash
                         + common + f"spacing={it.pad};")
            elif it.kind == "zone":
                style = ("rounded=1;arcSize=8;absoluteArcSize=1;" + fill + sk + dash + common
                         + f"spacingLeft={it.pad};spacingTop=2;container=0;")
            elif it.kind == "cyl":
                style = ("shape=cylinder3;boundedLbl=1;backgroundOutline=1;size=10;" + fill + sk + dash + common
                         + f"spacing={it.pad};")
            elif it.kind == "lane":
                hs = it.header_fill
                style = (f"swimlane;startSize={it.header_h};horizontal=1;rounded=0;fillColor={hs};"
                         f"swimlaneFillColor={it.fill};" + sk + dash
                         + f"html=1;fontFamily={FONT_FAMILY};fontSize=13;fontStyle=1;fontColor={it.header_color};"
                         f"align={it.header_align};spacingLeft=10;collapsible=0;swimlaneLine=1;")
            elif it.kind == "text":
                style = ("text;" + fill + "strokeColor=none;" + common + f"spacing={it.pad};")
            elif it.kind == "badge":
                style = ("ellipse;" + fill + sk + "html=1;fontFamily=Helvetica;fontSize=11;fontStyle=1;"
                         f"fontColor={WHITE};align=center;verticalAlign=middle;spacing=0;")
            elif it.kind == "ellipse":
                style = "ellipse;html=1;" + fill + sk
            elif it.kind == "actor":
                style = "shape=umlActor;verticalLabelPosition=bottom;verticalAlign=top;html=1;" + fill + sk
            else:
                raise ValueError(it.kind)
            if it.kind == "lane":
                value = html.escape(f'<span style="font-size:13px;font-weight:bold;color:{it.header_color}">'
                                    f'{html.escape(it.header)}</span>', quote=True)
            elif it.kind == "badge":
                value = html.escape(it.label[0].text)
                style = style.replace(f"fontColor={WHITE}", f"fontColor={it.label[0].color}").replace(
                    "fontSize=11", f"fontSize={it.label[0].size}")
            elif it.kind == "ellipse":
                value = ""
            else:
                value = html.escape(_html_label(it), quote=True)
            cells.append(
                f'<mxCell id="{it.id}" value="{value}" style="{style}" vertex="1" parent="1">'
                f'<mxGeometry x="{it.x}" y="{it.y}" width="{it.w}" height="{it.h}" as="geometry"/></mxCell>')
        else:
            e = it
            st = (f"edgeStyle=none;rounded=0;html=1;strokeColor={e.color};strokeWidth={e.sw};"
                  f"endArrow={'block' if e.end else 'none'};endFill=1;endSize=7;"
                  f"startArrow={'block' if e.start else 'none'};startFill=1;startSize=7;")
            st += f"dashed=1;dashPattern={e.dash};" if e.dash else ""
            st += "jumpStyle=arc;jumpSize=10;" if e.jump else ""
            attrs = ""
            sp, tp = e.pts[0], e.pts[-1]
            if e.src:
                s = d.byid[e.src]
                st += (f"exitX={(sp[0] - s.x) / s.w:.4f};exitY={(sp[1] - s.y) / s.h:.4f};exitDx=0;exitDy=0;"
                       "exitPerimeter=0;")
                attrs += f' source="{e.src}"'
            if e.tgt:
                t = d.byid[e.tgt]
                st += (f"entryX={(tp[0] - t.x) / t.w:.4f};entryY={(tp[1] - t.y) / t.h:.4f};entryDx=0;entryDy=0;"
                       "entryPerimeter=0;")
                attrs += f' target="{e.tgt}"'
            mids = "".join(f'<mxPoint x="{x}" y="{y}"/>' for x, y in e.pts[1:-1])
            geo = '<mxGeometry relative="1" as="geometry">'
            if not e.src:
                geo += f'<mxPoint x="{sp[0]}" y="{sp[1]}" as="sourcePoint"/>'
            if not e.tgt:
                geo += f'<mxPoint x="{tp[0]}" y="{tp[1]}" as="targetPoint"/>'
            if mids:
                geo += f'<Array as="points">{mids}</Array>'
            geo += "</mxGeometry>"
            cells.append(f'<mxCell id="{e.id}" style="{st}" edge="1" parent="1"{attrs}>{geo}</mxCell>')
    body = "".join(cells)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<mxfile host="drawio" type="device" compressed="false">'
            f'<diagram id="{d.name}" name="{d.name}">'
            f'<mxGraphModel dx="1600" dy="900" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" '
            f'arrows="1" fold="1" page="1" pageScale="1" pageWidth="{W}" pageHeight="{H}" math="0" shadow="0" '
            f'background="#FFFFFF">'
            f'<root>{body}</root></mxGraphModel></diagram></mxfile>\n')


# ---------------------------------------------------------------- svg
def _esc(s):
    return html.escape(s, quote=True)


def _svg_text_block(s: Shape, out):
    tx, ty, twd, th = s.layout()
    if not s.lines:
        return
    bh = s.block_h()
    if s.valign == "top":
        y = ty
    else:
        y = ty + (th - bh) / 2
    for ln, p, g in s.lines:
        y += g
        lh = p.size * LH
        base = y + (lh - 1.117 * p.size) / 2 + 0.905 * p.size
        if s.align == "left":
            x, anchor = tx, "start"
        elif s.align == "right":
            x, anchor = tx + twd, "end"
        else:
            x, anchor = tx + twd / 2, "middle"
        st = ' font-weight="bold"' if p.bold else ""
        st += ' font-style="italic"' if p.italic else ""
        st += ' text-decoration="line-through"' if p.strike else ""
        out.append(f'<text x="{x:.1f}" y="{base:.1f}" font-size="{p.size}" fill="{p.color}" '
                   f'text-anchor="{anchor}"{st}>{_esc(ln)}</text>')
        y += lh


def _dash(d):
    return f' stroke-dasharray="{d}"' if d else ""


def to_svg(d: Diagram) -> str:
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
           f'font-family="{SVG_FONT}">', f'<rect x="0" y="0" width="{W}" height="{H}" fill="#FFFFFF"/>']
    drawn_segs = []
    for it in layered(d):
        if isinstance(it, Shape):
            s = it
            fill = s.fill if s.fill != "none" else "none"
            sk = f'stroke="{s.stroke}" stroke-width="{s.sw}"' if s.stroke != "none" else 'stroke="none"'
            if s.kind in ("rect", "zone"):
                rx = s.arc if s.rounded else 0
                out.append(f'<rect x="{s.x}" y="{s.y}" width="{s.w}" height="{s.h}" rx="{rx}" fill="{fill}" '
                           f'{sk}{_dash(s.dash)}/>')
            elif s.kind == "text":
                if s.fill != "none":
                    out.append(f'<rect x="{s.x}" y="{s.y}" width="{s.w}" height="{s.h}" fill="{s.fill}"/>')
            elif s.kind == "cyl":
                e = 10
                x, y, w, h = s.x, s.y, s.w, s.h
                out.append(f'<path d="M{x},{y + e} A{w / 2},{e} 0 0 1 {x + w},{y + e} L{x + w},{y + h - e} '
                           f'A{w / 2},{e} 0 0 1 {x},{y + h - e} Z" fill="{fill}" {sk}{_dash(s.dash)}/>')
                out.append(f'<path d="M{x},{y + e} A{w / 2},{e} 0 0 0 {x + w},{y + e}" fill="none" '
                           f'{sk}{_dash(s.dash)}/>')
            elif s.kind == "lane":
                out.append(f'<rect x="{s.x}" y="{s.y}" width="{s.w}" height="{s.h}" fill="{s.fill}" {sk}'
                           f'{_dash(s.dash)}/>')
                out.append(f'<rect x="{s.x}" y="{s.y}" width="{s.w}" height="{s.header_h}" fill="{s.header_fill}" '
                           f'{sk}/>')
                if s.header_align == "left":
                    hx, anc = s.x + 10, "start"
                else:
                    hx, anc = s.x + s.w / 2, "middle"
                out.append(f'<text x="{hx}" y="{s.y + s.header_h / 2 + 4.6:.1f}" font-size="13" '
                           f'font-weight="bold" fill="{s.header_color}" text-anchor="{anc}">{_esc(s.header)}</text>')
            elif s.kind == "ellipse":
                out.append(f'<ellipse cx="{s.x + s.w / 2}" cy="{s.y + s.h / 2}" rx="{s.w / 2}" ry="{s.h / 2}" '
                           f'fill="{s.fill}" {sk}/>')
            elif s.kind == "badge":
                r = s.w / 2
                out.append(f'<circle cx="{s.x + r}" cy="{s.y + r}" r="{r}" fill="{s.fill}" stroke="{s.stroke}"/>')
            elif s.kind == "actor":
                x, y, w, h = s.x, s.y, s.w, s.h
                hr = h / 8
                cx = x + w / 2
                c = s.stroke
                out.append(f'<circle cx="{cx}" cy="{y + hr}" r="{hr}" fill="{WHITE}" stroke="{c}" stroke-width="1.5"/>')
                out.append(f'<path d="M{cx},{y + 2 * hr} L{cx},{y + h * 2 / 3} M{x},{y + h / 3} L{x + w},{y + h / 3} '
                           f'M{cx},{y + h * 2 / 3} L{x},{y + h} M{cx},{y + h * 2 / 3} L{x + w},{y + h}" '
                           f'stroke="{c}" stroke-width="1.5" fill="none"/>')
            _svg_text_block(s, out)
        else:
            e = it
            path = _jump_path(e, drawn_segs)
            out.append(f'<path d="{path}" fill="none" stroke="{e.color}" stroke-width="{e.sw}"'
                       f'{_dash(e.dash)} stroke-linejoin="miter"/>')
            if e.end:
                out.append(_arrow(e.pts[-2], e.pts[-1], e.color))
            if e.start:
                out.append(_arrow(e.pts[1], e.pts[0], e.color))
            if e.src is not None or e.tgt is not None:
                for a, b in zip(e.pts, e.pts[1:], strict=False):
                    drawn_segs.append((a, b))
    out.append("</svg>")
    return "\n".join(out)


def _arrow(a, b, color, L=9, Wd=4):
    (x1, y1), (x2, y2) = a, b
    dx, dy = x2 - x1, y2 - y1
    n = (dx * dx + dy * dy) ** 0.5 or 1
    ux, uy = dx / n, dy / n
    bx, by = x2 - ux * L, y2 - uy * L
    px, py = -uy * Wd, ux * Wd
    return (f'<path d="M{x2:.1f},{y2:.1f} L{bx + px:.1f},{by + py:.1f} L{bx - px:.1f},{by - py:.1f} Z" '
            f'fill="{color}" stroke="{color}" stroke-width="1"/>')


def _jump_path(e, drawn):
    r = 5
    d = f"M{e.pts[0][0]},{e.pts[0][1]}"
    for (x1, y1), (x2, y2) in zip(e.pts, e.pts[1:], strict=False):
        hits = []
        if e.jump:
            for (a, b) in drawn:
                if y1 == y2 and a[0] == b[0] and min(x1, x2) + r < a[0] < max(x1, x2) - r and \
                        min(a[1], b[1]) < y1 < max(a[1], b[1]):
                    hits.append(a[0])
                if x1 == x2 and a[1] == b[1] and min(y1, y2) + r < a[1] < max(y1, y2) - r and \
                        min(a[0], b[0]) < x1 < max(a[0], b[0]):
                    hits.append(a[1])
        if y1 == y2:
            sgn = 1 if x2 > x1 else -1
            for hx in sorted(set(hits), reverse=(sgn < 0)):
                d += f" L{hx - sgn * r},{y1} A{r},{r} 0 0 {1 if sgn > 0 else 0} {hx + sgn * r},{y1}"
        elif x1 == x2:
            sgn = 1 if y2 > y1 else -1
            for hy in sorted(set(hits), reverse=(sgn < 0)):
                d += f" L{x1},{hy - sgn * r} A{r},{r} 0 0 {0 if sgn > 0 else 1} {x1},{hy + sgn * r}"
        d += f" L{x2},{y2}"
    return d


# ---------------------------------------------------------------- checks and output
def check_drawio(path):
    root = ET.parse(path).getroot()
    cells = root.findall(".//mxCell")
    ids = {c.get("id") for c in cells}
    bad = [c.get("id") for c in cells if c.get("edge") == "1" and
           ((c.get("source") and c.get("source") not in ids) or (c.get("target") and c.get("target") not in ids))]
    return len(cells), bad


def render_png(svg_path, png_path):
    edge = r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
    png_path = png_path.replace("\\", "/")
    url = "file:///" + svg_path.replace("\\", "/")
    if os.path.exists(png_path):
        os.remove(png_path)
    import shutil
    import time
    import uuid
    for _attempt in range(4):
        prof = os.path.join(os.environ.get("TEMP", HERE), "pgdt_drawio_edge_" + uuid.uuid4().hex[:8])
        subprocess.run([edge, "--headless=new", "--disable-gpu", "--disable-background-networking", "--hide-scrollbars", f"--screenshot={png_path}",
                        f"--user-data-dir={prof}", "--no-first-run",
                        f"--window-size={W},{H}", "--force-device-scale-factor=2", url],
                       capture_output=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        # Edge may hand the screenshot to a child process: wait for the file to settle
        last = -1
        for _ in range(40):
            time.sleep(0.5)
            if os.path.exists(png_path):
                size = os.path.getsize(png_path)
                if size and size == last:
                    break
                last = size
        for _ in range(20):  # Edge's child processes release the profile a little later
            shutil.rmtree(prof, ignore_errors=True)
            if not os.path.exists(prof):
                break
            time.sleep(0.5)
        if os.path.exists(png_path) and os.path.getsize(png_path):
            return
    raise RuntimeError("no screenshot: " + png_path)


def emit(d: Diagram, png=False):
    warn, cross = d.lint()
    dpath = os.path.join(HERE, d.name + ".drawio")
    spath = os.path.join(HERE, d.name + ".svg")
    with open(dpath, "w", encoding="utf-8", newline="\n") as f:
        f.write(to_drawio(d))
    with open(spath, "w", encoding="utf-8", newline="\n") as f:
        f.write(to_svg(d))
    n, bad = check_drawio(dpath)
    print(f"== {d.name}: {n} cells, edge crossings {cross}, dangling edges {bad}")
    for w_ in warn:
        print("   !", w_)
    if png:
        render_png(spath, os.path.join(HERE, d.name + ".png"))


# ================================================================ diagrams
# DIAGRAMS-START
# ---------------------------------------------------------------- C4 vocabulary
C4_PERSON = "#08427B"
C4_SYS = "#1168BD"
C4_CONT = "#438DD5"
C4_EXT = "#999999"
C4_COMP = "#85BBF0"     # C4 component
C4_EDGE = "#55606B"
C4_TAG = "#E3ECF5"
HL = "#E67E22"          # to-be highlight (changed or new); not a status colour
NEW_FILL = "#E1EDF9"    # a new container or component in a target view: a pale C4 blue, dashed orange outline
NEW_DASH = "6 4"
DEC_ACCEPTED = NAVY     # the chip of a deciding record that is accepted
DEC_PROPOSED = TARGET   # the chip of a deciding record that is proposed
NODE = "#5B6B7A"        # deployment node border
GHOST_EDGE = "5 4"      # a flow that is not built yet, or not running
ROLLBACK = RED


# ---------------------------------------------------------------- the model (docs/architecture/model.yaml)
MODEL_PATH = os.path.join(os.path.dirname(HERE), "model.yaml")
SECTIONS = ("people", "systems", "containers", "components", "infrastructure", "environments")


def load_model(path=MODEL_PATH):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


M = load_model()


def _is_to_be(d):
    """a target view (`target: true` in the model's views): it draws each element and relation as its to_be gives it."""
    return bool(M["views"].get(d.name, {}).get("target"))


def element(eid):
    """(section, fields) of a model element; KeyError names the id that is not in the model."""
    for sec in SECTIONS:
        if eid in M[sec]:
            return sec, M[sec][eid]
    raise KeyError(f"{eid} is not an element of model.yaml")


def fact(eid, d):
    """the element's fields as this view draws them: its to-be fields in the to-be view, its in_view line where it has one."""
    sec, e = element(eid)
    f = {k: v for k, v in e.items() if k not in ("to_be", "in_view")}
    f["section"] = sec
    if _is_to_be(d):
        f.update(e.get("to_be", {}))      # with its change marker and its deciding records
    if d.name in e.get("in_view", {}):
        f["description"] = e["in_view"][d.name]
    return f


def tag_of(f):
    if "tag" in f:
        return f"[{f['tag']}]"
    tech = f.get("technology")
    word = {"people": "Person", "systems": "Software System", "containers": "Container", "components": "Component",
            "infrastructure": "Infrastructure", "environments": "Container"}[f["section"]]
    if f["section"] == "systems":
        return "[Software System]"
    return f"[{word}: {tech}]" if tech else f"[{word}]"


def kind_of(f):
    if f.get("change") in ("new", "retires"):        # set only in a target view
        return {"new": "new", "retires": "retire"}[f["change"]]
    if f.get("status") in ("planned", "parked"):
        return "ghost"
    return {"systems": "sys" if f.get("scope") == "internal" else "ext", "containers": "cont",
            "components": "comp", "infrastructure": "infra", "environments": "cont"}[f["section"]]


def E(d, eid, x, y, w, h, sid=None, desc=True, pad=5, kind=None, hl=None, chips=True, chips_at="left"):
    """draw a model element: its name, its [type: technology] and its line, all from the model. In a target view, a chip names each record
    that decides its change."""
    f = fact(eid, d)
    sid = sid or eid
    if f["section"] == "people":
        person(d, sid, x, y, w, h, f["name"], f.get("description"), tag_of(f))
        d.byid[sid].model = eid
        return d.byid[sid]
    if hl is None:
        hl = f.get("change") == "changes"
    s = c4(d, sid, x, y, w, h, f["name"], tag_of(f), f.get("description") if desc else None, kind=kind or kind_of(f),
           cyl=f.get("shape") == "cylinder", hl=hl, pad=pad, caption=f.get("caption"))
    s.model = eid
    if chips and f.get("decisions"):
        decision_chips(d, s, f["decisions"], at=chips_at)
    return s


def _chip_step(text):
    """the room a chip takes on its row, reckoned from the text's length and not its measured width, so the layout does not follow the font."""
    return round(len(text) * 6.5) + 16


def decision_chips(d, s, decisions, at="left"):
    """one chip per deciding record on the top edge of a shape: its id, and its status when it is not accepted (navy: accepted; purple:
    proposed). at="right" lines them up from the right edge, to leave the left of the edge to a line."""
    x = s.x + 8 if at == "left" else s.x + s.w - 8 - sum(_chip_step(dec(i)) for i in decisions) + 4
    for did in decisions:
        text = dec(did)
        chip(d, x, s.y - 9, text, fill=DEC_ACCEPTED if M["decisions"][did]["status"] == "accepted" else DEC_PROPOSED)
        x += _chip_step(text)


def relation(rid, d):
    r = dict(M["relations"][rid])
    if _is_to_be(d):
        r.update(r.pop("to_be", {}))     # a planned relation stays dashed: in a target view, dashed is new
    r.pop("to_be", None)
    return r


def _ends(v):
    return v if isinstance(v, list) else [v]


def Rl(d, rid, pts, at=None, maxw=150, src=None, tgt=None, label=True, **kw):
    """draw a model relation. The shapes at both ends must draw the model's from and to elements."""
    r = relation(rid, d)
    src = src or _ends(r["from"])[0]
    tgt = tgt or _ends(r["to"])[0]
    for sid, side in ((src, "from"), (tgt, "to")):
        got = getattr(d.byid[sid], "model", None)
        if got not in _ends(r[side]):
            raise ValueError(f"{d.name}: relation {rid} {side} is {r[side]}, the shape {sid} draws {got}")
    kw.setdefault("dash", GHOST_EDGE if r.get("status") in ("planned", "parked") else None)
    kw.setdefault("color", ROLLBACK if r.get("kind") == "rollback" or r.get("change") == "retires" else C4_EDGE)
    if r.get("kind") == "rollback":
        kw["dash"] = "7 4"
    verb = r.get("verb") if label else None
    proto = f"[{r['protocol']}]" if r.get("protocol") else None
    e = rel(d, src, tgt, pts, verb, proto, at=at, maxw=maxw, **kw)
    e.rid = rid
    return e


def rel_label(d, rid, x, y, w, h, owner):
    """the label of a relation drawn as several lines (a bus), placed by hand where one line of the bus runs."""
    r = relation(rid, d)
    d.text(d.nid("l"), x, y, w, h, [P(r["verb"], 10, False, "#2B3640"), P(f"[{r['protocol']}]", 10, False, SLATE)],
           bg=WHITE, pad=2).owner = owner.id


def instance(iid):
    return M["deployment"]["instances"][iid]


def fmt_binds(binds):
    """127.0.0.1:5050, :3000, :4000; consecutive ports as a range (127.0.0.1:4317-4318)."""
    out, last_addr = [], None
    runs = []
    for b in binds:
        addr, port = b.rsplit(":", 1)
        if addr.startswith("${") and addr.endswith("}"):     # a host setting gives the address: drawn by the model's label for it
            addr = M["deployment"]["bind_labels"][addr[2:-1]]
        port = int(port)
        if runs and runs[-1][0] == addr and runs[-1][2] == port - 1:
            runs[-1][2] = port
        else:
            runs.append([addr, port, port])
    for addr, lo, hi in runs:
        p = str(lo) if lo == hi else f"{lo}-{hi}"
        out.append((addr + ":" if addr != last_addr else ":") + p)
        last_addr = addr
    return ", ".join(out)


def Inst(d, iid, x, y, w, h, code=None, pad=4, sid=None):
    """a container instance of the deployment view: its name, technology, binds and note, all from the model."""
    inst = instance(iid)
    base = fact(inst["containers"][0], d) if inst.get("containers") else {}
    name = inst.get("name") or base["name"]
    tech = inst.get("technology") or base.get("technology")
    desc = " · ".join(t for t in (fmt_binds(inst.get("binds", [])), inst.get("note")) if t) or None
    cyl = (inst.get("shape") or base.get("shape")) == "cylinder"     # an instance of no model container (pgdt_airflow_db) says so itself
    dcont(d, sid or iid, x, y, w, h, name, f"[Container: {tech}]", desc, code, cyl=cyl, pad=pad,
          caption=base.get("caption"))
    d.byid[sid or iid].model = iid


def N(d, nid, x, y, w, h, fill="none", oneline=False, code=None):
    n = M["deployment"]["nodes"][nid]
    tag = f"[Deployment Node: {n['technology']}]" if n.get("technology") else "[Deployment Node]"
    s = dnode(d, nid, x, y, w, h, n["name"], tag, code or n.get("badge"), fill=fill, oneline=oneline)
    s.model = nid
    return s


def dec(did):
    """a decision as a title block cites it: the id, and its status when the record is not accepted."""
    st = M["decisions"][did]["status"]
    return did if st in ("accepted", "in force") else f"{did} ({st})"


def vmeta(d):
    return M["views"][d.name]


def asof(name):
    """the date of a view, as its title block gives it."""
    return M["views"][name]["date"]


def legend_frame(d, x, y, w, h, title="Key"):
    d.box(d.nid("lg"), x, y, w, h, [], fill=WHITE, stroke=LIGHTGREY, sw=1, solid=False, arc=4)
    d.text(d.nid("lgt"), x + 10, y + 5, w - 20, 18, [P(title, 12, True, NAVY)], align="left", solid=False)


def note(d, sid, x, y, w, h, label, **kw):
    kw.setdefault("align", "left")
    kw.setdefault("pad", 10)
    return d.box(sid, x, y, w, h, label, fill=WHITE, stroke=LIGHTGREY, sw=1, **kw)


def risk(d, cx, cy):
    return d.badge(cx, cy, "!", fill=RED, r=9)


def c4(d, sid, x, y, w, h, name, tag, desc=None, kind="cont", cyl=False, hl=False, pad=5, caption=None):
    """a C4 element: name, [type: technology], one short line of responsibility; caption: a small last line
    (the physical name, e.g. "(today: lab_database)")."""
    fill = {"cont": C4_CONT, "sys": C4_SYS, "ext": C4_EXT, "ghost": WHITE, "infra": WHITE, "comp": C4_COMP, "new": NEW_FILL,
            "retire": P_RED}[kind]
    tc = {"ghost": GREY, "infra": NAVY, "comp": NAVY, "new": NAVY, "retire": NAVY}.get(kind, WHITE)
    sc = {"ghost": GREY, "infra": SLATE, "comp": "#2F4A66", "new": SLATE, "retire": SLATE}.get(kind, C4_TAG)
    label = [P(name, 13, True, tc, strike=kind == "retire"), P(tag, 10, False, sc)]
    if desc:
        label.append(P(desc, 11, False, tc, gap=2))
    if caption:
        label.append(P(caption, 10, False, sc, gap=1))
    stroke = {"cont": "#3A78B5", "sys": "#0E5AA7", "ext": "#7F7F7F", "ghost": GREY, "infra": NODE,
              "comp": "#5D82A8", "new": HL, "retire": RED}[kind]
    sw, dash = 1, ("5 4" if kind == "ghost" else NEW_DASH if kind == "new" else None)
    if kind in ("new", "retire"):
        sw = 2
    if hl:
        stroke, sw = HL, 3
    if cyl:
        return d.db(sid, x, y, w, h, label, fill=fill, stroke=stroke, sw=sw, dash=dash, pad=pad)
    return d.box(sid, x, y, w, h, label, fill=fill, stroke=stroke, sw=sw, dash=dash, pad=pad, arc=8)


def person(d, sid, x, y, w, h, name, desc, tag="[Person]"):
    """C4 person: a head over a rounded body."""
    d.box(sid, x, y + 30, w, h - 30, [P(name, 13, True, WHITE), P(tag, 10, False, C4_TAG),
                                      P(desc, 11, False, WHITE, gap=2)],
          fill=C4_PERSON, stroke="#073763", sw=1, arc=16, pad=6)
    s = Shape(d, sid + "_head", "ellipse", x + w / 2 - 20, y, 40, 40, [], fill=C4_PERSON, stroke=WHITE, sw=2,
              solid=False)
    s.z = 1


def rel(d, src, tgt, pts, verb, proto, at=None, maxw=150, color=C4_EDGE, dash=None, sw=1.25, **kw):
    """a C4 relationship: the line plus a label 'verb phrase [protocol]' on a white ground."""
    e = d.edge(src, tgt, pts, color=color, sw=sw, dash=dash, **kw)
    if at is not None and verb:
        lines = wrap(verb, 10, False, maxw)
        label = [P(t, 10, False, "#2B3640") for t in lines] + ([P(proto, 10, False, SLATE)] if proto else [])
        wd = max(tw(p.text, 10) for p in label) + 8
        hh = len(label) * 12.5 + 4
        lb = d.text(d.nid("r"), at[0] - wd / 2, at[1] - hh / 2, wd, hh, label, bg=WHITE, pad=2)
        lb.owner = e.id
    return e


def chip(d, x, y, text, fill=HL, color=WHITE):
    w = tw(text, 10, True) + 12
    s = d.box(d.nid("chip"), x, y, w, 16, [P(text, 10, True, color)], fill=fill, stroke=fill, pad=0, arc=8,
              solid=False)
    s.z = 3
    return s


def title_block(d, name, view):
    m = vmeta(d)
    x, y, w, h = 1210, 790, 360, 100
    d.box(d.nid("tb"), x, y, w, h, [], fill=WHITE, stroke=NAVY, sw=1.25, rounded=False, solid=False)
    rows = [("Name", name), ("View", view), ("Version", m["version"] + "  ·  " + m["date"]),
            ("Status", "Draft for review  ·  owner: " + m.get("owner", "Platform")),
            ("Decisions", ", ".join(dec(i) for i in m["decisions"]))]
    for i, (k, v) in enumerate(rows):
        yy = y + 5 + i * 18
        d.text(d.nid("tbk"), x + 8, yy, 70, 17, [P(k, 10, True, SLATE)], align="left", solid=False)
        d.text(d.nid("tbv"), x + 84, yy, w - 92, 17, [P(v, 11, i == 0, NAVY)], align="left", solid=False)
    Edge(d, d.nid("tbl"), None, None, [(x + 78, y), (x + 78, y + h)], color=LIGHTGREY, sw=1, end=False, jump=False)


def key(d, items, x=30, y=790, w=1160, h=100, cols=3, title="Key"):
    """legend: items are (kind, fill, stroke, words, extra) with kind in box, cyl, line, dash, person, chip."""
    legend_frame(d, x, y, w, h, title)
    per = (len(items) + cols - 1) // cols
    cw = (w - 20) / cols
    for i, it in enumerate(items):
        kind, fill, stroke, words = it[:4]
        c, r = divmod(i, per)
        sx, sy = x + 12 + c * cw, y + 28 + r * 22
        if kind == "line":
            Edge(d, d.nid("e"), None, None, [(sx, sy + 9), (sx + 34, sy + 9)], color=stroke, sw=1.5,
                 dash=(it[4] if len(it) > 4 else None), jump=False)
        elif kind == "chip":
            d.box(d.nid("sw"), sx, sy + 1, 34, 16, [P(fill, 10, True, WHITE)], fill=stroke, stroke=stroke,
                      pad=0, arc=8, solid=False)
        elif kind == "badge":
            d.badge(sx + 17, sy + 9, fill, fill=stroke, r=9)
        elif kind == "person":
            Shape(d, d.nid("sw"), "ellipse", sx + 12, sy, 10, 10, [], fill=C4_PERSON, stroke=C4_PERSON, sw=1,
                  solid=False)
            d.box(d.nid("sw"), sx + 4, sy + 8, 26, 12, [], fill=C4_PERSON, stroke=C4_PERSON, pad=0, arc=5,
                  solid=False)
        else:
            dash = it[4] if len(it) > 4 else None
            sw = it[5] if len(it) > 5 else (2 if dash else 3) if stroke == HL else 1.25
            Shape(d, d.nid("sw"), "cyl" if kind == "cyl" else "rect", sx, sy - (3 if kind == "cyl" else 0), 34,
                  24 if kind == "cyl" else 18, [], fill=fill, stroke=stroke, sw=sw, dash=dash, solid=False, arc=4)
        d.text(d.nid("kt"), sx + 42, sy - 1, cw - 50, 20, [P(words, 11, False, NAVY)], align="left", solid=False)


K_PERSON = ("person", None, None, "Person")
K_CONT = ("box", C4_CONT, "#3A78B5", "Container [Container: technology]")
K_DB = ("cyl", C4_CONT, "#3A78B5", "Database container")
K_EXT = ("box", C4_EXT, "#7F7F7F", "External software system")
K_REL = ("line", None, C4_EDGE, "Relationship: verb phrase [protocol]")
K_GHOST = ("box", WHITE, GREY, "Built but not running (parked)", GHOST_EDGE)
K_GHOST_REL = ("line", None, C4_EDGE, "Relationship not running", GHOST_EDGE)
# the target views' change marker (README, Notation)
K_TODAY = ("box", C4_CONT, "#3A78B5", "Runs today, unchanged")
K_CHANGES = ("box", C4_CONT, HL, "Changes: orange outline")
K_NEW = ("box", NEW_FILL, HL, "New: dashed orange outline", NEW_DASH)
K_RETIRES = ("box", P_RED, RED, "Retires: red outline, name struck through", None, 2)
K_DEC = ("chip", "0080", DEC_ACCEPTED, "Record that decides the change")
K_DEC_PROPOSED = ("chip", "0081", DEC_PROPOSED, "Its status, when not accepted (proposed)")
K_REL_NEW = ("line", None, C4_EDGE, "New relationship", GHOST_EDGE)
K_REL_RETIRES = ("line", None, RED, "Relationship that retires")


# ================================================================ 1. system context
def c4_l1_system_context():
    d = Diagram("c4_l1_system_context",
                "PDDT turns public data into substation estimates that signed-in members use",
                "C4 level 1, system context: PDDT as one system, the people who use it and the systems it "
                "depends on · as of " + asof("c4_l1_system_context"))
    E(d, "pgdt", 560, 410, 480, 150, pad=12)
    E(d, "member", 570, 110, 180, 130)
    E(d, "stakeholders", 790, 110, 180, 130)
    E(d, "agents", 1240, 110, 200, 130)
    srcs = [("utilities", "fetch_utilities"), ("estat_meti", "fetch_statistics"), ("mlit", "fetch_mlit"),
            ("fit", "fetch_fit"), ("jma_jepx", "fetch_weather")]
    for i, (sid, rid) in enumerate(srcs):
        y = 160 + i * 120
        E(d, sid, 40, y, 220, 80)
        pts = [(560, 440), (440, 440), (440, y + 40), (260, y + 40)] if i != 2 else [(560, 440), (260, 440)]
        Rl(d, rid, pts, at=(350, y + 40), maxw=150)
    E(d, "github", 1260, 420, 260, 90)
    E(d, "healthchecks", 1260, 550, 260, 80)
    E(d, "linear", 1400, 670, 120, 80)
    Rl(d, "member_uses", [(660, 240), (660, 410)], at=(660, 320), maxw=170)
    Rl(d, "stakeholders_read", [(880, 240), (880, 410)], at=(880, 320), maxw=150)
    Rl(d, "agents_operate", [(1240, 200), (1100, 200), (1100, 435), (1040, 435)], at=(1100, 300), maxw=140)
    Rl(d, "agents_push", [(1390, 240), (1390, 420)], at=(1390, 330), maxw=170)
    Rl(d, "github_ci", [(1260, 465), (1040, 465)], at=(1150, 465), maxw=150)
    Rl(d, "pgdt_pings", [(1040, 530), (1110, 530), (1110, 590), (1260, 590)], at=(1185, 590), maxw=110)
    Rl(d, "pgdt_posts", [(1000, 560), (1000, 770), (1460, 770), (1460, 750)], at=(1230, 770), maxw=120)
    d.text("scope", 560, 610, 400, 60,
           [P("Inside PDDT: ingest, estimation, the warehouse and publication databases, the API, sign-in, the web "
              "app and the host jobs. See the container view.", 11, False, SLATE, italic=True)], solid=False)
    key(d, [K_PERSON, ("box", C4_SYS, "#0E5AA7", "Software system in scope"), K_EXT, K_GHOST, K_REL, K_GHOST_REL],
        cols=3)
    title_block(d, "PDDT system context", "C4 level 1: system context")
    return d


# ================================================================ 2. containers, as is
COLS = [60, 310, 560, 810, 1060]          # five columns, 150 wide, 100 apart
ROWS = {1: (230, 70), 2: (380, 90), 3: (550, 70), 4: (670, 70)}


def cell(col, row, w=150):
    y, h = ROWS[row]
    return COLS[col - 1], y, w, h


def c4_l2_containers_as_is():
    d = Diagram("c4_l2_containers_as_is",
                "The warehouse database builds a run; pgdt_pub serves only the sealed run, one way",
                "C4 level 2, containers as they run today; hosts, ports and binds are in the deployment view "
                "· as of " + asof("c4_l2_containers_as_is"))
    d.zone("bound", 40, 200, 1200, 570, "", NAVY, dash="8 5", sw=1.5, size=11)
    d.text("bound_t", 50, 748, 220, 18, [P("PDDT  [Software System]", 11, True, NAVY)], align="left", solid=False)
    E(d, "public_sources", 40, 90, 230, 80)
    E(d, "healthchecks", 560, 90, 190, 80)
    E(d, "member", 1330, 170, 180, 130)
    E(d, "stakeholders", 1330, 340, 180, 130)
    E(d, "ingest", *cell(1, 1))
    E(d, "engine", *cell(2, 1))
    E(d, "host_jobs", *cell(3, 1))
    E(d, "watchdog", *cell(4, 1))
    E(d, "web", *cell(5, 1))
    E(d, "warehouse_db", 60, 380, 150, 100)
    E(d, "publish", *cell(2, 2))
    E(d, "pub_db", *cell(3, 2))
    E(d, "api", *cell(4, 2))
    E(d, "gateway", *cell(5, 2))
    E(d, "dbt", *cell(1, 3))
    E(d, "checks", *cell(2, 3))
    E(d, "keycloak", *cell(5, 3))
    E(d, "marquez", *cell(1, 4), pad=3)
    E(d, "airflow", *cell(2, 4), pad=3)
    E(d, "mlflow", *cell(4, 4), pad=3)
    E(d, "keycloak_store", *cell(5, 4), pad=3)

    Rl(d, "ingest_downloads", [(100, 230), (100, 170)], at=(100, 200))
    Rl(d, "ingest_writes", [(100, 300), (100, 380)], at=(100, 340), maxw=90)
    Rl(d, "engine_rw", [(385, 300), (385, 340), (180, 340), (180, 380)], at=(282, 340), maxw=140, start=True)
    Rl(d, "publish_reads", [(310, 425), (210, 425)], at=(260, 425), maxw=88)
    Rl(d, "publish_seals", [(460, 425), (560, 425)], at=(510, 425), maxw=88)
    Rl(d, "api_reads_pub", [(810, 425), (710, 425)], at=(760, 425), maxw=88)
    Rl(d, "gateway_api", [(1060, 425), (960, 425)], at=(1010, 425), maxw=88)
    Rl(d, "web_gateway", [(1135, 300), (1135, 380)], at=(1135, 340))
    Rl(d, "gateway_keycloak", [(1135, 470), (1135, 550)], at=(1135, 510))
    Rl(d, "api_jwks", [(960, 450), (1000, 450), (1000, 585), (1060, 585)], at=(1000, 515), maxw=80)
    Rl(d, "keycloak_store_rw", [(1135, 620), (1135, 670)], at=(1135, 645), maxw=100)
    Rl(d, "member_web", [(1330, 250), (1210, 250)], at=(1270, 250), maxw=100)
    Rl(d, "stakeholders_web", [(1330, 420), (1270, 420), (1270, 285), (1210, 285)], at=(1270, 350), maxw=100)
    Rl(d, "dbt_builds", [(135, 550), (135, 480)], at=(135, 510), maxw=100)
    Rl(d, "airflow_lineage", [(310, 700), (210, 700)], at=(260, 700), maxw=88)
    Rl(d, "checks_warehouse", [(385, 550), (385, 510), (185, 510), (185, 480)], at=(285, 510), maxw=110)
    Rl(d, "airflow_dbt", [(330, 670), (330, 645), (135, 645), (135, 620)], at=(232, 645), maxw=100)
    Rl(d, "airflow_checks", [(420, 670), (420, 620)], at=(420, 645), maxw=100)
    Rl(d, "host_jobs_ping", [(635, 230), (635, 170)], at=(635, 200), maxw=100)
    Rl(d, "host_jobs_probe", [(690, 300), (690, 345), (1080, 345), (1080, 380)], at=(850, 345), maxw=170)
    Rl(d, "watchdog_pings", [(885, 230), (885, 130), (750, 130)], at=(885, 185), maxw=110)
    d.text("scope", 1290, 500, 280, 140,
           [P("Not shown here: staging, which runs the Gateway, Keycloak and the API at each merge's digests "
              "(environments view); hosts, ports and binds (deployment view); data classes and the published "
              "model's inputs (data flow view); CI runners and GitHub (context view).", 11, False, SLATE,
              italic=True)], align="left", valign="top", solid=False)
    key(d, [K_PERSON, K_CONT, K_DB, K_EXT, ("zone", "none", NAVY, "PDDT system boundary", "8 5"), K_REL, K_GHOST,
            K_GHOST_REL], cols=3)
    title_block(d, "PDDT containers, as is", "C4 level 2: containers (as is)")
    return d


# ================================================================ 3. containers, target (decisions 0049, 0080, 0081)
TCOLS = [60, 280, 500, 720, 940, 1160, 1380]          # seven columns, 140 wide, 80 apart
TROWS = {1: (210, 90), 2: (350, 80), 3: (500, 80), 4: (650, 80)}


def tcell(col, row, span=1):
    y, h = TROWS[row]
    return TCOLS[col - 1], y, 140 + (span - 1) * 220, h


def c4_l2_containers_to_be():
    """The target containers: what decisions 0049, 0080 and 0081 change, add and retire, drawn from each element's to_be."""
    d = Diagram("c4_l2_containers_to_be",
                "Target: models in the MLflow registry, scenarios as a base case plus a delta, results in Iceberg",
                "C4 level 2, the target containers under decisions 0049, 0080 and 0081; a chip names the record that decides each "
                "change. Unchanged and not shown: host jobs, Healthchecks, the Keycloak store (as-is view) · as of "
                + asof("c4_l2_containers_to_be"))
    d.zone("bound", 40, 190, 1520, 590, "", NAVY, dash="8 5", sw=1.5, size=11)
    d.text("bound_t", 1330, 758, 220, 18, [P("PDDT  [Software System]", 11, True, NAVY)], align="right", solid=False)
    E(d, "public_sources", 40, 90, 240, 80)
    E(d, "member", 1370, 70, 160, 100)
    # row 1: the jobs that read sources and models, MLflow between the two kinds of model, the scenario stores and the web app
    E(d, "ingest", *tcell(1, 1))
    E(d, "engine", *tcell(2, 1))
    E(d, "mlflow", *tcell(3, 1))
    E(d, "scenario_engine", *tcell(4, 1))
    E(d, "scenario_registry", *tcell(5, 1))
    E(d, "scenario_sidecar", *tcell(6, 1))
    E(d, "web", *tcell(7, 1))
    # row 2: the warehouse under the jobs that write it; the API and its gateway
    E(d, "warehouse_db", *tcell(1, 2, span=2))
    E(d, "publish", *tcell(3, 2))
    E(d, "api", *tcell(6, 2))
    E(d, "gateway", *tcell(7, 2))
    # row 3: the jobs that read the warehouse and write pgdt_pub
    E(d, "checks", *tcell(1, 3))
    E(d, "dbt", *tcell(2, 3))
    E(d, "pub_db", *tcell(3, 3, span=2))
    E(d, "probes", 1150, 500, 120, 80)
    E(d, "keycloak", *tcell(7, 3))
    # row 4: lineage, scheduling, the scenario results and what retires
    E(d, "marquez", *tcell(1, 4))
    E(d, "airflow", 280, 650, 200, 80)
    E(d, "scenario_results", 540, 650, 320, 80)
    E(d, "celery", *tcell(5, 4))

    # sources, models and the warehouse
    Rl(d, "ingest_downloads", [(170, 210), (170, 170)], at=(170, 190), maxw=120)
    Rl(d, "ingest_writes", [(130, 300), (130, 350)], at=(130, 325), maxw=120)
    Rl(d, "engine_rw", [(330, 300), (330, 350)], at=(330, 325), maxw=130, start=True)
    Rl(d, "engine_mlflow", [(420, 240), (500, 240)], at=(460, 240), maxw=70)
    Rl(d, "scenario_mlflow", [(720, 240), (640, 240)], at=(680, 240), maxw=70)
    Rl(d, "scenario_base_case", [(740, 300), (740, 325), (400, 325), (400, 350)], at=(600, 325), maxw=160)
    Rl(d, "scenario_writes", [(860, 270), (900, 270), (900, 690), (860, 690)], at=(900, 385), maxw=70)
    Rl(d, "publish_reads", [(500, 390), (420, 390)], at=(460, 390), maxw=70)
    Rl(d, "publish_seals", [(600, 430), (600, 500)], at=(600, 470), maxw=120)
    Rl(d, "dbt_builds", [(330, 500), (330, 430)], at=(330, 470), maxw=120)
    Rl(d, "checks_warehouse", [(90, 500), (90, 430)], at=(110, 470), maxw=130)
    Rl(d, "checks_write_results", [(185, 500), (185, 445), (520, 445), (520, 500)], at=(445, 445), maxw=130)
    Rl(d, "dbt_run_results", [(280, 530), (200, 530)], at=(240, 530), maxw=70)
    Rl(d, "dbt_serves", [(420, 540), (500, 540)], at=(460, 540), maxw=70)
    Rl(d, "dbt_reads_results", [(410, 580), (410, 610), (510, 610), (510, 690), (540, 690)], at=(460, 610), maxw=80)
    Rl(d, "dbt_lineage", [(290, 580), (290, 610), (130, 610), (130, 650)], at=(165, 610), maxw=80)
    Rl(d, "airflow_lineage", [(280, 700), (200, 700)], at=(240, 700), maxw=70)
    Rl(d, "airflow_dbt", [(350, 650), (350, 580)], at=(350, 615), maxw=70)
    Rl(d, "airflow_checks", [(280, 670), (240, 670), (240, 560), (200, 560)], at=(240, 638), maxw=70)
    # serving
    Rl(d, "member_web", [(1450, 170), (1450, 210)], at=(1450, 190), maxw=130)
    Rl(d, "web_gateway", [(1450, 300), (1450, 350)], at=(1450, 325), maxw=130)
    Rl(d, "gateway_api", [(1380, 390), (1300, 390)], at=(1340, 390), maxw=70)
    Rl(d, "gateway_keycloak", [(1450, 430), (1450, 500)], at=(1450, 465), maxw=130)
    Rl(d, "api_jwks", [(1300, 410), (1340, 410), (1340, 550), (1380, 550)], at=(1340, 480), maxw=70)
    Rl(d, "api_sidecar", [(1230, 350), (1230, 300)], at=(1230, 325), maxw=130)
    Rl(d, "api_registers", [(1160, 370), (1010, 370), (1010, 300)], at=(1085, 370), maxw=130)
    Rl(d, "api_reads_pub", [(1180, 430), (1180, 460), (800, 460), (800, 500)], at=(1040, 460), maxw=170)
    Rl(d, "probes_api", [(1220, 500), (1220, 430)], at=(1220, 467), maxw=80)
    Rl(d, "probes_write_results", [(1150, 550), (860, 550)], at=(1010, 550), maxw=170)
    Rl(d, "api_airflow", [(1290, 430), (1290, 755), (400, 755), (400, 730)], at=(830, 755), maxw=300)
    key(d, [K_PERSON, K_EXT, K_DB, K_TODAY, K_CHANGES, K_NEW, K_RETIRES, K_DEC, K_DEC_PROPOSED, K_REL, K_REL_NEW,
            ("zone", "none", NAVY, "PDDT system boundary", "8 5")], cols=4)
    title_block(d, "PDDT containers, target", "C4 level 2: containers (target)")
    return d


# ================================================================ 4. deployment
TECH = {"PG": "#336791", "DK": "#1D63ED", "KC": "#2C8EBB", "CD": "#1F7A8C", "AF": "#017CEE", "RE": "#087EA4",
        "PY": "#3776AB", "GH": "#24292F", "WIN": "#0067B8", "OL": "#5A6B7B"}


def tech(d, x, y, code):
    w = tw(code, 10, True) + 10
    s = d.box(d.nid("tech"), x - w, y, w, 16, [P(code, 10, True, WHITE)], fill=TECH[code], stroke=TECH[code],
              pad=0, arc=3, solid=False)
    s.z = 3


def dnode(d, sid, x, y, w, h, name, tag, code=None, fill=WHITE, oneline=False):
    if oneline:
        s = d.box(sid, x, y, w, h, [], fill=fill, stroke=NODE, sw=1.25, solid=False, arc=10)
        d.text(sid + "_n", x + 8, y + 4, tw(name, 11, True) + 6, 16, [P(name, 11, True, NAVY)], align="left",
               solid=False)
        d.text(sid + "_g", x + 14 + tw(name, 11, True), y + 4, tw(tag, 10) + 8, 16, [P(tag, 10, False, SLATE)],
               align="left", solid=False)
    else:
        s = d.box(sid, x, y, w, h, [P(name, 11, True, NAVY), P(tag, 10, False, SLATE)], fill=fill, stroke=NODE,
                  sw=1.25, solid=False, align="left", valign="top", pad=6, arc=10)
    if code:
        tech(d, x + w - 6, y + 4, code)
    return s


def dcont(d, sid, x, y, w, h, name, tag, desc, code=None, cyl=False, kind="cont", pad=4, caption=None):
    c4(d, sid, x, y, w, h, name, tag, desc, cyl=cyl, kind=kind, pad=pad, caption=caption)
    if code:
        tech(d, x + w - 4, y + (14 if cyl else 4), code)


def c4_deployment():
    d = Diagram("c4_deployment",
                "Everything listens on loopback except the members' site on the LAN",
                "C4 deployment view of the ESI server's accounts and the transitional Windows host, as of " + asof("c4_deployment")
                + ": nested deployment nodes, container instances with their binds, and the network zones as trust boundaries")
    bands = [("b_lan", 120, 180, F_SERVE, ["TRUST BOUNDARY", "LAN", "IIS network"]),
             ("b_lo", 310, 330, F_PROC, ["TRUST BOUNDARY", "LOOPBACK ONLY", "127.0.0.1"]),
             ("b_out", 650, 130, F_BAND, ["NO LISTENER", "outbound jobs"])]
    for bid, y, h, fill, lines in bands:
        d.box(bid, 30, y, 1540, h, [], fill=fill, stroke="#A0A8B0", sw=1, dash="3 3", rounded=False,
              solid=False)
        d.text(bid + "_t", 36, y + 6, 124, 46, [P(t, 10, True, NAVY) for t in lines], align="left",
               valign="top", solid=False)
    # ESI: one account per role, each with its rootless Docker and its systemd user units (decisions 0070, 0073)
    N(d, "esi", 320, 90, 670, 690, oneline=True)
    N(d, "esi_prd", 330, 120, 170, 520)
    N(d, "esi_stg", 510, 120, 140, 520)
    N(d, "esi_svc", 660, 120, 320, 650)
    # clients and outside systems
    for nid, iid, y in [("lan_browser", "web_lan", 150), ("host_browser", "web_host", 400)]:
        N(d, nid, 170, y, 130, 90, fill=WHITE)
        Inst(d, iid, 180, y + 40, 110, 40, "RE", pad=2)
    # outbound only, between the two hosts
    E(d, "healthchecks", 1000, 650, 130, 40, desc=False, pad=4)
    N(d, "github_com", 1000, 690, 130, 90, fill=WHITE)
    E(d, "github", 1010, 730, 110, 40, desc=False, pad=4)
    tech(d, 1116, 734, "GH")
    # pgdt-prd: production, in its parallel run until the #468 cut-over
    Inst(d, "prd_site", 340, 180, 150, 110, "CD")
    chip(d, 346, 171, "parallel run", fill=AMBER)
    d.text("note_prd", 340, 330, 150, 110,
           [P("Keycloak and pgdt_pub on the network pgdt-prd only; only the proxy publishes.", 11, False, SLATE,
              italic=True)], solid=False)
    # pgdt-stg: staging on ESI
    Inst(d, "stg_site", 520, 330, 120, 130, "CD")
    d.text("note_stg", 520, 470, 120, 100,
           [P("Reached with ssh -L. The Windows staging deploys each merge.", 11, False, SLATE, italic=True)],
           solid=False)
    # pgdt-svc: the data platform
    d.text("note_esi", 670, 170, 300, 100,
           [P("Nothing else on ESI faces the LAN: every other unit binds 127.0.0.1. Not drawn: the runner "
              "pool, the development database and the development account's lake.", 11, False, SLATE, italic=True)], solid=False)
    Inst(d, "airflow_svc", 670, 320, 150, 70, "AF")
    Inst(d, "airflow_db", 670, 400, 150, 80)
    Inst(d, "warehouse_record", 670, 490, 150, 80)
    Inst(d, "mlflow_svc", 830, 320, 140, 90, "PY")
    Inst(d, "observability_svc", 830, 420, 140, 150)
    Inst(d, "lake_svc", 670, 580, 300, 50)
    Inst(d, "lineage_svc", 670, 670, 150, 90, "OL")
    E(d, "deploy_runner", 830, 670, 140, 90, pad=4)
    jobs_esi = [j["line"] for j in M["host_jobs"].values() if j.get("scheduler") in ("Airflow", "systemd")]
    d.text("esi_jobs", 330, 660, 320, 110,
           [P("Airflow DAGs of pgdt-svc; systemd timers of pgdt-svc and pgdt-prd", 10, True, NAVY)]
           + [P("• " + t, 10, False, NAVY) for t in jobs_esi],
           align="left", valign="top", solid=False)
    # the Windows host: transitional until the #468 cut-over
    N(d, "host", 1140, 90, 430, 690, oneline=True)
    N(d, "docker", 1150, 120, 410, 470, oneline=True)
    Inst(d, "gateway_lan", 1160, 150, 190, 140, "CD")
    chip(d, 1166, 141, "transitional until #468", fill=AMBER)
    d.text("note_win", 1370, 150, 180, 90,
           [P("The members' site today; the way back in the rollback window.", 11, False, SLATE, italic=True)],
           solid=False)
    Inst(d, "staging", 1160, 320, 190, 80, "CD")
    risk(d, 1158, 320)
    Inst(d, "pub_db", 1160, 410, 190, 70, "PG")
    Inst(d, "warehouse_db", 1160, 490, 190, 90, "PG")
    Inst(d, "admin_tools", 1370, 320, 180, 90)
    Inst(d, "otel", 1370, 420, 180, 90)
    Inst(d, "api_lan", 1370, 590, 180, 50, "PY", pad=2)
    jobs = [j["line"] for j in M["host_jobs"].values() if j.get("scheduler", "Task Scheduler") == "Task Scheduler"]
    ts = M["infrastructure"]["task_scheduler"]
    d.box("task_scheduler", 1370, 660, 190, 110,
          [P(ts["name"], 13, True, NAVY), P(f"[Infrastructure: {ts['technology']}]", 10, False, SLATE)]
          + [P("• " + t, 10, False, NAVY, gap=2 if i == 0 else 0) for i, t in enumerate(jobs)],
          fill=WHITE, stroke=NODE, sw=1, pad=5, arc=8, align="left").model = "task_scheduler"
    E(d, "ci_runners", 1150, 710, 190, 60, pad=4)
    chip(d, 1156, 701, "logged-on runner: being retired", fill=AMBER)
    # relationships
    e = Rl(d, "lan_browser_site", [(300, 160), (310, 160), (310, 115), (1145, 115), (1145, 200), (1160, 200)], label=False, src="lan_browser")
    r = relation("lan_browser_site", d)
    d.text("lbl_site", 995, 100, 140, 30,
           [P(r["verb"], 10, False, "#2B3640"), P(f"[{r['protocol']}]", 10, False, SLATE)], bg=WHITE, pad=2).owner = e.id
    Rl(d, "lan_browser_prd", [(300, 230), (340, 230)], label=False, src="lan_browser")
    e = Rl(d, "lan_rollback_api", [(1350, 270), (1360, 270), (1360, 615), (1370, 615)], label=False)
    r = relation("lan_rollback_api", d)
    d.text("lbl_api", 1370, 245, 180, 56,
           [P(r["verb"], 10, False, "#2B3640"), P(f"[{r['protocol']}]", 10, False, SLATE)], bg=WHITE,
           align="left", pad=2).owner = e.id
    Rl(d, "deploy_poll", [(970, 750), (1010, 750)], label=False)
    Rl(d, "scheduler_pings", [(1370, 670), (1130, 670)], label=False)
    Rl(d, "runners_poll", [(1150, 750), (1120, 750)], label=False)
    key(d, [("box", WHITE, NODE, "Deployment node [technology]"),
            ("box", C4_CONT, "#3A78B5", "Container instance and its bind"),
            ("cyl", C4_CONT, "#3A78B5", "Database container"),
            ("box", F_PROC, "#A0A8B0", "Trust boundary (network zone)", "3 3"),
            ("line", None, C4_EDGE, "Connection; dashed: after the cut-over", GHOST_EDGE),
            ("badge", "!", RED, "Risk: no scheduled Keycloak backup"),
            ("chip", "PG", TECH["PG"], "PostgreSQL; PY Python, DK Docker, CD Caddy"),
            ("chip", "AF", TECH["AF"], "Airflow; RE React, OL Marquez, GH GitHub"),
            ("chip", "#468", AMBER, "Transitional, with its retire step")], cols=3)
    title_block(d, "PDDT deployment, ESI and the Windows host", "C4 deployment view")
    return d
# ================================================================ 5. data flow and classification
CLS = {"public": ("#E3F1E6", "#3C8D50", "Public"), "internal": ("#E3EDF8", "#2E6AA6", "Internal"),
       "restricted": ("#FCEBD5", "#C67A1A", "Restricted")}


def dset(d, sid, x, y, w, h, name, sub, cls, cyl=True, caption=None):
    fill, stroke, _ = CLS[cls]
    label = [P(name, 13, True, NAVY), P(sub, 11, False, SLATE)] + ([P(caption, 10, False, SLATE, gap=1)] if caption else [])
    if cyl:
        return d.db(sid, x, y, w, h, label, fill=fill, stroke=stroke, sw=1.75, pad=6)
    return d.box(sid, x, y, w, h, label, fill=fill, stroke=stroke, sw=1.75, pad=6, arc=8)


def egress(d, cx, cy, n):
    s = d.box(d.nid("eg"), cx - 18, cy - 9, 36, 18, [P("E" + str(n), 10, True, WHITE)], fill=NAVY, stroke=NAVY,
              pad=0, arc=9, solid=False)
    s.z = 3


def data_flow_and_classification():
    d = Diagram("data_flow_and_classification",
                "Outside the calibration area, nothing on the validation side enters the estimate",
                "Data lineage in medallion layers, coloured by data class; the published model's inputs (its model "
                "card) as a boundary; truth reaches members only through the sealed release (0039) · as of " + asof("data_flow_and_classification"))
    for sid, x, w, name, hf, hc in [("m_src", 30, 170, "SOURCES", "#EEF2F7", NAVY),
                                    ("m_br", 220, 220, "BRONZE · raw", "#EBD9C3", "#6E4A22"),
                                    ("m_si", 470, 230, "SILVER · conformed", "#E3E6EA", "#4E5862"),
                                    ("m_go", 720, 510, "GOLD · estimates and the release", "#F3E6B5",
                                     "#6B560C"),
                                    ("m_eg", 1250, 320, "EGRESS · leaves the platform", "#EEF2F7", NAVY)]:
        d.lane(sid, x, 90, w, 690, name, "#FBFBFC", header_fill=hf, header_color=hc)
    # estimating side
    dset(d, "sources", 40, 230, 150, 90, "Public sources", "utilities, e-Stat, METI, MLIT, FIT, JMA, JEPX",
         "public", cyl=False)
    dset(d, "bronze", 250, 220, 170, 90, "public_data", "files as ingested", "public")
    dset(d, "silver", 500, 220, 180, 90, "canonical", "node, demand, roster, mesh", "internal")
    dset(d, "gold_lab", 750, 170, 210, 130, "Warehouse estimates", "estimated_demand; champion = current run", "internal",
         caption="(today: lab_data)")
    dset(d, "gold_kn", 1030, 140, 180, 90, "key_numbers.json", "published figures", "public")
    dset(d, "gold_pub", 1030, 260, 180, 110, "pgdt_pub", "the sealed run: the release", "internal")
    dset(d, "gold_exp", 1030, 440, 180, 80, "Exports", "of the sealed run, logged", "internal")
    c4(d, "papers", 1300, 140, 250, 80, "Paper, slides, map", "[Publications]", "figures from key_numbers only",
       kind="ext")
    person(d, "members", 1300, 250, 250, 170, "Members", "DER developers, signed in")
    rel(d, "sources", "bronze", [(190, 265), (250, 265)], "Ingest", "[dt/ingest]", at=(220, 265), maxw=50)
    rel(d, "bronze", "silver", [(420, 265), (500, 265)], "Conform", "[dt/foundation]", at=(460, 265), maxw=70)
    rel(d, "silver", "gold_lab", [(680, 240), (750, 240)], "Estimate", "[dt/engine]", at=(715, 240), maxw=60)
    rel(d, "gold_lab", "gold_kn", [(960, 185), (1030, 185)], "Generate", "[dt/publish]", at=(995, 185), maxw=60)
    rel(d, "gold_lab", "gold_pub", [(960, 290), (1030, 290)], "Load, seal", "[db/pub]", at=(995, 290), maxw=60)
    rel(d, "gold_pub", "gold_exp", [(1120, 370), (1120, 440)], "Export", "[API]", at=(1120, 405), maxw=60)
    rel(d, "gold_kn", "papers", [(1210, 180), (1300, 180)], None, None)
    rel(d, "gold_pub", "members", [(1210, 310), (1300, 310)], None, None)
    rel(d, "gold_exp", "members", [(1210, 480), (1260, 480), (1260, 390), (1300, 390)], None, None)
    egress(d, 1255, 180, 3)
    egress(d, 1255, 310, 1)
    egress(d, 1260, 445, 2)
    # the published model's inputs
    d.box("fence", 220, 390, 780, 30,
          [P("MODEL INPUTS (model card)  ·  outside TEPCO, the published model reads nothing below", 11, True,
             WHITE)],
          fill=NAVY, stroke=NAVY, rounded=False, pad=6, align="left", solid=False)
    d.text("valside", 230, 428, 460, 34,
           [P("Validation side: read to score and to publish, never to estimate.", 11, False, SLATE, italic=True),
            P("Outside TEPCO, truth never enters the estimate.", 11, False, SLATE, italic=True)],
           align="left", solid=False)
    dset(d, "val", 250, 470, 170, 80, "validation", "measured flows, statistics", "public")
    dset(d, "key", 760, 470, 180, 80, "Answer key", "hold-out membership, rules", "restricted")
    c4(d, "validator", 500, 470, 180, 80, "Validator", "[Process: dt/validate]", "scores the estimate",
       kind="infra")
    rel(d, "sources", "val", [(115, 320), (115, 510), (250, 510)], "Ingest truth", "[dt/ingest]",
        at=(115, 420), maxw=70)
    rel(d, "val", "validator", [(420, 510), (500, 510)], "Reads truth", "[SQL]", at=(460, 510), maxw=60)
    rel(d, "key", "validator", [(760, 530), (680, 530)], "Reads the key", "[SQL]", at=(720, 530), maxw=60)
    rel(d, "gold_lab", "validator", [(750, 270), (735, 270), (735, 495), (680, 495)], "Reads estimates",
        "[SQL]", at=(735, 455), maxw=80)
    rel(d, "val", "gold_pub", [(335, 550), (335, 580), (1000, 580), (1000, 340), (1030, 340)],
        "Measured flows are member content (0039)", "[db/pub]", at=(860, 580), maxw=210)
    note(d, "n_key", 500, 620, 300, 80,
         [T("No egress"),
          B("The answer key stays inside the platform.", gap=4)])
    d.text("n_eg", 1270, 470, 290, 290,
           [T("Egress points"),
            B("E1  pages and JSON from the sealed run, through the gateway after login", gap=6),
            B("E2  downloads: exports of the sealed run, each delivery logged", gap=6),
            B("E3  published figures, only from key_numbers.json", gap=6)], align="left", valign="top",
           solid=False)
    key(d, [("box", CLS["public"][0], CLS["public"][1], "Public: public origin or published"),
            ("box", CLS["internal"][0], CLS["internal"][1], "Internal: the team and signed-in members"),
            ("box", CLS["restricted"][0], CLS["restricted"][1], "Restricted: stays inside the platform"),
            ("cyl", WHITE, NAVY, "Dataset: schema, table or file"),
            ("box", WHITE, NODE, "Process"),
            ("line", None, C4_EDGE, "Lineage: job [code]"),
            ("box", NAVY, NAVY, "Boundary: the published model's inputs"),
            ("chip", "E1", NAVY, "Egress point")], cols=3)
    title_block(d, "PDDT data lineage and classes", "Data flow view, medallion layers")
    return d


# ================================================================ 6. scorecard
def well_architected_scorecard():
    d = Diagram("well_architected_scorecard",
                "Reliability is the one red pillar: a restore that works comes first",
                "Self-assessment of PDDT against the six pillars of the AWS Well-Architected Framework; "
                "not an audit \u00b7 as of " + asof("well_architected_scorecard"))
    cols = [("Pillar", 30, 260), ("Status", 290, 140), ("Evidence", 430, 520), ("Next action", 950, 480),
            ("Order", 1430, 140)]
    for name, x, w in cols:
        d.box(d.nid("hd"), x, 100, w, 30, [P(name, 13, True, WHITE)], fill=NAVY, stroke=WHITE, sw=1,
              rounded=False, pad=4, align="left" if name not in ("Status", "Order") else "center", solid=False)
    rows = [("Operational excellence", "run and evolve the system", "a",
             "Delivery and CI are mainstream. Watching exists: Healthchecks pings for the host jobs and the members' site, "
             "Grafana, an OTel collector; the watchdog pings its own checks there every 10 minutes. Missing: on-call rules and SLOs.",
             "On-call rules and SLOs on the one alerting path; carry out decision " + dec("0049") + "; then the front-end upgrades.",
             [2, 3, 5]),
            ("Security", "protect data and systems", "a",
             "Good: loopback binds, a login in front of all data. Gaps: secrets in files, no scheduled Keycloak "
             "backup.",
             "Move secrets into a secret store; schedule a Keycloak backup.", [4]),
            ("Reliability", "recover from failure", "r",
             "The restore drill failed twice; every backup sits on the same machine.",
             "Pass a restore drill; keep a copy off this host.", [1]),
            ("Performance efficiency", "use resources well", "g",
             "Fit for the demo scale on one host.", "Re-assess at the next scale step.", []),
            ("Cost optimisation", "avoid needless cost", "g",
             "Zero spend: open source on one on-prem host.",
             "Revisit with the cloud or IaC decision, due before April 2027.", []),
            ("Sustainability", "limit environmental impact", "n",
             "Not assessed.", "Assess with the hosting decision.", [])]
    st = {"g": (GREEN, P_GREEN, "Green"), "a": (AMBER, P_AMBER, "Amber"), "r": (RED, P_RED, "Red"),
          "n": (GREY, "#F2F4F7", "Not assessed")}
    for i, (pil, sub, s_, ev, act, order) in enumerate(rows):
        y = 130 + i * 90
        band = WHITE if i % 2 else "#F7F9FB"
        for _name, x, w in cols:
            d.box(d.nid("cell"), x, y, w, 90, [], fill=band, stroke=LIGHTGREY, sw=1, rounded=False, solid=False)
        d.text(d.nid("pil"), 40, y + 10, 240, 70, [P(pil, 13, True, NAVY), P(sub, 11, False, SLATE)],
               align="left")
        c, f, word = st[s_]
        d.box(d.nid("st"), 310, y + 30, 100, 30, [P(word, 12, True, c)], fill=f, stroke=c, sw=1.75, pad=2, arc=15)
        d.text(d.nid("ev"), 440, y + 10, 500, 70, [P(ev, 11, False, NAVY)], align="left")
        d.text(d.nid("ac"), 960, y + 10, 460, 70, [P(act, 11, False, NAVY)], align="left")
        for j, n in enumerate(order):
            d.badge(1500 - (len(order) - 1) * 14 + j * 28, y + 45, n, r=12)
    legend_frame(d, 30, 680, 1540, 100, "Order of work, across the pillars")
    work = ["Restore drill: make a restore pass, with a copy off this host (Reliability)",
            "Decision " + dec("0049") + ": one source for each kind of fact (Operational excellence)",
            "On-call rules and SLOs on the one alerting path (Operational excellence)",
            "Secrets in a secret store, and a scheduled Keycloak backup (Security)",
            "Front-end upgrades: no Storybook (Operational excellence)"]
    for i, t_ in enumerate(work):
        c_, r_ = divmod(i, 3)
        bx, by = 42 + c_ * 770, 706 + r_ * 23
        d.badge(bx + 10, by + 9, i + 1, r=10)
        d.text(d.nid("ow"), bx + 28, by, 730, 20, [P(t_, 11, False, NAVY)], align="left", solid=False)
    key(d, [("box", P_GREEN, GREEN, "Green: meets the pillar's practice for this scale"),
            ("box", P_AMBER, AMBER, "Amber: partly; a known gap"),
            ("box", P_RED, RED, "Red: a gap that risks the data or the service"),
            ("box", "#F2F4F7", GREY, "Not assessed"),
            ("badge", "1", NAVY, "Order of work, 1 first")], cols=2, w=1160)
    title_block(d, "PDDT Well-Architected scorecard", "Assessment: AWS Well-Architected, six pillars")
    return d




# ================================================================ 7. API components
def c4_l3_api_components():
    """The API container, one level down, drawn from dt/api (main.py, app.py, tokens.py, audience.py, disclose.py,
    store.py, routes/, the *_export.py builders) and dt/disclosure."""
    d = Diagram("c4_l3_api_components",
                "One middleware stands in front of every route; the API reaches pgdt_pub only through three roles",
                "C4 level 3, components of the API container (FastAPI, dt/api), the members' boundary; routes "
                "grouped by feature · as of " + asof("c4_l3_api_components"))
    api = M["containers"]["api"]
    d.zone("bound", 300, 110, 890, 660, "", NAVY, dash="8 5", sw=1.5, size=11)
    d.text("bound_t", 310, 748, 300, 18, [P(f"{api['name']}  [Container: {api['technology']}, dt/api]", 11, True,
                                            NAVY)], align="left", solid=False)
    # outside the container
    E(d, "web", 40, 130, 210, 90)
    E(d, "gateway", 40, 330, 210, 90)
    E(d, "keycloak", 40, 550, 210, 90)
    E(d, "pub_db", 1270, 280, 260, 170, pad=10)
    E(d, "export_dir", 1270, 500, 260, 90, pad=6)
    E(d, "audit_record", 1270, 640, 260, 100, pad=6)
    # column 1: the request path
    d.text("flow", 340, 140, 240, 130,
           [P("Every request: the token is verified, the audience set, the route run, what a member may not see "
              "removed, and the request logged. A request whose log row cannot be written is refused.", 11, False,
              SLATE, italic=True)], align="left", valign="top", solid=False)
    E(d, "api_middleware", 340, 320, 240, 110)
    E(d, "api_tokens", 340, 540, 240, 90)
    # column 2: the routes, in groups
    E(d, "api_checks", 640, 130, 220, 70, pad=4)
    routes = [("api_meta", 220), ("api_catalogue", 310), ("api_stations", 400), ("api_areas", 490),
              ("api_exports", 580)]
    for sid, y in routes:
        E(d, sid, 640, y, 220, 80, pad=4)
    # column 3: the store, the builders, the policy
    E(d, "api_store", 960, 300, 180, 130)
    E(d, "api_builders", 960, 500, 180, 90)
    E(d, "api_policy", 960, 640, 180, 100)
    # the request path
    Rl(d, "web_calls_api", [(145, 220), (145, 330)], at=(145, 275), maxw=140)
    Rl(d, "gateway_mw", [(250, 375), (340, 375)], at=(295, 375), maxw=80)
    Rl(d, "mw_tokens", [(460, 430), (460, 540)], at=(460, 485), maxw=120)
    Rl(d, "tokens_keycloak", [(340, 595), (250, 595)], at=(295, 595), maxw=70)
    bus = {}
    for sid, y in [("api_checks", 130)] + routes:
        ym = y + 35 if sid == "api_checks" else y + 40
        bus[sid] = Rl(d, "mw_routes", [(580, 375), (610, 375), (610, ym), (640, ym)], tgt=sid, label=False,
                      dash=GHOST_EDGE if sid == "api_checks" else None)
    # each bus label sits where only one line of its bus runs (the check routes' and the meta routes')
    rel_label(d, "mw_routes", 590, 197, 40, 30, bus["api_checks"])
    for sid, y in routes:
        bus[sid + "_s"] = Rl(d, "routes_store", [(860, y + 40), (910, y + 40), (910, 365), (960, 365)], src=sid,
                             label=False)
    rel_label(d, "routes_store", 890, 290, 40, 30, bus["api_meta_s"])
    Rl(d, "exports_policy", [(860, 650), (960, 650)], at=(910, 650), maxw=86)
    Rl(d, "store_builders", [(1050, 430), (1050, 500)], at=(1050, 465), maxw=120)
    # the four roles to pgdt_pub, and the files
    for y, rid in [(312, "store_member_view"), (350, "store_internal_view"), (388, "store_access_log"),
                   (426, "store_scenario_runs")]:
        Rl(d, rid, [(1140, y), (1270, y)], at=(1205, y), maxw=124)
    Rl(d, "builders_files", [(1140, 545), (1270, 545)], at=(1205, 545), maxw=124)
    Rl(d, "policy_audit", [(1140, 690), (1270, 690)], at=(1205, 690), maxw=124)
    d.text("scope", 1270, 130, 290, 110,
           [P("Not shown: the dbt manifest the catalogue reads (PGDT_DBT_MANIFEST), the OpenAPI contract "
              "(openapi.yaml) and uvicorn. The member and internal views differ only in role and in what the "
              "middleware removes.", 11, False, SLATE, italic=True)], align="left", valign="top", solid=False)
    key(d, [K_CONT, K_DB,
            ("box", C4_COMP, "#5D82A8", "Component [Component: module]"),
            ("box", WHITE, GREY, "Not built yet (decision 0049)", "5 4"),
            ("cyl", WHITE, NODE, "Infrastructure: files outside the working tree"),
            ("zone", "none", NAVY, "API container boundary", "8 5"), K_REL], cols=3)
    title_block(d, "PDDT API components", "C4 level 3: components")
    return d


# ================================================================ 8. web components
def c4_l3_web_components():
    """The web application, one level down, drawn from web/src (main.tsx, App.tsx, modules.ts, auth/, shell/, pages/,
    regions/, components/MapView.tsx, state/, data/, i18n/) and docs/architecture/frontend.md."""
    d = Diagram("c4_l3_web_components",
                "The page signs in first, then draws; every server read goes through one generated client",
                "C4 level 3, components of the web application (web/src), in the member's browser · as of "
                + asof("c4_l3_web_components"))
    web = M["containers"]["web"]
    d.zone("bound", 280, 220, 950, 480, "", NAVY, dash="8 5", sw=1.5, size=11)
    d.text("bound_t", 900, 678, 320, 18, [P(f"{web['name']}  [Container: {web['technology']}]", 11, True, NAVY)],
           align="right", solid=False)
    # outside the container
    E(d, "member", 40, 90, 200, 120)
    E(d, "keycloak", 310, 100, 180, 90, pad=4)
    E(d, "product_copy", 790, 100, 180, 90, pad=4)
    E(d, "api", 30, 560, 180, 100)
    E(d, "gateway", 1330, 570, 230, 90, pad=4)
    E(d, "openapi_contract", 310, 720, 180, 60, pad=4, desc=False)
    # inside: start-up, the screens, the data and state
    cols = [310, 550, 790, 1030]
    rows = [250, 410, 570]
    grid = [["web_boot", "web_gate", "web_i18n", None],
            ["web_nav", "web_shell", "web_pages", "web_regions"],
            ["web_client", "web_hooks", "web_state", "web_map"]]
    for r_, row in enumerate(grid):
        for c_, eid in enumerate(row):
            if eid:
                E(d, eid, cols[c_], rows[r_], 180, 90, pad=4)
    Rl(d, "member_opens", [(140, 210), (140, 295), (310, 295)], at=(140, 250), maxw=100)
    Rl(d, "boot_signs_in", [(400, 250), (400, 190)], at=(400, 220), maxw=160)
    Rl(d, "boot_renders", [(490, 295), (550, 295)], at=(520, 295), maxw=50)
    Rl(d, "gate_i18n", [(730, 295), (790, 295)], at=(760, 295), maxw=50)
    Rl(d, "copy_i18n", [(880, 190), (880, 250)], at=(880, 220), maxw=160)
    Rl(d, "boot_token", [(310, 320), (290, 320), (290, 600), (310, 600)], at=(290, 375), maxw=110)
    Rl(d, "gate_pages", [(690, 340), (690, 375), (860, 375), (860, 410)], at=(775, 375), maxw=90)
    Rl(d, "pages_shell", [(790, 455), (730, 455)], at=(760, 455), maxw=50)
    Rl(d, "shell_nav", [(550, 455), (490, 455)], at=(520, 455), maxw=50)
    Rl(d, "pages_regions", [(970, 455), (1030, 455)], at=(1000, 455), maxw=50)
    Rl(d, "regions_map", [(1120, 500), (1120, 570)], at=(1120, 535), maxw=60)
    Rl(d, "regions_state", [(1060, 500), (1060, 535), (900, 535), (900, 570)], at=(980, 535), maxw=60)
    Rl(d, "pages_hooks", [(810, 500), (810, 520), (640, 520), (640, 570)], at=(725, 520), maxw=90)
    Rl(d, "hooks_client", [(550, 615), (490, 615)], at=(520, 615), maxw=50)
    Rl(d, "client_api", [(310, 640), (210, 640)], at=(260, 640), maxw=90)
    Rl(d, "contract_client", [(400, 720), (400, 660)], at=(400, 690), maxw=120)
    Rl(d, "map_basemap", [(1210, 615), (1330, 615)], at=(1270, 615), maxw=110)
    d.text("scope", 1290, 110, 270, 150,
           [P("Not shown: the fixtures the data chooser (data/index.ts) serves when VITE_API_URL is unset, the "
              "charts (ECharts) inside the regions, and the development harness. frontend.md names the files of "
              "each component.", 11, False, SLATE, italic=True)], align="left", valign="top", solid=False)
    key(d, [K_PERSON, K_CONT,
            ("box", C4_COMP, "#5D82A8", "Component [Component: files under web/src]"),
            ("box", WHITE, NODE, "Infrastructure: files in the repository"),
            ("zone", "none", NAVY, "Web app container boundary", "8 5"), K_REL], cols=3)
    title_block(d, "PDDT web app components", "C4 level 3: components")
    return d


# ================================================================ 9. model and scenario platform components
def _zone_title(d, sid, x, y, eid, align="left"):
    """the name and [Container: technology] of the container a boundary encloses, in two lines, from the model."""
    f = fact(eid, d)
    d.text(sid, x, y, 280, 30, [P(f["name"], 11, True, NAVY), P(f"[Container: {f['technology']}]", 10, False, SLATE)],
           align=align, valign="top", solid=False)


def c4_l3_model_and_scenario_platform():
    """The model and scenario platform one level down (decisions 0080 and 0081): the DAGs in Airflow, a model package and the scenario engine,
    with MLflow above them and the stores each result is written to and read from."""
    d = Diagram("c4_l3_model_and_scenario_platform",
                "Every model and scenario run is logged in MLflow; a scenario is a delta on the champion's base case",
                "C4 level 3, the components of the model and scenario platform under decisions 0080 and 0081, and the stores each "
                "result is written to and read from · as of " + asof("c4_l3_model_and_scenario_platform"))
    # above: who moves the champion, what retires, MLflow across the top; the API and the scenario registry
    E(d, "approval", 40, 90, 240, 70)
    E(d, "engine_registry", 340, 90, 240, 70)
    E(d, "mlflow", 40, 200, 1000, 60)
    E(d, "api", 1080, 90, 160, 70)
    E(d, "scenario_registry", 1300, 90, 260, 70)
    # Airflow: the DAGs
    d.zone("z_af", 40, 280, 1160, 170, "", NAVY, dash="8 5", sw=1.5)
    _zone_title(d, "z_af_t", 48, 283, "airflow")
    E(d, "estimate_run", 60, 330, 180, 100)
    E(d, "evaluation_harness", 300, 330, 190, 100)
    E(d, "training_pipeline", 550, 330, 160, 100)
    E(d, "promotion_gate", 770, 330, 200, 100)
    E(d, "scenario_run", 1030, 330, 150, 100)
    # a model package
    d.zone("z_mp", 40, 460, 750, 190, "", NAVY, dash="8 5", sw=1.5)
    _zone_title(d, "z_mp_t", 502, 463, "engine", align="right")
    E(d, "model_pyfunc", 100, 510, 160, 100)
    E(d, "model_estimator", 360, 510, 170, 100)
    E(d, "model_features", 600, 510, 170, 100)
    # the scenario engine
    d.zone("z_se", 800, 460, 440, 310, "", NAVY, dash="8 5", sw=1.5)
    _zone_title(d, "z_se_t", 808, 463, "scenario_engine")
    E(d, "base_case_resolver", 840, 510, 180, 100)
    E(d, "scenario_spec", 1090, 510, 140, 100)
    E(d, "scenario_delta", 840, 660, 170, 90)
    E(d, "modification_types", 1090, 660, 140, 90)
    # the stores each result is written to and read from
    E(d, "warehouse_db", 40, 690, 740, 80, chips_at="right")
    E(d, "pub_db", 1260, 220, 300, 80)
    E(d, "dbt", 1260, 370, 140, 100, pad=4)
    E(d, "headroom_loader", 1420, 370, 140, 100, pad=4)
    E(d, "scenario_results", 1260, 530, 300, 90)

    # what MLflow records, and who moves the champion
    Rl(d, "release_promotes", [(160, 160), (160, 200)], at=(160, 180), maxw=230)
    Rl(d, "registry_mirrors", [(460, 160), (460, 200)], at=(460, 180), maxw=230)
    Rl(d, "estimate_resolves", [(230, 330), (230, 260)], at=(230, 295), maxw=110)
    Rl(d, "harness_logs", [(470, 330), (470, 260)], at=(470, 295), maxw=120)
    Rl(d, "gate_registers", [(880, 330), (880, 260)], at=(880, 295), maxw=120)
    Rl(d, "base_case_mlflow", [(1000, 510), (1000, 260)], at=(1000, 295), maxw=96)
    # training: the training pipeline scores, gates and fits
    Rl(d, "training_scores", [(550, 380), (490, 380)], at=(520, 380), maxw=56)
    Rl(d, "training_gates", [(710, 380), (770, 380)], at=(740, 380), maxw=56)
    Rl(d, "training_fit", [(590, 430), (590, 455), (430, 455), (430, 510)], at=(510, 455), maxw=120)
    # batch inference: estimate_run runs the champion's predict
    Rl(d, "estimate_predicts", [(200, 430), (200, 510)], at=(200, 470), maxw=96)
    Rl(d, "estimate_writes", [(75, 430), (75, 690)], at=(75, 640), maxw=120)
    Rl(d, "pyfunc_estimator", [(260, 560), (360, 560)], at=(310, 560), maxw=90)
    Rl(d, "estimator_features", [(530, 560), (600, 560)], at=(565, 560), maxw=62)
    Rl(d, "features_read", [(640, 610), (640, 690)], at=(640, 650), maxw=130)
    # a scenario: the API registers its spec and starts the run; the engine applies the delta to the base case
    Rl(d, "api_registers", [(1240, 110), (1300, 110)], at=(1270, 110), maxw=56)
    Rl(d, "api_starts_run", [(1160, 160), (1160, 330)], at=(1160, 245), maxw=130)
    Rl(d, "api_reads_pub", [(1240, 150), (1270, 150), (1270, 220)], at=(1270, 185), maxw=200)
    Rl(d, "scenario_run_engine", [(1150, 430), (1150, 510)], at=(1150, 470), maxw=120)
    Rl(d, "spec_base_case", [(1090, 560), (1020, 560)], at=(1055, 560), maxw=62)
    Rl(d, "spec_types", [(1160, 610), (1160, 660)], at=(1160, 635), maxw=130)
    Rl(d, "base_case_delta", [(925, 610), (925, 660)], at=(925, 635), maxw=130)
    Rl(d, "delta_applies", [(1010, 705), (1090, 705)], at=(1050, 705), maxw=72)
    Rl(d, "base_case_reads", [(840, 590), (810, 590), (810, 730), (780, 730)], at=(810, 640), maxw=56)
    Rl(d, "delta_writes", [(990, 750), (990, 760), (1420, 760), (1420, 620)], at=(1420, 700), maxw=150)
    # where the results are read and served
    Rl(d, "dbt_reads_results", [(1320, 470), (1320, 530)], at=(1320, 498), maxw=120)
    Rl(d, "dbt_serves", [(1320, 370), (1320, 300)], at=(1320, 333), maxw=110)
    Rl(d, "headroom_loads", [(1490, 370), (1490, 300)], at=(1490, 333), maxw=110)
    key(d, [K_CONT, ("box", C4_COMP, "#5D82A8", "Component [Component: module]"), K_CHANGES, K_NEW, K_RETIRES, K_DEC,
            K_DEC_PROPOSED, K_REL, K_REL_NEW, K_REL_RETIRES, ("zone", "none", NAVY, "Container boundary", "8 5")], cols=4)
    title_block(d, "PDDT model and scenario platform", "C4 level 3: components (target)")
    return d


# ================================================================ 10. environments and promotion
def c4_environments_and_promotion():
    d = Diagram("c4_environments_and_promotion",
                "One image per merge: staging gets it at once, prod only after an approval",
                "Environments and promotion on the one host: dev, staging (18443) and prod (8443); dashed = not "
                "built yet, numbered by the slice of decision 0051 that builds it · as of "
                + asof("c4_environments_and_promotion"))
    stg = fmt_binds(instance("staging")["binds"])
    lan_port = instance("gateway_lan")["binds"][0].rsplit(":", 1)[1]
    for sid, x, w, label in [("z_dev", 30, 310, "DEV · a worktree and CI"),
                             ("z_build", 350, 300, "BUILD ONCE · per merge to main"),
                             ("z_stg", 670, 340, "STAGING · " + stg),
                             ("z_gate", 1020, 150, "GATE"),
                             ("z_prod", 1190, 380, f"PROD · members' site, LAN :{lan_port}")]:
        d.zone(sid, x, 100, w, 490, label, SLATE, dash="8 5")
    d.zone("z_data", 30, 610, 1540, 160, "DATA · one set of databases for every environment today", SLATE,
           dash="8 5")
    # dev
    E(d, "worktree", 50, 140, 260, 80)
    E(d, "ci_gates", 50, 280, 260, 80)
    E(d, "main_branch", 50, 420, 260, 70)
    Rl(d, "wt_ci", [(180, 220), (180, 280)], at=(180, 250), maxw=160)
    Rl(d, "ci_main", [(180, 360), (180, 420)], at=(180, 390), maxw=160)
    # build once
    E(d, "registry", 370, 140, 250, 90)
    E(d, "image_store", 370, 270, 250, 100)
    E(d, "build_job", 370, 410, 250, 100)
    Rl(d, "main_build", [(310, 455), (370, 455)], at=(340, 455), maxw=50)
    Rl(d, "build_store", [(495, 410), (495, 370)], at=(495, 390), maxw=110)
    Rl(d, "store_registry", [(495, 270), (495, 230)], at=(495, 250), maxw=110)
    d.text("asis_build", 370, 520, 260, 64,
           [P("Since slice 3 (2026-11-25) staging runs each merge's digests; the old stack pgdt_gateway_dryrun and "
              "api_demo are retired. Prod runs grid-0.6.0 until slice 4.", 11, False, SLATE, italic=True)],
           align="left", valign="top", solid=False)
    # staging
    E(d, "stakeholders", 720, 130, 220, 130)
    E(d, "staging_stack", 700, 300, 260, 70)
    E(d, "staging_record", 760, 400, 200, 70, pad=4)
    E(d, "staging_api", 700, 500, 260, 70)
    Rl(d, "stakeholders_walk", [(830, 260), (830, 300)], at=(830, 280), maxw=120)
    Rl(d, "staging_api_route", [(720, 370), (720, 500)], at=(720, 435), maxw=30)
    Rl(d, "store_staging", [(620, 335), (700, 335)], at=(660, 335), maxw=70)
    # gate
    E(d, "approval", 1030, 300, 130, 130)
    Rl(d, "staging_promote", [(960, 335), (1030, 335)], at=(995, 335), maxw=60)
    # prod: the stack's bind is the deployment instance's
    E(d, "member", 1270, 130, 220, 130)
    pf = fact("prod_stack", d)
    s = c4(d, "prod_stack", 1210, 300, 340, 80, pf["name"], tag_of(pf),
           fmt_binds(instance("gateway_lan")["binds"]) + "; " + pf["description"])
    s.model = "prod_stack"
    E(d, "prod_config", 1210, 400, 340, 70)
    Rl(d, "prod_config_stack", [(1500, 400), (1500, 380)])
    E(d, "prod_release", 1210, 500, 340, 80)
    Rl(d, "member_site", [(1380, 260), (1380, 300)], at=(1380, 280), maxw=140)
    Rl(d, "approval_deploys", [(1095, 430), (1095, 545), (1210, 545)], at=(1095, 490), maxw=96)
    # rollback: the previous digest, from the registry, above the boxes
    Rl(d, "rollback", [(495, 140), (495, 125), (1560, 125), (1560, 560), (1550, 560)], at=(930, 125), maxw=160)
    # data
    E(d, "warehouse_db", 50, 640, 260, 110)
    risk(d, 60, 650)
    E(d, "migration_step", 370, 650, 250, 90)
    E(d, "pub_db", 700, 640, 260, 110)
    risk(d, 710, 650)
    E(d, "prod_pub", 1210, 640, 340, 110)
    Rl(d, "wt_warehouse", [(50, 180), (40, 180), (40, 690), (50, 690)], at=(40, 570), maxw=70)
    Rl(d, "migration_warehouse", [(370, 695), (310, 695)], at=(340, 695), maxw=50)
    Rl(d, "migration_pub", [(620, 695), (700, 695)], at=(660, 695), maxw=50)
    Rl(d, "staging_api_pub", [(830, 570), (830, 640)], at=(830, 605), maxw=130)
    Rl(d, "prod_pub_read", [(1210, 360), (1180, 360), (1180, 690), (960, 690)], at=(1070, 690), maxw=150)
    # slice chips: green where decision 0051 records the slice as done
    done = set(M["decisions"]["0051"]["slices_done"])
    for _sid, b in list(d.byid.items()):
        m = getattr(b, "model", None)
        if m in M["environments"] and "slice" in M["environments"][m]:
            n = M["environments"][m]["slice"]
            chip(d, b.x + 8, b.y - 9, str(n), fill=GREEN if n in done else HL)
    n = M["relations"]["rollback"]["slice"]
    chip(d, 1100, 117, str(n), fill=GREEN if n in done else HL)
    key(d, [K_PERSON,
            ("box", C4_CONT, "#3A78B5", "Runs today, or defined in Git"),
            ("box", WHITE, GREY, "Not built yet", "5 4"),
            ("chip", "4", HL, "Slice of decision 0051 that builds it"),
            ("chip", "1", GREEN, "Slice of decision 0051 that is done"),
            ("line", None, C4_EDGE, "Flow today: verb [mechanism]"),
            ("line", None, C4_EDGE, "Flow not built yet", GHOST_EDGE),
            ("line", None, ROLLBACK, "Rollback path", "7 4"),
            ("zone", "none", SLATE, "Environment", "8 5"),
            ("badge", "!", RED, "Risk: one database for every environment")], cols=4)
    title_block(d, "PDDT environments and promotion", "C4 deployment view: environments")
    return d


ALL = [c4_l1_system_context, c4_l2_containers_as_is, c4_l2_containers_to_be, c4_l3_api_components,
       c4_l3_web_components, c4_l3_model_and_scenario_platform, c4_deployment, data_flow_and_classification,
       well_architected_scorecard, c4_environments_and_promotion]
# DIAGRAMS-END

if __name__ == "__main__":
    only = [a for a in sys.argv[1:] if not a.startswith("--")]
    for fn in ALL:
        dg = fn()
        if not only or dg.name in only:
            emit(dg, png="--png" in sys.argv)
