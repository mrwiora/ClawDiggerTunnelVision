#!/bin/bash
# Installs ClawDigger from this checkout: builds the images, asks for the keys and starts it.
#
#   deploy/install.sh          install, or build again and restart after a change
#   deploy/install.sh keys     enter other keys
#   deploy/install.sh check    check the keys and the repositories, costs nothing
#
# The keys only go into deploy/secrets, which git ignores and only the user of the containers can read.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
image=ghcr.io/the78mole/clawdiggertunnelvision:local

fail() { echo "error: $*" >&2; exit 1; }

ask() {  # ask VARIABLE QUESTION PATTERN
    local answer
    while true; do
        read -rp "$2 " answer || fail "no answer"
        if [[ $answer =~ ^($3)$ ]]; then printf -v "$1" %s "$answer"; return; fi
        echo "  This does not fit."
    done
}

ask_hidden() {
    local answer
    read -rsp "$2 " answer || fail "no answer"
    echo
    printf -v "$1" %s "$answer"
}

keep() {  # keep NAME: writes the input to a file that only the containers can read, without sudo
    docker run --rm --interactive --user 0 --network none --volume "$PWD/secrets:/secrets" --entrypoint sh "$image" -c \
        'umask 077 && cat > "/secrets/$1" && chown 10001:10001 /secrets "/secrets/$1" && chmod 500 /secrets && chmod 400 "/secrets/$1"' \
        sh "$1"
}

has_keys() {
    docker run --rm --user 0 --network none --volume "$PWD/secrets:/secrets:ro" --entrypoint sh "$image" -c \
        'test -s /secrets/github-app.pem && test -s /secrets/anthropic-api-key'
}

ask_keys() {
    local key pem
    ask pem "Path of the private key of the GitHub App (.pem):" ".+"
    pem=${pem/#\~/$HOME}
    grep -q "PRIVATE KEY" "$pem" || fail "$pem is no private key"
    ask_hidden key "API key for Claude (is not shown):"
    [ -n "$key" ] || fail "the API key is empty"
    keep github-app.pem < "$pem"
    printf '%s\n' "$key" | keep anthropic-api-key
    echo "The keys are in deploy/secrets. You can delete $pem."
}

ask_settings() {
    local id repositories list publish password hash
    cat <<'TEXT'

ClawDigger needs a GitHub App of your own. This address fills in the form:

  https://github.com/settings/apps/new?url=https://github.com/the78mole/ClawDiggerTunnelVision&public=false&webhook_active=false&contents=read&pull_requests=write&issues=write&checks=write

Choose a free name and create it. Then generate a private key at the bottom of its page, and install the app in
the repositories that it may review.

TEXT
    ask id "App ID (a number, at the top of the page of the app):" "[1-9][0-9]{0,11}"
    ask repositories "Repositories, as owner/name with spaces between them:" \
        "[A-Za-z0-9-]+/[A-Za-z0-9._-]+( +[A-Za-z0-9-]+/[A-Za-z0-9._-]+)*"
    ask publish "Write reviews into the pull requests? Otherwise they only stand on the web page. (y/n)" "[yn]"
    while true; do
        ask_hidden password "Password for the web page, at least 12 characters (is not shown):"
        # In a pipe, so that no other user of this computer sees it.
        hash=$(printf '%s\n%s\n' "$password" "$password" \
            | docker run --rm --interactive --network none "$image" password 2>/dev/null) && break
        echo "  This does not fit."
    done
    # shellcheck disable=SC2001
    list="[$(sed 's/  */, /g' <<< "$repositories")]"
    {
        echo "# All settings: clawdigger.example.yml"
        echo "github: {app_id: $id, private_key_file: /run/secrets/github-app.pem}"
        echo "anthropic: {api_key_file: /run/secrets/anthropic-api-key}"
        echo "repositories: $list"
        [ "$publish" = n ] || echo "publish: $list"
        echo "# Dollars. Also set a limit for the key in the Claude Console."
        echo "limits: {five_hours: 6, week: 23, month: 100}"
        echo "web: {sign_in: {password: {name: admin, hash: '$hash'}}}"
        echo "checkers: /run/clawdigger/checkers.sock"
    } > clawdigger.yml
    chmod 644 clawdigger.yml  # the containers read it as another user
}

check() {
    docker compose exec -T service python - <<'PYTHON'
import sys
from pathlib import Path

import anthropic

from clawdigger.broker import Broker
from clawdigger.platform import PlatformError
from clawdigger.settings import installation

settings = installation(Path("/etc/clawdigger/clawdigger.yml").read_text())
broker, failed = Broker(settings.broker), False


def show(what, ask):
    global failed
    try:
        print(f"ok:     {what}{ask() or ''}")
    except (PlatformError, anthropic.AnthropicError) as error:
        failed = True
        print(f"FAILED: {what}: {error}")


def claude():
    try:
        broker.claude().with_options(max_retries=1).messages.batches.retrieve("msgbatch_check")
    except (anthropic.NotFoundError, anthropic.BadRequestError):
        pass  # the key was accepted, and there is no such batch


show("GitHub App ", broker.own_name)
for repository in settings.repositories:
    show(f"access to {repository}", lambda name=repository: broker.token(name, "read") and "")
for repository in settings.publish:
    show(f"writing into {repository}", lambda name=repository: broker.token(name, "comment") and "")
show("API key for Claude", claude)
sys.exit(failed)
PYTHON
}

start() {
    # Always new containers, because Compose does not notice other keys or settings. Reviews go on where they stopped.
    docker compose up --detach --remove-orphans --force-recreate
    for _ in $(seq 30); do
        docker compose exec -T service test -S /run/broker/broker.sock 2>/dev/null && break
        sleep 1
    done
    echo
    if ! check; then
        echo "Something does not work yet, see above. Other keys: deploy/install.sh keys. Settings: deploy/clawdigger.yml"
        exit 1
    fi
    echo
    echo "ClawDigger runs. Web page: http://$(docker compose port web 8080), name: admin"
    echo "Log: cd deploy && docker compose logs -f service"
}

docker compose version >/dev/null || fail "Docker with Compose is needed"
if [ ! -e .env ]; then
    {
        echo "COMPOSE_FILE=compose.yml:compose.build.yml"
        echo "COMPOSE_PROFILES=web"
        echo "CLAWDIGGER_VERSION=local"
        echo "CLAWDIGGER_WEB_PORT=${CLAWDIGGER_WEB_PORT:-8080}"
    } > .env
elif ! grep -q "^CLAWDIGGER_VERSION=local$" .env; then
    fail "deploy/.env belongs to another installation"
fi

case ${1:-install} in
    install)
        # Both folders have to exist, or Docker creates them for root.
        mkdir -p secrets web-secrets
        docker compose build service broker webhook
        [ -e clawdigger.yml ] || ask_settings
        has_keys || ask_keys
        start ;;
    keys)
        ask_keys
        start ;;
    check) check ;;
    *) fail "unknown: $1" ;;
esac
