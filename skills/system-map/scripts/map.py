#!/usr/bin/env python3
"""system-map: check, lay out and render typed diagram files.

The model writes facts (elements, relationships, citations) in a JSON file.
This script does everything else: validation, placement, routing, the
citation check against git, and the page. Python 3 standard library only.

    map.py check  FILE...  [--repo DIR]
    map.py render FILE...  [--repo DIR] [--out PAGE.html] [--title T] [--open]
    map.py svg    FILE     [--out FILE.svg] [--theme auto|light|dark]
    map.py d2     FILE     [--out FILE.d2]
    map.py icons  WORD...
    map.py path   SLUG     [--project NAME]
    map.py list   [--project NAME]
"""
import argparse
import base64
import datetime as dt
import hashlib
import heapq
import html
import json
import math
import os
import random
import re
import subprocess
import sys
import unicodedata
import urllib.parse
import urllib.request

TYPES = ("architecture", "sequence", "lifecycle", "erd", "timeline", "flow", "landscape", "quadrant", "steps")
CHANGES = ("added", "modified", "removed")
STORE = os.path.expanduser("~/.claude/system-maps")

NODE_KINDS = {
    "architecture": ("actor", "ui", "service", "module", "store", "queue", "external"),
    "landscape": ("actor", "ui", "service", "module", "store", "queue", "external"),
    "lifecycle": ("start", "state", "wait", "end", "error"),
    "flow": ("start", "step", "decision", "end"),
}
EDGE_KINDS = ("call", "async", "data", "leak")
EDGE_KINDS_FOR = {"architecture": EDGE_KINDS, "landscape": EDGE_KINDS + ("manual", "pain"), "flow": (), "lifecycle": ()}
# where each type keeps the elements that can carry sources
ELEMENT_KEY = {"architecture": "nodes", "lifecycle": "states", "sequence": "participants", "erd": "entities",
               "timeline": "events", "flow": "nodes", "landscape": "nodes", "quadrant": "items", "steps": "steps"}
MSG_KINDS = ("call", "return", "async")
UNCITED_OK = ("actor", "external")

FS_LABEL, FS_SUB, FS_CAP, FS_EDGE = 13.5, 11, 9, 11
CHAR = 0.61        # width of a mono character, in ems
CHAR_SANS = 0.60   # bold sans names: wider than the average, so a box never clips its name

LIMITS = {"label": 40, "sub": 64, "edge": 40, "title": 90, "question": 200}


# ------------------------------------------------------------------- icons

ICON_BASE = "https://icons.terrastruct.com/"
ICON_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "references", "icons.txt")
ICON_W = 32          # room an icon takes at the left of a box
ICONS = {"names": None, "fetch": False, "data": {}, "missed": set()}


def icon_names():
    if ICONS["names"] is None:
        try:
            with open(ICON_FILE, encoding="utf-8") as f:
                ICONS["names"] = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
        except OSError:
            ICONS["names"] = []
    return ICONS["names"]


def icon_search(words, limit=40):
    words = [w.lower() for w in words]
    hits = [n for n in icon_names() if all(w in n.lower() for w in words)]
    # the plain icon before its variants: shorter names first
    return sorted(hits, key=lambda n: (len(n), n))[:limit]


def icon_url(name):
    return ICON_BASE + urllib.parse.quote(name + ".svg", safe="")


def icon_data(name):
    """The icon as a data URI, from the cache or fetched once. None when it cannot be had:
    the picture is then drawn without it. The page itself never loads anything."""
    if name in ICONS["data"]:
        return ICONS["data"][name]
    folder = os.path.join(STORE, ".icons")
    path = os.path.join(folder, hashlib.sha1(name.encode()).hexdigest() + ".svg")
    body = None
    try:
        with open(path, "rb") as f:
            body = f.read()
    except OSError:
        if ICONS["fetch"]:
            try:
                req = urllib.request.Request(icon_url(name), headers={"User-Agent": "system-map"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    got = r.read(400_000)
                if b"<svg" in got[:2000]:
                    body = got
                    os.makedirs(folder, mode=0o700, exist_ok=True)
                    with open(path + ".tmp", "wb") as f:
                        f.write(body)
                    os.replace(path + ".tmp", path)
            except (OSError, ValueError):
                body = None
    if body is None:
        ICONS["missed"].add(name)
    uri = "data:image/svg+xml;base64," + base64.b64encode(body).decode() if body else None
    ICONS["data"][name] = uri
    return uri


def icon_warnings():
    if not ICONS["missed"]:
        return []
    return ["icon(s) not drawn, they could not be fetched from icons.terrastruct.com: " + ", ".join(sorted(ICONS["missed"]))]


# ----------------------------------------------------------------- helpers

def esc(s):
    return html.escape(str(s), quote=True)


def tw(s, fs, char=CHAR):
    n = 0
    for ch in str(s):
        n += 2 if unicodedata.east_asian_width(ch) in "WF" else 1
    return n * fs * char


def wrap(text, width):
    words, lines, cur = str(text).split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return lines


def slugify(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "map"


def git(root, *args):
    try:
        p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return p.returncode, p.stdout


SRC_RE = re.compile(r"^(?P<path>[^:]+?)(?::(?P<a>\d+)(?:-(?P<b>\d+))?)?$")


def parse_source(s):
    m = SRC_RE.match(str(s).strip())
    if not m:
        return None
    path = m.group("path").strip()
    if path.startswith("/") or ".." in path.split("/"):
        return None
    a = int(m.group("a")) if m.group("a") else None
    b = int(m.group("b")) if m.group("b") else a
    if a is not None and b is not None and (a < 1 or b < a):
        return None
    while path.startswith("./"):
        path = path[2:]
    return {"path": path.rstrip("/") or ".", "a": a, "b": b, "raw": str(s).strip()}


# -------------------------------------------------------------- validation

class Problems:
    def __init__(self):
        self.errors, self.warnings = [], []

    def err(self, msg):
        self.errors.append(msg)

    def warn(self, msg):
        self.warnings.append(msg)


def _text(p, obj, key, where, limit, required=False):
    v = obj.get(key)
    if v is None or v == "":
        if required:
            p.err(f"{where}: missing '{key}'")
        return
    if not isinstance(v, str):
        p.err(f"{where}: '{key}' must be text")
    elif len(v) > limit:
        p.err(f"{where}: '{key}' is {len(v)} characters, the limit is {limit}. Shorten it or move detail to 'note'.")
    elif chr(0x2014) in v:
        p.err(f"{where}: '{key}' contains an em dash. Use a colon, a comma or two sentences.")


def _ids(p, items, where):
    seen = {}
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            p.err(f"{where}[{i}] must be an object")
            continue
        iid = it.get("id")
        if not isinstance(iid, str) or not re.match(r"^[a-z0-9][a-z0-9_-]*$", iid or ""):
            p.err(f"{where}[{i}]: 'id' must be lowercase letters, digits, '-' or '_'")
            continue
        if iid in seen:
            p.err(f"{where}: id '{iid}' is used twice")
        seen[iid] = it
    return seen


def _common_element(p, d, it, where, kinds=None, uncited=UNCITED_OK):
    _text(p, it, "label", where, LIMITS["label"], required=True)
    _text(p, it, "sub", where, LIMITS["sub"])
    _text(p, it, "note", where, 300)
    if kinds and it.get("kind") is not None and it["kind"] not in kinds:
        p.err(f"{where}: kind '{it['kind']}' is not one of {', '.join(kinds)}")
    if it.get("change") is not None and it["change"] not in CHANGES:
        p.err(f"{where}: change must be one of {', '.join(CHANGES)}")
    if it.get("icon") is not None and it["icon"] not in icon_names():
        last = re.split(r"[/ _-]+", str(it["icon"]).lower())[-1]
        near = icon_search([last], 5) if last else []
        p.err(f"{where}: icon '{it['icon']}' is not in the catalog. " +
              ("Closest: " + ", ".join(near) + ". " if near else "") + "Search with: map.py icons <words>")
    srcs = it.get("sources", [])
    if not isinstance(srcs, list) or len(srcs) > 3:
        p.err(f"{where}: 'sources' is a list of at most three 'path:start-end' strings")
        srcs = []
    for s in srcs:
        if parse_source(s) is None:
            p.err(f"{where}: source '{s}' is not 'path', 'path:line' or 'path:start-end' relative to the repo root")
    if d.get("repo") and not srcs and not it.get("assumed") and it.get("kind") not in uncited:
        p.err(f"{where}: no 'sources'. Cite the code that shows it, or set \"assumed\": true so the page says it was not checked.")


def validate(d):
    p = Problems()
    if not isinstance(d, dict):
        p.err("the file must hold one JSON object")
        return p
    t = d.get("type")
    if t not in TYPES:
        p.err(f"'type' must be one of {', '.join(TYPES)}")
        return p
    _text(p, d, "title", "file", LIMITS["title"], required=True)
    _text(p, d, "question", "file", LIMITS["question"], required=True)
    _text(p, d, "takeaway", "file", 400)
    if d.get("language", "en") not in ("en", "es"):
        p.err("'language' is 'en' or 'es'")
    for i, n in enumerate(d.get("notes", [])):
        if not isinstance(n, str) or len(n) > 300:
            p.err(f"notes[{i}] must be text of at most 300 characters")
    repo = d.get("repo")
    if repo is not None:
        if not isinstance(repo, dict) or not re.match(r"^[0-9a-f]{40}$", str(repo.get("commit", ""))):
            p.err("'repo.commit' must be the full 40 character commit the citations were read at")
    {"architecture": _v_graph, "lifecycle": _v_graph, "flow": _v_graph, "landscape": _v_graph,
     "sequence": _v_sequence, "erd": _v_erd, "timeline": _v_timeline, "quadrant": _v_quadrant,
     "steps": _v_steps}[t](p, d)
    _v_focus(p, d)
    return p


def _v_focus(p, d):
    """One or two elements carry 'emphasis': the part the takeaway is about."""
    key = ELEMENT_KEY[d["type"]]
    if d["type"] in ("erd", "timeline"):
        return
    items = [e for e in d.get(key) or [] if isinstance(e, dict)]
    marked = [e for e in items if e.get("emphasis")]
    if len(marked) > 2:
        p.warn(f"{len(marked)} elements have 'emphasis'. Past two nothing stands out: keep it on the one or two "
               "the takeaway is about.")
    elif not marked and d.get("takeaway") and d["type"] != "sequence" and len(items) > 4:
        p.warn("no element has 'emphasis', so every box has the same weight. Set \"emphasis\": true on the one or "
               "two elements the takeaway is about.")


def _v_graph(p, d):
    t = d["type"]
    nk, ek = ("states", "transitions") if t == "lifecycle" else ("nodes", "edges")
    gk, gf = ("zones", "zone") if t == "landscape" else ("groups", "group")
    nodes = d.get(nk) or []
    if not nodes:
        p.err(f"'{nk}' is empty")
    ids = _ids(p, nodes, nk)
    groups = _ids(p, d.get(gk) or [], gk) if t in ("architecture", "landscape") else {}
    if t == "landscape" and not 2 <= len(groups) <= 4:
        p.err("'zones' needs two to four entries, in the order the work travels")
    for g in groups.values():
        _text(p, g, "label", f"{gf} '{g.get('id')}'", LIMITS["label"], required=True)
    for iid, n in ids.items():
        where = f"{nk[:-1]} '{iid}'"
        _common_element(p, d, n, where, NODE_KINDS[t], UNCITED_OK + (("start", "end") if t == "flow" else ()))
        if n.get(gf) is not None and n[gf] not in groups:
            p.err(f"{where}: {gf} '{n[gf]}' is not declared in '{gk}'")
        if t == "landscape" and n.get(gf) is None:
            p.err(f"{where}: every node of a landscape sits in a 'zone'")
    for gid in groups:
        members = [n for n in ids.values() if n.get(gf) == gid]
        if not members:
            p.err(f"{gf} '{gid}' has no members")
        if t == "landscape" and len(members) > 5:
            p.warn(f"zone '{gid}' holds {len(members)} nodes: past five a zone stops reading as one stage. Merge or split.")
    for i, b in enumerate(d.get("shared") or [] if t == "landscape" else []):
        if not isinstance(b, dict):
            p.err(f"shared[{i}] must be an object")
            continue
        _text(p, b, "label", f"shared[{i}]", LIMITS["label"], required=True)
        _text(p, b, "sub", f"shared[{i}]", 90)
    if t == "landscape" and len(d.get("shared") or []) > 3:
        p.err("'shared' holds at most three bars")
    exits = {}
    for i, e in enumerate(d.get(ek) or []):
        where = f"{ek}[{i}]"
        if not isinstance(e, dict):
            p.err(f"{where} must be an object")
            continue
        for end in ("from", "to"):
            if e.get(end) not in ids:
                p.err(f"{where}: '{end}' is '{e.get(end)}', which is not a declared id")
        src = ids.get(e.get("from")) or {}
        exits[e.get("from")] = exits.get(e.get("from"), 0) + 1
        _text(p, e, "label", where, LIMITS["edge"], required=(t == "lifecycle" or src.get("kind") == "decision"))
        _text(p, e, "guard", where, LIMITS["edge"])
        if EDGE_KINDS_FOR[t] and e.get("kind") is not None and e["kind"] not in EDGE_KINDS_FOR[t]:
            p.err(f"{where}: kind must be one of {', '.join(EDGE_KINDS_FOR[t])}")
        if e.get("change") is not None and e["change"] not in CHANGES:
            p.err(f"{where}: change must be one of {', '.join(CHANGES)}")
    if t == "lifecycle" and nodes and not any(n.get("kind") == "start" for n in nodes if isinstance(n, dict)):
        p.warn("no state has kind 'start': a reader cannot tell where the lifecycle begins")
    if t == "flow":
        if nodes and not any(n.get("kind") == "start" for n in ids.values()):
            p.warn("no node has kind 'start': a reader cannot tell where the flow begins")
        for iid, n in ids.items():
            if n.get("kind") != "decision":
                continue
            if exits.get(iid, 0) < 2:
                p.err(f"decision '{iid}' has {exits.get(iid, 0)} way(s) out. A decision has at least two; otherwise it is a step.")
            elif exits[iid] > 3:
                p.warn(f"decision '{iid}' has {exits[iid]} ways out. Past three, split it into two decisions.")
    if len(nodes) > 14:
        p.warn(f"{len(nodes)} {nk}: past about 14 the picture stops being readable. Split it into an overview and a detail map.")
    if len(d.get(ek) or []) > 22:
        p.warn(f"{len(d.get(ek))} {ek}: drop the ones the question does not need, or split the map.")


def _v_sequence(p, d):
    parts = d.get("participants") or []
    if len(parts) < 2:
        p.err("'participants' needs at least two entries")
    ids = _ids(p, parts, "participants")
    for iid, n in ids.items():
        _common_element(p, d, n, f"participant '{iid}'")
    msgs = d.get("messages") or []
    if not msgs:
        p.err("'messages' is empty")
    for i, m in enumerate(msgs):
        where = f"messages[{i}]"
        if not isinstance(m, dict):
            p.err(f"{where} must be an object")
            continue
        for end in ("from", "to"):
            if m.get(end) not in ids:
                p.err(f"{where}: '{end}' is '{m.get(end)}', which is not a declared participant")
        _text(p, m, "label", where, 56, required=True)
        _text(p, m, "note", where, 72)
        _text(p, m, "section", where, 60)
        if m.get("kind") is not None and m["kind"] not in MSG_KINDS:
            p.err(f"{where}: kind must be one of {', '.join(MSG_KINDS)}")
        if m.get("change") is not None and m["change"] not in CHANGES:
            p.err(f"{where}: change must be one of {', '.join(CHANGES)}")
    if len(parts) > 8:
        p.warn(f"{len(parts)} participants: merge the ones that only forward, or split the exchange.")
    if len(msgs) > 24:
        p.warn(f"{len(msgs)} messages: split the exchange into sections or two maps.")


KEYS = ("pk", "fk", "uk")


def _v_erd(p, d):
    ents = d.get("entities") or []
    if not ents:
        p.err("'entities' is empty")
    ids = _ids(p, ents, "entities")
    groups = _ids(p, d.get("groups") or [], "groups")
    for g in groups.values():
        _text(p, g, "label", f"group '{g.get('id')}'", LIMITS["label"], required=True)
    fields = {}
    for iid, e in ids.items():
        where = f"entity '{iid}'"
        _common_element(p, d, e, where)
        if e.get("group") is not None and e["group"] not in groups:
            p.err(f"{where}: group '{e['group']}' is not declared in 'groups'")
        fs = e.get("fields") or []
        if not fs:
            p.err(f"{where}: 'fields' is empty. An entity shows every field it has.")
        for j, f in enumerate(fs):
            fw = f"{where} field[{j}]"
            if not isinstance(f, dict) or not isinstance(f.get("name"), str) or not f.get("name"):
                p.err(f"{fw}: needs a 'name'")
                continue
            if len(f["name"]) > 32 or len(str(f.get("type", ""))) > 28:
                p.err(f"{fw}: name is at most 32 characters and type at most 28")
            ks = f.get("key", [])
            ks = [ks] if isinstance(ks, str) else ks
            if any(k not in KEYS for k in ks):
                p.err(f"{fw}: key is pk, fk, uk or a list of them")
            if "fk" in ks and not f.get("ref"):
                p.err(f"{fw}: an fk field needs 'ref' like \"orders.id\"")
            if f.get("change") is not None and f["change"] not in CHANGES:
                p.err(f"{fw}: change must be one of {', '.join(CHANGES)}")
            fields[(iid, f["name"])] = f
    for iid, e in ids.items():
        for f in e.get("fields") or []:
            if isinstance(f, dict) and f.get("ref"):
                ref = str(f["ref"]).split(".")
                if len(ref) != 2 or (ref[0], ref[1]) not in fields:
                    p.err(f"entity '{iid}' field '{f.get('name')}': ref '{f['ref']}' does not name a declared entity.field")
    for i, r in enumerate(d.get("relations") or []):
        where = f"relations[{i}]"
        for end in ("from", "to"):
            if r.get(end) not in ids:
                p.err(f"{where}: '{end}' is '{r.get(end)}', which is not a declared entity")
        _text(p, r, "label", where, LIMITS["edge"])
        if r.get("card") is not None and not re.match(r"^[01N*]:[01N*]$", str(r["card"])):
            p.err(f"{where}: card looks like 1:N, N:1, 1:1 or N:N")
    for gid in groups:
        if not any(e.get("group") == gid for e in ids.values()):
            p.err(f"group '{gid}' has no members")
    if len(ents) > 12:
        p.warn(f"{len(ents)} entities: split the schema by domain into several maps.")


def _v_quadrant(p, d):
    for ax in ("x", "y"):
        a = d.get(ax)
        if not isinstance(a, dict):
            p.err(f"'{ax}' must be an object with 'label', and 'low' and 'high' for its two ends")
            continue
        _text(p, a, "label", f"axis {ax}", 24, required=True)
        _text(p, a, "low", f"axis {ax}", 16)
        _text(p, a, "high", f"axis {ax}", 16)
    q = d.get("quadrants") or {}
    if not isinstance(q, dict) or any(k not in ("tl", "tr", "bl", "br") for k in q):
        p.err("'quadrants' names the four cells with the keys tl, tr, bl and br")
        q = {}
    for k in q:
        _text(p, q, k, "quadrants", 28)
    items = d.get("items") or []
    if not items:
        p.err("'items' is empty")
    for i, it in enumerate(items):
        where = f"items[{i}]"
        if not isinstance(it, dict):
            p.err(f"{where} must be an object")
            continue
        _common_element(p, d, it, where)
        for ax in ("x", "y"):
            v = it.get(ax)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
                p.err(f"{where}: '{ax}' is a number from 0 (the low end) to 1 (the high end)")
            elif abs(v - 0.5) < 0.03:
                p.warn(f"{where}: '{ax}' is {v}, on the axis line, so its quadrant is ambiguous. Decide which side it is on.")
    if len(items) > 12:
        p.warn(f"{len(items)} items: past twelve the labels collide. Group them or split the map.")


def _v_steps(p, d):
    steps = d.get("steps") or []
    for i, st in enumerate(steps):
        where = f"steps[{i}]"
        if not isinstance(st, dict):
            p.err(f"{where} must be an object")
            continue
        _common_element(p, d, st, where)
        _text(p, st, "detail", where, 120)
    if len(steps) < 3:
        p.err(f"{len(steps)} step(s): fewer than three is a sentence or a list, not a picture")
    if len(steps) > 7:
        p.warn(f"{len(steps)} steps: past seven, group them into stages or split the map.")


def parse_time(s):
    s = str(s)
    try:
        if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            return dt.datetime.fromisoformat(s + "T12:00:00"), True
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")), False
    except ValueError:
        return None, False


def _v_timeline(p, d):
    lanes = _ids(p, d.get("lanes") or [], "lanes")
    for lid, l in lanes.items():
        _text(p, l, "label", f"lane '{lid}'", LIMITS["label"], required=True)
    evs = d.get("events") or []
    if not evs:
        p.err("'events' is empty")
    kinds = set()
    for i, e in enumerate(evs):
        where = f"events[{i}]"
        if not isinstance(e, dict):
            p.err(f"{where} must be an object")
            continue
        t, date_only = parse_time(e.get("at"))
        if t is None:
            p.err(f"{where}: 'at' must be an ISO date (2026-08-30) or a date and time with its offset (2026-08-30T14:05:00-04:00)")
        else:
            if not date_only and t.tzinfo is None:
                p.err(f"{where}: 'at' has a time but no offset. Write the time zone, for example -04:00 or Z.")
            kinds.add("date" if date_only else "time")
        if e.get("end") is not None and parse_time(e["end"])[0] is None:
            p.err(f"{where}: 'end' is not an ISO date or date and time")
        if lanes and e.get("lane") not in lanes:
            p.err(f"{where}: lane '{e.get('lane')}' is not declared in 'lanes'")
        _text(p, e, "label", where, 60, required=True)
        _text(p, e, "detail", where, 220)
        if e.get("evidence", "observed") not in ("observed", "illustrative"):
            p.err(f"{where}: evidence is 'observed' or 'illustrative'")
        if e.get("change") is not None and e["change"] not in CHANGES:
            p.err(f"{where}: change must be one of {', '.join(CHANGES)}")
        srcs = e.get("sources", [])
        if not isinstance(srcs, list) or len(srcs) > 3 or any(parse_source(s) is None for s in srcs):
            p.err(f"{where}: 'sources' is a list of at most three 'path:start-end' strings")
    if len(kinds) > 1:
        p.err("events mix dates and date-times. Use one form for every event.")
    if d.get("layout", "list") not in ("list", "scale"):
        p.err("'layout' is 'list' (cards in order, the default) or 'scale' (one line drawn to true scale)")
    marked = sum(1 for e in evs if isinstance(e, dict) and e.get("milestone"))
    if marked > max(2, len(evs) // 3):
        p.warn(f"{marked} of {len(evs)} events are milestones. Keep it for the few the rest lead up to.")
    if d.get("layout") == "scale" and len(evs) > 14:
        p.warn(f"{len(evs)} events on one line: past about 14 the labels collide. Use the list layout or split by phase.")
    if len(lanes) > 4:
        p.warn(f"{len(lanes)} lanes: more than four gets wide. Merge sources that tell the same story.")
    if len(evs) > 30:
        p.warn(f"{len(evs)} events: keep the ones that change the reading, or split by phase.")


# -------------------------------------------------------- citation checking

def elements(d):
    """Every element that can carry sources, as (id, label, element)."""
    key = ELEMENT_KEY[d["type"]]
    out = []
    for i, e in enumerate(d.get(key) or []):
        out.append((e.get("id") or f"e{i + 1}", e.get("label", ""), e))
    return out


def check_sources(d, root):
    """Returns (rows, errors, warnings). rows: one per citation, with a status."""
    rows, errors, warnings = [], [], []
    cited = [(i, l, e) for i, l, e in elements(d) if e.get("sources")]
    if not cited:
        return rows, errors, warnings
    repo = d.get("repo")
    if not repo:
        errors.append("elements cite sources but the file has no 'repo.commit' to check them against")
        return rows, errors, warnings
    commit = repo["commit"]
    if root is None:
        for i, l, e in cited:
            for s in e["sources"]:
                rows.append({"id": i, "label": l, "src": parse_source(s), "status": "unchecked"})
        warnings.append("no repository given (--repo): citations were not checked")
        return rows, errors, warnings
    rc, _ = git(root, "cat-file", "-e", commit + "^{commit}")
    if rc != 0:
        errors.append(f"commit {commit[:10]} does not exist in {root}")
        return rows, errors, warnings
    lines = {}
    paths = set()
    for i, l, e in cited:
        for s in e["sources"]:
            src = parse_source(s)
            status = "verified"
            rc, kind = git(root, "cat-file", "-t", f"{commit}:{src['path']}")
            if rc != 0:
                status = "missing"
                errors.append(f"'{l}': {src['path']} does not exist at {commit[:10]}")
            elif kind.strip() == "tree":
                if src["a"] is not None:
                    status = "missing"
                    errors.append(f"'{l}': {src['path']} is a directory, it cannot have line numbers")
            else:
                paths.add(src["path"])
                if src["a"] is not None:
                    if src["path"] not in lines:
                        _, body = git(root, "show", f"{commit}:{src['path']}")
                        lines[src["path"]] = body.count("\n") + (0 if body.endswith("\n") or not body else 1)
                    if src["b"] > lines[src["path"]]:
                        status = "missing"
                        errors.append(f"'{l}': {src['raw']} runs past the end of the file ({lines[src['path']]} lines at {commit[:10]})")
            rows.append({"id": i, "label": l, "src": src, "status": status})
    if paths:
        _, changed = git(root, "diff", "--name-only", commit, "HEAD", "--", *sorted(paths))
        _, dirty = git(root, "status", "--porcelain", "--", *sorted(paths))
        stale = set(changed.split()) | {ln[3:].strip() for ln in dirty.splitlines() if ln.strip()}
        for r in rows:
            if r["status"] == "verified" and r["src"]["path"] in stale:
                r["status"] = "stale"
        if stale:
            warnings.append("changed since the pinned commit, reread and repin: " + ", ".join(sorted(stale)))
    return rows, errors, warnings


def forge_base(root, commit):
    if root is None:
        return None
    rc, url = git(root, "remote", "get-url", "origin")
    if rc != 0:
        return None
    url = url.strip()
    m = re.match(r"^(?:https?://(?:[^@/]+@)?|git@|ssh://git@)(github\.com|gitlab\.com)[:/](.+?)(?:\.git)?/?$", url)
    if not m:
        return None
    sep = "/-/blob/" if m.group(1) == "gitlab.com" else "/blob/"
    return f"https://{m.group(1)}/{m.group(2)}{sep}{commit}/"


# ------------------------------------------------------------ graph layout

SLOT = 24      # distance between parallel horizontal lines. A label sits 5 above its own line
               # and 11 clear of the line over it, so it reads as belonging to the line below it
VTRACK = 10    # distance between parallel vertical lines
GPAD = 12      # padding of a group box around its cells
GLABEL = 26    # room for a group label above its top row
BEND = 90      # cost of a corner, in pixels of detour it is worth
CROWD = 30     # cost of joining a side of a box that already carries a line


def assign_layers(ids, edges):
    out = {i: [] for i in ids}
    for e in edges:
        if e["src"] != e["dst"]:
            out[e["src"]].append(e["dst"])
    state, back = {}, set()
    for root in ids:
        if root in state:
            continue
        stack = [(root, iter(out[root]))]
        state[root] = 1
        while stack:
            u, it = stack[-1]
            for v in it:
                if state.get(v) == 1:
                    back.add((u, v))
                elif v not in state:
                    state[v] = 1
                    stack.append((v, iter(out[v])))
                    break
            else:
                state[u] = 2
                stack.pop()
    fwd = {i: [v for v in out[i] if (i, v) not in back] for i in ids}
    indeg = {i: 0 for i in ids}
    for u in ids:
        for v in fwd[u]:
            indeg[v] += 1
    preds = dict(indeg)
    queue = [i for i in ids if indeg[i] == 0]
    topo, layer = [], {i: 0 for i in ids}
    while queue:
        u = queue.pop(0)
        topo.append(u)
        for v in fwd[u]:
            layer[v] = max(layer[v], layer[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    for u in reversed(topo):
        if preds[u] == 0 and fwd[u]:
            layer[u] = max(layer[u], min(layer[v] for v in fwd[u]) - 1)
    return layer


def _nearest_free(desired, taken):
    base = int(round(desired))
    for k in range(0, 400):
        for cand in ((base,) if k == 0 else (base + k, base - k)):
            if cand not in taken:
                return cand
    return base


def lifecycle_cells(states, transitions):
    """A fixed grid for a lifecycle, as {id: (column, row)}: the usual path on the top
    row, waits, retries and side steps in a band under it, end and error states in a
    last column. The usual path starts at the start state and keeps following the
    transition to the not yet visited plain state that is listed first."""
    ids = [s["id"] for s in states]
    kind = {s["id"]: s.get("kind") or "state" for s in states}
    order = {i: k for k, i in enumerate(ids)}
    out, nbr = {i: [] for i in ids}, {i: [] for i in ids}
    for e in transitions:
        a, b = e["src"], e["dst"]
        if a != b:
            out[a].append(b)
            nbr[a].append(b)
            nbr[b].append(a)
    cur = next((i for i in ids if kind[i] == "start"), ids[0])
    rail = [cur]
    while True:
        nxt = sorted({v for v in out[cur] if v not in rail and kind[v] in ("state", "start")}, key=order.get)
        if not nxt:
            break
        cur = nxt[0]
        rail.append(cur)
    cell = {i: (c, 0) for c, i in enumerate(rail)}
    terminal = [i for i in ids if i not in cell and kind[i] in ("end", "error")]
    last = len(rail) - 1
    for i in ids:
        if i in cell or i in terminal:
            continue
        # one column to the right of the state it hangs off, so the line between them
        # has a level run to carry its label instead of dropping straight down
        cols = [cell[o][0] for o in nbr[i] if o in cell]
        want = int(round(sum(cols) / len(cols))) + 1 if cols else 0
        taken, spot, r = set(cell.values()), None, 1
        while spot is None:
            for c in sorted(range(last + 2), key=lambda c: (abs(c - want), -c)):
                if (c, r) not in taken:
                    spot = (c, r)
                    break
            r += 1
        cell[i] = spot
    last = max(c for c, _ in cell.values())
    used = set()
    for i in terminal:
        rows = [cell[o][1] for o in nbr[i] if o in cell]
        want = int(round(sum(rows) / len(rows))) if rows else 0
        r = next(c for k in range(len(ids) + 1) for c in (want + k, want - k) if c >= 0 and c not in used)
        used.add(r)
        cell[i] = (last + 1, r)
    return cell


class GraphLayout:
    """Places boxes on a grid of columns (layers) and rows, then routes every
    edge through the gaps between cells, so a line never crosses a box."""

    def __init__(self, nodes, edges, groups):
        self.nodes = {n["id"]: n for n in nodes}
        self.ids = [n["id"] for n in nodes]
        self.edges = edges
        self.groups = groups
        self.layer = assign_layers(self.ids, edges)
        self.nbrs = {i: [] for i in self.ids}
        for e in edges:
            if e["src"] != e["dst"]:
                self.nbrs[e["src"]].append(e["dst"])
                self.nbrs[e["dst"]].append(e["src"])
        self.units = {}
        for n in nodes:
            key = ("g", n["group"]) if n.get("group") else ("n", n["id"])
            self.units.setdefault(key, []).append(n["id"])
        self.local = {}
        for key, mem in self.units.items():
            self.local.update(self._local_rows(mem))

    def _local_rows(self, mem):
        placed = {}
        order = {m: k for k, m in enumerate(self.ids)}
        for L in sorted({self.layer[m] for m in mem}):
            col = [m for m in mem if self.layer[m] == L]
            want = {}
            for m in col:
                rs = [placed[o] for o in self.nbrs[m] if o in placed]
                want[m] = sum(rs) / len(rs) if rs else None
            taken = set()
            for m in sorted(col, key=lambda m: (want[m] is None, want[m] or 0, order[m])):
                if want[m] is None:
                    r = 0
                    while r in taken:
                        r += 1
                else:
                    r = _nearest_free(want[m], taken)
                placed[m] = r
                taken.add(r)
        low = min(placed.values())
        return {m: r - low for m, r in placed.items()}

    def _place(self, order):
        rects, row = [], {}
        for key in order:
            mem = self.units[key]
            l0, l1 = min(self.layer[m] for m in mem), max(self.layer[m] for m in mem)
            h = max(self.local[m] for m in mem) + 1
            ds = [row[o] - self.local[m] for m in mem for o in self.nbrs[m] if o in row]
            want = sum(ds) / len(ds) if ds else 0

            def free(off):
                for (a0, a1, b0, b1) in rects:
                    if l0 <= a1 and a0 <= l1 and off <= b1 and b0 <= off + h - 1:
                        return False
                return True

            base, off = int(round(want)), None
            for k in range(0, 400):
                for cand in ((base,) if k == 0 else (base + k, base - k)):
                    if free(cand):
                        off = cand
                        break
                if off is not None:
                    break
            rects.append((l0, l1, off, off + h - 1))
            for m in mem:
                row[m] = off + self.local[m]
        low = min(row.values())
        return {m: r - low for m, r in row.items()}

    def fixed(self, cell):
        """Route the edges over cells chosen by the caller, {id: (column, row)}."""
        self.layer = {i: cell[i][0] for i in self.ids}
        return Routed(self, {i: cell[i][1] for i in self.ids})

    def best(self):
        keys = list(self.units)
        first = {k: min(self.layer[m] for m in self.units[k]) for k in keys}
        orders = [sorted(keys, key=lambda k: (first[k], keys.index(k))), list(keys),
                  sorted(keys, key=lambda k: (-len(self.units[k]), first[k], keys.index(k)))]
        rng = random.Random(7)
        for _ in range(36 if len(keys) > 2 else 0):
            o = list(keys)
            rng.shuffle(o)
            orders.append(o)
        best, seen = None, set()
        for o in orders:
            row = self._place(o)
            sig = tuple(sorted(row.items()))
            if sig in seen:
                continue
            seen.add(sig)
            res = Routed(self, row)
            if best is None or res.score < best.score:
                best = res
        return best


class Routed:
    def __init__(self, g, row):
        self.g, self.row, self.layer = g, row, g.layer
        self.C = max(g.layer.values()) + 1
        self.R = max(row.values()) + 1
        self.occ = {(g.layer[i], row[i]): i for i in g.ids}
        self.h = {i: g.nodes[i]["h"] for i in g.ids}
        self.w = {i: g.nodes[i]["w"] for i in g.ids}
        self.cgw = [64.0] * (self.C + 1)
        self.rgh = [36.0] * (self.R + 1)
        self.cgw[0] = self.cgw[-1] = 22.0
        self.rgh[0] = self.rgh[-1] = 18.0
        self.vtracks = [0] * (self.C + 1)
        self.htracks = [0] * (self.R + 1)
        self.group_top = set()
        for key, mem in g.units.items():
            if key[0] == "g":
                self.group_top.add(min(row[m] for m in mem))
        self.loops = [e for e in g.edges if e["src"] == e["dst"]]
        self.edges = [e for e in g.edges if e["src"] != e["dst"]]
        self.off = {}
        self._geometry()
        self.sides, self.load = {}, {}
        for k, e in enumerate(self.edges):
            ss, ts = self.sides[k] = self._choose_sides(e)
            for key in ((e["src"], ss), (e["dst"], ts)):
                self.load[key] = self.load.get(key, 0) + 1
        self._slots()
        self._geometry()
        self.paths = {k: self._route(e, *self.sides[k], self._port(k, "s"), self._port(k, "t"))[1]
                      for k, e in enumerate(self.edges)}
        self._tracks()
        self._geometry()
        for _ in range(4):
            self._points()
            if not self._fit_labels():
                break
            self._geometry()
        self._points()
        self._measure()

    # geometry -----------------------------------------------------------
    def _geometry(self):
        colw = [0.0] * self.C
        rowh = [0.0] * self.R
        for i in self.g.ids:
            colw[self.layer[i]] = max(colw[self.layer[i]], self.w[i])
            rowh[self.row[i]] = max(rowh[self.row[i]], self.h[i])
        self.colw, self.rowh = colw, rowh
        self.gx0, self.colx, x = [], [], 0.0
        for c in range(self.C):
            self.gx0.append(x)
            x += self.cgw[c]
            self.colx.append(x)
            x += colw[c]
        self.gx0.append(x)
        self.W = x + self.cgw[self.C]
        self.gy0, self.rowy, y = [], [], 0.0
        for r in range(self.R):
            self.gy0.append(y)
            y += self.rgh[r]
            self.rowy.append(y)
            y += rowh[r]
        self.gy0.append(y)
        self.H = y + self.rgh[self.R]
        self.pos = {}
        for i in self.g.ids:
            c, r = self.layer[i], self.row[i]
            self.pos[i] = (self.colx[c] + (colw[c] - self.w[i]) / 2, self.rowy[r] + (rowh[r] - self.h[i]) / 2)

    def X(self, vk, k=None):
        if vk[0] == "g":
            return self.gx0[vk[1]] + self.cgw[vk[1]] / 2
        return self._port(k, vk[1])[0]

    def Y(self, hk, k=None):
        if hk[0] == "h":
            return self.gy0[hk[1]] + self.rgh[hk[1]] / 2
        return self._port(k, hk[1])[1]

    def _port(self, k, end, side=None):
        e = self.edges[k]
        i = e["src"] if end == "s" else e["dst"]
        side = side or self.sides[k][0 if end == "s" else 1]
        x, y = self.pos[i]
        w, h = self.w[i], self.h[i]
        off = self.off.get((k, end), 0.0)
        fixed = e.get("sy" if end == "s" else "ty")
        if side in ("left", "right"):
            py = y + fixed if fixed is not None else y + h / 2 + off
            return (x + w if side == "right" else x, py)
        return (x + w / 2 + off, y + h if side == "bottom" else y)

    # routing ------------------------------------------------------------
    def _choose_sides(self, e):
        s, t = e["src"], e["dst"]
        ls, lt, rs, rt = self.layer[s], self.layer[t], self.row[s], self.row[t]
        up, down = rt < rs, rt > rs
        if lt > ls:
            cands = [("right", "left")]
            if up:
                cands += [("top", "left"), ("right", "bottom"), ("top", "bottom")]
            if down:
                cands += [("bottom", "left"), ("right", "top"), ("bottom", "top")]
        elif lt < ls:
            cands = [("left", "right"), ("bottom", "bottom"), ("top", "top")]
            if up:
                cands += [("top", "right"), ("left", "bottom")]
            if down:
                cands += [("bottom", "right"), ("left", "top")]
        else:
            cands = [("bottom", "top") if rt > rs else ("top", "bottom"), ("right", "right"), ("left", "left")]
        if e.get("sy") is not None or e.get("ty") is not None:
            cands = [c for c in cands if c[0] in ("left", "right") and c[1] in ("left", "right")] or [("right", "left")]
        best = None
        for ss, ts in cands:
            cost, _ = self._route(e, ss, ts, self._side_mid(s, ss), self._side_mid(t, ts))
            # a side that already carries lines costs more, so a hub spreads over its sides
            cost += CROWD * (self.load.get((s, ss), 0) + self.load.get((t, ts), 0))
            if best is None or cost < best[0]:
                best = (cost, (ss, ts))
        return best[1]

    def _side_mid(self, i, side):
        x, y = self.pos[i]
        w, h = self.w[i], self.h[i]
        return {"right": (x + w, y + h / 2), "left": (x, y + h / 2),
                "bottom": (x + w / 2, y + h), "top": (x + w / 2, y)}[side]

    def _route(self, e, sside, tside, sp, tp):
        s, t = e["src"], e["dst"]
        cs, ct, rs, rt = self.layer[s], self.layer[t], self.row[s], self.row[t]
        same_line = rs == rt and abs(sp[1] - tp[1]) < 0.5 and sside in ("left", "right") and tside in ("left", "right")
        ty_key = ("y", "s") if same_line else ("y", "t")

        px = {"s": sp[0], "t": tp[0]}
        py = {"s": sp[1], "t": tp[1]}
        prow = {"s": rs, "t": rt}
        stub_line, stub_col = {}, {}

        def ends(side, c, r, key, pkey, other_key, other_row, other_side):
            if side == "right":
                return (("g", c + 1), key), "H"
            if side == "left":
                return (("g", c), key), "H"
            # a line leaving the top or bottom may run on through empty cells
            step = 1 if side == "bottom" else -1
            hks, rr = [("h", r + 1 if side == "bottom" else r)], r + step
            while 0 <= rr < self.R and (c, rr) not in self.occ:
                if other_row == rr and other_side in ("left", "right"):
                    hks.append(other_key)
                hks.append(("h", rr + 1 if side == "bottom" else rr))
                rr += step
            stub_line[pkey] = hks
            stub_col[pkey] = c
            return (("p", pkey), hks[0]), "V"

        start, sdir = ends(sside, cs, rs, ("y", "s"), "s", ty_key, rt, tside)
        goal, gdir = ends(tside, ct, rt, ty_key, "t", ("y", "s"), rs, sside)

        def X(vk):
            return self.gx0[vk[1]] + self.cgw[vk[1]] / 2 if vk[0] == "g" else px[vk[1]]

        def Y(hk):
            return self.gy0[hk[1]] + self.rgh[hk[1]] / 2 if hk[0] == "h" else py[hk[1]]

        stubs = {}
        for pkey, hks in stub_line.items():
            for hk in hks:
                stubs.setdefault(hk, []).append(("p", pkey))
        hkeys = [("h", h) for h in range(self.R + 1)]
        ykeys = [("y", "s")] + ([] if same_line else [("y", "t")])
        hkeys_sorted = sorted(hkeys + ykeys, key=Y)

        def neighbours(v):
            vk, hk = v
            res = []
            if hk[0] == "h":
                line = sorted([("g", g) for g in range(self.C + 1)] + stubs.get(hk, []), key=X)
                i = line.index(vk)
                for j in (i - 1, i + 1):
                    if 0 <= j < len(line):
                        res.append(((line[j], hk), "H", abs(X(line[j]) - X(vk)) * 1.15))
            elif vk[0] == "g":
                r = prow[hk[1]]
                g = vk[1]
                if g + 1 <= self.C and (g, r) not in self.occ:
                    res.append(((("g", g + 1), hk), "H", abs(X(("g", g + 1)) - X(vk))))
                if g - 1 >= 0 and (g - 1, r) not in self.occ:
                    res.append(((("g", g - 1), hk), "H", abs(X(("g", g - 1)) - X(vk))))
                for pv in stubs.get(hk, []):
                    if stub_col[pv[1]] in (g, g - 1):
                        res.append(((pv, hk), "H", abs(X(pv) - X(vk))))
            else:
                c = stub_col[vk[1]]
                for g in (c, c + 1):
                    res.append(((("g", g), hk), "H", abs(X(("g", g)) - X(vk))))
            if vk[0] == "g":
                i = hkeys_sorted.index(hk)
                for j in (i - 1, i + 1):
                    if 0 <= j < len(hkeys_sorted):
                        res.append(((vk, hkeys_sorted[j]), "V", abs(Y(hkeys_sorted[j]) - Y(hk))))
            else:
                hks = stub_line[vk[1]]
                i = hks.index(hk)
                for j in (i - 1, i + 1):
                    if 0 <= j < len(hks):
                        res.append(((vk, hks[j]), "V", abs(Y(hks[j]) - Y(hk))))
            return res

        first = abs(X(start[0]) - sp[0]) + abs(Y(start[1]) - sp[1])
        heap = [(first, 0, start, sdir, None)]
        seen, came, n, done = {}, {}, 0, None
        while heap:
            cost, _, v, d, prev = heapq.heappop(heap)
            if (v, d) in seen:
                continue
            seen[(v, d)] = cost
            came[(v, d)] = prev
            if v == goal:
                extra = 0 if d == gdir else BEND
                if done is None or cost + extra < done[0]:
                    done = (cost + extra, (v, d))
                if len([1 for dd in ("H", "V") if (goal, dd) in seen]) == 2:
                    break
                continue
            for nv, nd, length in neighbours(v):
                if (nv, nd) in seen:
                    continue
                n += 1
                heapq.heappush(heap, (cost + length + (BEND if nd != d else 0), n, nv, nd, (v, d)))
        if done is None:
            return 1e9, [start, goal]
        path, cur = [], done[1]
        while cur is not None:
            path.append(cur[0])
            cur = came[cur]
        path.reverse()
        last = abs(X(goal[0]) - tp[0]) + abs(Y(goal[1]) - tp[1])
        return done[0] + last, path

    def _slots(self):
        by_side = {}
        for k, e in enumerate(self.edges):
            for end, i, o in (("s", e["src"], e["dst"]), ("t", e["dst"], e["src"])):
                side = self.sides[k][0 if end == "s" else 1]
                if side in ("left", "right") and e.get("sy" if end == "s" else "ty") is not None:
                    continue
                ox, oy = self.pos[o][0] + self.w[o] / 2, self.pos[o][1] + self.h[o] / 2
                by_side.setdefault((i, side), []).append((oy if side in ("left", "right") else ox, k, end))
        for (i, side), lst in by_side.items():
            lst.sort()
            pitch = SLOT if side in ("left", "right") else 20
            for j, (_, k, end) in enumerate(lst):
                self.off[(k, end)] = (j - (len(lst) - 1) / 2) * pitch
            if side in ("left", "right"):
                self.h[i] = max(self.h[i], (len(lst) - 1) * pitch + 30)
            else:
                self.w[i] = max(self.w[i], (len(lst) - 1) * pitch + 40)
        counts = {key: len(v) for key, v in by_side.items()}
        for k, e in enumerate(self.edges):
            ss, ts = self.sides[k]
            if {ss, ts} != {"left", "right"} or self.row[e["src"]] != self.row[e["dst"]]:
                continue
            if e.get("sy") is not None or e.get("ty") is not None:
                continue
            a, b = self.off[(k, "s")], self.off[(k, "t")]
            if a == b:
                continue
            if counts[(e["dst"], ts)] == 1:
                self.off[(k, "t")] = a
            elif counts[(e["src"], ss)] == 1:
                self.off[(k, "s")] = b

    def _segments(self, k):
        """Runs of the path on one line: (orientation, line key, first vertex, last vertex)."""
        path, segs, i = self.paths[k], [], 0
        while i < len(path) - 1:
            a, b = path[i], path[i + 1]
            o = "H" if a[1] == b[1] else "V"
            j = i + 1
            while j < len(path) - 1 and ((path[j + 1][1] == a[1]) if o == "H" else (path[j + 1][0] == a[0])):
                j += 1
            segs.append((o, a[1] if o == "H" else a[0], path[i], path[j]))
            i = j
        return segs

    def _tracks(self):
        vs, hs = {}, {}
        for k in self.paths:
            path = self.paths[k]
            sp, tp = self._port(k, "s"), self._port(k, "t")
            for o, line, a, b in self._segments(k):
                if o == "V" and line[0] == "g":
                    gx = self.X(line)
                    i, j = path.index(a), path.index(b)
                    before = self.X(path[i - 1][0], k) if i > 0 else sp[0]
                    after = self.X(path[j + 1][0], k) if j < len(path) - 1 else tp[0]
                    ends = []
                    for v, other in ((a, before), (b, after)):
                        if v[1][0] == "y":
                            ends.append((self.Y(v[1], k), "L" if other < gx else "R"))
                    y0, y1 = sorted((self.Y(a[1], k), self.Y(b[1], k)))
                    vs.setdefault(line[1], []).append((y0, y1, k, ends))
                elif o == "H" and line[0] == "h":
                    x0, x1 = sorted((self.X(a[0], k), self.X(b[0], k)))
                    hs.setdefault(line[1], []).append((x0, x1, k, []))
        self.vt, self.ht = {}, {}
        for store, out, counts in ((vs, self.vt, self.vtracks), (hs, self.ht, self.htracks)):
            for line, items in store.items():
                items.sort(key=lambda it: (it[0], it[1], it[2]))
                # a line that arrives from the left at some height stays left of one
                # that leaves to the right at the same height, so they never share a run
                after = {n: set() for n in range(len(items))}
                for m, A in enumerate(items):
                    for n, B in enumerate(items):
                        if m == n:
                            continue
                        if any(sa == "L" and sb == "R" and abs(ya - yb) < 6 for ya, sa in A[3] for yb, sb in B[3]):
                            after[n].add(m)
                tracks, placed, pending = [], {}, list(range(len(items)))
                while pending:
                    ready = [n for n in pending if not (after[n] - set(placed))] or pending[:1]
                    n = ready[0]
                    pending.remove(n)
                    lo, hi, k, _ = items[n]
                    t = max([placed[m] + 1 for m in after[n] if m in placed] + [0])
                    while True:
                        if t >= len(tracks):
                            tracks.append([])
                        if all(hi < a0 - 6 or lo > a1 + 6 for a0, a1 in tracks[t]):
                            break
                        t += 1
                    tracks[t].append((lo, hi))
                    placed[n] = t
                    out[(line, k)] = t
                counts[line] = len(tracks)
        for g in range(self.C + 1):
            inner = 0 < g < self.C
            need = 14 + self.vtracks[g] * VTRACK + 14
            self.cgw[g] = max(64.0 if inner else 22.0, need)
        looped = {self.row[e["src"]] for e in self.loops}
        for h in range(self.R + 1):
            inner = 0 < h < self.R
            label = GLABEL if h in self.group_top else 10
            need = 10 + self.htracks[h] * SLOT + (6 if self.htracks[h] else 0) + label
            if h in looped:
                need += 22
            self.rgh[h] = max(36.0 if inner else 18.0, need)

    def _track_x(self, g, t):
        return self.gx0[g] + 14 + t * VTRACK + 4

    def _track_y(self, h, t):
        return self.gy0[h] + 10 + t * SLOT + 12

    def _points(self):
        self.pts = {}
        for k, e in enumerate(self.edges):
            segs = self._segments(k)
            vx, hy = {}, {}
            for o, line, a, b in segs:
                if o == "V" and line[0] == "g":
                    vx[line] = self._track_x(line[1], self.vt[(line[1], k)])
                elif o == "H" and line[0] == "h":
                    hy[line] = self._track_y(line[1], self.ht[(line[1], k)])
            sp, tp = self._port(k, "s"), self._port(k, "t")
            pts = [sp]
            for vk, hk in self.paths[k]:
                x = vx.get(vk, self.X(vk, k))
                y = hy.get(hk, self.Y(hk, k))
                pts.append((x, y))
            pts.append(tp)
            # the stubs leave and enter a box square on
            ss, ts = self.sides[k]
            if ss in ("left", "right"):
                pts[1] = (pts[1][0], sp[1])
            else:
                pts[1] = (sp[0], pts[1][1])
            if ts in ("left", "right"):
                pts[-2] = (pts[-2][0], tp[1])
            else:
                pts[-2] = (tp[0], pts[-2][1])
            clean = [pts[0]]
            for p in pts[1:]:
                if abs(p[0] - clean[-1][0]) < 0.01 and abs(p[1] - clean[-1][1]) < 0.01:
                    continue
                if len(clean) >= 2:
                    a, b = clean[-2], clean[-1]
                    if (abs(a[0] - b[0]) < 0.01 and abs(b[0] - p[0]) < 0.01) or (abs(a[1] - b[1]) < 0.01 and abs(b[1] - p[1]) < 0.01):
                        clean[-1] = p
                        continue
                clean.append(p)
            self.pts[k] = clean

    def _label_seg(self, k):
        pts, best = self.pts[k], None
        for a, b in zip(pts, pts[1:]):
            if abs(a[1] - b[1]) < 0.01:
                length = abs(a[0] - b[0])
                if best is None or length > best[0]:
                    best = (length, a, b)
        return best

    def _fit_labels(self):
        grow = {}
        for k, e in enumerate(self.edges):
            text = e.get("text")
            if not text:
                continue
            need = tw(text, FS_EDGE) + 18
            seg = self._label_seg(k)
            if seg is None:
                continue
            length, a, b = seg
            if length >= need:
                continue
            x0, x1 = sorted((a[0], b[0]))
            best, best_ov = 0, -1.0
            for g in range(self.C + 1):
                ov = min(x1, self.gx0[g] + self.cgw[g]) - max(x0, self.gx0[g])
                if ov > best_ov:
                    best, best_ov = g, ov
            grow[best] = max(grow.get(best, 0.0), need - length)
        for g, extra in grow.items():
            self.cgw[g] += extra
        return bool(grow)

    def _measure(self):
        segs = []
        for k, pts in self.pts.items():
            for a, b in zip(pts, pts[1:]):
                segs.append((k, a, b))
        cross = overlap = 0
        for i in range(len(segs)):
            k1, a, b = segs[i]
            for j in range(i + 1, len(segs)):
                k2, c, d = segs[j]
                if k1 == k2:
                    continue
                h1, h2 = abs(a[1] - b[1]) < 0.01, abs(c[1] - d[1]) < 0.01
                if h1 != h2:
                    (ha, hb), (va, vb) = ((a, b), (c, d)) if h1 else ((c, d), (a, b))
                    x0, x1 = sorted((ha[0], hb[0]))
                    y0, y1 = sorted((va[1], vb[1]))
                    if x0 + 0.5 < va[0] < x1 - 0.5 and y0 + 0.5 < ha[1] < y1 - 0.5:
                        cross += 1
                elif h1:
                    if abs(a[1] - c[1]) < 3:
                        lo = max(min(a[0], b[0]), min(c[0], d[0]))
                        hi = min(max(a[0], b[0]), max(c[0], d[0]))
                        if hi - lo > 8 and not self._shared_end(k1, k2):
                            overlap += 1
                else:
                    if abs(a[0] - c[0]) < 3:
                        lo = max(min(a[1], b[1]), min(c[1], d[1]))
                        hi = min(max(a[1], b[1]), max(c[1], d[1]))
                        if hi - lo > 8 and not self._shared_end(k1, k2):
                            overlap += 1
        through = 0
        for _, a, b in segs:
            x0, x1 = sorted((a[0], b[0]))
            y0, y1 = sorted((a[1], b[1]))
            for i in self.g.ids:
                nx, ny = self.pos[i]
                if x0 < nx + self.w[i] - 2 and x1 > nx + 2 and y0 < ny + self.h[i] - 2 and y1 > ny + 2:
                    through += 1
        self.through = through
        bends = sum(max(0, len(p) - 2) for p in self.pts.values())
        length = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for _, a, b in segs)
        self.crossings, self.overlaps, self.bends = cross, overlap, bends
        self.score = 60 * cross + 400 * overlap + 2000 * through + 8 * bends + length / 30 + 20 * self.R + 5 * self.C

    def _shared_end(self, k1, k2):
        a, b = self.edges[k1], self.edges[k2]
        return bool({a["src"], a["dst"]} & {b["src"], b["dst"]}) and (
            self.pts[k1][0] == self.pts[k2][0] or self.pts[k1][-1] == self.pts[k2][-1])

    def group_box(self, gid):
        mem = self.g.units[("g", gid)]
        c0, c1 = min(self.layer[m] for m in mem), max(self.layer[m] for m in mem)
        r0, r1 = min(self.row[m] for m in mem), max(self.row[m] for m in mem)
        x0, x1 = self.colx[c0] - GPAD, self.colx[c1] + self.colw[c1] + GPAD
        y0, y1 = self.rowy[r0] - GLABEL + 2, self.rowy[r1] + self.rowh[r1] + 8
        return x0, y0, x1 - x0, y1 - y0


# ---------------------------------------------------------------- svg bits

LIGHT = {"bg": "#FFFFFF", "panel": "#F4F5F8", "fg": "#0A1530", "muted": "#58607A", "line": "#8A93AC",
         "border": "#B7BFD0", "soft": "#ECEEF3", "accent": "#1B4DCC", "add": "#0B7A60", "mod": "#8C6500",
         "del": "#B23A2A", "leak": "#D14836"}
DARK = {"bg": "#0A1530", "panel": "#111D3E", "fg": "#F4F5F8", "muted": "#8A94B0", "line": "#7C88A8",
        "border": "#35466F", "soft": "#16234A", "accent": "#8FB0F5", "add": "#8FE8CF", "mod": "#F2CF6B",
        "del": "#F7B0A6", "leak": "#F08A7B"}


def css_vars(theme, scope):
    def block(vals):
        return "".join(f"--sm-{k}:{v};" for k, v in vals.items())
    if theme == "light":
        return f"{scope}{{{block(LIGHT)}}}"
    if theme == "dark":
        return f"{scope}{{{block(DARK)}}}"
    return f"{scope}{{{block(LIGHT)}}}@media (prefers-color-scheme: dark){{{scope}{{{block(DARK)}}}}}"


SVG_CSS = """
.sm text{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"DejaVu Sans Mono",monospace;fill:var(--sm-fg)}
.sm .bg{fill:var(--sm-bg)}
.sm .box{fill:var(--sm-panel);stroke:var(--sm-border);stroke-width:1.4}
.sm .box.heavy{stroke:var(--sm-fg);stroke-width:2.6}
.sm .box.dashed{stroke-dasharray:5 4}
.sm .inner{fill:none;stroke:var(--sm-border);stroke-width:1.2}
.sm .pause{fill:var(--sm-muted)}
.sm .tile{fill:#FFFFFF}
.sm .lbl{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;font-size:13.5px;font-weight:700}
.sm .sub{font-size:11px;fill:var(--sm-muted)}
.sm .cap{font-size:9px;letter-spacing:.08em;fill:var(--sm-muted)}
.sm .edge{fill:none;stroke:var(--sm-line);stroke-width:1.5}
.sm .edge.async{stroke-dasharray:6 4}
.sm .edge.data{stroke-dasharray:2 4;stroke-linecap:round}
.sm .edge.return{stroke-dasharray:6 4}
.sm .edge.leak,.sm .edge.pain{stroke:var(--sm-leak);stroke-width:2}
.sm .edge.manual{stroke-dasharray:10 4 2 4}
.sm .box.pain{stroke:var(--sm-leak);stroke-width:2}
.sm .cap.pain{fill:var(--sm-leak);font-weight:700}
.sm .axisl{stroke:var(--sm-line);stroke-width:1.4}
.sm .pt{fill:var(--sm-line)}
.sm .pt.focus{fill:var(--sm-fg)}
.sm .ring{fill:none;stroke:var(--sm-fg);stroke-width:1.6}
.sm .num{font-size:13px;font-weight:700}
.sm .qname{font-size:10px;letter-spacing:.1em;fill:var(--sm-muted);font-weight:700}
.sm .elbl{font-size:11px;paint-order:stroke;stroke:var(--sm-bg);stroke-width:5px;stroke-linejoin:round}
.sm .elbl.leak,.sm .elbl.pain{fill:var(--sm-leak);font-weight:700}
.sm .group{fill:var(--sm-soft);fill-opacity:.55;stroke:var(--sm-border);stroke-width:1.2;stroke-dasharray:7 5}
.sm .glbl{font-size:9.5px;letter-spacing:.1em;fill:var(--sm-muted);font-weight:700}
.sm .badge{fill:var(--sm-bg);stroke:var(--sm-accent);stroke-width:1.2}
.sm .badge-t{font-size:9px;fill:var(--sm-accent);font-weight:700}
.sm a:hover .badge{fill:var(--sm-accent)}
.sm a:hover .badge-t{fill:var(--sm-bg)}
.sm .faded{opacity:.45}
.sm .added .box{stroke:var(--sm-add);stroke-width:2.4}
.sm .modified .box{stroke:var(--sm-mod);stroke-width:2.4}
.sm .removed .box{stroke:var(--sm-del);stroke-dasharray:3 4}
.sm .removed .lbl{text-decoration:line-through}
.sm .removed{opacity:.7}
.sm .chg{font-size:8.5px;font-weight:700;letter-spacing:.08em}
.sm .chg.added{fill:var(--sm-add)}.sm .chg.modified{fill:var(--sm-mod)}.sm .chg.removed{fill:var(--sm-del)}
.sm .edge.added{stroke:var(--sm-add);stroke-width:2.2}
.sm .edge.modified{stroke:var(--sm-mod);stroke-width:2.2}
.sm .edge.removed{stroke:var(--sm-del);stroke-dasharray:2 5}
.sm .elbl.added{fill:var(--sm-add)}.sm .elbl.modified{fill:var(--sm-mod)}.sm .elbl.removed{fill:var(--sm-del)}
.sm .life{stroke:var(--sm-border);stroke-width:1.2;stroke-dasharray:3 5}
.sm .rule{stroke:var(--sm-border);stroke-width:1}
.sm .row-alt{fill:var(--sm-soft);fill-opacity:.6}
.sm .key{font-size:8.5px;font-weight:700;fill:var(--sm-accent)}
.sm .dot{fill:var(--sm-accent)}
.sm .span{stroke:var(--sm-accent);stroke-width:5;stroke-linecap:round;opacity:.55}
.sm .axis{font-size:10.5px;fill:var(--sm-muted)}
.sm .axis.day{fill:var(--sm-fg);font-weight:700}
.sm .mk{fill:var(--sm-line)}
.sm .mk.leak{fill:var(--sm-leak)}.sm .mk.added{fill:var(--sm-add)}.sm .mk.modified{fill:var(--sm-mod)}.sm .mk.removed{fill:var(--sm-del)}
.sm .mko{fill:none;stroke:var(--sm-line);stroke-width:1.4}
"""

CHANGE_SIGN = {"added": "(+)", "modified": "(~)", "removed": "(-)"}
CHANGE_WORD = {"en": {"added": "ADDED", "modified": "CHANGED", "removed": "REMOVED"},
               "es": {"added": "NUEVO", "modified": "CAMBIA", "removed": "ELIMINADO"}}


class Svg:
    def __init__(self, uid, lang="en", badges=True):
        self.uid, self.lang, self.out, self.badges = uid, lang, [], badges
        self.used = set()

    def add(self, s):
        self.out.append(s)

    def text(self, x, y, s, cls, anchor="start", extra=""):
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" class="{cls}" text-anchor="{anchor}"{extra}>{esc(s)}</text>')

    def marker(self, kind):
        return f"url(#{self.uid}-m-{kind})"

    def defs(self):
        ms = []
        for kind in ("line", "leak", "added", "modified", "removed"):
            cls = "mk" if kind == "line" else f"mk {kind}"
            ms.append(f'<marker id="{self.uid}-m-{kind}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" '
                      f'markerHeight="8" orient="auto-start-reverse"><path d="M0,1 L10,5 L0,9 z" class="{cls}"/></marker>')
        ms.append(f'<marker id="{self.uid}-m-open" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" '
                  f'markerHeight="9" orient="auto-start-reverse"><path d="M1,1 L9,5 L1,9" class="mko"/></marker>')
        return "<defs>" + "".join(ms) + "</defs>"

    def wrap(self, w, h, title, theme="auto", standalone=False, desc=""):
        w, h = math.ceil(w), math.ceil(h)
        style = css_vars(theme, f"#{self.uid}") + SVG_CSS.replace(".sm ", f"#{self.uid} ") if standalone else ""
        head = '<?xml version="1.0" encoding="UTF-8"?>\n' if standalone else ""
        st = f"<style>{style}</style>" if standalone else ""
        named = f"{self.uid}-title" + (f" {self.uid}-desc" if desc else "")
        dtag = f'<desc id="{self.uid}-desc">{esc(desc)}</desc>' if desc else ""
        return (f'{head}<svg xmlns="http://www.w3.org/2000/svg" id="{self.uid}" class="sm" viewBox="0 0 {w} {h}" '
                f'width="{w}" height="{h}" role="img" aria-labelledby="{named}">'
                f'<title id="{self.uid}-title">{esc(title)}</title>{dtag}{st}'
                f'{self.defs()}<rect class="bg" width="{w}" height="{h}"/>{"".join(self.out)}</svg>')


def poly_path(pts, r=7):
    if len(pts) < 2:
        return ""
    d = [f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"]
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        l1 = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        l2 = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        rr = min(r, l1 / 2, l2 / 2)
        if rr < 1:
            d.append(f"L{p1[0]:.1f},{p1[1]:.1f}")
            continue
        a = (p1[0] - (p1[0] - p0[0]) / l1 * rr, p1[1] - (p1[1] - p0[1]) / l1 * rr)
        b = (p1[0] + (p2[0] - p1[0]) / l2 * rr, p1[1] + (p2[1] - p1[1]) / l2 * rr)
        d.append(f"L{a[0]:.1f},{a[1]:.1f} Q{p1[0]:.1f},{p1[1]:.1f} {b[0]:.1f},{b[1]:.1f}")
    d.append(f"L{pts[-1][0]:.1f},{pts[-1][1]:.1f}")
    return " ".join(d)


KIND_CAP = {"en": {"actor": "ACTOR", "ui": "UI", "service": "SERVICE", "module": "MODULE", "store": "STORE",
                   "queue": "QUEUE", "external": "EXTERNAL", "start": "START", "wait": "WAITING", "end": "END",
                   "error": "ERROR", "decision": "DECISION"},
            "es": {"actor": "ACTOR", "ui": "UI", "service": "SERVICIO", "module": "MÓDULO", "store": "ALMACÉN",
                   "queue": "COLA", "external": "EXTERNO", "start": "INICIO", "wait": "EN ESPERA", "end": "FIN",
                   "error": "ERROR", "decision": "DECISIÓN"}}


def measure_box(n, lang):
    cap = KIND_CAP[lang].get(n.get("kind"), "")
    if n.get("pain"):
        cap = (cap + " · " if cap else "") + ("PUNTO DE DOLOR" if lang == "es" else "PAIN POINT")
    if n.get("assumed"):
        cap = (cap + " · " if cap else "") + ("SUPUESTO" if lang == "es" else "ASSUMED")
    if n.get("change"):
        cap = (cap + " · " if cap else "") + CHANGE_WORD[lang][n["change"]]
    lines = wrap(n["label"], 20)
    subs = wrap(n.get("sub", ""), 26)
    w = max([112.0] + [tw(l, FS_LABEL, CHAR_SANS) + 30 for l in lines] + [tw(s, FS_SUB) + 30 for s in subs] +
            [tw(cap, FS_CAP) * 1.1 + 44])
    h = 14 + (13 if cap else 0) + len(lines) * 17 + len(subs) * 14 + 10
    n["_cap"], n["_lines"], n["_subs"] = cap, lines, subs
    n["w"], n["h"] = w + (ICON_W if n.get("icon") else 0), max(h, 48.0)


def draw_box(svg, n, x, y, w, h, badge=None):
    kind = n.get("kind")
    cls = "box"
    if n.get("emphasis"):
        cls += " heavy"
        svg.used.add(("emphasis", ""))
    if kind == "external" or n.get("assumed"):
        cls += " dashed"
    if n.get("pain"):
        cls += " pain"
        svg.used.add(("pain", ""))
    if kind in ("start", "wait", "end", "decision"):
        svg.used.add(("state", kind))
    gcls = " ".join(c for c in (n.get("change"), "faded" if n.get("faded") else None) if c)
    svg.add(f'<g class="{gcls}">' if gcls else "<g>")
    if n.get("note"):
        svg.add(f"<title>{esc(n['note'])}</title>")
    rx = min(h / 2, 24) if kind in ("actor", "start") else 6
    if kind == "decision":
        # cut corners: a decision is told apart by its shape, and every side stays flat for its lines
        c = 11
        svg.add(f'<path class="{cls}" d="M{x + c:.1f},{y:.1f} h{w - 2 * c:.1f} l{c},{c} v{h - 2 * c:.1f} l{-c},{c} '
                f'h{-(w - 2 * c):.1f} l{-c},{-c} v{-(h - 2 * c):.1f} z"/>')
    elif kind == "store":
        e = 7
        svg.add(f'<path class="{cls}" d="M{x:.1f},{y + e:.1f} a{w / 2:.1f},{e} 0 0 1 {w:.1f},0 v{h - 2 * e:.1f} '
                f'a{w / 2:.1f},{e} 0 0 1 {-w:.1f},0 z"/>')
        svg.add(f'<path class="inner" d="M{x:.1f},{y + e:.1f} a{w / 2:.1f},{e} 0 0 0 {w:.1f},0"/>')
    else:
        svg.add(f'<rect class="{cls}" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx:.1f}"/>')
    if kind == "queue":
        for k in (6, 11):
            svg.add(f'<line class="inner" x1="{x + k:.1f}" y1="{y + 6:.1f}" x2="{x + k:.1f}" y2="{y + h - 6:.1f}"/>')
    if kind == "ui":
        svg.add(f'<line class="inner" x1="{x:.1f}" y1="{y + 9:.1f}" x2="{x + w:.1f}" y2="{y + 9:.1f}"/>')
    if kind == "end":
        svg.add(f'<rect class="inner" x="{x + 4:.1f}" y="{y + 4:.1f}" width="{w - 8:.1f}" height="{h - 8:.1f}" rx="4"/>')
    if n.get("icon"):
        uri = icon_data(n["icon"])
        if uri:
            # a white tile under it: many icons are drawn in black for a light page
            svg.add(f'<rect class="tile" x="{x + 8:.1f}" y="{y + h / 2 - 14:.1f}" width="28" height="28" rx="5"/>'
                    f'<image href="{uri}" x="{x + 10:.1f}" y="{y + h / 2 - 12:.1f}" width="24" height="24"/>')
            svg.used.add(("icon", ""))
    elif kind == "wait":
        # a pause mark: parked until something outside happens. Dashes are kept for "assumed".
        for k in (9, 14):
            svg.add(f'<rect class="pause" x="{x + k:.1f}" y="{y + 8:.1f}" width="2.6" height="9" rx="1"/>')
    content = (13 if n["_cap"] else 0) + len(n["_lines"]) * 17 + len(n["_subs"]) * 14
    cy = y + (h - content) / 2 + (3 if kind == "store" else 0)
    cx = x + w / 2 + (ICON_W / 2 if n.get("icon") else 0)
    if n["_cap"]:
        cc = "cap" + (f" chg {n['change']}" if n.get("change") else " pain" if n.get("pain") else "")
        svg.text(cx, cy + 8, n["_cap"], cc, "middle")
        cy += 13
    for l in n["_lines"]:
        svg.text(cx, cy + 13, l, "lbl", "middle")
        cy += 17
    for s in n["_subs"]:
        svg.text(cx, cy + 10.5, s, "sub", "middle")
        cy += 14
    svg.add("</g>")
    if badge:
        draw_badge(svg, x + w - 4, y + 2, badge)


def draw_badge(svg, cx, cy, badge):
    num, href, tip = badge
    wide = 9 + 3 * (len(str(num)) - 1)
    inner = (f'<rect class="badge" x="{cx - wide:.1f}" y="{cy - 9:.1f}" width="{wide * 2:.1f}" height="18" rx="9"/>'
             f'<text class="badge-t" x="{cx:.1f}" y="{cy + 3.2:.1f}" text-anchor="middle">{esc(num)}</text>')
    if href:
        svg.add(f'<a href="{esc(href)}"><title>{esc(tip)}</title>{inner}</a>')
    else:
        svg.add(f"<g><title>{esc(tip)}</title>{inner}</g>")


def badge_for(svg, d, e, eid, numbers):
    if not d.get("repo") or not svg.badges:
        return None
    lang = d.get("language", "en")
    if e.get("sources"):
        n = numbers[eid]
        return (n, f"#{svg.uid}-src-{n}", ("Fuente " if lang == "es" else "Source ") + str(n))
    if e.get("assumed"):
        return ("?", None, "Supuesto, no verificado en el código" if lang == "es" else "Assumed, not checked against the code")
    return None


def number_sources(d):
    nums, n = {}, 0
    for eid, _, e in elements(d):
        if e.get("sources"):
            n += 1
            nums[eid] = n
    return nums


# ---------------------------------------------------- graph-shaped diagrams

def build_graph(d, svg):
    lang = d.get("language", "en")
    t = d["type"]
    numbers = number_sources(d)
    stats = {}
    if t == "erd":
        nodes, edges = _erd_nodes(d)
        groups = d.get("groups") or []
    else:
        nk, ek = ("states", "transitions") if t == "lifecycle" else ("nodes", "edges")
        nodes = [dict(n) for n in d[nk]]
        for n in nodes:
            if t == "landscape":
                n["group"] = n["zone"]
            measure_box(n, lang)
        edges = []
        for e in d.get(ek) or []:
            text = e.get("label", "")
            if e.get("guard"):
                text = f"{text} [{e['guard']}]".strip()
            if e.get("kind") == "leak":
                text = (text + " " if text else "") + ("(fuga)" if lang == "es" else "(leak)")
            if e.get("change"):
                text = (text + " " if text else "") + CHANGE_SIGN[e["change"]]
            edges.append({"src": e["from"], "dst": e["to"], "text": text, "kind": e.get("kind", "call"),
                          "change": e.get("change")})
        groups = d.get("zones" if t == "landscape" else "groups") or []
    graph = GraphLayout(nodes, edges, groups)
    if t == "landscape":
        # one column per zone, in the order given; its nodes stacked in the order listed
        col, depth, cell = {g["id"]: c for c, g in enumerate(groups)}, {}, {}
        for n in nodes:
            cell[n["id"]] = (col[n["zone"]], depth.get(n["zone"], 0))
            depth[n["zone"]] = depth.get(n["zone"], 0) + 1
        lay = graph.fixed(cell)
    else:
        lay = graph.best()
    if t == "lifecycle":
        banded = graph.fixed(lifecycle_cells(nodes, edges))
        if not (banded.through or banded.overlaps) or lay.through or lay.overlaps:
            lay = banded
    pad = 14
    svg.add(f'<g transform="translate({pad},{pad})">')
    for g in groups:
        x, y, w, h = lay.group_box(g["id"])
        svg.add(f'<rect class="group" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="10"/>')
        svg.text(x + 12, y + 16, g["label"].upper(), "glbl")
    labels, boxes, clashes = [], [], 0
    runs = [(k, min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
            for k, pts in lay.pts.items() for a, b in zip(pts, pts[1:])]

    def clear(box, k):
        """No other label under this one, and no line of another edge through it."""
        if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in boxes):
            return False
        return not any(o != k and box[0] < x1 and x0 < box[2] and box[1] < y1 and y0 < box[3]
                       for o, x0, y0, x1, y1 in runs)

    for k, e in enumerate(lay.edges):
        pts = lay.pts[k]
        kind, chg = e.get("kind", "call"), e.get("change")
        cls = "edge" + (f" {kind}" if kind != "call" else "") + (f" {chg}" if chg else "")
        mk = chg or ("leak" if kind in ("leak", "pain") else "line")
        end = "" if t == "erd" else (f' marker-end="{svg.marker("open" if kind == "async" and not chg else mk)}"')
        svg.add(f'<path class="{cls}" d="{poly_path(pts)}"{end}/>')
        svg.used.add(("edge", kind))
        if chg:
            svg.used.add(("change", chg))
        if e.get("text"):
            seg = lay._label_seg(k)
            lc = "elbl" + (f" {kind}" if kind in ("leak", "pain") else "") + (f" {chg}" if chg else "")
            if seg:
                # along its own line, at the first spot clear of other labels and lines
                length, a, b = seg
                half = tw(e["text"], FS_EDGE) / 2
                x0, x1 = sorted((a[0], b[0]))
                room = length > 2 * half + 28
                for f in (0.5, 0.32, 0.68, 0.18, 0.82) if room else (0.5,):
                    lx = min(max(x0 + length * f, x0 + half + 10), x1 - half - 10) if room else (x0 + x1) / 2
                    box = (lx - half - 3, a[1] - 5 - FS_EDGE, lx + half + 3, a[1] - 3)
                    if clear(box, k):
                        break
                else:
                    lx = (x0 + x1) / 2
                    box = (lx - half - 3, a[1] - 5 - FS_EDGE, lx + half + 3, a[1] - 3)
                    clashes += 1
                boxes.append(box)
                labels.append((lx, a[1] - 5, e["text"], lc, "middle"))
            else:
                # a straight drop: beside the line, on the side that is free
                a, b = pts[0], pts[-1]
                wide, my = tw(e["text"], FS_EDGE), (a[1] + b[1]) / 2 + 3
                for anchor, lx in (("start", a[0] + 7), ("end", a[0] - 7)):
                    x0 = lx if anchor == "start" else lx - wide
                    box = (x0 - 3, my - FS_EDGE, x0 + wide + 3, my + 3)
                    if clear(box, k):
                        break
                else:
                    clashes += 1
                boxes.append(box)
                labels.append((lx, my, e["text"], lc, anchor))
        for which, text in (("s", e.get("scard")), ("t", e.get("tcard"))):
            if text:
                p = pts[0] if which == "s" else pts[-1]
                q = pts[1] if which == "s" else pts[-2]
                dx = 9 if q[0] >= p[0] else -9
                labels.append((p[0] + dx, p[1] - 5, text, "elbl", "start" if dx > 0 else "end"))
    for e in lay.loops:
        i = e["src"]
        x, y = lay.pos[i]
        w = lay.w[i]
        x1, x2 = x + w - 46, x + w - 18
        kind, chg = e.get("kind", "call"), e.get("change")
        cls = "edge" + (f" {chg}" if chg else "")
        svg.add(f'<path class="{cls}" d="M{x1:.1f},{y:.1f} C{x1:.1f},{y - 26:.1f} {x2:.1f},{y - 26:.1f} {x2:.1f},{y - 1:.1f}" '
                f'marker-end="{svg.marker(chg or "line")}"/>')
        if e.get("text"):
            labels.append(((x1 + x2) / 2, y - 25, e["text"], "elbl" + (f" {chg}" if chg else ""), "middle"))
    for n in nodes:
        x, y = lay.pos[n["id"]]
        w, h = lay.w[n["id"]], lay.h[n["id"]]
        src = next(el for eid, _, el in elements(d) if eid == n["id"])
        badge = badge_for(svg, d, src, n["id"], numbers)
        if n.get("change"):
            svg.used.add(("change", n["change"]))
        if n.get("assumed"):
            svg.used.add(("assumed", ""))
        if t == "erd":
            _draw_entity(svg, n, x, y, w, h, badge)
        else:
            draw_box(svg, n, x, y, w, h, badge)
    for x, y, text, cls, anchor in labels:
        svg.text(x, y, text, cls, anchor)
    svg.add("</g>")
    height = lay.H + 2 * pad
    for b in (d.get("shared") or []) if t == "landscape" else []:
        # a bar under every zone: something all of them lean on
        x, w = pad + 10, lay.W - 20
        svg.add(f'<rect class="box" x="{x:.1f}" y="{height - 6:.1f}" width="{w:.1f}" height="34" rx="6"/>')
        svg.text(x + 14, height + 15.5, b["label"], "lbl")
        if b.get("sub"):
            svg.text(x + 14 + tw(b["label"], FS_LABEL, CHAR_SANS) + 14, height + 15, b["sub"], "sub")
        height += 42
    stats.update(crossings=lay.crossings, overlaps=lay.overlaps, through=lay.through, labels=clashes,
                 width=lay.W + 2 * pad, height=height)
    return lay.W + 2 * pad, height, stats


ROW_H, HEAD_H = 20, 30


def _erd_nodes(d):
    lang = d.get("language", "en")
    nodes, edges, index = [], [], {}
    for ent in d["entities"]:
        n = dict(ent)
        fields = n.get("fields") or []
        kw = 0
        for f in fields:
            ks = f.get("key", [])
            f["_keys"] = [ks] if isinstance(ks, str) else list(ks)
            kw = max(kw, len(f["_keys"]))
        name_w = max([tw(f["name"], 11) for f in fields] + [40])
        type_w = max([tw(f.get("type", ""), FS_SUB) for f in fields] + [0])
        key_w = kw * 21
        cap = ""
        if n.get("assumed"):
            cap = "SUPUESTO" if lang == "es" else "ASSUMED"
        if n.get("change"):
            cap = (cap + " · " if cap else "") + CHANGE_WORD[lang][n["change"]]
        n["_cap"] = cap
        n["_cols"] = (key_w, name_w, type_w)
        n["w"] = max(150.0, 12 + key_w + name_w + 16 + type_w + 12, tw(n["label"], FS_LABEL, CHAR_SANS) + 44,
                     tw(n.get("sub", ""), FS_SUB) + 24)
        n["_head"] = HEAD_H + (13 if n.get("sub") else 0) + (11 if cap else 0)
        n["h"] = n["_head"] + len(fields) * ROW_H + 6
        for j, f in enumerate(fields):
            index[(n["id"], f["name"])] = n["_head"] + j * ROW_H + ROW_H / 2
        nodes.append(n)
    seen = set()
    for ent in d["entities"]:
        for f in ent.get("fields") or []:
            if f.get("ref"):
                pe, pf = str(f["ref"]).split(".")
                seen.add((pe, ent["id"]))
                edges.append({"src": pe, "dst": ent["id"], "text": "", "kind": "call", "change": f.get("change"),
                              "sy": index[(pe, pf)] if pe != ent["id"] else None,
                              "ty": index[(ent["id"], f["name"])] if pe != ent["id"] else None,
                              "scard": "1", "tcard": "1" if "uk" in f["_keys"] or "pk" in f["_keys"] and len(
                                  [x for x in ent["fields"] if "pk" in x.get("_keys", [])]) == 1 else "N"})
    for r in d.get("relations") or []:
        a, b = (str(r.get("card", "")) + ":").split(":")[:2]
        edges.append({"src": r["from"], "dst": r["to"], "text": r.get("label", ""), "kind": "call",
                      "change": r.get("change"), "scard": a or None, "tcard": b or None})
    return nodes, edges


def _draw_entity(svg, n, x, y, w, h, badge):
    gcls = n.get("change") or ""
    svg.add(f'<g class="{gcls}">' if gcls else "<g>")
    if n.get("note"):
        svg.add(f"<title>{esc(n['note'])}</title>")
    cls = "box" + (" dashed" if n.get("assumed") else "")
    svg.add(f'<rect class="{cls}" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="6"/>')
    ty = y + 19
    if n["_cap"]:
        svg.text(x + 12, y + 13, n["_cap"], "cap" + (f" chg {n['change']}" if n.get("change") else ""))
        ty += 11
    svg.text(x + 12, ty, n["label"], "lbl")
    if n.get("sub"):
        svg.text(x + 12, ty + 13, n["sub"], "sub")
    svg.add(f'<line class="rule" x1="{x:.1f}" y1="{y + n["_head"]:.1f}" x2="{x + w:.1f}" y2="{y + n["_head"]:.1f}"/>')
    key_w, name_w, _ = n["_cols"]
    for j, f in enumerate(n.get("fields") or []):
        fy = y + n["_head"] + j * ROW_H
        if j % 2 == 1:
            svg.add(f'<rect class="row-alt" x="{x + 1:.1f}" y="{fy:.1f}" width="{w - 2:.1f}" height="{ROW_H}"/>')
        kx = x + 12
        for kk in f["_keys"]:
            svg.text(kx, fy + 13.5, kk.upper(), "key")
            kx += 21
        chg = f.get("change")
        extra = f' style="font-size:11px"'
        svg.text(x + 12 + key_w, fy + 14, f["name"], "elbl " + chg if chg else "", "start", extra)
        if f.get("type"):
            svg.text(x + w - 12, fy + 14, f["type"], "sub", "end")
        if chg:
            svg.used.add(("change", chg))
    svg.add("</g>")
    if badge:
        draw_badge(svg, x + w - 4, y + 2, badge)


# ---------------------------------------------------------------- sequence

def build_sequence(d, svg):
    lang = d.get("language", "en")
    numbers = number_sources(d)
    parts = [dict(p) for p in d["participants"]]
    idx = {p["id"]: i for i, p in enumerate(parts)}
    for p in parts:
        measure_box(p, lang)
        p["w"] = max(p["w"], 104.0)
    hh = max(p["h"] for p in parts)
    n = len(parts)
    gap = [(parts[i]["w"] + parts[i + 1]["w"]) / 2 + 30 for i in range(n - 1)]
    msgs = []
    for k, m in enumerate(d["messages"]):
        text = f"{k + 1}. {m['label']}" + (f" {CHANGE_SIGN[m['change']]}" if m.get("change") else "")
        need = max(tw(text, FS_EDGE), tw(m.get("note", ""), 9.5)) + 34
        msgs.append({"m": m, "text": text, "a": idx[m["from"]], "b": idx[m["to"]], "need": need})
    right_extra = 0.0
    for mm in sorted(msgs, key=lambda q: abs(q["a"] - q["b"])):
        a, b = sorted((mm["a"], mm["b"]))
        if a == b:
            need = mm["need"] + 30
            if a < n - 1:
                gap[a] = max(gap[a], need + parts[a + 1]["w"] / 2 - 6)
            else:
                right_extra = max(right_extra, need - parts[a]["w"] / 2)
            continue
        cur = sum(gap[a:b])
        if cur < mm["need"]:
            add = (mm["need"] - cur) / (b - a)
            for i in range(a, b):
                gap[i] += add
    pad = 16
    cx, x = [], pad + parts[0]["w"] / 2
    for i in range(n):
        cx.append(x)
        if i < n - 1:
            x += gap[i]
    width = cx[-1] + parts[-1]["w"] / 2 + right_extra + pad
    y = pad + hh + 18
    rows, section = [], None
    for mm in msgs:
        m = mm["m"]
        if m.get("section") and m["section"] != section:
            section = m["section"]
            rows.append(("section", y + 14, section))
            y += 30
        hrow = (46 if mm["a"] == mm["b"] else 34) + (13 if m.get("note") else 0)
        rows.append(("msg", y + 20, mm))
        y += hrow
    height = y + 14
    for i, p in enumerate(parts):
        svg.add(f'<line class="life" x1="{cx[i]:.1f}" y1="{pad + hh:.1f}" x2="{cx[i]:.1f}" y2="{height - 10:.1f}"/>')
    for kind, ry, item in rows:
        if kind == "section":
            svg.add(f'<line class="rule" x1="{pad}" y1="{ry:.1f}" x2="{width - pad:.1f}" y2="{ry:.1f}"/>')
            svg.text(pad + 4, ry - 5, item.upper(), "glbl")
            continue
        m, a, b = item["m"], item["a"], item["b"]
        mk, chg = m.get("kind", "call"), m.get("change")
        cls = "edge" + (" return" if mk == "return" else " async" if mk == "async" else "") + (f" {chg}" if chg else "")
        marker = svg.marker(chg or ("open" if mk == "async" else "line"))
        lcls = "elbl" + (f" {chg}" if chg else "")
        svg.used.add(("msg", mk))
        if chg:
            svg.used.add(("change", chg))
        if a == b:
            x0 = cx[a]
            svg.add(f'<path class="{cls}" d="M{x0:.1f},{ry:.1f} h26 v16 h-24" marker-end="{marker}"/>')
            svg.text(x0 + 34, ry + 11, item["text"], lcls)
            if m.get("note"):
                svg.text(x0 + 34, ry + 24, m["note"], "sub", "start", ' style="font-size:9.5px"')
        else:
            x0, x1 = cx[a], cx[b] + (-2 if b > a else 2)
            svg.add(f'<path class="{cls}" d="M{x0:.1f},{ry:.1f} L{x1:.1f},{ry:.1f}" marker-end="{marker}"/>')
            svg.text((x0 + x1) / 2, ry - 6, item["text"], lcls, "middle")
            if m.get("note"):
                svg.text((x0 + x1) / 2, ry + 13, m["note"], "sub", "middle", ' style="font-size:9.5px"')
    for i, p in enumerate(parts):
        src = d["participants"][i]
        if p.get("change"):
            svg.used.add(("change", p["change"]))
        if p.get("assumed"):
            svg.used.add(("assumed", ""))
        draw_box(svg, p, cx[i] - p["w"] / 2, pad + (hh - p["h"]) / 2, p["w"], p["h"], badge_for(svg, d, src, p["id"], numbers))
    return width, height, {"crossings": 0, "overlaps": 0, "width": width, "height": height}


# ---------------------------------------------------------------- timeline

def fmt_elapsed(sec, lang):
    if sec < 90:
        return f"+{int(round(sec))} s"
    if sec < 5400:
        return f"+{int(round(sec / 60))} min"
    if sec < 36 * 3600:
        v = sec / 3600
        return f"+{v:.1f} h".replace(".0", "")
    v = sec / 86400
    unit = "d"
    return f"+{v:.1f} {unit}".replace(".0", "")


def _stamp(t):
    return t.timestamp() if t.tzinfo else t.replace(tzinfo=dt.timezone.utc).timestamp()


def _ticks(t0, t1, offset):
    """Round moments between two timestamps, at most about ten: (timestamp, label)."""
    span = max(t1 - t0, 1)
    tz = dt.timezone(dt.timedelta(seconds=offset))

    def at(ts):
        return dt.datetime.fromtimestamp(ts, tz)

    units = (60, 300, 900, 3600, 3 * 3600, 6 * 3600, 12 * 3600, 86400, 2 * 86400, 7 * 86400, 14 * 86400)
    unit = next((u for u in units if span / u <= 10), None)
    out = []
    if unit:
        first = math.ceil((t0 + offset) / unit) * unit - offset
        day = None
        for k in range(0, 12):
            ts = first + k * unit
            if ts > t1:
                break
            m = at(ts)
            if unit >= 86400:
                label = m.strftime("%Y-%m-%d") if not out else m.strftime("%m-%d")
            else:
                label = m.strftime("%H:%M") if m.date() == day else m.strftime("%m-%d %H:%M")
                day = m.date()
            out.append((ts, label))
        return out
    months = (t1 - t0) / (30.44 * 86400)
    step = next((x for x in (1, 3, 6, 12, 24, 60, 120) if months / x <= 10), 240)
    m = at(t0)
    y, mo = m.year, m.month
    if step >= 12:
        mo = 1
    else:
        mo = ((mo - 1) // step) * step + 1
    while len(out) < 14:
        ts = dt.datetime(y, mo, 1, tzinfo=tz).timestamp()
        if ts > t1:
            break
        if ts >= t0:
            out.append((ts, str(y) if step >= 12 else f"{y}-{mo:02d}"))
        mo += step
        y, mo = y + (mo - 1) // 12, (mo - 1) % 12 + 1
    return out


def build_timeline_scale(d, svg):
    """One horizontal line drawn to true scale: equal distances are equal times."""
    lang = d.get("language", "en")
    numbers = number_sources(d)
    lanes = {l["id"]: l["label"] for l in d.get("lanes") or []}
    evs = []
    for i, e in enumerate(d["events"]):
        t, date_only = parse_time(e["at"])
        evs.append({"e": e, "t": t, "ts": _stamp(t), "date_only": date_only, "id": e.get("id") or f"e{i + 1}", "i": i})
    evs.sort(key=lambda v: (v["ts"], v["i"]))
    offset = evs[0]["t"].utcoffset().total_seconds() if evs[0]["t"].tzinfo else 0
    ends = [_stamp(parse_time(v["e"]["end"])[0]) for v in evs if v["e"].get("end")]
    lo, hi = evs[0]["ts"], max([v["ts"] for v in evs] + ends)
    span = (hi - lo) or 86400.0
    t0, t1 = lo - span * 0.05, hi + span * 0.05
    pad, width = 16, 1120.0
    x0, pw = pad + 60, width - 2 * pad - 120

    def X(ts):
        return x0 + (ts - t0) / (t1 - t0) * pw

    many_days = (hi - lo) > 86400
    for v in evs:
        e = v["e"]
        tags = [lanes[e["lane"]].upper()] if lanes.get(e.get("lane")) else []
        if e.get("evidence") == "illustrative":
            tags.append("ILUSTRATIVO" if lang == "es" else "ILLUSTRATIVE")
            svg.used.add(("illustrative", ""))
        if e.get("change"):
            tags.append(CHANGE_WORD[lang][e["change"]])
            svg.used.add(("change", e["change"]))
        when = v["t"].strftime("%m-%d") if v["date_only"] else v["t"].strftime("%m-%d %H:%M" if many_days else "%H:%M")
        if e.get("end"):
            sec = _stamp(parse_time(e["end"])[0]) - v["ts"]
            if sec > 0:
                when += " · " + fmt_elapsed(sec, lang)[1:]
        v["lines"], v["when"], v["tags"] = wrap(e["label"], 22), when, " · ".join(tags)
        badge = 22 if e.get("sources") and d.get("repo") and svg.badges else 0
        v["w"] = max([tw(l, FS_LABEL, CHAR_SANS) for l in v["lines"]] + [tw(when, 10.5) + badge, tw(v["tags"], FS_CAP) * 1.1]) + 12
        v["h"] = 14 + (12 if v["tags"] else 0) + len(v["lines"]) * 17 + 4
        v["x"] = X(v["ts"])
        v["bx"] = min(max(v["x"] - v["w"] / 2, pad), width - pad - v["w"])
    step = max(v["h"] for v in evs) + 12
    placed, clashes, levels = [], 0, {1: 0, -1: 0}
    for k, v in enumerate(evs):
        first = 1 if k % 2 == 0 else -1
        spot = None
        for level in (1, 2, 3, 4):
            for side in (first, -first):
                if not any(s2 == side and l2 == level and v["bx"] < b1 + 8 and b0 < v["bx"] + v["w"] + 8 for s2, l2, b0, b1 in placed):
                    spot = (side, level)
                    break
            if spot:
                break
        if spot is None:
            spot, clashes = (first, 4), clashes + 1
        v["side"], v["level"] = spot
        levels[spot[0]] = max(levels[spot[0]], spot[1])
        placed.append((spot[0], spot[1], v["bx"], v["bx"] + v["w"]))
    base = pad + 22 + levels[1] * step
    height = base + 36 + levels[-1] * step + pad
    svg.add(f'<path class="axisl" d="M{x0 - 30:.1f},{base:.1f} L{x0 + pw + 30:.1f},{base:.1f}" marker-end="{svg.marker("line")}"/>')
    # an event with a date and no time sits at midday, so day ticks do too
    noon = 43200 if all(v["date_only"] for v in evs) else 0
    for ts, label in _ticks(lo - noon, hi - noon, offset):
        tx = X(ts + noon)
        svg.add(f'<line class="rule" x1="{tx:.1f}" y1="{base - 5:.1f}" x2="{tx:.1f}" y2="{base + 5:.1f}"/>')
        svg.text(tx, base + 19, label, "axis", "middle")
    for v in evs:
        e, x = v["e"], v["x"]
        if v["side"] == 1:
            top = base - 22 - (v["level"] - 1) * step - v["h"]
            y0, y1 = top + v["h"], base - 7
        else:
            top = base + 34 + (v["level"] - 1) * step
            y0, y1 = base + 7, top
        svg.add(f'<line class="rule" x1="{x:.1f}" y1="{y0:.1f}" x2="{x:.1f}" y2="{y1:.1f}"/>')
        if e.get("end"):
            xe = X(_stamp(parse_time(e["end"])[0]))
            if xe > x:
                svg.add(f'<line class="span" x1="{x:.1f}" y1="{base:.1f}" x2="{xe:.1f}" y2="{base:.1f}"/>')
        mile = e.get("milestone")
        if mile:
            svg.add(f'<circle class="ring" cx="{x:.1f}" cy="{base:.1f}" r="9"/>')
            svg.used.add(("milestone", ""))
        svg.add(f'<circle class="dot" cx="{x:.1f}" cy="{base:.1f}" r="{5.5 if mile else 4.5}"/>')
        svg.add(f'<g class="{e.get("change") or ""}">' + (f"<title>{esc(e['detail'])}</title>" if e.get("detail") else ""))
        svg.add(f'<rect class="bg" x="{v["bx"]:.1f}" y="{top:.1f}" width="{v["w"]:.1f}" height="{v["h"]:.1f}"/>')
        tx, ty = v["bx"] + 6, top
        if v["tags"]:
            svg.text(tx, ty + 9, v["tags"], "cap" + (f" chg {e['change']}" if e.get("change") else ""))
            ty += 12
        svg.text(tx, ty + 10, v["when"], "axis")
        ty += 14
        for l in v["lines"]:
            svg.text(tx, ty + 12, l, "lbl", "start", "" if mile else ' style="font-weight:500"')
            ty += 17
        svg.add("</g>")
        if e.get("sources") and d.get("repo") and svg.badges:
            n = numbers[v["id"]]
            draw_badge(svg, v["bx"] + 6 + tw(v["when"], 10.5) + 14, top + (12 if v["tags"] else 0) + 6,
                       (n, f"#{svg.uid}-src-{n}", ("Fuente " if lang == "es" else "Source ") + str(n)))
    svg.used.add(("scale", ""))
    return width, height, {"crossings": 0, "overlaps": 0, "labels": clashes, "width": width, "height": height}


def build_timeline(d, svg):
    if d.get("layout") == "scale":
        return build_timeline_scale(d, svg)
    lang = d.get("language", "en")
    numbers = number_sources(d)
    lanes = d.get("lanes") or [{"id": "_", "label": ""}]
    lane_i = {l["id"]: i for i, l in enumerate(lanes)}
    evs = []
    for i, e in enumerate(d["events"]):
        t, date_only = parse_time(e["at"])
        evs.append({"e": e, "t": t, "date_only": date_only, "id": e.get("id") or f"e{i + 1}", "i": i})
    evs.sort(key=lambda v: (v["t"].timestamp() if v["t"].tzinfo else v["t"].replace(tzinfo=dt.timezone.utc).timestamp(), v["i"]))

    def ts(v):
        return v["t"].timestamp() if v["t"].tzinfo else v["t"].replace(tzinfo=dt.timezone.utc).timestamp()

    gaps = [ts(b) - ts(a) for a, b in zip(evs, evs[1:])]
    base = min([g for g in gaps if g > 0] or [1])
    pad, axis_w, lane_w, lane_gap = 16, 132, 300, 26
    top = pad + (26 if lanes[0]["label"] else 4)
    lx = [pad + axis_w + i * (lane_w + lane_gap) for i in range(len(lanes))]
    width = lx[-1] + lane_w + pad
    y, cards, last_day, marks = top + 8, [], None, []
    for k, v in enumerate(evs):
        e = v["e"]
        if k > 0:
            g = gaps[k - 1]
            extra = 0 if g <= 0 else min(52.0, 6 + 15 * math.log10(1 + g / base))
            if g > 0:
                marks.append((y + extra / 2 + 3, fmt_elapsed(g, lang)))
            y += 12 + extra
        lines = wrap(e["label"], 30)
        det = wrap(e.get("detail", ""), 36)
        tags = []
        if e.get("evidence") == "illustrative":
            tags.append("ILUSTRATIVO" if lang == "es" else "ILLUSTRATIVE")
            svg.used.add(("illustrative", ""))
        if e.get("change"):
            tags.append(CHANGE_WORD[lang][e["change"]])
            svg.used.add(("change", e["change"]))
        if e.get("end"):
            dur = parse_time(e["end"])[0]
            sec = (dur.timestamp() if dur.tzinfo else dur.replace(tzinfo=dt.timezone.utc).timestamp()) - ts(v)
            if sec > 0:
                det = det + [("duro " if lang == "es" else "lasted ") + fmt_elapsed(sec, lang)[1:]]
        h = 12 + (12 if tags else 0) + len(lines) * 16 + len(det) * 13 + 8
        day = v["t"].strftime("%Y-%m-%d")
        cards.append({"v": v, "y": y, "h": h, "lines": lines, "det": det, "tags": tags,
                      "day": day if day != last_day else None,
                      "time": None if v["date_only"] else v["t"].strftime("%H:%M")})
        last_day = day
        y += h
    height = y + pad
    for i, l in enumerate(lanes):
        mid = lx[i] + 10
        svg.add(f'<line class="life" x1="{mid:.1f}" y1="{top:.1f}" x2="{mid:.1f}" y2="{height - pad + 4:.1f}"/>')
        if l["label"]:
            svg.text(lx[i], pad + 12, l["label"].upper(), "glbl")
    for my, text in marks:
        svg.text(pad + axis_w - 14, my, text, "axis", "end", ' style="font-size:9.5px;font-style:italic"')
    for c in cards:
        e, v = c["v"]["e"], c["v"]
        i = lane_i.get(e.get("lane"), 0)
        x, yy = lx[i] + 26, c["y"]
        ay = yy + 16
        if c["day"]:
            svg.text(pad + axis_w - 14, ay, c["day"], "axis day", "end")
            if c["time"]:
                svg.text(pad + axis_w - 14, ay + 13, c["time"], "axis", "end")
        elif c["time"]:
            svg.text(pad + axis_w - 14, ay, c["time"], "axis", "end")
        svg.add(f'<line class="rule" x1="{pad + axis_w - 8:.1f}" y1="{ay - 4:.1f}" x2="{lx[i] + 10:.1f}" y2="{ay - 4:.1f}"/>')
        if e.get("milestone"):
            svg.add(f'<circle class="ring" cx="{lx[i] + 10:.1f}" cy="{ay - 4:.1f}" r="9"/>')
            svg.used.add(("milestone", ""))
        svg.add(f'<circle class="dot" cx="{lx[i] + 10:.1f}" cy="{ay - 4:.1f}" r="{5.5 if e.get("milestone") else 4.5}"/>')
        cls = "box" + (" dashed" if e.get("evidence") == "illustrative" else "") + (" heavy" if e.get("milestone") else "")
        gcls = e.get("change") or ""
        svg.add(f'<g class="{gcls}">' if gcls else "<g>")
        w = lane_w - 26
        svg.add(f'<rect class="{cls}" x="{x:.1f}" y="{yy:.1f}" width="{w:.1f}" height="{c["h"]:.1f}" rx="6"/>')
        ty = yy + 10
        if c["tags"]:
            svg.text(x + 12, ty + 7, " · ".join(c["tags"]), "cap" + (f" chg {e['change']}" if e.get("change") else ""))
            ty += 12
        for l in c["lines"]:
            svg.text(x + 12, ty + 12, l, "lbl")
            ty += 16
        for s in c["det"]:
            svg.text(x + 12, ty + 10, s, "sub")
            ty += 13
        svg.add("</g>")
        if e.get("sources") and d.get("repo") and svg.badges:
            n = numbers[v["id"]]
            draw_badge(svg, x + w - 4, yy + 2, (n, f"#{svg.uid}-src-{n}", ("Fuente " if lang == "es" else "Source ") + str(n)))
    return width, height, {"crossings": 0, "overlaps": 0, "width": width, "height": height}


# ---------------------------------------------------------------- quadrant

def build_quadrant(d, svg):
    lang = d.get("language", "en")
    numbers = number_sources(d)
    ax, ay = d["x"], d["y"]
    low, high = ("bajo", "alto") if lang == "es" else ("low", "high")

    def tip(a, end):
        return f"{a['label']}: {a.get(end) or (low if end == 'low' else high)}".upper()

    left, right = tip(ax, "low"), tip(ax, "high")
    side = max(tw(left, 10), tw(right, 10)) * 1.12 + 18
    pw, ph, top = 560.0, 420.0, 34.0
    x0, y0 = 16 + side, top
    width, height = x0 + pw + side + 16, top + ph + 34
    cx, cy = x0 + pw / 2, y0 + ph / 2
    svg.add(f'<rect class="group" x="{x0:.1f}" y="{y0:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="8"/>')
    arrow = f' marker-end="{svg.marker("line")}"'
    svg.add(f'<path class="axisl" d="M{x0:.1f},{cy:.1f} L{x0 + pw:.1f},{cy:.1f}"{arrow}/>')
    svg.add(f'<path class="axisl" d="M{cx:.1f},{y0 + ph:.1f} L{cx:.1f},{y0:.1f}"{arrow}/>')
    svg.text(cx, y0 - 12, tip(ay, "high"), "qname", "middle")
    svg.text(cx, y0 + ph + 20, tip(ay, "low"), "qname", "middle")
    svg.text(x0 - 10, cy + 3.5, left, "qname", "end")
    svg.text(x0 + pw + 10, cy + 3.5, right, "qname", "start")
    q = d.get("quadrants") or {}
    for key, qx, qy, anchor in (("tl", x0 + 12, y0 + 20, "start"), ("tr", x0 + pw - 12, y0 + 20, "end"),
                                ("bl", x0 + 12, y0 + ph - 12, "start"), ("br", x0 + pw - 12, y0 + ph - 12, "end")):
        if q.get(key):
            svg.text(qx, qy, q[key].upper(), "glbl", anchor)
    inset, placed, clashes = 26, [], 0
    items = sorted(enumerate(d["items"]), key=lambda v: (not v[1].get("emphasis"), -v[1]["y"], v[1]["x"]))
    for i, it in items:
        px = x0 + inset + it["x"] * (pw - 2 * inset)
        py = y0 + ph - inset - it["y"] * (ph - 2 * inset)
        wide = tw(it["label"], FS_LABEL, CHAR_SANS)
        badge = 22 if it.get("sources") and d.get("repo") and svg.badges else 0
        # beside the dot, on the side with room; then above or below it
        off = 15 if it.get("emphasis") else 11
        spots = [("start", px + off, py + 4.5), ("end", px - off, py + 4.5), ("middle", px, py - off - 1),
                 ("middle", px, py + off + 11)]
        if px + off + wide + badge > x0 + pw - 6:
            spots[0], spots[1] = spots[1], spots[0]
        for anchor, lx, ly in spots:
            bx = lx if anchor == "start" else lx - wide if anchor == "end" else lx - wide / 2
            box = (bx - 3, ly - 12, bx + wide + badge + 3, ly + 4)
            inside = box[0] >= x0 + 2 and box[2] <= x0 + pw - 2 and box[1] >= y0 + 2 and box[3] <= y0 + ph - 2
            crosses = (box[0] < cx < box[2] and anchor != "middle") or (box[1] < cy < box[3])
            if inside and not crosses and not any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in placed):
                break
        else:
            clashes += 1
        placed.append(box)
        placed.append((px - 8, py - 8, px + 8, py + 8))
        svg.add("<g>" + (f"<title>{esc(it['note'])}</title>" if it.get("note") else ""))
        if it.get("emphasis"):
            svg.add(f'<circle class="ring" cx="{px:.1f}" cy="{py:.1f}" r="8.5"/>')
            svg.used.add(("emphasis", ""))
        svg.add(f'<circle class="pt{" focus" if it.get("emphasis") else ""}" cx="{px:.1f}" cy="{py:.1f}" r="4.5"/>')
        style = "" if it.get("emphasis") else ' style="font-weight:500"'
        svg.text(lx, ly, it["label"], "lbl", anchor, style)
        svg.add("</g>")
        if it.get("assumed"):
            svg.used.add(("assumed", ""))
        if badge:
            n = numbers[it.get("id") or f"e{i + 1}"]
            draw_badge(svg, box[2] - 12, ly - 4, (n, f"#{svg.uid}-src-{n}", ("Fuente " if lang == "es" else "Source ") + str(n)))
    return width, height, {"crossings": 0, "overlaps": 0, "labels": clashes, "width": width, "height": height}


# ------------------------------------------------------------------- steps

def build_steps(d, svg):
    lang = d.get("language", "en")
    numbers = number_sources(d)
    steps = d["steps"]
    cols = []
    for st in steps:
        lines, det = wrap(st["label"], 18), wrap(st.get("detail") or st.get("sub") or "", 24)
        cols.append((lines, det))
    stage = max([150.0] + [tw(l, FS_LABEL, CHAR_SANS) + 26 for ls, _ in cols for l in ls] +
                [tw(x, FS_SUB) + 26 for _, ds in cols for x in ds])
    pad, r, rail = 18, 17, 18 + 17 + 6
    art = 38 if any(st.get("icon") for st in steps) else 0
    width = 2 * pad + stage * len(steps)
    height = rail + r + 16 + art + max(len(ls) * 17 + len(ds) * 14 for ls, ds in cols) + pad
    mid = [pad + stage * (k + 0.5) for k in range(len(steps))]
    for a, b in zip(mid, mid[1:]):
        svg.add(f'<path class="edge" d="M{a + r + 5:.1f},{rail:.1f} L{b - r - 6:.1f},{rail:.1f}" marker-end="{svg.marker("line")}"/>')
    for k, st in enumerate(steps):
        cx = mid[k]
        cls = "box" + (" heavy" if st.get("emphasis") else "") + (" dashed" if st.get("assumed") else "")
        if st.get("emphasis"):
            svg.used.add(("emphasis", ""))
        if st.get("assumed"):
            svg.used.add(("assumed", ""))
        svg.add("<g>" + (f"<title>{esc(st['note'])}</title>" if st.get("note") else ""))
        svg.add(f'<circle class="{cls}" cx="{cx:.1f}" cy="{rail:.1f}" r="{r}"/>')
        svg.text(cx, rail + 4.5, f"{k + 1:02d}", "num", "middle")
        y = rail + r + 16
        if st.get("icon") and icon_data(st["icon"]):
            svg.add(f'<rect class="tile" x="{cx - 16:.1f}" y="{y - 4:.1f}" width="32" height="32" rx="6"/>'
                    f'<image href="{icon_data(st["icon"])}" x="{cx - 14:.1f}" y="{y - 2:.1f}" width="28" height="28"/>')
            svg.used.add(("icon", ""))
        y += art
        for l in cols[k][0]:
            svg.text(cx, y + 12, l, "lbl", "middle")
            y += 17
        for x in cols[k][1]:
            svg.text(cx, y + 11, x, "sub", "middle")
            y += 14
        svg.add("</g>")
        if st.get("sources") and d.get("repo") and svg.badges:
            n = numbers[st.get("id") or f"e{k + 1}"]
            draw_badge(svg, cx + r + 1, rail - r + 3, (n, f"#{svg.uid}-src-{n}", ("Fuente " if lang == "es" else "Source ") + str(n)))
    return width, height, {"crossings": 0, "overlaps": 0, "width": width, "height": height}


BUILDERS = {"architecture": build_graph, "lifecycle": build_graph, "erd": build_graph, "flow": build_graph,
            "landscape": build_graph, "sequence": build_sequence, "timeline": build_timeline,
            "quadrant": build_quadrant, "steps": build_steps}


def build(d, uid, theme="auto", standalone=False):
    svg = Svg(uid, d.get("language", "en"), badges=not standalone)
    w, h, stats = BUILDERS[d["type"]](d, svg)
    desc = " ".join(x for x in (d.get("question"), d.get("takeaway")) if x)
    return svg.wrap(w, h, d["title"], theme, standalone, desc), stats, svg.used


def layout_warnings(d, stats):
    out = []
    if stats.get("through"):
        out.append(f"{stats['through']} line(s) pass through a box. Remove a relationship or split the map.")
    if stats["overlaps"]:
        out.append(f"{stats['overlaps']} pair(s) of lines run on top of each other. Remove a relationship the question "
                   "does not need, or split the map.")
    if stats.get("labels"):
        out.append(f"{stats['labels']} label(s) sit on another label or on a line that is not theirs. Shorten the "
                   "labels there, remove a relationship or split the map.")
    if stats["crossings"] > 6:
        out.append(f"{stats['crossings']} line crossings. List the elements in reading order, group what belongs "
                   "together, or split the map.")
    if stats["width"] > 1500:
        out.append(f"the picture is {int(stats['width'])}px wide, so the page scrolls sideways. Shorten labels on the "
                   "longest path or split the map.")
    return out


# ---------------------------------------------------------------------- d2

D2_RESERVED = {"label", "shape", "icon", "style", "link", "tooltip", "near", "width", "height", "top", "left",
               "direction", "constraint", "class", "classes", "vars", "layers", "scenarios", "steps", "source-arrowhead",
               "target-arrowhead", "grid-rows", "grid-columns", "grid-gap", "vertical-gap", "horizontal-gap", "desc"}
D2_SHAPE = {"actor": "person", "store": "cylinder", "queue": "queue", "start": "oval", "end": "oval",
            "decision": "diamond", "ui": "page"}
D2_KEY = {"pk": "primary_key", "fk": "foreign_key", "uk": "unique"}


def to_d2(d):
    """The same facts as D2 text, for a repository that keeps its diagrams as code.
    D2 places and routes by itself, so the picture will not match the page."""
    t = d["type"]
    if t == "quadrant":
        raise SystemExit("a quadrant has no D2 form: D2 draws boxes and lines, not positions on two axes. Use 'svg'.")

    def q(text):
        return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'

    def key(i):
        return i + "_" if i in D2_RESERVED else i

    out = [f"# {d['title']}", f"# {d['question']}"]
    if d.get("takeaway"):
        out.append(f"# {d['takeaway']}")
    if d.get("repo"):
        out.append(f"# Citations are tooltips, read at commit {d['repo']['commit']}")
    out.append("# Written by system-map. D2 lays this out itself; edit the map file, not this one.")
    out.append("")

    def props(e, shape=None, extra=()):
        ps = [f"shape: {shape}"] if shape else []
        if e.get("assumed") or e.get("kind") == "external":
            ps.append("style.stroke-dash: 4")
        if e.get("emphasis"):
            ps += ["style.stroke-width: 4", "style.bold: true"]
        if e.get("pain"):
            ps.append(f'style.stroke: "{LIGHT["leak"]}"')
        if e.get("change"):
            ps.append(f'style.stroke: "{LIGHT[{"added": "add", "modified": "mod", "removed": "del"}[e["change"]]]}"')
        if e.get("sources"):
            ps.append(f"tooltip: {q(', '.join(e['sources']))}")
        if e.get("icon"):
            ps.append(f"icon: {icon_url(e['icon'])}")
        return ps + list(extra)

    def text(e):
        parts = [e["label"]] + ([e["sub"]] if e.get("sub") else [])
        tags = [w for k, w in (("assumed", "assumed"), ("pain", "pain point")) if e.get(k)]
        tags += [CHANGE_WORD["en"][e["change"]].lower()] if e.get("change") else []
        return "\n".join(parts + (["(" + ", ".join(tags) + ")"] if tags else []))

    def node(k, e, shape=None, indent="", extra=()):
        ps = props(e, shape, extra)
        out.append(f"{indent}{k}: {q(text(e))}" + (" {" + "; ".join(ps) + "}" if ps else ""))

    def link(a, b, label="", ps=()):
        out.append(f"{a} -> {b}" + (f": {q(label)}" if label else "") + (" {" + "; ".join(ps) + "}" if ps else ""))

    def edge_props(e):
        kind, ps = e.get("kind", "call"), []
        if kind in ("async", "return", "manual"):
            ps.append("style.stroke-dash: 4")
        if kind == "data":
            ps.append("style.stroke-dash: 2")
        if kind in ("leak", "pain"):
            ps += [f'style.stroke: "{LIGHT["leak"]}"', "style.stroke-width: 3"]
        if e.get("change"):
            ps.append(f'style.stroke: "{LIGHT[{"added": "add", "modified": "mod", "removed": "del"}[e["change"]]]}"')
        return ps

    def edge_text(e):
        label = e.get("label", "") + (f" [{e['guard']}]" if e.get("guard") else "")
        if e.get("kind") == "leak":
            label += " (leak)"
        return (label + (f" {CHANGE_SIGN[e['change']]}" if e.get("change") else "")).strip()

    if t in ("architecture", "landscape", "lifecycle", "flow"):
        nk, ek = ("states", "transitions") if t == "lifecycle" else ("nodes", "edges")
        gk, gf = ("zones", "zone") if t == "landscape" else ("groups", "group")
        out.append("direction: down" if t == "flow" else "direction: right")
        path = {}
        for g in d.get(gk) or [] if t in ("architecture", "landscape") else []:
            out.append(f"{key(g['id'])}: {q(g['label'])} " + "{")
            for n in d[nk]:
                if n.get(gf) == g["id"]:
                    path[n["id"]] = f"{key(g['id'])}.{key(n['id'])}"
                    node(key(n["id"]), n, D2_SHAPE.get(n.get("kind")), "  ")
            out.append("}")
        for n in d[nk]:
            if n["id"] not in path:
                path[n["id"]] = key(n["id"])
                extra = ("style.double-border: true",) if n.get("kind") == "end" else ()
                node(key(n["id"]), n, D2_SHAPE.get(n.get("kind")), "", extra)
        for k, b in enumerate(d.get("shared") or [] if t == "landscape" else []):
            node(f"shared_{k + 1}", b)
        for e in d.get(ek) or []:
            link(path[e["from"]], path[e["to"]], edge_text(e), edge_props(e))
    elif t == "sequence":
        out.append("shape: sequence_diagram")
        for p_ in d["participants"]:
            node(key(p_["id"]), p_, "person" if p_.get("kind") == "actor" else None)
        section, open_ = None, False
        for k, m in enumerate(d["messages"]):
            if m.get("section") and m["section"] != section:
                if open_:
                    out.append("}")
                section, open_ = m["section"], True
                out.append(f"part_{k + 1}: {q(section)} " + "{")
            label = f"{k + 1}. {m['label']}" + (f" ({m['note']})" if m.get("note") else "")
            out.append(("  " if open_ else "") + f"{key(m['from'])} -> {key(m['to'])}: {q(edge_text(dict(m, label=label)))}" +
                       (" {" + "; ".join(edge_props(m)) + "}" if edge_props(m) else ""))
        if open_:
            out.append("}")
    elif t == "erd":
        path = {}

        def table(ent, indent):
            out.append(f"{indent}{key(ent['id'])}: {q(ent['label'])} " + "{")
            out.append(f"{indent}  shape: sql_table")
            for f in ent.get("fields") or []:
                ks = [f["key"]] if isinstance(f.get("key"), str) else list(f.get("key") or [])
                cons = "; ".join(D2_KEY[x] for x in ks)
                cons = (" {constraint: " + (f"[{cons}]" if len(ks) > 1 else cons) + "}") if ks else ""
                out.append(f"{indent}  {q(f['name'])}: {q(f.get('type', ''))}{cons}")
            out.append(f"{indent}" + "}")

        for g in d.get("groups") or []:
            out.append(f"{key(g['id'])}: {q(g['label'])} " + "{")
            for ent in d["entities"]:
                if ent.get("group") == g["id"]:
                    path[ent["id"]] = f"{key(g['id'])}.{key(ent['id'])}"
                    table(ent, "  ")
            out.append("}")
        for ent in d["entities"]:
            if ent["id"] not in path:
                path[ent["id"]] = key(ent["id"])
                table(ent, "")
        for ent in d["entities"]:
            for f in ent.get("fields") or []:
                if f.get("ref"):
                    pe, pf = str(f["ref"]).split(".")
                    link(f"{path[ent['id']]}.{q(f['name'])}", f"{path[pe]}.{q(pf)}")
        for r in d.get("relations") or []:
            link(path[r["from"]], path[r["to"]], " ".join(x for x in (r.get("label"), r.get("card")) if x))
    else:   # timeline and steps: a chain in order
        out.append("direction: down" if t == "timeline" else "direction: right")
        if t == "timeline":
            lanes = {l["id"]: l["label"] for l in d.get("lanes") or []}
            evs = sorted(enumerate(d["events"]), key=lambda v: (parse_time(v[1]["at"])[0].replace(tzinfo=None), v[0]))
            items = [(f"e{i + 1}", dict(e, label=f"{e['at']}\n{e['label']}", sub=lanes.get(e.get("lane"), ""),
                                       assumed=e.get("evidence") == "illustrative", emphasis=e.get("milestone")))
                     for i, e in evs]
        else:
            items = [(f"s{k + 1}", dict(st, label=f"{k + 1:02d} {st['label']}", sub=st.get("detail") or st.get("sub") or ""))
                     for k, st in enumerate(d["steps"])]
        for k, e in items:
            node(k, e)
        for (a, _), (b, _) in zip(items, items[1:]):
            link(a, b)
    return "\n".join(out) + "\n"


# -------------------------------------------------------------------- page

STR = {
    "en": {"question": "Question", "read": "How to read it", "legend": "Legend", "evidence": "Evidence",
           "element": "Element", "source": "Source", "status": "Check", "verified": "verified",
           "stale": "changed since", "missing": "not found", "unchecked": "not checked",
           "pinned": "Citations pinned to commit", "none": "Drawn from a description. Nothing here was checked against code.",
           "unverified": "Citations were not checked against the repository.",
           "made": "Made with system-map from", "types": {"architecture": "Architecture", "sequence": "Sequence",
                                                       "lifecycle": "Lifecycle", "erd": "Data model", "timeline": "Timeline",
                                                       "flow": "Flow", "landscape": "Current state", "quadrant": "Quadrant",
                                                       "steps": "Steps"},
           "lg": {"call": "call or use", "async": "asynchronous", "data": "data moves", "leak": "knowledge leaking across a seam",
                  "return": "reply", "added": "added", "modified": "changed", "removed": "removed",
                  "assumed": "assumed, not checked against the code", "badge": "number: the code that shows it, listed below",
                  "illustrative": "illustrative, not from a record", "elapsed": "spacing is compressed; the time between events is printed",
                  "emphasis": "heavy border: find this first", "start": "where it begins",
                  "wait": "parked until something outside happens", "end": "final state",
                  "decision": "decision: one way out per answer", "manual": "carried by hand: a file, an email, a copy",
                  "pain": "pain point", "milestone": "milestone",
                  "scale": "drawn to scale: equal distances are equal times"}},
    "es": {"question": "Pregunta", "read": "Cómo leerlo", "legend": "Leyenda", "evidence": "Evidencia",
           "element": "Elemento", "source": "Fuente", "status": "Revisión", "verified": "verificado",
           "stale": "cambió desde", "missing": "no encontrado", "unchecked": "sin revisar",
           "pinned": "Citas fijadas al commit", "none": "Dibujado desde una descripción. Nada aquí fue verificado contra el código.",
           "unverified": "Las citas no fueron verificadas contra el repositorio.",
           "made": "Hecho con system-map desde", "types": {"architecture": "Arquitectura", "sequence": "Secuencia",
                                                         "lifecycle": "Ciclo de vida", "erd": "Modelo de datos", "timeline": "Línea de tiempo",
                                                         "flow": "Flujo", "landscape": "Estado actual", "quadrant": "Cuadrante",
                                                         "steps": "Pasos"},
           "lg": {"call": "llamada o uso", "async": "asíncrono", "data": "movimiento de datos", "leak": "conocimiento que cruza una costura",
                  "return": "respuesta", "added": "nuevo", "modified": "cambia", "removed": "eliminado",
                  "assumed": "supuesto, no verificado en el código", "badge": "número: el código que lo muestra, listado abajo",
                  "illustrative": "ilustrativo, no viene de un registro", "elapsed": "el espaciado está comprimido; el tiempo entre eventos está escrito",
                  "emphasis": "borde grueso: lo primero que hay que encontrar", "start": "donde empieza",
                  "wait": "detenido hasta que pase algo afuera", "end": "estado final",
                  "decision": "decisión: una salida por respuesta", "manual": "se lleva a mano: un archivo, un correo, una copia",
                  "pain": "punto de dolor", "milestone": "hito",
                  "scale": "dibujado a escala: distancias iguales son tiempos iguales"}},
}

PAGE_CSS = """
*{box-sizing:border-box}
body{margin:0;background:var(--sm-bg);color:var(--sm-fg);font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
main{max-width:1180px;margin:0 auto;padding:40px 28px 72px}
header.page{margin-bottom:36px}
h1{font-size:28px;line-height:1.2;margin:0 0 6px;text-wrap:balance}
h2{font-size:21px;line-height:1.25;margin:0 0 4px;text-wrap:balance}
.meta{font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--sm-muted);letter-spacing:.02em}
section.map{margin:0 0 56px;padding-top:28px;border-top:1px solid var(--sm-border)}
section.map:first-of-type{border-top:0;padding-top:0}
.q{margin:14px 0 4px;max-width:70ch}
.q b{font:700 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.1em;text-transform:uppercase;color:var(--sm-muted);display:block;margin-bottom:5px}
.take{max-width:70ch;margin:8px 0 0;color:var(--sm-fg)}
.frame{margin:20px 0 14px;border:1px solid var(--sm-border);border-radius:10px;overflow-x:auto;background:var(--sm-bg)}
.frame svg{display:block;margin:0 auto;max-width:none}
.frame.fit svg{max-width:100%;height:auto}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:8px 40px;max-width:980px}
h3{font:700 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.1em;text-transform:uppercase;color:var(--sm-muted);margin:18px 0 8px}
ul{margin:0;padding-left:18px;max-width:70ch}
li{margin:3px 0}
.legend{list-style:none;padding:0;font-size:14px}
.legend li{display:flex;align-items:center;gap:10px}
.legend svg{flex:none}
table{border-collapse:collapse;width:100%;font-size:14px;margin-top:2px}
th{font:700 11px/1 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.1em;text-transform:uppercase;color:var(--sm-muted);text-align:left;padding:6px 10px;border-bottom:1px solid var(--sm-border)}
td{padding:6px 10px;border-bottom:1px solid var(--sm-soft);vertical-align:top}
td.n{font:700 12px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--sm-accent);width:36px}
td code,.pin code{font:12.5px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;overflow-wrap:anywhere}
tr:target td{background:var(--sm-soft)}
a{color:var(--sm-accent);text-underline-offset:2px}
.st{font:700 11px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.04em;white-space:nowrap}
.st.verified{color:var(--sm-add)}.st.stale{color:var(--sm-mod)}.st.missing{color:var(--sm-del)}.st.unchecked{color:var(--sm-muted)}
.pin{font-size:14px;color:var(--sm-muted);margin:6px 0 0}
.warn{border:1px solid var(--sm-mod);border-radius:8px;padding:8px 12px;font-size:14px;margin:12px 0;max-width:70ch}
footer{margin-top:48px;font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--sm-muted);overflow-wrap:anywhere}
@media print{main{padding:0}.frame{border:0}}
"""


def legend_items(used, lang, uid):
    s = STR[lang]["lg"]
    items = []

    def line(cls, marker="line"):
        return (f'<svg class="sm" width="46" height="14" viewBox="0 0 46 14"><path class="edge {cls}" d="M2,7 L42,7" '
                f'marker-end="url(#{uid}-m-{marker})"/></svg>')

    def box(cls="", rx=3, inner=""):
        return (f'<svg class="sm" width="46" height="14" viewBox="0 0 46 14"><rect class="box {cls}" x="4" y="1.5" '
                f'width="38" height="11" rx="{rx}"/>{inner}</svg>')

    if ("emphasis", "") in used:
        items.append((box("heavy"), s["emphasis"]))
    marks = {"start": box(rx=5.5),
             "wait": box(inner='<rect class="pause" x="8" y="4" width="2" height="6"/><rect class="pause" x="12" y="4" width="2" height="6"/>'),
             "end": box(inner='<rect class="inner" x="6.5" y="4" width="33" height="6" rx="1.5"/>')}
    marks["decision"] = ('<svg class="sm" width="46" height="14" viewBox="0 0 46 14"><path class="box" '
                         'd="M9,1.5 h28 l5,5.5 l-5,5.5 h-28 l-5,-5.5 z"/></svg>')
    for k in ("start", "wait", "decision", "end"):
        if ("state", k) in used:
            items.append((marks[k], s[k]))
    if ("pain", "") in used:
        items.append((box("pain"), s["pain"]))
    if ("milestone", "") in used:
        items.append(('<svg class="sm" width="46" height="20" viewBox="0 0 46 20"><circle class="ring" cx="23" cy="10" r="8"/>'
                      '<circle class="dot" cx="23" cy="10" r="5"/></svg>', s["milestone"]))
    edge_kinds = {k for kind, k in used if kind == "edge"} | {k for kind, k in used if kind == "msg"}
    if len(edge_kinds - {"call"}) > 0:
        for k in ("call", "return", "async", "data", "manual", "leak", "pain"):
            if k in edge_kinds:
                items.append((line("" if k == "call" else k, "open" if k == "async" else "leak" if k in ("leak", "pain") else "line"), s[k]))
    for c in CHANGES:
        if ("change", c) in used:
            items.append((line(c, c), s[c]))
    if ("assumed", "") in used:
        items.append((box("dashed"), s["assumed"]))
    if ("illustrative", "") in used:
        items.append((box("dashed"), s["illustrative"]))
    return items


def section_html(d, k, root, allow_unverified):
    lang = d.get("language", "en")
    s = STR[lang]
    uid = f"m{k}"
    svg, stats, used = build(d, uid)
    rows, errors, warnings = check_sources(d, root)
    if errors and not allow_unverified:
        raise SystemExit("citation check failed:\n  " + "\n  ".join(errors))
    numbers = number_sources(d)
    out = [f'<section class="map" id="{uid}-sec">']
    out.append(f'<p class="meta">{esc(s["types"][d["type"]])}</p><h2>{esc(d["title"])}</h2>')
    out.append(f'<p class="q"><b>{esc(s["question"])}</b>{esc(d["question"])}</p>')
    if d.get("takeaway"):
        out.append(f'<p class="take">{esc(d["takeaway"])}</p>')
    fit = " fit" if stats["width"] <= 1420 else ""
    out.append(f'<div class="frame{fit}">{svg}</div>')
    notes = list(d.get("notes") or [])
    if d["type"] == "timeline":
        notes.append(s["lg"]["scale" if d.get("layout") == "scale" else "elapsed"])
    if numbers:
        notes.append(s["lg"]["badge"])
    items = legend_items(used, lang, uid)
    out.append('<div class="cols">')
    if notes:
        out.append(f'<div><h3>{esc(s["read"])}</h3><ul>' + "".join(f"<li>{esc(n)}</li>" for n in notes) + "</ul></div>")
    if items:
        out.append(f'<div><h3>{esc(s["legend"])}</h3><ul class="legend">' +
                   "".join(f"<li>{icon}<span>{esc(text)}</span></li>" for icon, text in items) + "</ul></div>")
    out.append("</div>")
    if rows:
        base = forge_base(root, d["repo"]["commit"])
        out.append(f'<h3>{esc(s["evidence"])}</h3>')
        if errors or any(r["status"] == "unchecked" for r in rows):
            out.append(f'<p class="warn">{esc(s["unverified"])}</p>')
        out.append(f'<table><thead><tr><th>#</th><th>{esc(s["element"])}</th><th>{esc(s["source"])}</th>'
                   f'<th>{esc(s["status"])}</th></tr></thead><tbody>')
        last = None
        for r in rows:
            n = numbers[r["id"]]
            src = r["src"]
            text = src["path"] + (f":{src['a']}" + (f"-{src['b']}" if src["b"] != src["a"] else "") if src["a"] else "")
            cell = f"<code>{esc(text)}</code>"
            if base and r["status"] in ("verified", "stale"):
                anchor = (f"#L{src['a']}" + (f"-L{src['b']}" if src["b"] != src["a"] else "")) if src["a"] else ""
                cell = f'<a href="{esc(base + src["path"] + anchor)}" rel="noreferrer">{cell}</a>'
            first = r["id"] != last
            rid = f' id="{uid}-src-{n}"' if first else ""
            out.append(f'<tr{rid}><td class="n">{n if first else ""}</td><td>{esc(r["label"]) if first else ""}</td>'
                       f'<td>{cell}</td><td><span class="st {r["status"]}">{esc(s[r["status"]])}</span></td></tr>')
            last = r["id"]
        out.append("</tbody></table>")
        out.append(f'<p class="pin">{esc(s["pinned"])} <code>{esc(d["repo"]["commit"][:12])}</code></p>')
    elif not d.get("repo"):
        out.append(f'<p class="pin">{esc(s["none"])}</p>')
    out.append("</section>")
    return "".join(out), warnings + layout_warnings(d, stats), errors, ("icon", "") in used


def page_html(docs, files, root, title=None, allow_unverified=False):
    lang = docs[0].get("language", "en")
    sections, notices, icons = [], [], False
    for k, d in enumerate(docs):
        sec, warns, errs, has_icons = section_html(d, k + 1, root, allow_unverified)
        sections.append(sec)
        icons = icons or has_icons
        notices += [f"{os.path.basename(files[k])}: {w}" for w in warns + errs]
    notices += icon_warnings()
    credit = (" · Iconos: " if lang == "es" else " · Icons: ") + "icons.terrastruct.com" if icons else ""
    title = title or (docs[0]["title"] if len(docs) == 1 else (docs[0].get("repo") or {}).get("name") or docs[0]["title"])
    project = (docs[0].get("repo") or {}).get("name", "")
    today = dt.date.today().isoformat()
    head = ""
    if len(docs) > 1:
        head = (f'<header class="page"><h1>{esc(title)}</h1><p class="meta">'
                f'{esc(" · ".join(x for x in (project, today, f"{len(docs)} {'mapas' if lang == 'es' else 'maps'}") if x))}</p></header>')
    else:
        head = f'<header class="page"><p class="meta">{esc(" · ".join(x for x in (project, today) if x))}</p></header>'
    names = ", ".join(os.path.basename(f) for f in files)
    return (f'<!doctype html>\n<html lang="{lang}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:">'
            f'<title>{esc(title)}</title><style>{css_vars("auto", ":root")}{PAGE_CSS}{SVG_CSS}</style></head><body><main>'
            f'{head}{"".join(sections)}<footer>{esc(STR[lang]["made"])} {esc(names)}{esc(credit)}</footer></main></body></html>\n'), notices


# --------------------------------------------------------------------- cli

def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as ex:
        raise SystemExit(f"{path}: {ex}")


def find_root(arg):
    root = arg or os.getcwd()
    rc, top = git(root, "rev-parse", "--show-toplevel")
    if rc != 0:
        if arg:
            raise SystemExit(f"{arg} is not inside a git repository")
        return None
    return top.strip()


def cmd_check(a):
    bad = False
    for path in a.files:
        d = load(path)
        p = validate(d)
        errors, warnings = list(p.errors), list(p.warnings)
        if not errors:
            root = find_root(a.repo) if (a.repo or d.get("repo")) else None
            _, e2, w2 = check_sources(d, root)
            errors += e2
            warnings += w2
            _, stats, _ = build(d, "m1")
            warnings += layout_warnings(d, stats)
        for e in errors:
            print(f"ERROR   {path}: {e}")
        for w in warnings:
            print(f"warning {path}: {w}")
        if not errors:
            n = len(elements(d))
            cited = sum(1 for _, _, e in elements(d) if e.get("sources"))
            print(f"ok      {path}: {d['type']}, {n} elements, {cited} cited, {stats['crossings']} crossings")
        bad = bad or bool(errors)
    return 1 if bad else 0


def cmd_render(a):
    ICONS["fetch"] = True
    docs = [load(f) for f in a.files]
    for path, d in zip(a.files, docs):
        p = validate(d)
        if p.errors:
            raise SystemExit("\n".join(f"ERROR   {path}: {e}" for e in p.errors))
    needs_repo = any(d.get("repo") for d in docs)
    root = find_root(a.repo) if (a.repo or needs_repo) else None
    out = a.out or (os.path.splitext(a.files[0])[0] + ".html")
    page, notices = page_html(docs, a.files, root, a.title, a.allow_unverified)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(page)
    os.replace(tmp, out)
    for n in notices:
        print(f"warning {n}")
    print(out)
    if a.open:
        subprocess.run(["open", out], check=False)
    return 0


def cmd_svg(a):
    d = load(a.file)
    p = validate(d)
    if p.errors:
        raise SystemExit("\n".join(f"ERROR   {a.file}: {e}" for e in p.errors))
    uid = "sm" + hashlib.sha1(os.path.abspath(a.file).encode()).hexdigest()[:8]
    ICONS["fetch"] = True
    svg, _, _ = build(d, uid, a.theme, standalone=True)
    for w in icon_warnings():
        print(f"warning {a.file}: {w}", file=sys.stderr)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(svg + "\n")
        print(a.out)
    else:
        sys.stdout.write(svg + "\n")
    return 0


def cmd_icons(a):
    hits = icon_search(a.words)
    if not hits:
        print("no icon name holds all of: " + " ".join(a.words))
        return 1
    print("\n".join(hits))
    return 0


def cmd_d2(a):
    d = load(a.file)
    p = validate(d)
    if p.errors:
        raise SystemExit("\n".join(f"ERROR   {a.file}: {e}" for e in p.errors))
    text = to_d2(d)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(a.out)
    else:
        sys.stdout.write(text)
    return 0


def main_root():
    """The repository a worktree belongs to, so every worktree of a project
    shares one store. Outside git, a bare repository or a submodule: the
    working tree itself."""
    rc, common = git(os.getcwd(), "rev-parse", "--path-format=absolute", "--git-common-dir")
    common = common.strip()
    if rc == 0 and os.path.basename(common) == ".git":
        return os.path.dirname(common)
    return find_root(None)


def project_name(arg):
    if arg:
        return slugify(arg)
    root = main_root()
    return slugify(os.path.basename(root)) if root else slugify(os.path.basename(os.getcwd()))


def cmd_path(a):
    folder = os.path.join(STORE, project_name(a.project))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(STORE, 0o700)
    print(os.path.join(folder, f"{dt.date.today().isoformat()}-{slugify(a.slug)}.json"))
    return 0


def cmd_list(a):
    base = os.path.join(STORE, project_name(a.project)) if a.project or find_root(None) else STORE
    if not os.path.isdir(base):
        print("no maps stored yet")
        return 0
    for folder, _, names in sorted(os.walk(base)):
        for name in sorted(names):
            if name.endswith(".json"):
                full = os.path.join(folder, name)
                try:
                    d = load(full)
                    print(f"{full}\t{d.get('type', '?')}\t{d.get('title', '')}")
                except SystemExit:
                    print(f"{full}\tunreadable")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Check and render system-map files.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="validate, lay out and check citations")
    c.add_argument("files", nargs="+")
    c.add_argument("--repo", help="repository the citations point into (default: the current one)")
    c.set_defaults(fn=cmd_check)
    r = sub.add_parser("render", help="write one offline HTML page")
    r.add_argument("files", nargs="+")
    r.add_argument("--repo")
    r.add_argument("--out")
    r.add_argument("--title")
    r.add_argument("--open", action="store_true")
    r.add_argument("--allow-unverified", action="store_true",
                   help="render even when citations fail, and say so on the page")
    r.set_defaults(fn=cmd_render)
    s = sub.add_parser("svg", help="write one standalone SVG for a README or another page")
    s.add_argument("file")
    s.add_argument("--out")
    s.add_argument("--theme", choices=("auto", "light", "dark"), default="auto")
    s.set_defaults(fn=cmd_svg)
    d2 = sub.add_parser("d2", help="write the same facts as D2 text (d2lang.com), for diagrams kept as code")
    d2.add_argument("file")
    d2.add_argument("--out")
    d2.set_defaults(fn=cmd_d2)
    ic = sub.add_parser("icons", help="search the icon catalog by words in the name")
    ic.add_argument("words", nargs="+")
    ic.set_defaults(fn=cmd_icons)
    pth = sub.add_parser("path", help="print where a new map file belongs, outside the repo")
    pth.add_argument("slug")
    pth.add_argument("--project")
    pth.set_defaults(fn=cmd_path)
    ls = sub.add_parser("list", help="list stored maps")
    ls.add_argument("--project")
    ls.set_defaults(fn=cmd_list)
    a = ap.parse_args()
    sys.exit(a.fn(a))


if __name__ == "__main__":
    main()
