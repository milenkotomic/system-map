---
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Bash, Write, Edit]
---

dibuja esto: el navegador llama a la API, la API revisa Redis, y si no está en caché consulta PostgreSQL y llena el caché antes de responder
