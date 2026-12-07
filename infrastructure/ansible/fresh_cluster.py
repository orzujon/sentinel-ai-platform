#!/usr/bin/env python3
"""Explicit fresh-cluster stages. No implicit retries, cleanup or old inventory reuse."""
from __future__ import annotations

import argparse
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import urllib.request
import uuid

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'config'))
from cluster import (ConfigError, ansible_vars, load_profile, profile_sha256,
                     render_inventory, require_provisioning)
PLAYBOOKS = Path(__file__).resolve().parent / "playbooks"
STAGES = {
    "readiness": "00-readiness.yml",
    "baseline": "20-containerd-baseline.yml",
    "repository": "60-kubernetes-repository.yml",
    "packages": "80-kubernetes-package-install.yml",
    "init": "90-kubeadm-control-plane.yml",
    "cni": "120-reconcile-flannel.yml",
    "join": "130-reconcile-worker.yml",
    "verify": "140-cluster-validate.yml",
    "network-test": "150-active-network.yml",
    "reboot-test": "170-fresh-reboot-persistence.yml",
}
READ_ONLY = {"readiness", "verify"}


class Blocked(ConfigError):
    pass


def validate_binding(profile: dict, revision: str, name: str, manifest: dict, trusted_line: str) -> dict:
    profile = require_provisioning(profile)
    nodes = {node['name']: node for node in profile['spec']['nodes']}
    if name not in nodes:
        raise Blocked("Unknown fresh node")
    node = nodes[name]
    expected = {"schema": 3, "purpose": "sentinel-fresh-cluster-v1", "node": name,
                "privateIP": node['ip'], "managementMAC": node['managementMAC'].upper(),
                "privateMAC": node['privateMAC'].upper(), "kubernetesInstall": False,
                "sourceImageSHA256": profile['spec']['provisioning']['image']['sha256']}
    if any(type(manifest.get(k)) is not type(v) or manifest[k] != v for k, v in expected.items()):
        raise Blocked("Fresh manifest scope mismatch")
    if not re.fullmatch(r"[a-f0-9]{64}", manifest.get("nonce", "")):
        raise Blocked("Invalid provisioning nonce")
    provenance = {'configRevision', 'profileSHA256'}
    if provenance.intersection(manifest) and (
            not provenance.issubset(manifest)
            or not isinstance(manifest['configRevision'], str)
            or not re.fullmatch(r'[a-f0-9]{40}', manifest['configRevision'])
            or not isinstance(manifest['profileSHA256'], str)
            or not re.fullmatch(r'[a-f0-9]{64}', manifest['profileSHA256'])):
        raise Blocked('Provisioning manifest has malformed creation provenance')
    # Creation provenance is historical; a later config commit can change unrelated
    # settings. Exact VM fields above and UUID/nonce/host-key bindings stay required.
    if uuid.UUID(manifest["vmId"]).int == 0:
        raise Blocked("Empty VM identity")
    fields = trusted_line.strip().split()
    if len(fields) != 3 or fields[:2] != [node['ip'], "ssh-ed25519"] or len(trusted_line.splitlines()) != 1:
        raise Blocked("Only one exact pinned ED25519 host record is allowed")
    wire = base64.b64decode(fields[2], validate=True)
    if len(wire) != 51 or not wire.startswith(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"):
        raise Blocked("Invalid pinned host key")
    return {**manifest, "trustedLine": " ".join(fields) + "\n"}


def validate_pair(profile: dict, bindings: list[dict]) -> None:
    profile = require_provisioning(profile)
    if len(bindings) != 2 or {b["node"] for b in bindings} != {n['name'] for n in profile['spec']['nodes']}:
        raise Blocked("Exactly the fresh pair is required")
    for field in ("vmId", "nonce", "trustedLine"):
        values = [b[field].lower() if field == "vmId" else b[field] for b in bindings]
        if len(set(values)) != 2:
            raise Blocked("Duplicate pair identity: " + field)
    if len({b["trustedLine"].split()[2] for b in bindings}) != 2:
        raise Blocked("Guests share an SSH host key")
    if len({b["sourceImageSHA256"] for b in bindings}) != 1:
        raise Blocked("Pair was built from different source images")


def build_inventory(profile: dict, bindings: list[dict], trust: Path) -> dict:
    validate_pair(profile, bindings)
    selected = require_provisioning(profile)
    selected['spec']['ssh']['knownHostsPath'] = str(trust)
    inventory = render_inventory(selected)
    by_name = {item['node']: item for item in bindings}
    groups = inventory['all']['children']['sentinel_sandbox']['children']
    for group in groups.values():
        for name, host in group['hosts'].items():
            host['ansible_ssh_common_args'] += ' ' + shlex.join([
                '-o', 'HostKeyAlgorithms=ssh-ed25519', '-o', 'VerifyHostKeyDNS=no', '-o', 'ControlMaster=no'])
            host['ansible_python_interpreter'] = '/usr/bin/python3'
            host['sentinel_expected_nonce'] = by_name[name]['nonce']
    return inventory


def render_playbook(stage: str, source: str) -> str:
    """Retained compatibility hook: environment values are now Ansible variables."""
    if stage not in STAGES:
        raise Blocked('Unknown cluster stage')
    return source


def retrieve_verified_release(version: str, digest: str, destination: Path) -> None:
    url = f'https://github.com/flannel-io/flannel/releases/download/{version}/kube-flannel.yml'
    request = urllib.request.Request(url, headers={'User-Agent': 'Sentinel-HyperV/1.0'})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            payload = response.read(250_001)
    except Exception:
        raise Blocked('Cannot fetch the pinned Flannel release over HTTPS') from None
    if not 1_000 < len(payload) <= 250_000 or hashlib.sha256(payload).hexdigest() != digest:
        raise Blocked('Flannel artifact size or digest differs from the private profile')
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(payload)


def render_flannel(profile: dict, payload: bytes, upstream_sha: str) -> bytes:
    spec = require_provisioning(profile)['spec']
    version = spec['kubernetes']['flannelVersion']
    if not re.fullmatch(r"[a-f0-9]{64}", upstream_sha) or hashlib.sha256(payload).hexdigest() != upstream_sha:
        raise Blocked("Upstream Flannel digest mismatch")
    text = payload.decode("utf-8")
    docs = list(yaml.safe_load_all(text))
    maps = [d for d in docs if isinstance(d, dict) and d.get("kind") == "ConfigMap"
            and d.get("metadata", {}).get("name") == "kube-flannel-cfg"]
    if len(maps) != 1 or json.loads(maps[0]["data"]["net-conf.json"]).get("Network") != "10.244.0.0/16":
        raise Blocked("Unexpected upstream Flannel network configuration")
    if text.count("10.244.0.0/16") != 1 or f"ghcr.io/flannel-io/flannel:{version}" not in text:
        raise Blocked("Unexpected Flannel release layout or version")
    network = json.loads(maps[0]["data"]["net-conf.json"])
    network["Network"] = spec['network']['podCIDR']
    maps[0]["data"]["net-conf.json"] = json.dumps(network, indent=2) + "\n"
    daemons = [d for d in docs if isinstance(d, dict) and d.get("kind") == "DaemonSet"
               and d.get("metadata", {}).get("name") == "kube-flannel-ds"]
    if len(daemons) != 1:
        raise Blocked("Expected exactly one Flannel DaemonSet")
    containers = [c for c in daemons[0]["spec"]["template"]["spec"]["containers"] if c.get("name") == "kube-flannel"]
    if len(containers) != 1 or containers[0].get("image") != f"ghcr.io/flannel-io/flannel:{version}":
        raise Blocked("Unexpected Flannel container")
    args = containers[0].get("args", [])
    if not isinstance(args, list) or "--kube-subnet-mgr" not in args or any(a.startswith("--iface") for a in args):
        raise Blocked("Unexpected Flannel interface arguments")
    # Bind VXLAN to the profile's private NIC, not management DHCP.
    containers[0]["args"] = [*args, '--iface=' + spec['network']['privateInterface']]
    return yaml.safe_dump_all(docs, sort_keys=False).encode("utf-8")


def require_approval(stage: str, approval: str | None) -> None:
    expected = "FRESH_" + stage.upper().replace("-", "_")
    if stage not in STAGES or (stage not in READ_ONLY and approval != expected):
        raise Blocked("Explicit per-stage approval required")
    if stage in READ_ONLY and approval:
        raise Blocked("Read-only stage does not accept approval")


def load_bindings(profile: dict, revision: str) -> list[dict]:
    profile = require_provisioning(profile)
    root = Path(profile['spec']['provisioning']['controllerVmRoot'])
    if any(parent.is_symlink() for parent in (root, *root.parents)):
        raise Blocked('Symlinked VM identity state ancestry')
    bindings = []
    for node in profile['spec']['nodes']:
        name = node['name']
        folder = root / name
        for path in (folder, folder / "provisioning.json", folder / "trusted_known_hosts"):
            if path.is_symlink() or not path.exists():
                raise Blocked("Missing or symlinked identity/trust state")
        manifest = folder / "provisioning.json"
        trust = folder / "trusted_known_hosts"
        if manifest.stat().st_size > 4096 or trust.stat().st_size > 1024:
            raise Blocked("Oversized identity/trust record")
        bindings.append(validate_binding(profile, revision, name, json.loads(manifest.read_text(encoding="utf-8-sig")),
                                         trust.read_text(encoding="ascii")))
    validate_pair(profile, bindings)
    return bindings


def stage_variables(profile: dict, stage: str, run: Path) -> dict:
    profile = require_provisioning(profile)
    spec = profile['spec']
    names = {node['role']: node['name'] for node in spec['nodes']}
    return {**ansible_vars(profile),
        'sentinel_expected_cp': names['control-plane'],
        'sentinel_expected_worker': names['worker'],
        'sentinel_expected_containerd': spec['kubernetes']['containerdVersion'],
        'sentinel_fresh_stage': stage,
        'sentinel_apply_approved': stage == 'baseline',
        'sentinel_repo_bootstrap_approved': stage == 'repository',
        'sentinel_report_root': str(run),
        'sentinel_k8s_install_approved': stage == 'packages',
        'sentinel_kubeadm_mode': 'apply',
        'sentinel_cp_init_approved': stage == 'init',
        'sentinel_reconcile_mode': 'apply' if stage in {'cni', 'join', 'network-test'} else 'plan',
        'sentinel_reconcile_approved': stage in {'cni', 'join', 'network-test'},
        'sentinel_network_test_enabled': stage == 'network-test',
        'sentinel_netcheck_namespace': 'sentinel-netcheck-' + secrets.token_hex(6),
        'sentinel_netcheck_image': spec['provisioning']['networkTestImage'],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=STAGES, required=True)
    parser.add_argument("--approval")
    parser.add_argument('--config-repo', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--environment', choices=['hyperv'], default='hyperv')
    args = parser.parse_args()
    require_approval(args.stage, args.approval)
    profile = require_provisioning(load_profile(args.config_repo, args.revision, args.environment))
    spec = profile['spec']
    if os.name != "posix" or not str(Path.home()).startswith("/home/"):
        raise Blocked("Run through the Windows controller in the existing WSL Ubuntu environment")
    key = Path(spec['ssh']['privateKeyPath'])
    if not key.is_file() or any(parent.is_symlink() for parent in (key, *key.parents)):
        raise Blocked("Existing WSL login key missing")
    bindings = load_bindings(profile, args.revision)
    state = Path(spec['provisioning']['controllerStateRoot'])
    # Reject symlinked state ancestry before mkdir/write.
    for parent in (state, *state.parents):
        if parent.is_symlink():
            raise Blocked("Symlinked controller state ancestry")
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.stat().st_mode & 0o077:
        raise Blocked("Fresh controller state permissions too open")
    run = Path(tempfile.mkdtemp(prefix=args.stage + "-", dir=state))
    os.chmod(run, 0o700)
    old_mask = os.umask(0o077)
    try:
        trust = run / "known_hosts"
        trust.write_text("".join(b["trustedLine"] for b in bindings), encoding="ascii")
        inventory = run / "inventory.json"
        inventory.write_text(json.dumps(build_inventory(profile, bindings, trust)), encoding="utf-8")
        variables = stage_variables(profile, args.stage, run)
        hashes = {}
        if args.stage == "cni":
            upstream = run / "flannel-upstream.yml"
            upstream_sha = spec['provisioning']['flannelUpstreamSHA256']
            retrieve_verified_release(spec['kubernetes']['flannelVersion'], upstream_sha, upstream)
            rendered = render_flannel(profile, upstream.read_bytes(), upstream_sha)
            artifact = run / "flannel-fresh.yml"
            artifact.write_bytes(rendered)
            digest = hashlib.sha256(rendered).hexdigest()
            if digest != spec['kubernetes']['flannelSHA256']:
                raise Blocked('Rendered Flannel artifact differs from the pinned cluster profile')
            hashes = {"upstreamSHA256": upstream_sha, "renderedSHA256": digest}
            variables.update(sentinel_flannel_version=spec['kubernetes']['flannelVersion'],
                             sentinel_flannel_sha256=digest, sentinel_flannel_artifact=str(artifact))
        source = (PLAYBOOKS / STAGES[args.stage]).read_text(encoding="utf-8")
        rendered_playbook = run / "stage.yml"
        rendered_playbook.write_text(render_playbook(args.stage, source), encoding="utf-8")
        variables_path = run / "vars.json"
        variables_path.write_text(json.dumps(variables), encoding="utf-8")
        env = dict(os.environ, ANSIBLE_HOST_KEY_CHECKING="True", ANSIBLE_CONFIG=str(run / "ansible.cfg"))
        (run / "ansible.cfg").write_text("[defaults]\nhost_key_checking=True\nretry_files_enabled=False\n[ssh_connection]\nssh_args=-C -o ControlMaster=no\n", encoding="ascii")
        results = []
        audit = {"profile": "sentinel-fresh-cluster-v1", "stage": args.stage,
                 "configRevision": args.revision.lower(), "profileSHA256": profile_sha256(profile),
                 "vmIds": [b["vmId"] for b in bindings], "imageSHA256": bindings[0]["sourceImageSHA256"],
                 "sourcePlaybookSHA256": hashlib.sha256(source.encode()).hexdigest(), **hashes,
                 "status": "failed", "steps": results}
        try:
            for playbook in (PLAYBOOKS / "05-fresh-identity.yml", PLAYBOOKS / "00-readiness.yml", rendered_playbook):
                # Revalidate local binding files before each stage; never use a completion flag to skip identity.
                if load_bindings(profile, args.revision) != bindings:
                    raise Blocked("Binding changed during stage")
                completed = subprocess.run(["ansible-playbook", "-i", str(inventory),
                    "-e", "@" + str(variables_path), str(playbook)], env=env, check=False)
                results.append({"playbook": playbook.name, "exitCode": completed.returncode})
                if completed.returncode:
                    raise Blocked("Stage failed; inspect private audit, no automatic retry or cleanup")
            audit["status"] = "passed"
        finally:
            (run / "audit.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
            print("FRESH_AUDIT: " + str(run / "audit.json"), flush=True)
        print("FRESH_STAGE_PASS: " + args.stage, flush=True)
    finally:
        os.umask(old_mask)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, yaml.YAMLError) as exc:
        raise SystemExit("BLOCKED: " + str(exc))
