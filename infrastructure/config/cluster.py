#!/usr/bin/env python3
"""Validate and render private two-cluster configuration; never deploy resources."""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shlex
import subprocess
from urllib.parse import urlparse

import yaml

from source import ConfigError, HEX_SHA, parse_yaml, read_pinned_config, require_keys

API_VERSION = "infra.sentinel.dev/v1beta1"
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
NAME = re.compile(r"[a-z][a-z0-9-]{0,62}")
VERSION = re.compile(r"v?\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.]+)?")
PACKAGE = re.compile(r"[0-9][A-Za-z0-9.+:~-]{0,79}")
TF_REQUIRED = {"kubeconfig_path", "kube_context", "release_name", "namespace", "chart_version", "datadog_values"}
TF_OPTIONAL = {"gpu_node_name", "runtime_class_name", "model_cache_path", "enable_advanced_vllm"}


def _text(value, label, pattern=None):
    if (not isinstance(value, str) or not value or len(value) > 4096
            or any(ord(c) < 32 for c in value)
            or any(marker in value for marker in ("{{", "}}", "{%", "%}"))
            or (pattern is not None and not re.fullmatch(pattern, value))):
        raise ConfigError(f"Invalid {label}")
    return value


def _path(value, label, *, posix=False):
    value = _text(value, label)
    wp, pp = PureWindowsPath(value), PurePosixPath(value)
    if (posix and not pp.is_absolute()) or (not posix and not (wp.is_absolute() or pp.is_absolute())):
        raise ConfigError(f"{label} must be an absolute path")
    if ".." in wp.parts or ".." in pp.parts or value.startswith(("//", "\\\\")):
        raise ConfigError(f"Invalid {label} path traversal or network path")
    if posix and "\\" in value:
        raise ConfigError(f"{label} must be a Linux controller path")
    return value


def _int(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ConfigError(f"Invalid {label}")


def profile_sha256(profile):
    return hashlib.sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _windows_path(value, label):
    value = _path(value, label)
    if not re.match(r"^[A-Za-z]:[\\/]", value) or not PureWindowsPath(value).is_absolute():
        raise ConfigError(f"{label} must be a local Windows drive path")
    return PureWindowsPath(value)


def _validate_provisioning(spec, environment):
    if environment != 'hyperv':
        raise ConfigError('VM provisioning is currently supported only for Hyper-V')
    p = require_keys(spec['provisioning'], ('image', 'windowsPrivateKeyPath', 'windowsPublicKeyPath',
                     'hostAddress', 'dnsServers', 'controllerStateRoot', 'controllerVmRoot', 'networkTestImage',
                     'hostMemoryReserveGB', 'hostDiskReserveGB', 'flannelUpstreamSHA256'), label='provisioning')
    image = require_keys(p['image'], ('path', 'sha256', 'buildId', 'sourceUrl'), label='provisioning image')
    path = _windows_path(image['path'], 'source image')
    cache = _windows_path(spec['host']['imageCache'], 'image cache')
    if not path.is_relative_to(cache) or path == cache or path.suffix.lower() != '.img':
        raise ConfigError('Source image must be an .img file inside the configured image cache')
    _text(image['sha256'], 'source image digest', r'[a-f0-9]{64}')
    _text(p['flannelUpstreamSHA256'], 'upstream Flannel digest', r'[a-f0-9]{64}')
    _text(image['buildId'], 'source image build', r'20[0-9]{6}')
    source = urlparse(_text(image['sourceUrl'], 'source image URL'))
    if (source.scheme != 'https' or source.netloc != 'cloud-images.ubuntu.com' or source.query or source.fragment
            or f"/release-{image['buildId']}/" not in source.path or not source.path.endswith('.img')):
        raise ConfigError('Source image requires a dated Canonical HTTPS URL matching its build')
    private = _windows_path(p['windowsPrivateKeyPath'], 'Windows SSH private key reference')
    public = _windows_path(p['windowsPublicKeyPath'], 'Windows SSH public key reference')
    if private == public:
        raise ConfigError('Windows private and public SSH key references must differ')
    vm_root = _windows_path(spec['host']['vmRoot'], 'VM root')
    controller_vm_root = _path(p['controllerVmRoot'], 'controller VM root', posix=True)
    expected_mount = PurePosixPath('/mnt', vm_root.drive[0].lower(), *vm_root.parts[1:])
    if PurePosixPath(controller_vm_root) != expected_mount:
        raise ConfigError('Controller VM root must explicitly match the WSL mount of the Windows VM root')
    state_root = PurePosixPath(_path(p['controllerStateRoot'], 'controller state root', posix=True))
    if len(state_root.parts) < 4 or state_root.parts[1] != 'home':
        raise ConfigError('Controller state must be a private Linux directory below /home/<user>/')
    if state_root.is_relative_to(PurePosixPath(controller_vm_root)):
        raise ConfigError('Controller run state must be separate from VM identity state')
    network = ipaddress.IPv4Network(spec['network']['nodeCIDR'])
    try:
        host = ipaddress.IPv4Address(p['hostAddress'])
        dns = [ipaddress.IPv4Address(item) for item in p['dnsServers']] if isinstance(p['dnsServers'], list) else []
    except (ValueError, TypeError):
        raise ConfigError('Invalid provisioning host or DNS address') from None
    if (host not in network or host in {network.network_address, network.broadcast_address}
            or str(host) in {node['ip'] for node in spec['nodes']}):
        raise ConfigError('Host address must be a distinct usable address in the node network')
    if not 1 <= len(dns) <= 4 or len(set(dns)) != len(dns) or any(a.is_unspecified or a.is_multicast or a.is_loopback for a in dns):
        raise ConfigError('Provisioning requires one to four distinct unicast DNS addresses')
    _int(p['hostMemoryReserveGB'], 1, 1024, 'host RAM reserve')
    _int(p['hostDiskReserveGB'], 1, 16384, 'host disk reserve')
    _text(p['networkTestImage'], 'network diagnostic image', r'[A-Za-z0-9][A-Za-z0-9._:/@-]{0,250}')
    if ':' not in p['networkTestImage'].rsplit('/', 1)[-1] or p['networkTestImage'].endswith(':latest'):
        raise ConfigError('Network diagnostic image must have an explicit non-latest version or digest')


def require_provisioning(profile):
    profile = validate_profile(profile)
    spec = profile['spec']
    if profile['metadata']['name'] != 'hyperv' or 'provisioning' not in spec:
        raise ConfigError('Hyper-V provisioning requires an explicit private provisioning section')
    if len(spec['nodes']) != 2 or any(node['guestManagement'] != 'ansible' for node in spec['nodes']):
        raise ConfigError('Fresh provisioning requires exactly one control plane and one Ansible worker')
    if spec['ssh'].get('authentication', 'file') != 'file' or not spec['ssh']['requirePasswordlessSudo']:
        raise ConfigError('Fresh provisioning requires an existing file SSH identity and passwordless sudo')
    return profile


def _nonsecret_tree(value, label="Terraform values", depth=0):
    """Reject credential fields and template expressions, never echo field values."""
    if depth > 20:
        raise ConfigError(f"{label} nesting is too deep")
    if isinstance(value, dict):
        for key, child in value.items():
            _text(key, label + " key")
            canonical = re.sub(r"[^a-z]", "", key.lower())
            if canonical in {"apikey", "appkey", "password", "token", "accesstoken", "secretkey", "privatekey", "clientsecret", "bearertoken"}:
                raise ConfigError(f"{label} cannot contain inline credentials")
            _nonsecret_tree(child, label, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _nonsecret_tree(child, label, depth + 1)
    elif isinstance(value, str):
        if value:
            _text(value, label)
        if "PRIVATE KEY-----" in value:
            raise ConfigError(f"{label} cannot contain private keys")
    elif value is not None and type(value) not in {bool, int, float}:
        raise ConfigError(f"Unsupported {label} data")


def validate_profile(document: dict) -> dict:
    """Return an isolated, validated profile. Validation grants no apply authority."""
    require_keys(document, ("apiVersion", "kind", "metadata", "spec"), label="profile")
    if document["apiVersion"] != API_VERSION or document["kind"] != "SentinelCluster":
        raise ConfigError("Unsupported cluster profile version/kind")
    require_keys(document["metadata"], ("name",), label="metadata")
    environment = document["metadata"]["name"]
    if environment not in {"hyperv", "dell"}:
        raise ConfigError("Select exactly hyperv or dell")
    spec = require_keys(document["spec"], ("provider", "nodes", "network", "ssh", "kubernetes", "host", "terraform"), ("vmware", "provisioning"), "spec")
    if spec["provider"] != {"hyperv": "hyperv", "dell": "vmware"}[environment]:
        raise ConfigError("Provider differs from selected cluster")
    net = require_keys(spec["network"], ("nodeCIDR", "podCIDR", "serviceCIDR", "privateInterface"), label="network")
    networks = []
    for key in ("nodeCIDR", "podCIDR", "serviceCIDR"):
        try:
            network = ipaddress.ip_network(net[key], strict=True)
        except (ValueError, TypeError):
            raise ConfigError(f"Invalid {key}") from None
        if network.version != 4 or network.is_multicast or network.is_loopback or network.prefixlen > 30:
            raise ConfigError(f"Unsupported {key}")
        if any(network.overlaps(existing) for existing in networks):
            raise ConfigError("Node, pod and service networks must not overlap")
        networks.append(network)
    _text(net["privateInterface"], "private interface", r"[a-zA-Z][a-zA-Z0-9_.-]{0,14}")
    if not isinstance(spec["nodes"], list) or not 2 <= len(spec["nodes"]) <= 64:
        raise ConfigError("A cluster requires one control plane and at least one worker")
    names, addresses, macs = set(), set(), set()
    controls = 0
    for node in spec["nodes"]:
        require_keys(node, ("name", "role", "ip", "guestManagement"), ("managementMAC", "privateMAC", "sudoEntry"), "node")
        if node['guestManagement'] not in {'ansible', 'external'}:
            raise ConfigError('Guest management must be ansible or external')
        if node['role'] == 'control-plane' and node['guestManagement'] != 'ansible':
            raise ConfigError('Control plane must be managed through Ansible')
        if 'sudoEntry' in node:
            _text(node['sudoEntry'], 'sudo credential reference')
        name = _text(node["name"], "node name", NAME)
        if name in names or node["role"] not in {"control-plane", "worker"}:
            raise ConfigError("Duplicate node name or unsupported role")
        controls += node["role"] == "control-plane"
        try:
            address = ipaddress.ip_address(node["ip"])
        except (ValueError, TypeError):
            raise ConfigError("Invalid node address") from None
        if address not in networks[0] or address in {networks[0].network_address, networks[0].broadcast_address} or address in addresses:
            raise ConfigError("Node addresses must be unique usable addresses in nodeCIDR")
        names.add(name)
        addresses.add(address)
        for key in ("managementMAC", "privateMAC"):
            if key in node:
                mac = _text(node[key], key, r"[0-9A-Fa-f]{12}").upper()
                if mac in macs or int(mac[:2], 16) & 1 or mac == "000000000000":
                    raise ConfigError("Duplicate or invalid node MAC")
                macs.add(mac)
    if controls != 1:
        raise ConfigError("Exactly one control plane is currently supported")
    ssh = require_keys(spec["ssh"], ("user", "knownHostsPath", "requireCloudInit", "requirePasswordlessSudo"),
                       ("becomeExe", "authentication", "privateKeyPath", "publicKeyPath", "agentSocket",
                        "credentialPlaybookPath", "credentialPlaybookSHA256"), label="ssh")
    credential_fields = {"credentialPlaybookPath", "credentialPlaybookSHA256"}
    if credential_fields.intersection(ssh):
        if not credential_fields.issubset(ssh):
            raise ConfigError("Credential preparation requires both a playbook path and its SHA256")
        _path(ssh["credentialPlaybookPath"], "credential playbook reference", posix=True)
        _text(ssh["credentialPlaybookSHA256"], "credential playbook SHA256", r"[a-f0-9]{64}")
    authentication = ssh.get("authentication", "file")
    if authentication not in ("file", "agent"):
        raise ConfigError("SSH authentication must be file or agent")
    if authentication == "agent":
        if "privateKeyPath" in ssh or not {"publicKeyPath", "agentSocket"}.issubset(ssh):
            raise ConfigError("Agent authentication requires publicKeyPath and agentSocket, without privateKeyPath")
        identity_path = _path(ssh["publicKeyPath"], "SSH public identity reference", posix=True)
        _path(ssh["agentSocket"], "SSH agent socket", posix=True)
        if ssh["agentSocket"] in (identity_path, ssh["knownHostsPath"]):
            raise ConfigError("SSH agent socket must differ from identity and trust files")
    else:
        if "privateKeyPath" not in ssh or "publicKeyPath" in ssh or "agentSocket" in ssh:
            raise ConfigError("File authentication requires privateKeyPath and cannot include agent settings")
        identity_path = _path(ssh["privateKeyPath"], "SSH key reference", posix=True)
    if 'becomeExe' in ssh:
        _path(ssh['becomeExe'], 'sudo executable', posix=True)
        if not re.fullmatch(r'/[A-Za-z0-9_./-]+', ssh['becomeExe']):
            raise ConfigError('Sudo executable must be a single absolute path')
    _text(ssh["user"], "SSH user", r"[a-z_][a-z0-9_-]{0,31}")
    _path(ssh["knownHostsPath"], "SSH trust reference", posix=True)
    if identity_path == ssh["knownHostsPath"]:
        raise ConfigError("SSH key and trust store references must differ")
    for key in ("requireCloudInit", "requirePasswordlessSudo"):
        if type(ssh[key]) is not bool:
            raise ConfigError(f"{key} must be boolean")
    k8s = require_keys(spec["kubernetes"], ("version", "packageVersion", "containerdVersion", "flannelVersion", "flannelSHA256"), label="kubernetes")
    _text(k8s["version"], "Kubernetes version", r"v\d+\.\d+\.\d+")
    _text(k8s["packageVersion"], "Kubernetes package version", PACKAGE)
    _text(k8s["containerdVersion"], "containerd version", PACKAGE)
    _text(k8s["flannelVersion"], "Flannel version", r"v\d+\.\d+\.\d+")
    _text(k8s["flannelSHA256"], "Flannel digest", r"[a-f0-9]{64}")
    if not k8s["packageVersion"].startswith(k8s["version"][1:] + "-"):
        raise ConfigError("Kubernetes runtime and package versions differ")
    host = require_keys(spec["host"], (), ("vmRoot", "managementSwitch", "privateSwitch", "imageCache", "wslDistribution", "memoryGB", "vcpus", "diskGB"), "host")
    for key in ("vmRoot", "imageCache"):
        if key in host:
            _path(host[key], key)
    for key in ("managementSwitch", "privateSwitch", "wslDistribution"):
        if key in host:
            _text(host[key], key, r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}")
    for key, lo, hi in (("memoryGB", 1, 1024), ("vcpus", 1, 256), ("diskGB", 10, 16384)):
        if key in host:
            _int(host[key], lo, hi, key)
    if environment == "hyperv":
        if set(host) != {"vmRoot", "managementSwitch", "privateSwitch", "imageCache", "wslDistribution", "memoryGB", "vcpus", "diskGB"}:
            raise ConfigError("Hyper-V host parameters must all be explicit")
        if any("managementMAC" not in n or "privateMAC" not in n for n in spec["nodes"]):
            raise ConfigError("Hyper-V nodes require explicit management and private MACs")
        if host["managementSwitch"] == host["privateSwitch"]:
            raise ConfigError("Hyper-V management/private switches must differ")
    tf = require_keys(spec["terraform"], ("root", "statePath", "stateLineage", "clusterUID", "inputs"), ("verificationContext",), label="terraform")
    if "verificationContext" in tf:
        _text(tf["verificationContext"], "verification context", r"[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,127}")
    for key in ('stateLineage', 'clusterUID'):
        _text(tf[key], key, r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}')
    if tf["root"] != {"hyperv": "windows", "dell": "dell"}[environment]:
        raise ConfigError("Terraform root differs from selected cluster")
    state_path = _path(tf["statePath"], "Terraform state")
    if not state_path.endswith(".tfstate"):
        raise ConfigError("Terraform state must name an existing .tfstate file")
    inputs = require_keys(tf["inputs"], TF_REQUIRED, TF_OPTIONAL if environment == "dell" else (), "Terraform inputs")
    if environment == 'dell' and not TF_OPTIONAL.issubset(inputs):
        raise ConfigError('Dell profiles must explicitly supply GPU placement, RuntimeClass, model cache and advanced vLLM selection')
    if environment == 'dell' and type(inputs['enable_advanced_vllm']) is not bool:
        raise ConfigError('enable_advanced_vllm must be a boolean')
    _path(inputs["kubeconfig_path"], "kubeconfig reference")
    _text(inputs["kube_context"], "kubeconfig context", r"[A-Za-z0-9][A-Za-z0-9_.:@/-]{0,127}")
    for key in ("release_name", "namespace"):
        _text(inputs[key], key, NAME)
    _text(inputs["chart_version"], "Datadog chart version", VERSION)
    values = inputs["datadog_values"]
    if not isinstance(values, dict) or not isinstance(values.get("datadog"), dict):
        raise ConfigError("Datadog values must include a datadog mapping")
    _text(values["datadog"].get("apiKeyExistingSecret"), "Datadog existing Secret", NAME)
    _nonsecret_tree(inputs)
    if "gpu_node_name" in inputs and inputs["gpu_node_name"] not in names:
        raise ConfigError("GPU node must be present in this cluster inventory")
    if "runtime_class_name" in inputs:
        _text(inputs["runtime_class_name"], "RuntimeClass", NAME)
    if "model_cache_path" in inputs:
        _path(inputs["model_cache_path"], "model cache", posix=True)
    if "vmware" in spec:
        if environment != "dell":
            raise ConfigError("VMware configuration belongs only to Dell")
        vmware = require_keys(spec["vmware"], ("product",), ("endpoint", "credentialRef"), "vmware")
        if vmware["product"] not in {"unknown", "vcenter", "esxi", "workstation"}:
            raise ConfigError("Unsupported VMware product")
        if "endpoint" in vmware:
            endpoint = urlparse(_text(vmware["endpoint"], "VMware endpoint"))
            if endpoint.scheme != "https" or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment or endpoint.path not in {"", "/"}:
                raise ConfigError("VMware endpoint must be an HTTPS origin without credentials")
        if "credentialRef" in vmware:
            _text(vmware["credentialRef"], "VMware credential reference", r"(?:vault|credential)://[A-Za-z0-9/_-]{1,160}")
    if 'provisioning' in spec:
        _validate_provisioning(spec, environment)
    normalized = copy.deepcopy(document)
    for node in normalized['spec']['nodes']:
        for field in ('managementMAC', 'privateMAC'):
            if field in node:
                node[field] = node[field].upper()
    return normalized


def load_profile(repo, revision, environment):
    if environment not in {"hyperv", "dell"}:
        raise ConfigError("Select exactly hyperv or dell")
    profile = validate_profile(parse_yaml(read_pinned_config(repo, revision, environment)))
    if profile["metadata"]["name"] != environment:
        raise ConfigError("Profile filename and cluster identity differ")
    return profile


def ansible_vars(profile):
    spec = validate_profile(profile)["spec"]
    k8s, net, ssh = spec["kubernetes"], spec["network"], spec["ssh"]
    return {
        "sentinel_cluster": profile["metadata"]["name"],
        "sentinel_pod_cidr": net["podCIDR"], "sentinel_service_cidr": net["serviceCIDR"],
        "sentinel_node_cidr": net["nodeCIDR"], "sentinel_private_interface": net["privateInterface"],
        "sentinel_kubernetes_version": k8s["version"], "sentinel_k8s_version": k8s["packageVersion"],
        "sentinel_containerd_version": k8s["containerdVersion"],
        "sentinel_flannel_version": k8s["flannelVersion"], "sentinel_flannel_sha256": k8s["flannelSHA256"],
        "sentinel_require_cloud_init": ssh["requireCloudInit"],
        "sentinel_require_passwordless_sudo": ssh["requirePasswordlessSudo"],
        "sentinel_expected_nodes": [node["name"] for node in spec["nodes"]],
        "sentinel_expected_node_ips": {node['name']: node['ip'] for node in spec['nodes']},
        "sentinel_cluster_uid": spec['terraform']['clusterUID'],
    }


def render_inventory(profile):
    profile = validate_profile(profile)
    spec, groups = profile["spec"], {"control-plane": {}, "worker": {}}
    ssh = spec["ssh"]
    agent_mode = ssh.get("authentication", "file") == "agent"
    identity_path = ssh["publicKeyPath"] if agent_mode else ssh["privateKeyPath"]
    agent = ssh["agentSocket"] if agent_mode else "none"
    args = shlex.join(["-F", "none", "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=" + ssh["knownHostsPath"], "-o", "GlobalKnownHostsFile=/dev/null", "-o", "UpdateHostKeys=no", "-o", "BatchMode=yes", "-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no", "-o", "PreferredAuthentications=publickey", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=" + agent, "-o", "ForwardAgent=no"])
    for node in spec["nodes"]:
        if node['guestManagement'] == 'external':
            continue
        groups[node["role"]][node["name"]] = {
            "ansible_host": node["ip"], "ansible_user": ssh["user"],
            # OpenSSH permits a public IdentityFile to select its matching agent key.
            "ansible_ssh_private_key_file": identity_path,
            "ansible_ssh_common_args": args, "ansible_connection": "ssh",
            "sentinel_expected_hostname": node["name"],
        }
        if 'sudoEntry' in node:
            groups[node['role']][node['name']]['sentinel_sudo_entry'] = node['sudoEntry']
        if 'becomeExe' in ssh:
            groups[node['role']][node['name']]['ansible_become_exe'] = ssh['becomeExe']
    return {"all": {"vars": ansible_vars(profile), "children": {"sentinel_sandbox": {"children": {
        "sentinel_control_plane": {"hosts": groups["control-plane"]},
        "sentinel_workers": {"hosts": groups["worker"]},
    }}}}}


def terraform_inputs(profile):
    return validate_profile(profile)["spec"]["terraform"]["inputs"]


def _protect_directory(path):
    if os.name == "nt":
        identity = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True)
        sid = next(csv.reader(identity.stdout.strip().splitlines()))[1]
        if not re.fullmatch(r"S-1-[0-9-]+", sid):
            raise ConfigError("Cannot identify private output directory owner")
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"], capture_output=True, check=True)
    else:
        path.chmod(0o700)
        if path.stat().st_mode & 0o077:
            raise ConfigError("Output directory is not private")


def write_bundle(profile, revision, output_dir):
    """Create a new private input bundle. It is not an approval or an apply plan."""
    profile = validate_profile(profile)
    if not isinstance(revision, str) or not HEX_SHA.fullmatch(revision):
        raise ConfigError("An immutable configuration revision is required")
    output = Path(output_dir).absolute()
    if any(parent.is_symlink() or (hasattr(parent, "is_junction") and parent.is_junction()) for parent in (output, *output.parents)):
        raise ConfigError("Output must not have symlink or junction ancestry")
    if output.resolve().is_relative_to(REPOSITORY_ROOT.resolve()):
        raise ConfigError("Private output must be outside the public repository")
    if not output.parent.is_dir():
        raise ConfigError("Create the private parent directory before rendering")
    if output.exists():
        raise ConfigError("Never overwrite an existing input bundle")
    profile_bytes = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    binding = {
        "schemaVersion": 1, "cluster": profile["metadata"]["name"],
        "configRevision": revision.lower(), "profileSHA256": hashlib.sha256(profile_bytes).hexdigest(),
        "terraformRoot": profile["spec"]["terraform"]["root"],
        "statePath": profile["spec"]["terraform"]["statePath"],
        "kubeContext": profile["spec"]["terraform"]["inputs"]["kube_context"],
        "stateLineage": profile['spec']['terraform']['stateLineage'],
        "clusterUID": profile['spec']['terraform']['clusterUID'],
        "deploymentPermitted": False,
    }
    files = {
        "profile.json": json.dumps(profile, indent=2) + "\n",
        "inventory.yml": yaml.safe_dump(render_inventory(profile), sort_keys=False),
        "vars.json": json.dumps(ansible_vars(profile), indent=2) + "\n",
        "terraform.tfvars.json": json.dumps(terraform_inputs(profile), indent=2) + "\n",
    }
    binding["filesSHA256"] = {name: hashlib.sha256(content.encode()).hexdigest() for name, content in files.items()}
    files["binding.json"] = json.dumps(binding, indent=2) + "\n"
    output.mkdir(mode=0o700)
    _protect_directory(output)
    for name, content in files.items():
        fd = os.open(output / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
    return binding


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config-file", help="Offline validation only; cannot render operational inputs")
    source.add_argument("--config-repo")
    parser.add_argument("--revision")
    parser.add_argument("--environment", required=True, choices=("hyperv", "dell"))
    parser.add_argument("--output", help="New private directory outside checkout")
    parser.add_argument("--emit-profile", action="store_true", help="Emit validated JSON only from a pinned private revision")
    parser.add_argument("--require-provisioning", action="store_true", help="Require the explicit fresh Hyper-V provisioning contract")
    args = parser.parse_args()
    try:
        if args.config_file:
            if args.output or args.revision or args.emit_profile:
                raise ConfigError("Local files support offline validation only")
            profile = validate_profile(parse_yaml(Path(args.config_file).read_text(encoding="utf-8")))
            if profile["metadata"]["name"] != args.environment:
                raise ConfigError("Selected environment differs from profile")
        else:
            profile = load_profile(args.config_repo, args.revision, args.environment)
        if args.require_provisioning:
            profile = require_provisioning(profile)
        if args.emit_profile:
            if args.output:
                raise ConfigError('Profile emission cannot also write a bundle')
            resolved = {'configRevision': args.revision.lower(), 'profileSHA256': profile_sha256(profile)}
            print(json.dumps({**profile, '_resolved': resolved}, sort_keys=True, separators=(',', ':')))
            return
        if args.config_repo:
            if args.output:
                write_bundle(profile, args.revision, args.output)
        print(json.dumps({"cluster": args.environment, "status": "VALID", "deploymentPermitted": False, "bundleWritten": bool(args.output)}))
    except (ConfigError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"BLOCKED: {exc}\n")


if __name__ == "__main__":
    main()
