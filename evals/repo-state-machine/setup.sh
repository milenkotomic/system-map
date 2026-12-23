#!/bin/bash
# Prepares the run's working directory. Runs only with --scaffold.
set -e
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p evals/fixtures
cp -R "$here/../fixtures/turnstile" evals/fixtures/
git init -q .
git add -A
git -c user.name=eval -c user.email=eval@example.invalid commit -qm 'initial commit'
