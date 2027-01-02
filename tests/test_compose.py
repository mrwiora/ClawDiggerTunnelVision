"""The containers of an installation: who has which keys, networks and sockets.

@relation(DEL-004, scope=file)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).parent.parent
SERVICES: dict[str, Any] = yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))["services"]
ENGINES = [name for name in SERVICES if name.startswith("engine-")]


def test_only_the_broker_has_keys() -> None:
    """@relation(REV-019, scope=function)"""
    secrets = {name: [mount["source"] for mount in one["volumes"] if isinstance(mount, dict)] for name, one in SERVICES.items()}
    assert {name: found for name, found in secrets.items() if found} == {
        "broker": ["./secrets/github-app.pem", "./secrets/anthropic-api-key"], "webhook": ["./secrets/webhook-secret"]}
    assert not any("./secrets" in mount for one in SERVICES.values() for mount in one["volumes"] if isinstance(mount, str))
    assert "broker:/run/broker:ro" in SERVICES["service"]["volumes"]


@pytest.mark.parametrize("name", ENGINES)
def test_engines_have_nothing(name: str) -> None:
    """@relation(REV-108, REV-903, scope=function)"""
    engine = SERVICES[name]
    assert engine["network_mode"] == "none"
    assert not {"environment", "env_file", "ports", "networks"} & set(engine)
    assert engine["volumes"] == [f"{name}:/run/clawdigger", "lists:/lists:ro"]
    assert engine["entrypoint"][:2] == ["clawdigger-sandbox", "-stream"]
    assert f"{name}:/run/engines/{name.removeprefix('engine-')}:ro" in SERVICES["service"]["volumes"]


def test_as_many_engines_as_the_settings_allow() -> None:
    """@relation(REV-905, scope=function)"""
    assert ENGINES == [f"engine-{number}" for number in range(1, 5)]
    assert set(ENGINES) < set(SERVICES["service"]["depends_on"])


def test_only_the_service_has_the_data() -> None:
    """Everybody else asks it, over a socket of their own. @relation(REV-904, scope=function)"""
    users: dict[str, set[str]] = {}
    for name, one in SERVICES.items():
        for mount in one["volumes"]:
            if isinstance(mount, str) and not mount.startswith("."):
                users.setdefault(mount.partition(":")[0], set()).add(name)
    assert users["data"] == users["mirrors"] == users["control"] == {"service"}
    assert {side: users[f"desk-{side}"] - {"service"} for side in ("web", "api", "broker")} == {
        "web": {"web"}, "api": {"api"}, "broker": {"broker"}}
    assert users["wake"] == {"service", "webhook"}


def test_every_container_is_locked_up() -> None:
    for one in SERVICES.values():
        assert (one["read_only"], one["cap_drop"], one["security_opt"]) == (True, ["ALL"], ["no-new-privileges:true"])
    networks = [network for one in SERVICES.values() for network in one.get("networks", [])]
    assert len(networks) == len(set(networks))  # no two containers reach each other over one
    assert {name for name, one in SERVICES.items() if "ports" in one} == {"web", "api", "webhook"}
    assert all(one["ports"][0].startswith("${CLAWDIGGER_") and ":-127.0.0.1}" in one["ports"][0]
               for one in SERVICES.values() if "ports" in one)


def test_release_publishes_all_images() -> None:
    """@relation(DEL-004, scope=function)"""
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8"))["jobs"]
    prefix = "ghcr.io/the78mole/clawdiggertunnelvision-"
    assert {one["image"].partition(":")[0].removeprefix(prefix) for one in SERVICES.values()} == set(
        jobs["push-image"]["strategy"]["matrix"]["part"])
    assert jobs["publish-image"]["strategy"]["matrix"]["part"] == jobs["push-image"]["strategy"]["matrix"]["part"]
    assert {"test", "go", "image"} <= set(jobs["release"]["needs"])


def test_checkout_builds_every_image() -> None:
    builds = yaml.safe_load((ROOT / "deploy" / "compose.build.yml").read_text(encoding="utf-8"))["services"]
    assert set(builds) == {*SERVICES, "setup"}
    assert all(one["pull_policy"] == "never" for one in builds.values())
    without = {name for name, one in builds.items() if "build" not in one}
    assert without == set(ENGINES) - {"engine-1"}
