"""Tidy judgement, tidying, line wrap and the auto mode's learning of a chat's card layout including the rieul wrap. Pure: no storage, no guard.

Judgement (``judge``; ``card_layout.flow_direction`` is its seat): the drawn cards of a Flow are tidy when, for one
direction (horizontal / vertical),
- every arrow runs along that axis, off it by at most ``AXIS_TOLERANCE`` (24). Also accepted: an arrow out of a
  branching card or into a join card that goes forward and lands on the line grid across (a branch spread as
  ``card_layout`` / ``tidy`` draw it: its offset across within ``AXIS_TOLERANCE`` of a whole or half line step, at
  most as many line steps as the arrows of that branch / join -- ``_spread_ok``), and the wrap arrows (exactly one line
  step across, as ``wrap_chain`` draws them) -- rieul: straight across to the next line from a line end; Z: from the
  line end back to the line start on the next line;
- the arrows progress one way: every along arrow forward, except whole lines running back in a rieul wrap;
- the gaps are even: the median distance of the along gaps from their median is at most ``GAP_SPREAD_MAX`` (30%) of it;
- no two cards overlap.

Tidying (``tidy``) an untidy Flow keeps the arrows and their order: the longest chain on one line from where its first
card is drawn, side branches on the lines beside the line they leave, a join card on the trunk line when it is free.
Only the definition's cards move (free documents are not among them). Without a branch it wraps like ``wrap_chain``
when a wrap is asked. No point of ``tidy`` / ``wrap_next`` leaves the boundary (x, y >= ``START``): no line goes out.

Wrap (``wrap_chain`` / ``wrap_next``): a chain's line ends after ``lane`` cards and goes on in the next line -- rieul: back
the other way, from right under the line end; Z: from the line start again. The default shape is ``DEFAULT_WRAP``
(rieul, provisional until the user confirms it: change that one constant). The auto mode wraps at the Canvas width the
user last looked at (``lane_of``; none: ``WRAP_COLUMNS`` cards, ``WRAP_WIDTH``); a Flow that already wraps keeps its
longest line as the lane.

Learning (``learned``): a card the chat placed and the user moved within ``LEARN_WINDOW_SEC`` gives one sample (the
axis and gap from the card before it, ``move_sample``); ``LEARN_MIN_MOVES`` samples of one axis make the auto mode use
that direction and their median gap.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Optional, Sequence

from flowgate.flow.graph.model.card_layout import (AUTO, BOX_H, BOX_W, HORIZONTAL, START, STEP_X, STEP_Y, VERTICAL,
                                                  Point, resolve)

WRAP_Z, WRAP_RIEUL = "z", "rieul"
WRAP_SHAPES = (WRAP_Z, WRAP_RIEUL)
DEFAULT_WRAP = WRAP_RIEUL          # provisional (not decided yet): the one place to switch the default to Z
AXIS_TOLERANCE = 24.0
GAP_SPREAD_MAX = 0.30
WRAP_COLUMNS = 6
WRAP_WIDTH = WRAP_COLUMNS * STEP_X  # 1,560
LEARN_WINDOW_SEC = 3600
LEARN_MIN_MOVES = 2
LEARN_RECENT = 20                  # the newest samples that count
MAX_LINES = 200


@dataclass
class Judgement:
    tidy: bool
    direction: Optional[str]       # tidy: the axis the arrows run along; not tidy: the axis most arrows run along
    wrap: Optional[str] = None     # z / rieul: the tidy Flow already wraps its line
    lane: int = 0                  # cards on the longest line
    gap: Optional[float] = None    # the median along gap
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"tidy": self.tidy, "direction": self.direction, "wrap": self.wrap, "lane": self.lane,
                "gap": self.gap, "reasons": list(self.reasons)}


def _axes(direction: str) -> tuple[int, int]:
    """(along index, across index) of a point."""
    return (0, 1) if direction == HORIZONTAL else (1, 0)


def _steps(direction: str, step: Optional[float]) -> tuple[Point, Point]:
    """(along step, across step) vectors."""
    if direction == HORIZONTAL:
        return (float(step or STEP_X), 0.0), (0.0, float(STEP_Y))
    return (0.0, float(step or STEP_Y)), (float(STEP_X), 0.0)


def _overlap(a: Point, b: Point) -> bool:
    return abs(a[0] - b[0]) < BOX_W and abs(a[1] - b[1]) < BOX_H


def overlapping(at: Mapping[str, Point]) -> bool:
    points = list(at.values())
    return any(_overlap(points[i], points[j]) for i in range(len(points)) for j in range(i + 1, len(points)))


def _lines(values: Iterable[float]) -> list[list[float]]:
    """Coordinates grouped into lines: neighbours within ``AXIS_TOLERANCE`` share a line."""
    groups: list[list[float]] = []
    for v in sorted(values):
        if groups and v - groups[-1][-1] <= AXIS_TOLERANCE:
            groups[-1].append(v)
        else:
            groups.append([v])
    return groups


def _line_of(value: float, lines: list[list[float]]) -> int:
    return next(i for i, line in enumerate(lines) if line[0] - 1e-9 <= value <= line[-1] + 1e-9)


def _arrows(edges: Iterable[tuple[str, str]], at: Mapping[str, Point]) -> list[tuple[str, str]]:
    return [(s, t) for s, t in dict.fromkeys(edges) if s != t and s in at and t in at]


def linked(edges: Iterable[tuple[str, str]], at: Mapping[str, Point]) -> bool:
    """Whether any arrow joins two different drawn cards (a Flow the tidy can lay out)."""
    return bool(_arrows(edges, at))


def _spread_ok(direction: str, dc: float, fan: int) -> bool:
    """Whether a branch / join arrow's offset across ``dc`` keeps to the line grid: within ``AXIS_TOLERANCE`` of a
    multiple of half a line step (``card_layout`` centres an even number of siblings between lines), at most ``fan``
    (the arrows out of the branch or into the join) line steps away."""
    step = float(STEP_Y if direction == HORIZONTAL else STEP_X)
    half = step / 2
    if abs(dc) > fan * step + AXIS_TOLERANCE:
        return False
    k = abs(dc) / half
    return min(abs(abs(dc) - math.floor(k) * half), abs(abs(dc) - math.ceil(k) * half)) <= AXIS_TOLERANCE


def _vote(arrows: list[tuple[str, str]], at: Mapping[str, Point]) -> Optional[str]:
    """The axis most arrows run along (ties: horizontal); None without an arrow."""
    h = v = 0
    for s, t in arrows:
        dx, dy = at[t][0] - at[s][0], at[t][1] - at[s][1]
        if abs(dx) < 1 and abs(dy) < 1:
            continue
        if abs(dx) >= abs(dy):
            h += 1
        else:
            v += 1
    if not h and not v:
        return None
    return HORIZONTAL if h >= v else VERTICAL


def _judge_axis(direction: str, arrows: list[tuple[str, str]], at: Mapping[str, Point],
                outs: Mapping[str, int], ins: Mapping[str, int]) -> dict:
    a, c = _axes(direction)
    line_step = abs(_steps(direction, None)[1][c])
    keys = {k for arrow in arrows for k in arrow}
    lo = min(at[k][a] for k in keys)
    hi = max(at[k][a] for k in keys)
    along: list[tuple[str, str, float]] = []
    bends: set[str] = set()
    problems: list[str] = []
    for s, t in arrows:
        p, q = at[s], at[t]
        da, dc = q[a] - p[a], q[c] - p[c]
        next_line = abs(dc - line_step) <= AXIS_TOLERANCE   # a wrap goes exactly one line on (``wrap_chain``)
        if abs(dc) <= AXIS_TOLERANCE and abs(da) > AXIS_TOLERANCE:
            along.append((s, t, da))
        elif ((outs.get(s, 0) > 1 or ins.get(t, 0) > 1) and da > AXIS_TOLERANCE
              and _spread_ok(direction, dc, max(outs.get(s, 0), ins.get(t, 0)))):
            continue                                        # a branch spread / a join coming back, on the grid
        elif next_line and abs(da) <= AXIS_TOLERANCE and (
                abs(p[a] - lo) <= AXIS_TOLERANCE or abs(p[a] - hi) <= AXIS_TOLERANCE):
            bends.add(WRAP_RIEUL)                           # rieul: straight across from a line end
        elif (next_line and da < -AXIS_TOLERANCE and abs(p[a] - hi) <= AXIS_TOLERANCE
              and abs(q[a] - lo) <= AXIS_TOLERANCE):
            bends.add(WRAP_Z)                               # Z: from the line end back to the next line's start
        else:
            problems.append("off_axis")
    if len(bends) > 1:
        problems.append("two_wrap_shapes")
    lines = _lines(at[k][c] for k in keys)
    signs: dict[int, set[bool]] = {}
    for s, _t, da in along:
        signs.setdefault(_line_of(at[s][c], lines), set()).add(da > 0)
    if any(len(v) > 1 for v in signs.values()):
        problems.append("two_directions")
    backward = [i for i, v in signs.items() if v == {False}]
    if backward and WRAP_RIEUL not in bends:
        problems.append("two_directions")
    gaps = [abs(da) for _s, _t, da in along]
    gap = statistics.median(gaps) if gaps else None
    if gap and len(gaps) > 1 and statistics.median(abs(g - gap) for g in gaps) > GAP_SPREAD_MAX * gap:
        problems.append("uneven_gaps")
    lane = max((len(line) for line in lines), default=0)
    wrap = next(iter(bends)) if len(bends) == 1 else None
    return {"ok": not problems, "problems": sorted(set(problems)), "along": len(along), "wrap": wrap,
            "lane": lane, "gap": gap}


def judge(edges: Iterable[tuple[str, str]], at: Mapping[str, Point]) -> Judgement:
    """Whether the drawn cards ``at`` (``{node_key: (x, y)}``) with their arrows ``edges`` are tidy."""
    at = dict(at)
    arrows = _arrows(edges, at)
    crowded = overlapping(at)
    if not arrows:
        return Judgement(not crowded, None, reasons=["overlap"] if crowded else [])
    outs: dict[str, int] = {}
    ins: dict[str, int] = {}
    for s, t in arrows:
        outs[s] = outs.get(s, 0) + 1
        ins[t] = ins.get(t, 0) + 1
    result = {d: _judge_axis(d, arrows, at, outs, ins) for d in (HORIZONTAL, VERTICAL)}
    good = [d for d in (HORIZONTAL, VERTICAL) if result[d]["ok"]]
    if len(good) == 2:      # only branch spreads: the axis with more along arrows, else the one most arrows run along
        h, v = result[HORIZONTAL]["along"], result[VERTICAL]["along"]
        good = [HORIZONTAL if h > v else VERTICAL if v > h else (_vote(arrows, at) or HORIZONTAL)]
    if good and not crowded:
        r = result[good[0]]
        return Judgement(True, good[0], r["wrap"], r["lane"], r["gap"])
    direction = good[0] if good else _vote(arrows, at)
    r = result[direction or HORIZONTAL]
    reasons = (["overlap"] if crowded else []) + r["problems"]
    return Judgement(False, direction, None, r["lane"], r["gap"], reasons)


# ── tidying ─────────────────────────────────────────────────────────────────


def _graph(keys: Sequence[str], edges: Iterable[tuple[str, str]]):
    key_set = set(keys)
    preds: dict[str, list[str]] = {k: [] for k in keys}
    succs: dict[str, list[str]] = {k: [] for k in keys}
    for s, t in dict.fromkeys(edges):
        if s in key_set and t in key_set and s != t:
            succs[s].append(t)
            preds[t].append(s)
    return preds, succs


def _columns(keys: Sequence[str], preds, succs) -> tuple[dict[str, int], list[str]]:
    """(each card's column: its longest distance from a first card, the cards in topological order). A cycle's
    cards follow in key order after their placed predecessors."""
    order_of = {k: i for i, k in enumerate(keys)}
    waiting = {k: len(preds[k]) for k in keys}
    ready = sorted((k for k in keys if not waiting[k]), key=order_of.get)
    col: dict[str, int] = {}
    order: list[str] = []
    while len(order) < len(keys):
        if not ready:       # a cycle: take the first card left
            ready = [next(k for k in keys if k not in col)]
        key = ready.pop(0)
        if key in col:
            continue
        col[key] = max((col[p] + 1 for p in preds[key] if p in col), default=0)
        order.append(key)
        for t in succs[key]:
            waiting[t] -= 1
            if waiting[t] == 0 and t not in col:
                ready.append(t)
                ready.sort(key=order_of.get)
    return col, order


def _trunk(keys: Sequence[str], preds, col: Mapping[str, int]) -> list[str]:
    """The longest chain: from the card in the farthest column back along predecessors one column before."""
    if not keys:
        return []
    end = max(keys, key=lambda k: (col[k], -keys.index(k)))
    trunk = [end]
    while True:
        back = [p for p in preds[trunk[-1]] if col.get(p) == col[trunk[-1]] - 1 and p not in trunk]
        if not back:
            break
        trunk.append(back[0])
    return trunk[::-1]


def chain_order(keys: Sequence[str], edges: Iterable[tuple[str, str]]) -> Optional[list[str]]:
    """The cards in arrow order when they form one chain without a branch or a join; else None."""
    if not keys:
        return None
    preds, succs = _graph(keys, edges)
    if any(len(preds[k]) > 1 or len(succs[k]) > 1 for k in keys):
        return None
    heads = [k for k in keys if not preds[k]]
    if len(heads) != 1:
        return None
    out = [heads[0]]
    while succs[out[-1]]:
        nxt = succs[out[-1]][0]
        if nxt in out:
            return None
        out.append(nxt)
    return out if len(out) == len(keys) else None


def tidy(keys: Sequence[str], edges: Iterable[tuple[str, str]], at: Mapping[str, Point], direction: str,
         step: Optional[float] = None, wrap: Optional[str] = None, lane: int = WRAP_COLUMNS) -> dict[str, Point]:
    """New ``{node_key: (x, y)}`` of the cards ``keys`` (the definition's cards, in its order), tidied in
    ``direction`` from where the first trunk card is drawn now (``at``). ``wrap``: a chain without branch wraps in that
    shape after ``lane`` cards."""
    keys = [k for k in dict.fromkeys(keys)]
    if not keys:
        return {}
    edges = list(edges)
    preds, succs = _graph(keys, edges)
    col, order = _columns(keys, preds, succs)
    trunk = _trunk(keys, preds, col)
    drawn = at.get(trunk[0], START) if trunk else START
    origin = (max(float(drawn[0]), START[0]), max(float(drawn[1]), START[1]))   # moved inside the boundary
    chain = chain_order(keys, edges) if wrap in WRAP_SHAPES else None
    if chain is not None:
        return dict(zip(chain, wrap_chain(len(chain), origin, direction, lane, wrap, step)))
    along, across = _steps(direction, step)
    c = _axes(direction)[1]
    line_of: dict[str, int] = {k: 0 for k in trunk}
    taken: set[tuple[int, int]] = {(col[k], 0) for k in trunk}
    used = {0}
    for key in order:
        if key in line_of:
            continue
        placed = [p for p in preds[key] if p in line_of]
        if len(preds[key]) > 1:                 # a join: on the trunk line when free, else beside its branches
            middle = round(sum(line_of[p] for p in placed) / len(placed)) if placed else 0
            candidates = [0] + _around(middle, middle != 0)
        elif placed:
            home = line_of[placed[0]]
            candidates = _around(home, home != 0)  # a side branch never takes the trunk line
        else:                                   # another first card (a second chain): a new line past the others
            candidates = list(range(max(used) + 1, max(used) + 1 + MAX_LINES))
        line = next((n for n in candidates                          # a line outside the boundary is no candidate
                     if origin[c] + across[c] * n >= START[c] and (col[key], n) not in taken), max(used) + 1)
        line_of[key] = line
        taken.add((col[key], line))
        used.add(line)
    return {k: (origin[0] + along[0] * col[k] + across[0] * line_of[k],
                origin[1] + along[1] * col[k] + across[1] * line_of[k]) for k in keys}


def _around(line: int, include_self: bool) -> list[int]:
    """Lines nearest to ``line`` first: itself (when allowed), one further, one nearer, two further, ... -- never the
    trunk line (0): only a join card takes it."""
    out = [line] if include_self else []
    for n in range(1, MAX_LINES):
        out += [line + n, line - n]
    return [n for n in out if n != 0]


# ── wrap ────────────────────────────────────────────────────────────────────


def lane_of(direction: str, width: Optional[float], step: Optional[float] = None) -> int:
    """Cards per line within the Canvas width the user last looked at (none: ``WRAP_COLUMNS``). A vertical Flow's
    lines run down, so they keep ``WRAP_COLUMNS``."""
    if direction != HORIZONTAL or not width or width <= 0:
        return WRAP_COLUMNS
    return max(1, int((width - BOX_W) // float(step or STEP_X)) + 1)


def wrap_chain(count: int, origin: Point, direction: str, lane: int, shape: str,
               step: Optional[float] = None) -> list[Point]:
    """Points of a ``count``-card chain from ``origin`` wrapped after ``lane`` cards (rieul or Z)."""
    along, across = _steps(direction, step)
    lane = max(1, int(lane))
    out = []
    for i in range(count):
        line, pos = divmod(i, lane)
        if shape == WRAP_RIEUL and line % 2:
            pos = lane - 1 - pos
        out.append((origin[0] + along[0] * pos + across[0] * line, origin[1] + along[1] * pos + across[1] * line))
    return out


def wrap_next(chain: Sequence[Point], count: int, direction: str, lane: int, shape: str,
              step: Optional[float] = None) -> list[Point]:
    """Points of ``count`` cards that continue the drawn chain ``chain`` (points in arrow order): on its last line
    while it holds fewer than ``lane`` cards, then the next line (rieul: right under the line end, coming back; Z: from
    the line start)."""
    if not chain:
        return wrap_chain(count, START, direction, lane, shape, step)
    a, c = _axes(direction)
    along, across = _steps(direction, step)
    size = abs(along[a])
    points = [tuple(p) for p in chain]
    start_along = points[0][a]
    out: list[Point] = []
    for _ in range(count):
        line = _last_line(points, c)
        sign = _line_sign(points, line, a, c, shape)
        last = points[-1]
        nxt = list(last)
        if len(line) < max(1, int(lane)) and (sign > 0 or last[a] - size >= START[a]):
            nxt[a] = last[a] + sign * size
        else:                                   # the line is full, or running back it would leave the boundary
            nxt[c] = last[c] + across[c]
            if shape == WRAP_Z:
                nxt[a] = start_along
        point = (max(float(nxt[0]), START[0]), max(float(nxt[1]), START[1]))
        points.append(point)
        out.append(point)
    return out


def _last_line(points: Sequence[Point], c: int) -> list[Point]:
    line = [points[-1]]
    for p in reversed(points[:-1]):
        if abs(p[c] - line[-1][c]) > AXIS_TOLERANCE:
            break
        line.append(p)
    return line[::-1]


def _line_sign(points: Sequence[Point], line: list[Point], a: int, c: int, shape: str) -> int:
    """The way the last line runs: its own arrows, else (one card) rieul: back from the line before, Z: forward."""
    if len(line) > 1:
        return 1 if line[-1][a] >= line[-2][a] else -1
    if shape != WRAP_RIEUL or len(points) < 2:
        return 1
    before = points[:-1]
    prev = _last_line(before, c)
    if len(prev) > 1:
        return -1 if prev[-1][a] >= prev[-2][a] else 1
    return 1


# ── learning ────────────────────────────────────────────────────────────────


def move_sample(anchor: Optional[Point], moved: Point) -> Optional[tuple[str, float]]:
    """(axis, gap) of a moved card from the card before it; None: no card before it or no distance."""
    if anchor is None:
        return None
    dx, dy = moved[0] - anchor[0], moved[1] - anchor[1]
    if abs(dx) < 1 and abs(dy) < 1:
        return None
    return (HORIZONTAL, abs(dx)) if abs(dx) >= abs(dy) else (VERTICAL, abs(dy))


def learned(samples: Sequence[tuple[str, float]]) -> Optional[tuple[str, float]]:
    """(direction, gap) the auto mode applies: the axis with the most of the newest samples (newest first; ties: the
    newest), when it has ``LEARN_MIN_MOVES`` or more; the gap is their median, kept clear of an overlap."""
    recent = [s for s in samples[:LEARN_RECENT] if s[0] in (HORIZONTAL, VERTICAL) and s[1] and s[1] > 0]
    if not recent:
        return None
    counts = {d: sum(1 for s in recent if s[0] == d) for d in (HORIZONTAL, VERTICAL)}
    best = max(counts.values())
    direction = next(s[0] for s in recent if counts[s[0]] == best)
    if counts[direction] < LEARN_MIN_MOVES:
        return None
    gap = statistics.median(s[1] for s in recent if s[0] == direction)
    low, high = (BOX_W + 20, STEP_X * 4) if direction == HORIZONTAL else (BOX_H + 20, STEP_Y * 4)
    return direction, float(min(max(gap, low), high))


# ── a placement's layout ────────────────────────────────────────────────────


def plan(judged: Judgement, preference: Optional[str], *, requested: Optional[str] = None, wrap: Optional[str] = None,
         tidy: object = True, linked: bool = False, samples: Callable[[], Sequence] = lambda: (),
         width: Callable[[], Optional[float]] = lambda: None, fallback: Optional[str] = None,
         wraps: bool = True) -> Optional[dict]:
    """A placement's layout from the judgement of the cards drawn now (the chat placement and the context read both
    ask this). None: nothing decides the direction (the caller asks: 409
    ``layout_preference_required``).

    - ``direction`` (``resolve``): ``requested`` -> the tidy Flow's own -> ``preference`` (auto: the direction
      ``learned`` from ``samples()``, read only then, else horizontal) -> ``fallback``.
    - ``tidy``: an untidy Flow with an arrow between drawn cards (``linked``) is tidied first unless ``tidy`` is
      False, also when no axis wins the judgement's vote.
    - ``step``: a tidy Flow laid out its own way keeps its gap, else the learned one.
    - ``wrap`` / ``lane``: a tidy Flow that already wraps keeps its shape and longest line; the auto mode (or a
      ``wrap`` asked) wraps in that shape (default ``DEFAULT_WRAP``) at ``width()``, the Canvas width the user last
      looked at (``lane_of``). None with ``wraps`` False: the inside of a subflow, whose line runs from its start card
      to its end card."""
    flow = judged.direction if judged.tidy else None
    auto = preference == AUTO and requested is None
    # the learned direction only where the preference decides (no tidy Flow direction); the wrap in any auto placement
    taught = learned(samples() or []) if auto and flow is None else None
    direction = resolve(requested, flow, preference, taught[0] if taught else None) or fallback
    if direction is None:
        return None
    step = None
    own = flow is not None and direction == flow     # a tidy Flow laid out its own way keeps its gap and wrap
    if own and judged.gap:
        step = float(judged.gap)
    elif taught and taught[0] == direction:
        step = taught[1]
    shape, lane = None, 0
    if wraps and own and judged.wrap:
        shape, lane = judged.wrap, judged.lane
    elif wraps and (wrap or auto):
        shape = wrap or DEFAULT_WRAP
        lane = lane_of(direction, width(), step)
    return {"direction": direction, "judged": judged, "tidy": not judged.tidy and linked and tidy is not False,
            "step": step, "wrap": shape, "lane": lane, "auto": auto, "learned": taught}
