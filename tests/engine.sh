#!/bin/bash
# Runs the tests of the review engine against its real container, and then lets the worker in Go lead it:
# tests/engine.sh IMAGE PYTHON TEST, where TEST is from "go test -c ./internal/worker". There, the analysers run in their container.
# @relation(REV-903, scope=file)
set -euo pipefail
image=$1
python=$2
test=$(realpath "$3")
folder=$(mktemp -d)
name="engine-test-$$"
trap 'docker rm -f "$name" "$name-checkers" >/dev/null 2>&1; rm -rf "$folder"' EXIT
start() {  # start NAME FOLDER ARGUMENTS: as in compose.yml
    mkdir "$2"
    docker run --detach --name "$1" --user "$(id -u):$(id -g)" --network none --read-only --cap-drop ALL \
        --security-opt no-new-privileges --pids-limit 256 --memory 2g --tmpfs /tmp --volume "$2:/run/clawdigger" \
        --entrypoint clawdigger-sandbox "$image" "${@:3}" >/dev/null
    for _ in $(seq 50); do [ -S "$2/checkers.sock" ] && break; sleep 0.1; done
}
start "$name" "$folder/engine" -stream -timeout 3h clawdigger-engine
start "$name-checkers" "$folder/checkers" clawdigger-checkers
export CLAWDIGGER_ENGINE="$folder/engine/checkers.sock" CLAWDIGGER_CHECKERS="$folder/checkers/checkers.sock"
"$python" -m pytest -q -p no:cacheprovider tests/test_engine.py
(cd "$folder" && "$test" -test.run TestRealEngine -test.v | grep -v "level=\| INFO \| WARN \| ERROR ")
for one in "$name" "$name-checkers"; do
    [ "$(docker inspect "$one" --format '{{.State.Running}}')" = true ] || { echo "FAILED: the container has ended"; docker logs "$one"; exit 1; }
    if docker logs "$one" 2>&1 | grep "a bug\|^panic"; then docker logs "$one"; exit 1; fi
done
