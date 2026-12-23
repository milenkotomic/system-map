---
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Bash, Write, Edit]
---

dibuja esto: el navegador llama a la API, la API revisa Redis, y si no está en caché consulta PostgreSQL y llena el caché antes de responder

(The eval sandbox does not allow writes under ~/.claude. For this run, write the map file and the page under "$TMPDIR/system-maps" instead.)
