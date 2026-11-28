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
| `type` | yes | | `architecture`, `sequence`, `lifecycle`, `erd` or `timeline` |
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
- Node `emphasis: true` draws a heavy border (the part the reader must find
  first); `faded: true` draws it pale (context, or the inside of something
  that became one part).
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

- State `kind`: `start`, `state` (default), `wait` (parked until something
  outside happens), `end`, `error`.
- Transition `label` (40, required): the event. `guard` (40): the condition,
  drawn in square brackets. `from` equal to `to` is a retry on the spot.
- List the start state first and the others in the order of the usual path.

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
- `evidence`: `observed` (default: it comes from a log, a commit, a ticket)
  or `illustrative` (a reconstruction; drawn dashed and tagged). Never give
  an invented time as observed.
- Events are sorted by time. Spacing is compressed, and the time between
  consecutive events is printed, so a gap of five days and a gap of five
  minutes are both readable.

## What `check` reports

- `ERROR`: the file is wrong or a citation does not hold. Nothing is
  rendered until it is fixed.
- `warning`: the picture is hard to read (too many elements, crossings,
  lines on top of each other, too wide) or a cited file changed since the
  pinned commit. The page is still written; simplify or split.
