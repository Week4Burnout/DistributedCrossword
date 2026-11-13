"""
Generate the architecture overview diagram (architecture_overview.svg).

Pure Python, no dependencies.

    python3 generate_overview.py

Edit the CONFIG section below to change the figure (number of server nodes,
which one is the Raft leader, rooms and their players, labels), then run the
script again. Positions and arrows are computed automatically.
"""

# =============================================================== CONFIG

OUTPUT_FILE = "architecture_overview.svg"

# Server nodes in the Raft cluster, left to right.
# role: "leader" or "follower"
SERVERS = [
    {"name": "Server node 1", "role": "follower"},
    {"name": "Server node 2", "role": "leader"},
    {"name": "Server node 3", "role": "follower"},
]

# Lines shown under the Raft role in every server box.
SERVER_DETAILS = ["Room manager", "Room table copy"]

# Rooms, left to right.
# players: number of players including the host (2-6)
# manager: index in SERVERS of the node that manages the room (0 = first)
ROOMS = [
    {"name": "Room A", "players": 4, "manager": 0},
    {"name": "Room B", "players": 3, "manager": 2},
]

ROOM_SUBTITLE = "P2P mesh, CRDT state"
# Box labels: either a plain string ("Load balancer") for a title only,
# or a pair ("Clients", "Downloaded app") for a title and a subtitle.
CLIENT_LABEL = ("Clients", "Downloaded app")
LOAD_BALANCER_LABEL = "Load balancer"

# Text next to the arrow from the load balancer to the server layer.
# Use "" for no text.
LOAD_BALANCER_ARROW_LABEL = ""
SERVER_LAYER_TITLE = "Server layer (Raft cluster)"

LEGEND = [
    ("host", "Room host (elected with Bully)"),
    ("heartbeat", "Heartbeats from host to its room manager"),
    ("raft", "Raft log replication from leader to followers"),
]

# =============================================================== STYLE

FONT = "Helvetica, Arial, sans-serif"

COLORS = {
    "text": "#2C2C2A",
    "text_muted": "#5F5E5A",
    "gray_fill": "#F1EFE8", "gray_stroke": "#5F5E5A", "gray_text": "#444441",
    "purple_fill": "#EEEDFE", "purple_stroke": "#534AB7", "purple_text": "#3C3489",
    "teal_fill": "#E1F5EE", "teal_stroke": "#0F6E56", "teal_text": "#085041",
    "coral_fill": "#FAECE7", "coral_stroke": "#993C1D", "coral_text": "#712B13",
    "heartbeat": "#D85A30",
    "box_fill": "#FFFFFF", "box_stroke": "#888780",
    "mesh": "#888780",
}

MARGIN = 40            # outer margin of the canvas
SERVER_W, SERVER_H = 160, 110
SERVER_GAP = 30
ROOM_W, ROOM_H = 290, 190
ROOM_GAP = 20
PLAYER_R = 20          # radius of a player circle

# Vertical layout (y coordinates)
TOP_Y = 40             # clients and load balancer
SERVER_LAYER_Y = 120   # top of the server layer container
SERVER_BOX_Y = 190     # top of the server boxes
SERVER_LAYER_H = 200
ROOMS_Y = SERVER_LAYER_Y + SERVER_LAYER_H + 60
LEGEND_Y = ROOMS_Y + ROOM_H + 25
LEGEND_STEP = 20

# =============================================================== SVG HELPERS

parts = []


def add(element):
    parts.append(element)


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=12, weight=400, anchor="middle", color=None):
    color = color or COLORS["text_muted"]
    add(f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" dominant-baseline="central" '
        f'font-size="{size}" font-weight="{weight}" fill="{color}">{esc(s)}</text>')


def rect(x, y, w, h, fill, stroke, rx=8):
    add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w}" height="{h}" rx="{rx}" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="0.5"/>')


def circle(cx, cy, r, fill, stroke):
    add(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="0.5"/>')


def line(x1, y1, x2, y2, color, width=1.5, marker=None):
    m = f' marker-end="url(#{marker})"' if marker else ""
    add(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
        f'stroke="{color}" stroke-width="{width}"{m}/>')


def path(d, color, width=1.5, marker=None):
    m = f' marker-end="url(#{marker})"' if marker else ""
    add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{m}/>')


def marker_def(marker_id, color):
    return (f'<marker id="{marker_id}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" '
            f'markerHeight="6" orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" '
            f'stroke="{color}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></marker>')


def label_box(x, y, w, h, label, fill, stroke, title_color):
    """Box with a title, or a title and a subtitle.

    label is a string (title only) or a (title, subtitle) pair.
    """
    rect(x, y, w, h, fill, stroke)
    if isinstance(label, str):
        text(x + w / 2, y + h / 2, label, 14, 500, color=title_color)
    else:
        title, subtitle = label
        text(x + w / 2, y + h / 2 - 9, title, 14, 500, color=title_color)
        text(x + w / 2, y + h / 2 + 9, subtitle, 12)


# =============================================================== LAYOUT

def row_positions(count, item_w, gap, canvas_w):
    """x of the left edge of each item, with the row centred on the canvas."""
    total = count * item_w + (count - 1) * gap
    start = (canvas_w - total) / 2
    return [start + i * (item_w + gap) for i in range(count)]


def player_positions(room_x, n):
    """Players on an ellipse inside the room; the host is at the top."""
    import math
    cx, cy = room_x + ROOM_W / 2, ROOMS_Y + 95
    rx, ry = 105, 50
    points = []
    for k in range(n):
        angle = math.radians(-90 + 360 * k / n)
        points.append((cx + rx * math.cos(angle), cy + ry * math.sin(angle)))
    return points


def validate():
    leaders = [s for s in SERVERS if s["role"] == "leader"]
    assert len(leaders) == 1, "Exactly one server must have role 'leader'."
    for room in ROOMS:
        assert 2 <= room["players"] <= 6, f"{room['name']}: players must be 2-6."
        assert 0 <= room["manager"] < len(SERVERS), f"{room['name']}: manager index out of range."


# =============================================================== BUILD

def build():
    validate()

    width = max(
        680,
        2 * MARGIN + 40 + len(SERVERS) * SERVER_W + (len(SERVERS) - 1) * SERVER_GAP,
        2 * MARGIN + len(ROOMS) * ROOM_W + (len(ROOMS) - 1) * ROOM_GAP,
    )
    height = LEGEND_Y + len(LEGEND) * LEGEND_STEP + 10

    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="{FONT}">')
    add("<title>System architecture overview</title>")
    add("<defs>" + marker_def("arr-gray", COLORS["gray_stroke"])
        + marker_def("arr-coral", COLORS["heartbeat"])
        + marker_def("arr-purple", COLORS["purple_stroke"]) + "</defs>")
    add(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#FFFFFF"/>')

    # ---- Clients and load balancer
    lb_w, client_w, box_h = 160, 140, 56
    lb_x = width / 2 - lb_w / 2
    client_x = lb_x - 50 - client_w
    label_box(client_x, TOP_Y, client_w, box_h, CLIENT_LABEL,
              COLORS["gray_fill"], COLORS["gray_stroke"], COLORS["gray_text"])
    line(client_x + client_w, TOP_Y + box_h / 2, lb_x - 4, TOP_Y + box_h / 2,
         COLORS["gray_stroke"], marker="arr-gray")
    label_box(lb_x, TOP_Y, lb_w, box_h, LOAD_BALANCER_LABEL,
              COLORS["gray_fill"], COLORS["gray_stroke"], COLORS["gray_text"])
    line(width / 2, TOP_Y + box_h, width / 2, SERVER_LAYER_Y - 2,
         COLORS["gray_stroke"], marker="arr-gray")
    if LOAD_BALANCER_ARROW_LABEL:
        text(width / 2 + 12, (TOP_Y + box_h + SERVER_LAYER_Y) / 2,
             LOAD_BALANCER_ARROW_LABEL, anchor="start")

    # ---- Server layer
    rect(MARGIN, SERVER_LAYER_Y, width - 2 * MARGIN, SERVER_LAYER_H,
         COLORS["purple_fill"], COLORS["purple_stroke"], rx=20)
    text(MARGIN + 20, SERVER_LAYER_Y + 22, SERVER_LAYER_TITLE, 14, 500,
         anchor="start", color=COLORS["purple_text"])

    server_xs = row_positions(len(SERVERS), SERVER_W, SERVER_GAP, width)
    server_centers = [x + SERVER_W / 2 for x in server_xs]
    leader_i = next(i for i, s in enumerate(SERVERS) if s["role"] == "leader")

    # Raft replication arcs (drawn before the boxes)
    lx = server_centers[leader_i]
    for i, fx in enumerate(server_centers):
        if i == leader_i:
            continue
        rank = abs(i - leader_i)
        lift = 40 + 14 * (rank - 1)
        start_x = lx + (12 if fx > lx else -12)
        d = (f"M {start_x:.1f} {SERVER_BOX_Y - 2} "
             f"Q {(start_x + fx) / 2:.1f} {SERVER_BOX_Y - 2 * lift} {fx:.1f} {SERVER_BOX_Y - 4}")
        path(d, COLORS["purple_stroke"], marker="arr-purple")

    for x, server in zip(server_xs, SERVERS):
        rect(x, SERVER_BOX_Y, SERVER_W, SERVER_H, COLORS["box_fill"], COLORS["box_stroke"])
        cx = x + SERVER_W / 2
        role = "Raft leader" if server["role"] == "leader" else "Raft follower"
        text(cx, SERVER_BOX_Y + 22, server["name"], 14, 500, color=COLORS["text"])
        for j, detail in enumerate([role] + SERVER_DETAILS):
            text(cx, SERVER_BOX_Y + 46 + 20 * j, detail)

    # ---- Rooms
    room_xs = row_positions(len(ROOMS), ROOM_W, ROOM_GAP, width)
    gap_top = SERVER_LAYER_Y + SERVER_LAYER_H
    gap_h = ROOMS_Y - gap_top

    for i, (rx, room) in enumerate(zip(room_xs, ROOMS)):
        rect(rx, ROOMS_Y, ROOM_W, ROOM_H, COLORS["teal_fill"], COLORS["teal_stroke"], rx=20)
        text(rx + 20, ROOMS_Y + 24, room["name"], 14, 500, anchor="start", color=COLORS["teal_text"])
        text(rx + ROOM_W / 2, ROOMS_Y + ROOM_H - 18, ROOM_SUBTITLE, color=COLORS["teal_stroke"])

        players = player_positions(rx, room["players"])

        # Full mesh between players, trimmed to the circle edges
        for a in range(len(players)):
            for b in range(a + 1, len(players)):
                (x1, y1), (x2, y2) = players[a], players[b]
                dist = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
                ux, uy = (x2 - x1) / dist, (y2 - y1) / dist
                line(x1 + ux * PLAYER_R, y1 + uy * PLAYER_R,
                     x2 - ux * PLAYER_R, y2 - uy * PLAYER_R, COLORS["mesh"], width=1)

        for k, (px, py) in enumerate(players):
            if k == 0:
                circle(px, py, PLAYER_R, COLORS["coral_fill"], COLORS["coral_stroke"])
                text(px, py, "Host", color=COLORS["coral_text"])
            else:
                circle(px, py, PLAYER_R, COLORS["gray_fill"], COLORS["gray_stroke"])
                text(px, py, f"P{k + 1}", color=COLORS["gray_text"])

        # Heartbeat arrow: host -> its room manager (routed through the gap)
        hx, hy = players[0]
        mx = server_centers[room["manager"]]
        box_bottom = SERVER_BOX_Y + SERVER_H
        if abs(hx - mx) < 1:
            line(hx, hy - PLAYER_R - 2, mx, box_bottom + 4, COLORS["heartbeat"], marker="arr-coral")
        else:
            mid_y = gap_top + gap_h * (i + 1) / (len(ROOMS) + 1)
            d = (f"M {hx:.1f} {hy - PLAYER_R - 2:.1f} L {hx:.1f} {mid_y:.1f} "
                 f"L {mx:.1f} {mid_y:.1f} L {mx:.1f} {box_bottom + 4}")
            path(d, COLORS["heartbeat"], marker="arr-coral")

    # ---- Legend
    for j, (kind, label) in enumerate(LEGEND):
        y = LEGEND_Y + j * LEGEND_STEP
        if kind == "host":
            circle(MARGIN + 12, y, 7, COLORS["coral_fill"], COLORS["coral_stroke"])
        elif kind == "heartbeat":
            line(MARGIN, y, MARGIN + 24, y, COLORS["heartbeat"])
        elif kind == "raft":
            line(MARGIN, y, MARGIN + 24, y, COLORS["purple_stroke"])
        text(MARGIN + 34, y, label, anchor="start")

    add("</svg>")
    return "\n".join(parts) + "\n"


if __name__ == "__main__":
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write(build())
    print(f"Wrote {OUTPUT_FILE}")
