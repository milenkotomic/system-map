---
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Bash, Write, Edit]
---

flowchart for our refund rule, and give me a D2 file of it too in ./refund.d2: if the order is older than 30 days we reject it, otherwise if it is over 200 dollars a manager approves it, otherwise it is refunded automatically

(The eval sandbox does not allow writes under ~/.claude. For this run, write the map file and the page under "$TMPDIR/system-maps" instead.)
