# system-map

A Claude Code skill that answers one question about a system with one
picture. Claude writes the facts in a small JSON file; a script places the
boxes, routes the lines, checks every citation against git and writes one
offline HTML page.

- **Five kinds of map**: architecture, sequence, lifecycle, data model and
  timeline, chosen by the shape of the question.
- **Every box cites the code.** In a repository each element points at
  `path:lines` at a pinned commit. The script verifies that those lines exist
  at that commit and refuses to write the page when one does not. Anything
  not cited is drawn dashed with the word ASSUMED.
- **The model never draws.** No coordinates, no SVG, no HTML by hand. Layout
  is deterministic: the same file gives the same picture, and a line never
  passes through a box.
- **Maps of a change**: one picture holding before and after, with what was
  added, changed and removed marked on it.
- **It tells you when a map went stale**: `check` lists the cited files that
  changed since the pinned commit.
- **Offline and outside the repo.** The page loads nothing from the network
  and follows light or dark. Maps are stored under
  `~/.claude/system-maps/<project>/`.
- **A picture for other places**: `map.py svg` writes a self-contained SVG
  for a README, a design document or another skill's page.

## Install

```
claude plugin marketplace add milenkotomic/claude-plugins
claude plugin install system-map@milenkotomic
```

Requires Python 3 and git. Nothing else.

## Use

In Claude Code: "map how a game is stored and shipped in this repo", "draw
the request path: browser, API, Redis, Postgres on a miss", "state machine
for a round", "timeline of last night's incident", "diagram for the README",
or in Spanish "haz un diagrama de esto", "mapa del sistema", "línea de
tiempo del incidente". Or
`/system-map:system-map [question or subject | list | revise <slug>]`.

The script works on its own too:

```
python3 skills/system-map/scripts/map.py path   round-steps
python3 skills/system-map/scripts/map.py check  round.json --repo ~/code/app
python3 skills/system-map/scripts/map.py render arch.json round.json --repo ~/code/app --open
python3 skills/system-map/scripts/map.py svg    arch.json --out docs/architecture.svg --theme light
python3 skills/system-map/scripts/map.py list
```

## With the other plugins

Each of these uses system-map when it is installed and works without it:

- **review-map** adds a "Shape of the change" picture when a diff touches
  structure.
- **architecture-review** draws its before and after pictures with it.
- **design-doc** puts a map in the Design section of a design doc or RFC.

## Layout

- `skills/system-map/SKILL.md`: the steps and the rules
- `skills/system-map/references/format.md`: the map file, per type
- `skills/system-map/references/evidence.md`: how to read a repository for a
  map
- `skills/system-map/scripts/map.py`: validation, layout, routing, citation
  check, page and SVG; Python 3 standard library only
- `skills/system-map/evals/`: test cases for `claude plugin eval`

## Limits

- Graph maps run left to right only. A chain of more than about seven steps
  gets wide; split it.
- Groups are one level deep.
- About 14 elements is the ceiling for a readable picture. `check` warns
  past it rather than shrinking the text.
- The page is static: no zoom, no click to trace a path.

## Credits

The ideas come from [tt-a1i/archify](https://github.com/tt-a1i/archify)
(Apache-2.0): a typed description that a script renders, citations pinned to
a commit and verified, choosing the diagram by the shape of the question,
change marks on one merged picture with one hop of context, and checking the
finished picture by answering the question from it. The guidance in
`references/evidence.md` is adapted from Archify's repository authoring
reference. The script is an independent implementation with no Archify code:
a few hundred lines of layout in place of a full viewer, five types in place
of ten, no explainer pages, no video, no network.

## License

MIT
