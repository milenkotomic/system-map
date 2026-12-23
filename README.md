# system-map

A Claude Code skill that answers one question about a system with one
picture. Claude writes the facts in a small JSON file; a script places the
boxes, routes the lines, checks every citation against git and writes one
offline HTML page.

- **Nine kinds of map**: architecture, sequence, lifecycle, data model,
  timeline, decision flow, current-state landscape, quadrant and steps,
  chosen by the shape of the question.
- **Every box cites the code.** In a repository each element points at
  `path:lines` at a pinned commit. The script verifies that those lines exist
  at that commit and refuses to write the page when one does not. Anything
  not cited is drawn dashed with the word ASSUMED.
- **The model never draws.** No coordinates, no SVG, no HTML by hand. Layout
  is deterministic: the same file gives the same picture, and a line never
  passes through a box.
- **Two timelines**: cards in order with the gaps printed, or one line drawn
  to true scale, and milestones on either.
- **Readable by rule.** One or two elements carry the emphasis, each label
  sits against its own line, and a lifecycle puts the usual path on one row
  with waits and retries under it and end states in a last column. `check`
  warns when a map breaks one of these.
- **Maps of a change**: one picture holding before and after, with what was
  added, changed and removed marked on it.
- **It tells you when a map went stale**: `check` lists the cited files that
  changed since the pinned commit.
- **Icons when they help**: an element can carry one of the 1,480 icons at
  [icons.terrastruct.com](https://icons.terrastruct.com) (AWS, Azure, GCP,
  developer tools). The script fetches it once, caches it and embeds it.
- **Offline and outside the repo.** The page loads nothing from the network
  and follows light or dark. Maps are stored under
  `~/.claude/system-maps/<project>/`, named after the main repository, so
  every git worktree of a project shares one store.
- **A picture for other places**: `map.py svg` writes a self-contained SVG
  for a README, a design document or another skill's page.
- **D2 when you keep diagrams as code**: `map.py d2` writes the same facts
  as [D2](https://d2lang.com) text, with each citation as a tooltip.

## Install

```
claude plugin marketplace add milenkotomic/claude-plugins
claude plugin install system-map@milenkotomic
```

Requires Python 3 and git. Nothing else. The network is used for one thing
only: fetching an icon the first time a map names it.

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
python3 skills/system-map/scripts/map.py d2     arch.json --out docs/architecture.d2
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
- `skills/system-map/references/icons.txt`: the names of the icons that can
  be used, for `map.py icons` to search
- `skills/system-map/scripts/map.py`: validation, layout, routing, citation
  check, page and SVG; Python 3 standard library only
- `evals/`: test cases for `claude plugin eval`

## Evals

`evals/` holds the cases for `claude plugin eval`: one folder per case with the
prompt, a `setup.sh` where the case needs files, and one grader per assertion.

```
claude plugin eval . --scaffold --allow-tools Bash Write Edit
```

`--scaffold` runs each case's `setup.sh`, which prepares the run's working
directory. Add `--runs 1 --ablation none` for a quick pass (the default is three
runs per case plus a run without the plugin).

The eval sandbox does not allow writes under `~/.claude`, so a run
there stores the map in a temp folder, which the store-path grader accepts.

## Limits

- Graph maps run left to right only. A chain of more than about seven steps
  gets wide; split it.
- Groups are one level deep.
- About 14 elements is the ceiling for a readable picture. `check` warns
  past it rather than shrinking the text.
- The page is static: no zoom, no click to trace a path.
- A flow runs left to right like every other graph map, not top to bottom.
- D2 does its own layout, so a D2 export does not look like the page, and a
  quadrant cannot be exported to it.

## Credits

The ideas come from [tt-a1i/archify](https://github.com/tt-a1i/archify)
(Apache-2.0): a typed description that a script renders, citations pinned to
a commit and verified, choosing the diagram by the shape of the question,
change marks on one merged picture with one hop of context, and checking the
finished picture by answering the question from it. The guidance in
`references/evidence.md` is adapted from Archify's repository authoring
reference. The script is an independent implementation with no Archify code:
a few hundred lines of layout in place of a full viewer, no explainer pages,
no video, no network.

The readability rules come from
[cathrynlavery/diagram-design](https://github.com/cathrynlavery/diagram-design)
(MIT): emphasis on one or two elements, a visible gap between a label and any
line that is not its own, the lifecycle drawn as a main row with a band for
waits and retries and a place for end states, the flow, current-state,
quadrant and steps types and their limits, the timeline drawn to scale with
milestones, sans for names with mono kept
for technical text, a title and a description on every SVG, the remove test,
asking first whether a table would do, and reporting what an imported sketch
lost. Only the ideas were taken: there the model writes the SVG by hand and a
linter checks it, here the script still draws everything.

Icons are not part of this repository. They are fetched from
[icons.terrastruct.com](https://icons.terrastruct.com), which Terrastruct
hosts free for use in diagrams; `references/icons.txt` holds only their
names. Product and cloud icons remain the trademarks of their owners, and
using one in a map does not imply endorsement.

## License

MIT
