#!/bin/bash
# Lets the coordinator and the review engine work together in their real containers, with an invented GitHub and model:
# tests/coordinator.sh IMAGE ENGINE TEST, where TEST is from "go test -c ./cmd/clawdigger-coordinator"
# @relation(REV-903, REV-904, scope=file)
set -euo pipefail
image=$1
engine=$2
test=$(realpath "$3")
folder=$(mktemp -d)
name="engine-of-coordinator-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1; rm -rf "$folder"' EXIT
mkdir "$folder/engine" "$folder/tests"
docker run --detach --name "$name" --user "$(id -u):$(id -g)" --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --pids-limit 256 --memory 2g --tmpfs /tmp --volume "$folder/engine:/run/clawdigger" \
    --entrypoint clawdigger-sandbox "$engine" -stream -timeout 3h python -I -m clawdigger.engine >/dev/null
for _ in $(seq 50); do [ -S "$folder/engine/checkers.sock" ] && break; sleep 0.1; done
(cd "$folder" && TMPDIR="$folder/tests" CLAWDIGGER_ENGINE="$folder/engine/checkers.sock" CLAWDIGGER_COORDINATOR="$image" \
    "$test" -test.run 'TestService$' -test.v)
[ "$(docker inspect "$name" --format '{{.State.Running}}')" = true ] || { echo "FAILED: the container has ended"; docker logs "$name"; exit 1; }
if docker logs "$name" 2>&1 | grep Traceback; then docker logs "$name"; exit 1; fi
