"""
Draw the "RAFT on the Servers + Structured p2p" architecture diagram.

Pure Python (no dependencies) -> writes raft_architecture.svg
Optional PNG export:  pip install cairosvg   (then PNG is written too)

Run:  python3 architecture.py
"""
import math

W, H = 1600, 1100          # canvas size (px)
FONT = "Inter, Helvetica, Arial, sans-serif"
parts = []                 # SVG elements are collected here


# ---------------------------------------------------------------- primitives
def add(s):
    parts.append(s)


def text(x, y, s, size=16, weight=400, anchor="middle", color="#1e293b"):
    s = s.replace("&", "&amp;").replace("<", "&lt;")
    add(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
        f'text-anchor="{anchor}" fill="{color}">{s}</text>')


def line(x1, y1, x2, y2, arrow=False, color="#334155", w=2):
    m = ' marker-end="url(#arr)"' if arrow else ''
    add(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" '
        f'stroke-width="{w}" stroke-linecap="round"{m}/>')


# ---------------------------------------------------------------- components
def note(x, y, w, h, header, items):
    """Yellow sticky-note card. items = list of items, each a list of lines."""
    add(f'<g filter="url(#sh)"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" '
        f'fill="#FFF8DB" stroke="#E9C46A" stroke-width="1.5"/></g>')
    # header bar
    add(f'<rect x="{x}" y="{y}" width="{w}" height="46" rx="10" fill="#FBE7A1"/>')
    add(f'<rect x="{x}" y="{y+36}" width="{w}" height="10" fill="#FBE7A1"/>')
    add(f'<line x1="{x}" y1="{y+46}" x2="{x+w}" y2="{y+46}" stroke="#E9C46A" stroke-width="1.5"/>')
    text(x + 18, y + 29, header, 17, 700, "start", "#5b4a12")
    # numbered list
    cy = y + 78
    for i, lines in enumerate(items, 1):
        text(x + 20, cy, f"{i}.", 16, 600, "start", "#8a6d1a")
        for j, ln in enumerate(lines):
            text(x + 44, cy + j * 22, ln, 16, 500, "start", "#334155")
        cy += 22 * len(lines) + 10


def server(cx, cy, label_lines, leader=False):
    """Rounded server box centred at (cx, cy)."""
    w, h = 180, 92
    fill = "#1D4E89" if leader else "#3B82C4"
    add(f'<g filter="url(#sh)"><rect x="{cx-w/2}" y="{cy-h/2}" width="{w}" height="{h}" '
        f'rx="12" fill="{fill}"/></g>')
    n = len(label_lines)
    for i, l in enumerate(label_lines):
        text(cx, cy + 6 + (i - (n - 1) / 2) * 22, l, 18, 700, "middle", "#ffffff")


def p2p_cluster(cx, cy, R, r, n=5):
    """n peers on a circle, fully connected (mesh). Returns outer radius."""
    pts = [(cx + R * math.cos(math.radians(-90 + 360 / n * k)),
            cy + R * math.sin(math.radians(-90 + 360 / n * k))) for k in range(n)]
    outer = R + r + 14
    add(f'<circle cx="{cx}" cy="{cy}" r="{outer}" fill="#EFF6FF" stroke="#BFDBFE" '
        f'stroke-width="1.5" stroke-dasharray="5 5"/>')
    for i in range(n):
        for j in range(i + 1, n):
            line(*pts[i], *pts[j], color="#64748b", w=1.6)
    for x, y in pts:
        add(f'<circle cx="{x}" cy="{y}" r="{r}" fill="#7DB9EA" stroke="#2563A8" stroke-width="2"/>')
    return outer


# ---------------------------------------------------------------- build diagram
def build():
    add(f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="{FONT}">
<defs>
  <marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" orient="auto-start-reverse">
    <path d="M0,0 L10,5 L0,10 z" fill="#334155"/>
  </marker>
  <filter id="sh" x="-10%" y="-10%" width="120%" height="130%">
    <feDropShadow dx="0" dy="3" stdDeviation="4" flood-color="#0f172a" flood-opacity="0.12"/>
  </filter>
  <pattern id="dots" width="24" height="24" patternUnits="userSpaceOnUse">
    <circle cx="2" cy="2" r="1.1" fill="#e2e8f0"/>
  </pattern>
</defs>
<rect width="{W}" height="{H}" fill="#ffffff"/>
<rect width="{W}" height="{H}" fill="url(#dots)"/>''')

    # RAFT server group
    gx, gy, gw, gh = 615, 345, 640, 330
    add(f'<rect x="{gx}" y="{gy}" width="{gw}" height="{gh}" rx="18" fill="#F8FAFC" '
        f'stroke="#94A3B8" stroke-width="1.5" stroke-dasharray="8 6"/>')
    text(gx + gw, gy - 16, "RAFT on the Servers", 26, 600, "end", "#0f172a")

    L, F1, F2 = (935, 425), (735, 590), (1135, 590)
    line(L[0] - 90, L[1] + 30, F1[0] + 30, F1[1] - 50, arrow=True)
    line(L[0] + 90, L[1] + 30, F2[0] - 30, F2[1] - 50, arrow=True)
    server(*L, ["Leader", "server"], leader=True)
    server(*F1, ["followerserver"])
    server(*F2, ["followerserver"])
    text(935, 590, "Each server manages multiple", 13, 500, "middle", "#475569")
    text(935, 608, "rooms", 13, 500, "middle", "#475569")

    # server-side notes
    note(330, 40, 240, 275, "Information stored:",
         [["Room capacity"], ["Code"], ["Host"], ["Ongoing/ complete"],
          ["Time started/ finished"], ["Room key"]])
    note(590, 40, 270, 275, "Functionality:",
         [["Generate the room", "with the puzzle"],
          ["Generate also the", "unique key for the", "room"],
          ["Keep track of", "heartbeats"]])
    line(F1[0] - 20, F1[1] - 48, 588, 328, arrow=True)

    # p2p rooms
    c1 = (300, 600);  o1 = p2p_cluster(*c1, 62, 20)
    line(F1[0] - 90, F1[1] + 10, c1[0] + o1, c1[1] + 4)

    c2 = (1430, 600); o2 = p2p_cluster(*c2, 100, 30)
    line(F2[0] + 90, F2[1] + 6, c2[0] - o2, c2[1])

    c3 = (585, 875);  o3 = p2p_cluster(*c3, 100, 30)
    line(F1[0] - 10, F1[1] + 46, c3[0] + 98, c3[1] - 98)
    text(c3[0], c3[1] + o3 + 28, "Structured p2p", 17, 600, "middle", "#1e293b")

    # callout
    ax, ay = 790, 835
    add(f'<rect x="{ax}" y="{ay}" width="420" height="96" rx="10" fill="#ffffff" '
        f'stroke="#CBD5E1" stroke-width="1.5"/>')
    add(f'<rect x="{ax}" y="{ay}" width="5" height="96" fill="#3B82C4"/>')
    for i, s in enumerate(["Leader chosen with BULLY",
                           "heartbeat signals to each other to signal if active",
                           "Game state is contained here"]):
        text(ax + 22, ay + 30 + i * 24, s, 15, 500, "start", "#334155")

    # room-side note
    note(70, 845, 300, 200, "Functionality in the room:",
         [["verify solution"], ["Start new game"],
          ["Handle joins/ leaves", "automatically(host)"]])
    line(c3[0] - 100, c3[1] + 70, 378, 945, arrow=True)

    add('</svg>')
    return "\n".join(parts)


if __name__ == "__main__":
    svg = build()
    with open("raft_architecture.svg", "w", encoding="utf-8") as f:
        f.write(svg)
    print("wrote raft_architecture.svg")
    try:
        import cairosvg
        cairosvg.svg2png(bytestring=svg.encode(), write_to="raft_architecture.png", scale=2)
        print("wrote raft_architecture.png")
    except ImportError:
        print("(pip install cairosvg to also export PNG)")