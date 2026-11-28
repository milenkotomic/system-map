# Mapping a real repository

The code is the authority. The map is complete when the question is answered
and every element on it points at the lines that show it.

## 1. Pin what you read

From the repository, before reading anything:

```sh
git rev-parse HEAD
git status --short
```

Put the full 40 character commit in `repo.commit` and the project name in
`repo.name`. Citations are checked against the committed files at that
commit, not against the working tree. If the tree is dirty in a file you
need, say so in the reply and cite only what is committed.

## 2. Read the slice the question needs

Start from entry points, registrations, manifests and deployment config to
find the candidate parts, then follow imports and call sites until the thing
the question asks about reaches its real input, output or side effect. Read
a small connected slice. Do not scan the repository for names that would
look good in a box.

When a dispatcher picks between two paths that the map would draw as one
box, follow both. If they run in different places or reach the outside
through different parts, the map shows both.

## 3. Trace who does what

A relationship comes from the call site: who starts it, what the operation
is, who receives it.

- Separate the part that asks for an operation from the part that runs it
  and from the store that receives the bytes.
- For a file or a database line, find the code that reads or writes. "Owns
  tasks" in a comment is not a write.
- For a state change, read the branch that assigns the next state. An error
  shown to the user can accompany an ordinary transition.
- For a shortcut or a fallback, read the whole condition. Keep every clause
  whose absence would change which path runs, as `guard` or in the label.
- A configured provider, an injected adapter, a local stand-in and a real
  service are four different claims. Label the one the code supports.
- A function that is exported or configured but never called on the normal
  path is an optional capability, not a line on the map.

## 4. Cite while you read

Read with line numbers (`nl -ba <file> | sed -n '40,90p'`, or the Read tool)
and copy the start and end lines from what is on screen. Write each
citation as `path:start-end`, relative to the repository root, at most three
per element.

Only elements carry citations: nodes, participants, states, entities,
events. A relationship is cited on the element that owns it: the caller, the
writer, the state being left. A folder cites its entry file or its README; a
bare directory path is accepted but shows only that the directory exists.

## 5. Name what you did not see

When the next read would not settle it, do not guess. Either leave the
element out and say so in `notes`, or keep it with `"assumed": true` and a
`note` that says what is unknown ("writeFile is called here; whether it is
flushed is not visible"). The page draws it dashed with the word ASSUMED.
Actors and external systems (`kind` `actor` or `external`) need no citation.

## 6. Stop

Stop when every part of the question has lines behind it and what remains
unknown cannot change the picture. There is no number of boxes, lines or
citations to reach. Each further read should answer a question that could
change the map.

## What goes wrong

- **Startup citation reused for everything.** The file that wires a client
  does not show what the client sends.
- **Arrow in the direction of the data instead of the call.** Pick one
  meaning per map (who starts it) and say so in `notes` if a reader could
  take it the other way.
- **A box per file.** Fold helpers into the part that owns them; a map with
  one box per file is a file listing.
- **A box for something the README promises.** If the code does not exist
  yet, it is not on a repository map. Say it is planned in `notes`.
