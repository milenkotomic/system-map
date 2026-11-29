# The map file

One JSON object per map. `map.py check` enforces everything on this page and
says what to fix. There are no coordinates and no sizes anywhere: the script
places and routes.

## Every map

```json
{
  "type": "architecture",
  "title": "Where a game runs and how it ships",
  "question": "What runs on the phone, what runs in AWS, and how does a new build reach a player?",
  "takeaway": "A game never leaves the phone. AWS only serves static files.",
  "language": "en",
  "repo": {"name": "bingo-mat", "commit": "3f9c2a7d41e8b05c6a1d9e7f20b4c8a3d5e6f701"},
  "notes": ["Phase 1 only: there is no server yet."]
}
```

| Field | Required | Limit | What it is |
|---|---|---|---|
| `type` | yes | | `architecture`, `sequence`, `lifecycle`, `erd`, `timeline`, `flow`, `landscape`, `quadrant` or `steps` |
| `title` | yes | 90 | names the subject |
| `question` | yes | 200 | the one question the picture answers, shown above it |
| `takeaway` | no | 400 | the answer in one or two sentences, shown under the question |
| `language` | no | | `en` (default) or `es`: the page's own words. Your labels are shown as written |
| `repo` | for a repository | | `name`, and `commit` as the full 40 characters. Leave it out for a map drawn from a description |
| `notes` | no | 300 each | how to read the map: what was left out, what an arrow means, what is illustrative |

## Every element

Nodes, participants, states, entities and events share these:

| Field | Limit | What it is |
|---|---|---|
| `id` | | lowercase letters, digits, `-`, `_`; unique in the file |
| `label` | 40 | the real name from the code or the domain |
| `sub` | 64 | one short line under the label: role, port, key |
| `note` | 300 | shown on hover; detail that does not fit a label |
| `sources` | 3 | `"path:start-end"`, `"path:line"` or `"path"`, relative to the repo root |
| `assumed` | | `true` when the code was not read for it; drawn dashed with the word ASSUMED |
| `icon` | | a name from the catalog, such as `dev/postgresql`, found with `map.py icons <words>`. Drawn on nodes, participants, states and steps; `check` rejects a name that is not in the catalog |
| `emphasis` | | `true` on the one or two nodes, participants, states, items or steps the takeaway is about; drawn with a heavy border. `check` warns past two, and when a map with a takeaway has none |
| `change` | | `added`, `modified` or `removed`, for a map of a change |

With `repo` present, an element needs `sources` or `assumed`, except kinds
`actor` and `external`. Keep labels short: the limit is a ceiling, and a
label of 15 characters reads better than one of 40.

## architecture

```json
{
  "groups": [{"id": "phone", "label": "Phone browser"}, {"id": "aws", "label": "AWS"}],
  "nodes": [
    {"id": "player", "kind": "actor", "label": "Player"},
    {"id": "app", "kind": "ui", "group": "phone", "label": "App shell", "sub": "picks the screen",
     "sources": ["apps/web/src/App.tsx:12-127"]},
    {"id": "store", "kind": "store", "group": "phone", "label": "localStorage",
     "sources": ["apps/web/src/state/store.ts:41-42"]},
    {"id": "cdn", "kind": "service", "group": "aws", "label": "CloudFront", "sources": ["infra/site.tf:52-141"]}
  ],
  "edges": [
    {"from": "player", "to": "app", "label": "taps"},
    {"from": "app", "to": "store", "label": "JSON", "kind": "data"},
    {"from": "app", "to": "cdn", "label": "fetches build"}
  ]
}
```

- Node `kind`: `actor` (a person or outside caller), `ui`, `service`,
  `module`, `store`, `queue`, `external` (a system you do not own). Each has
  its own shape and a small caption, so colour never carries the meaning.
- Node `group`: one group per node, one level deep. A group is something
  real: a machine, a process, a network, an owner. Not a tidy category.
- Node `faded: true` draws it pale (context, or the inside of something that
  became one part).
- Edge `kind`: `call` (default, solid), `async` (dashed, open arrow), `data`
  (dotted: bytes moving), `leak` (red and labelled: knowledge crossing a
  seam it should not).
- Edge `label` (40): the action, the protocol or the payload. An arrow points
  from the part that starts the interaction to the part that receives it.
- List nodes in reading order. The first node sits leftmost; a reply back to
  an earlier node is drawn as a return and does not move anything.

## sequence

```json
{
  "participants": [
    {"id": "player", "kind": "actor", "label": "Player"},
    {"id": "game", "label": "Game", "sub": "screen", "sources": ["apps/web/src/screens/Game.tsx:105-121"]},
    {"id": "session", "label": "useSession", "sources": ["apps/web/src/state/useSession.ts:24-49"]}
  ],
  "messages": [
    {"from": "player", "to": "game", "label": "tap a square", "section": "Mark"},
    {"from": "game", "to": "game", "label": "right colour and still free?", "note": "otherwise ignored"},
    {"from": "game", "to": "session", "label": "onMark(index)"},
    {"from": "session", "to": "game", "label": "new marks", "kind": "return"}
  ]
}
```

- Participants are drawn left to right in the order listed; messages top to
  bottom in the order listed, and numbered.
- Message `kind`: `call` (default), `return` (dashed), `async` (dashed, open
  arrow: the sender does not wait).
- `from` equal to `to` is a step a participant does on its own.
- `label` (56), `note` (72: a condition or a consequence, under the arrow),
  `section` (60: starts a labelled band at this message).
- Cite the call site on the participant that makes the call.

## lifecycle

```json
{
  "states": [
    {"id": "pick", "kind": "start", "label": "pick", "sub": "choose the category",
     "sources": ["apps/web/src/screens/Game.tsx:241-300"]},
    {"id": "answer", "label": "answer", "sources": ["apps/web/src/screens/Game.tsx:302-317"]},
    {"id": "done", "kind": "end", "label": "left the mat", "sources": ["apps/web/src/App.tsx:118-119"]}
  ],
  "transitions": [
    {"from": "pick", "to": "answer", "label": "category picked"},
    {"from": "answer", "to": "pick", "label": "wrong or back"},
    {"from": "pick", "to": "done", "label": "close", "guard": "marks > 0"}
  ]
}
```

- State `kind`: `start` (rounded), `state` (default), `wait` (parked until
  something outside happens, drawn with a pause mark), `end` (double border),
  `error`.
- Transition `label` (40, required): the event. `guard` (40): the condition,
  drawn in square brackets. `from` equal to `to` is a retry on the spot.
- List the start state first and the others in the order of the usual path.
  The picture has three parts. The usual path runs along the top row: from
  the start state, each step follows the transition to the plain state listed
  earliest that is not on the row yet. Waits, retries and side steps sit in a
  band under it. `end` and `error` states take the last column. A state that
  should be on the top row and is not is listed too late, or has the wrong
  kind.

## erd

```json
{
  "groups": [{"id": "stored", "label": "Stored"}],
  "entities": [
    {"id": "session", "group": "stored", "label": "Session", "sub": "session.v1",
     "sources": ["apps/web/src/state/store.ts:7-12"],
     "fields": [
       {"name": "gameCode", "type": "string", "key": "pk"},
       {"name": "marks", "type": "number[]"}
     ]},
    {"id": "mat", "label": "Mat", "sources": ["packages/game/src/types.ts:47-52"],
     "fields": [
       {"name": "gameCode", "type": "string", "key": "fk", "ref": "session.gameCode"},
       {"name": "squares", "type": "Color[25]"}
     ]}
  ]
}
```

- Show every field an entity has, with its real type. `name` (32), `type`
  (28).
- `key`: `pk`, `fk`, `uk`, or a list such as `["pk", "fk"]`. An `fk` field
  needs `ref` as `"entity.field"`; the line is drawn from that field to the
  field it points at, with 1 and N at its ends.
- `relations` is only for a relationship no field carries:
  `"relations": [{"from": "session", "to": "prefs", "card": "1:1", "label": "same device"}]`.
  `card` is `1:N`, `N:1`, `1:1` or `N:N`. Do not repeat a relationship an
  `fk` field already draws.
- Works for database tables and for typed shapes in code. For shapes, say so
  in `notes`.

## timeline

```json
{
  "lanes": [{"id": "alerts", "label": "Alerts"}, {"id": "people", "label": "Response"}],
  "events": [
    {"at": "2026-08-25T14:02:00-04:00", "lane": "alerts", "label": "p99 above 2 s",
     "detail": "API latency alert fires.", "sources": ["docs/incidents/0825.md:12-14"]},
    {"at": "2026-08-25T14:09:00-04:00", "end": "2026-08-25T14:31:00-04:00", "lane": "people",
     "label": "Rollback", "evidence": "illustrative"}
  ]
}
```

- `at`: an ISO date (`2026-08-25`) or a date and time with its offset. Use
  one form for every event in the file.
- `end`: prints how long the event lasted.
- `lanes`: at most four, one per source or actor. Leave `lanes` and `lane`
  out for a single column.
- `label` (60), `detail` (220).
- `"milestone": true` on the few events the others lead up to: a ringed dot
  and a heavier label. `check` warns when more than a third carry it.
- `evidence`: `observed` (default: it comes from a log, a commit, a ticket)
  or `illustrative` (a reconstruction; drawn dashed and tagged). Never give
  an invented time as observed.
- Events are sorted by time. Spacing is compressed, and the time between
  consecutive events is printed, so a gap of five days and a gap of five
  minutes are both readable.
- `"layout": "scale"` at the top of the file draws one horizontal line to
  true scale instead: equal distances are equal times, with ticks on round
  moments and labels above and below. Use it when the gaps are the point (how
  long the outage lasted, how late the fix came) and there are about 14
  events or fewer. `detail` then shows only on hover, a lane becomes a small
  caption on each label, and `end` draws a bar along the line. Events packed
  into a small part of the span will collide: `check` warns, and the default
  layout is the answer.

## flow

```json
{
  "nodes": [
    {"id": "tap", "kind": "start", "label": "Player taps a square"},
    {"id": "colour", "kind": "decision", "label": "Right colour?", "sub": "square colour = round colour",
     "sources": ["apps/web/src/screens/Game.tsx:105-108"]},
    {"id": "mark", "kind": "step", "label": "Cross the square", "sources": ["apps/web/src/screens/Game.tsx:109-112"]},
    {"id": "ignore", "kind": "end", "label": "Tap ignored"}
  ],
  "edges": [
    {"from": "tap", "to": "colour"},
    {"from": "colour", "to": "mark", "label": "yes"},
    {"from": "colour", "to": "ignore", "label": "no"}
  ]
}
```

- Node `kind`: `start`, `step` (default), `decision` (cut corners), `end`
  (double border). `start` and `end` need no `sources`.
- A decision's `label` is the question it asks. It has two or three ways
  out and every one of them carries a `label`: the answer. `check` rejects a
  decision with one way out or an unlabelled one, and warns past three.
- Several `end` nodes are fine: one per outcome reads better than lines
  converging on a shared one.
- The flow runs left to right. List the nodes along the usual path first.

## landscape

How things are today, before a change.

```json
{
  "zones": [{"id": "collect", "label": "Collection"}, {"id": "process", "label": "Processing"}],
  "nodes": [
    {"id": "survey", "zone": "collect", "kind": "service", "label": "Survey tool", "sub": "PostgreSQL"},
    {"id": "drive", "zone": "process", "kind": "store", "label": "Shared drive", "sub": "no version control",
     "pain": true, "emphasis": true},
    {"id": "analysts", "zone": "process", "kind": "module", "label": "Analyst machines"}
  ],
  "edges": [
    {"from": "survey", "to": "drive", "label": "CSV", "kind": "manual"},
    {"from": "drive", "to": "analysts", "label": "copy", "kind": "pain"}
  ],
  "shared": [{"label": "Identity", "sub": "Active Directory"}]
}
```

- `zones`: two to four stages or departments, in the order the work
  travels. Each is one column; its nodes stack in the order listed, five at
  most. Every node names its `zone`.
- Node `kind`: the same as `architecture`. `"pain": true` marks a node that
  hurts (a bottleneck, a single point of failure, a manual step) with a red
  border and the words PAIN POINT; say why in `sub`.
- Edge `kind`: those of `architecture`, plus `manual` (carried by hand: a
  file, an email, a copy; dash-dot) and `pain` (a hand-off that hurts; red).
  The `label` is what travels: CSV, Excel, email.
- `shared`: up to three bars under every zone, for what all of them lean on
  (identity, backups, monitoring). `label` and `sub` only.
- Mark pain only where someone said it hurts or the evidence shows it. A
  landscape with pain on every box says nothing.

## quadrant

```json
{
  "x": {"label": "Effort", "low": "low", "high": "high"},
  "y": {"label": "Impact"},
  "quadrants": {"tl": "Do first", "tr": "Plan", "bl": "Fill in", "br": "Avoid"},
  "items": [
    {"label": "Split Game.tsx", "x": 0.3, "y": 0.9, "emphasis": true},
    {"label": "API server", "x": 0.9, "y": 0.3, "note": "needs the phase 2 design"}
  ]
}
```

- `x` and `y`: `label` (24) names the measure; `low` and `high` (16) name
  its ends and default to low and high.
- `quadrants`: a name (28) for any of the four cells, `tl`, `tr`, `bl`,
  `br`.
- Items: `label`, and `x` and `y` from 0 (the low end) to 1 (the high end).
  Twelve at most. Keep them off 0.5: an item on an axis line belongs to no
  quadrant, and `check` warns.
- Positions are a judgement unless a number backs them. Say in `notes` what
  each axis was measured or estimated from.

## steps

```json
{
  "steps": [
    {"label": "Push to master", "detail": "the only trigger", "sources": [".github/workflows/deploy.yml:3-6"]},
    {"label": "Build", "detail": "tests must pass"},
    {"label": "Invalidate the CDN", "detail": "the moment it goes live", "emphasis": true}
  ]
}
```

- Three to seven steps, numbered in the order listed. `label` (40) and
  `detail` (120: one short line about the step).
- One rail, no branches, no time scale. A branch makes it a `flow`; real
  elapsed time makes it a `timeline`.
- `id` is optional, as it is for timeline events and quadrant items.

## What `check` reports

- `ERROR`: the file is wrong or a citation does not hold. Nothing is
  rendered until it is fixed.
- `warning`: the picture is hard to read (too many elements, crossings,
  lines on top of each other, a label sitting on another label or on a line
  that is not its own, too wide), nothing or too much carries `emphasis`, or
  a cited file changed since the pinned commit. The page is still written;
  simplify or split.
