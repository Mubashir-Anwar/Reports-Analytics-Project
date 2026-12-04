"""deploy/kubernetes: the manifests parse, hang together, and keep the safety rules of deploy/docker-compose.yml.

No cluster is needed: the files are read as YAML. CI also renders them with `kubectl kustomize`.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "deploy" / "kubernetes"
WORKLOADS = ("Deployment", "StatefulSet")


def _kustomization() -> dict:
    return yaml.safe_load((FOLDER / "kustomization.yaml").read_text(encoding="utf-8"))


def _objects() -> list[dict]:
    found = []
    for name in _kustomization()["resources"]:
        found += [item for item in yaml.safe_load_all((FOLDER / name).read_text(encoding="utf-8")) if item]
    return found


def _by_kind(kind: str) -> list[dict]:
    return [item for item in _objects() if item["kind"] == kind]


def _workloads() -> list[dict]:
    return [item for item in _objects() if item["kind"] in WORKLOADS]


def _containers(workload: dict) -> list[dict]:
    spec = workload["spec"]["template"]["spec"]
    return spec.get("initContainers", []) + spec["containers"]


def test_every_listed_file_exists_and_every_yaml_is_listed():
    listed = set(_kustomization()["resources"])
    assert all((FOLDER / name).exists() for name in listed)
    assert {p.name for p in FOLDER.glob("*.yaml")} - {"kustomization.yaml"} == listed


def test_names_are_unique_per_kind():
    seen = [(item["kind"], item["metadata"]["name"]) for item in _objects()]
    assert len(seen) == len(set(seen))


@pytest.mark.parametrize("workload", _workloads(), ids=lambda w: w["metadata"]["name"])
def test_pods_meet_pod_security_restricted(workload):
    pod = workload["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    context = pod["securityContext"]
    assert context["runAsNonRoot"] is True and context["runAsUser"] != 0
    assert context["seccompProfile"]["type"] == "RuntimeDefault"
    for container in _containers(workload):
        own = container["securityContext"]
        assert own["allowPrivilegeEscalation"] is False
        assert own["capabilities"]["drop"] == ["ALL"]
        assert "memory" in container["resources"]["limits"], container["name"]
        assert container["resources"].get("requests"), container["name"]


@pytest.mark.parametrize("workload", _workloads(), ids=lambda w: w["metadata"]["name"])
def test_selectors_match_the_pod_labels(workload):
    wanted = workload["spec"]["selector"]["matchLabels"]
    labels = workload["spec"]["template"]["metadata"]["labels"]
    assert wanted.items() <= labels.items()


def test_services_reach_a_workload_on_a_named_port():
    for service in _by_kind("Service"):
        selector = service["spec"]["selector"]
        targets = [w for w in _workloads() if selector.items() <= w["spec"]["template"]["metadata"]["labels"].items()]
        assert targets, service["metadata"]["name"]
        ports = {p["name"] for c in targets[0]["spec"]["template"]["spec"]["containers"] for p in c.get("ports", [])}
        for port in service["spec"]["ports"]:
            assert port.get("targetPort", port["name"]) in ports | {port["port"]}


def test_claims_and_config_exist():
    claims = {item["metadata"]["name"] for item in _by_kind("PersistentVolumeClaim")}
    maps = {item["metadata"]["name"] for item in _by_kind("ConfigMap")}
    for workload in _workloads():
        pod = workload["spec"]["template"]["spec"]
        for volume in pod.get("volumes", []):
            if "persistentVolumeClaim" in volume:
                assert volume["persistentVolumeClaim"]["claimName"] in claims
        for container in _containers(workload):
            for source in container.get("envFrom", []):
                if "configMapRef" in source:
                    assert source["configMapRef"]["name"] in maps
    # shared by pods on several nodes
    assert all(item["spec"]["accessModes"] == ["ReadWriteMany"] for item in _by_kind("PersistentVolumeClaim"))


def test_secret_keys_are_the_ones_make_env_writes():
    spec = importlib.util.spec_from_file_location("make_env", ROOT / "deploy" / "make_env.py")
    make_env = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make_env)
    for workload in _workloads():
        for container in _containers(workload):
            for item in container.get("env", []):
                ref = item.get("valueFrom", {}).get("secretKeyRef")
                if ref:
                    assert ref["name"] == "analysis-secrets" and ref["key"] in make_env.NEEDED
                if "$(" in item.get("value", ""):
                    used = item["value"].split("$(")[1].split(")")[0]
                    assert used in make_env.NEEDED


def test_web_and_worker_match_compose():
    compose = yaml.safe_load((ROOT / "deploy" / "docker-compose.yml").read_text(encoding="utf-8"))
    config = _by_kind("ConfigMap")[0]["data"]
    for name in ("REPORTING_STORAGE", "REPORTING_PYTHON_RUNNER", "REPORTING_PYTHON_SPOOL", "REPORTING_PYTHON_REQUIRE_ISOLATION",
                 "REPORTING_SECURE_COOKIES", "REPORTING_EXPORT_DIR"):
        assert str(compose["x-app-env"][name]) == config[name], name
    roles = {}
    for workload in _workloads():
        env = {item["name"]: item.get("value") for c in workload["spec"]["template"]["spec"]["containers"] for item in c.get("env", [])}
        if "REPORTING_ROLE" in env:
            roles[env["REPORTING_ROLE"]] = env["REPORTING_SCHEDULER"]
    assert roles == {"web": "off", "worker": "on"}


def test_python_runner_is_cut_off():
    runner = next(w for w in _workloads() if w["metadata"]["name"] == "analysis-python-runner")
    pod = runner["spec"]["template"]["spec"]
    container = pod["containers"][0]
    assert pod["securityContext"]["runAsUser"] == 65534
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert "envFrom" not in container and not any("valueFrom" in item for item in container.get("env", []))
    assert [v["persistentVolumeClaim"]["claimName"] for v in pod["volumes"] if "persistentVolumeClaim" in v] == ["analysis-pyjobs"]
    policy = next(p for p in _by_kind("NetworkPolicy") if p["spec"]["podSelector"]["matchLabels"] == runner["spec"]["selector"]["matchLabels"])
    assert set(policy["spec"]["policyTypes"]) == {"Ingress", "Egress"}
    assert policy["spec"]["ingress"] == [] and policy["spec"]["egress"] == []


def test_web_has_probes_and_is_not_reset_by_apply():
    web = next(w for w in _workloads() if w["metadata"]["name"] == "analysis-web")
    container = web["spec"]["template"]["spec"]["containers"][0]
    assert {"startupProbe", "readinessProbe", "livenessProbe"} <= container.keys()
    assert "replicas" not in web["spec"]                # the autoscaler owns the count
    assert any(h["spec"]["scaleTargetRef"]["name"] == "analysis-web" for h in _by_kind("HorizontalPodAutoscaler"))


def test_secrets_file_is_never_committed():
    assert "deploy/kubernetes/secrets.env" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
