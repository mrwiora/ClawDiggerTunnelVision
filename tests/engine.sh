#!/bin/bash
# Runs the tests of the review engine against its real container, and then lets the worker in Go lead it:
# tests/engine.sh IMAGE PYTHON TEST, where TEST is from "go test -c ./internal/worker"
# @relation(REV-903, scope=file)
set -euo pipefail
image=$1
python=$2
test=$(realpath "$3")
folder=$(mktemp -d)
name="engine-test-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1; rm -rf "$folder"' EXIT
docker run --detach --name "$name" --user "$(id -u):$(id -g)" --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --pids-limit 256 --memory 2g --tmpfs /tmp --volume "$folder:/run/clawdigger" \
    --entrypoint clawdigger-sandbox "$image" -stream -timeout 3h python -I -m clawdigger.engine >/dev/null
for _ in $(seq 50); do [ -S "$folder/checkers.sock" ] && break; sleep 0.1; done
CLAWDIGGER_ENGINE="$folder/checkers.sock" "$python" -m pytest -q -p no:cacheprovider tests/test_engine.py
(cd "$folder" && CLAWDIGGER_ENGINE="$folder/checkers.sock" "$test" -test.run TestRealEngine -test.v | grep -v "level=\| INFO \| WARN \| ERROR ")
[ "$(docker inspect "$name" --format '{{.State.Running}}')" = true ] || { echo "FAILED: the container has ended"; docker logs "$name"; exit 1; }
if docker logs "$name" 2>&1 | grep Traceback; then docker logs "$name"; exit 1; fi
