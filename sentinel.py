#!/usr/bin/env python3
"""One explicit cluster selection for configuration, readiness and Terraform plans.

This migration entry point deliberately has no apply, import, reset or delete command.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'infrastructure/config'))
from cluster import ConfigError, load_profile, parse_yaml, write_bundle


def existing_file(value):
    path = Path(value)
    if any(p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()) for p in (path, *path.parents)):
        raise ConfigError('Input file has symlink/reparse ancestry')
    if not path.is_file():
        raise ConfigError('Required local input file is missing; do not substitute a new empty file')
    return path


def check_state(profile):
    tf = profile['spec']['terraform']
    state_path = existing_file(tf['statePath'])
    if state_path.resolve().is_relative_to(ROOT):
        raise ConfigError('Terraform state must remain outside the public checkout')
    state = json.loads(state_path.read_text(encoding='utf-8-sig'))
    if state.get('lineage') != tf['stateLineage']:
        raise ConfigError('State lineage differs from the selected cluster; refusing initialization')
    if not isinstance(state.get('resources'), list) or not state['resources']:
        raise ConfigError('Existing-cluster planning requires populated state')
    if profile['metadata']['name'] == 'dell' and tf['inputs']['enable_advanced_vllm'] is False:
        advanced = [resource for resource in state['resources'] if isinstance(resource, dict)
                    and resource.get('mode', 'managed') == 'managed' and not resource.get('module')
                    and resource.get('type') == 'helm_release' and resource.get('name') == 'sentinel_vllm_advanced'
                    and resource.get('instances')]
        if advanced:
            raise ConfigError('Advanced vLLM is present in the existing state; keep it enabled or review an explicit retirement')
    return state_path


def run(command, *, env=None, timeout=180, capture=False):
    result = subprocess.run(command, env=env, check=False, timeout=timeout,
                            capture_output=capture, text=True)
    if result.returncode:
        # Do not echo captured kubeconfig/host inventory output in errors.
        raise ConfigError(f'{Path(command[0]).name} failed; no subsequent operation executed')
    return result.stdout if capture else None


def verify_context_binding(profile):
    """Bind read-only verification and Terraform to one unambiguous cluster entry."""
    tf = profile['spec']['terraform']; values = tf['inputs']
    try:
        configuration = parse_yaml(existing_file(values['kubeconfig_path']).read_text(encoding='utf-8-sig'))
    except (ConfigError, OSError, UnicodeError, RecursionError):
        # A YAML parser exception can contain credential-bearing source lines.
        raise ConfigError('Kubeconfig could not be read safely for context binding') from None
    if not isinstance(configuration, dict):
        raise ConfigError('Kubeconfig must contain an explicit context and cluster mapping')
    contexts = configuration.get('contexts')
    clusters = configuration.get('clusters')
    if not isinstance(contexts, list) or not isinstance(clusters, list):
        raise ConfigError('Kubeconfig contexts and clusters must be explicit lists')

    def context_cluster(name):
        matches = [entry for entry in contexts if isinstance(entry, dict) and entry.get('name') == name]
        if len(matches) != 1 or not isinstance(matches[0].get('context'), dict):
            raise ConfigError('Selected kubeconfig context is missing or ambiguous')
        cluster = matches[0]['context'].get('cluster')
        if not isinstance(cluster, str) or not cluster:
            raise ConfigError('Selected kubeconfig context has no explicit cluster')
        return cluster

    target_cluster = context_cluster(values['kube_context'])
    verifier_cluster = context_cluster(tf.get('verificationContext', values['kube_context']))
    if target_cluster != verifier_cluster:
        raise ConfigError('Verification and Terraform contexts must reference the same kubeconfig cluster entry')
    matches = [entry for entry in clusters if isinstance(entry, dict) and entry.get('name') == target_cluster]
    if len(matches) != 1 or not isinstance(matches[0].get('cluster'), dict):
        raise ConfigError('Selected kubeconfig cluster entry is missing or ambiguous')


def verify_context(profile):
    tf = profile['spec']['terraform']; values = tf['inputs']
    verify_context_binding(profile)
    command = ['kubectl', '--kubeconfig=' + values['kubeconfig_path'],
               '--context=' + tf.get('verificationContext', values['kube_context']), '--request-timeout=8s',
               'get', '--raw=/api/v1/namespaces/kube-system']
    evidence = json.loads(run(command, timeout=15, capture=True))
    if evidence.get('metadata', {}).get('uid') != tf['clusterUID']:
        raise ConfigError('Kubernetes cluster identity differs from selected profile')


def verify_gpu_runtime(profile):
    """Check the externally owned Dell RuntimeClass without changing it."""
    if profile['metadata']['name'] != 'dell':
        return
    values = profile['spec']['terraform']['inputs']
    command = ['kubectl', '--kubeconfig=' + values['kubeconfig_path'],
               '--context=' + profile['spec']['terraform'].get('verificationContext', values['kube_context']), '--request-timeout=8s', 'get']
    runtime = json.loads(run(command + ['runtimeclass', values['runtime_class_name'], '-o', 'json'],
                             timeout=15, capture=True))
    node = json.loads(run(command + ['node', values['gpu_node_name'], '-o', 'json'],
                          timeout=15, capture=True))
    if (not isinstance(runtime, dict) or runtime.get('kind') != 'RuntimeClass'
            or runtime.get('metadata', {}).get('name') != values['runtime_class_name']
            or runtime.get('handler') != 'nvidia'):
        raise ConfigError('Existing RuntimeClass identity or handler differs from the Dell profile')
    if (not isinstance(node, dict) or node.get('kind') != 'Node'
            or node.get('metadata', {}).get('name') != values['gpu_node_name']):
        raise ConfigError('GPU node identity differs from the Dell profile')
    scheduling = runtime.get('scheduling') or {}
    if not isinstance(scheduling, dict):
        raise ConfigError('Existing RuntimeClass scheduling is malformed')
    selector = scheduling.get('nodeSelector') or {}
    labels = node.get('metadata', {}).get('labels') or {}
    if (not isinstance(selector, dict) or not isinstance(labels, dict)
            or any(not isinstance(k, str) or not isinstance(v, str) for k, v in selector.items())):
        raise ConfigError('Existing RuntimeClass selector or GPU node labels are malformed')
    if any(labels.get(key) != value for key, value in selector.items()):
        raise ConfigError('Existing RuntimeClass scheduling excludes the selected GPU node; review its external owner')


def verify_cluster(profile):
    """Inspect the existing cluster through the controller's explicit kubeconfig."""
    verify_context(profile)
    spec = profile['spec']
    values = spec['terraform']['inputs']
    command = ['kubectl', '--kubeconfig=' + values['kubeconfig_path'],
               '--context=' + spec['terraform'].get('verificationContext', values['kube_context']), '--request-timeout=8s', 'get']
    if run(command + ['--raw=/readyz'], timeout=15, capture=True).strip() != 'ok':
        raise ConfigError('Selected Kubernetes API is not ready')
    evidence = json.loads(run(command + ['nodes', '-o', 'json'], timeout=15, capture=True))
    nodes = evidence.get('items') if isinstance(evidence, dict) else None
    expected = {node['name']: node['ip'] for node in spec['nodes']}
    if not isinstance(nodes, list) or len(nodes) != len(expected):
        raise ConfigError('Cluster membership differs from the selected profile')
    names = []
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get('metadata'), dict) or not isinstance(node.get('status'), dict):
            raise ConfigError('Kubernetes node evidence is incomplete')
        name = node['metadata'].get('name')
        if name not in expected or name in names:
            raise ConfigError('Cluster membership differs from the selected profile')
        names.append(name)
        status = node['status']
        info = status.get('nodeInfo', {})
        conditions = status.get('conditions', [])
        addresses = status.get('addresses', [])
        if (not isinstance(info, dict) or not isinstance(conditions, list) or not isinstance(addresses, list)
                or any(not isinstance(item, dict) for item in [*conditions, *addresses])):
            raise ConfigError('Kubernetes node status evidence is incomplete')
        if info.get('kubeletVersion') != spec['kubernetes']['version']:
            raise ConfigError('A node Kubernetes version differs from the selected profile')
        if [item.get('status') for item in conditions if item.get('type') == 'Ready'] != ['True']:
            raise ConfigError('An expected cluster member is not Ready')
        if expected[name] not in [item.get('address') for item in addresses if item.get('type') == 'InternalIP']:
            raise ConfigError('A node InternalIP differs from the selected profile')
    evidence = json.loads(run(command + ['configmap', 'kubeadm-config', '--namespace=kube-system', '-o', 'json'],
                              timeout=15, capture=True))
    data = evidence.get('data') if isinstance(evidence, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get('ClusterConfiguration'), str):
        raise ConfigError('Kubeadm cluster network evidence is missing')
    configuration = parse_yaml(data['ClusterConfiguration'])
    networks = configuration.get('networking') if isinstance(configuration, dict) else None
    if (not isinstance(networks, dict) or networks.get('podSubnet') != spec['network']['podCIDR']
            or networks.get('serviceSubnet') != spec['network']['serviceCIDR']):
        raise ConfigError('Cluster pod/service networks differ from the selected profile')
    verify_gpu_runtime(profile)
    scope = ['clusterIdentity', 'apiReadiness', 'membership', 'nodeAddresses', 'kubeletVersions', 'nodeReady', 'clusterNetworks']
    if profile['metadata']['name'] == 'dell':
        scope.append('gpuRuntimeClass')
    return {'status': 'CLUSTER_VERIFIED', 'scope': scope, 'guestSudoUsed': False}


def terraform_plan(profile, output):
    tf = profile['spec']['terraform']
    if os.environ.get('TF_WORKSPACE', 'default') != 'default':
        raise ConfigError('Only the default workspace is supported for the explicitly bound local state')
    if any(k.startswith('TF_VAR_') or k.startswith('TF_CLI_ARGS') for k in os.environ):
        raise ConfigError('Remove ambient Terraform variable/CLI overrides before cluster-bound planning')
    state = check_state(profile)
    verify_context(profile)
    verify_gpu_runtime(profile)
    root = ROOT / 'infrastructure/terraform/environments' / tf['root']
    # Terraform automatically loads these, even when a var-file is supplied.
    if any(root.glob('*.tfvars')) or any(root.glob('*.tfvars.json')):
        raise ConfigError('Remove local auto-loaded Terraform inputs from this source root; use the pinned profile')
    env = dict(os.environ, TF_DATA_DIR=str(output / 'terraform-data'), TF_IN_AUTOMATION='1', TF_WORKSPACE='default')
    command = ['terraform', '-chdir=' + str(root)]
    run(command + ['init', '-reconfigure', '-input=false', '-lockfile=readonly', '-backend-config=path=' + str(state)], env=env)
    # Recheck immediately before planning: never migrate or replace state.
    check_state(profile)
    result = subprocess.run(command + ['plan', '-input=false', '-lock-timeout=10s', '-detailed-exitcode',
                            '-out=' + str(output / 'terraform.tfplan'),
                            '-var-file=' + str(output / 'terraform.tfvars.json')], env=env, check=False, timeout=600)
    if result.returncode not in (0, 2):
        raise ConfigError('Terraform plan failed')
    return 'NO_CHANGES' if result.returncode == 0 else 'CHANGES_REQUIRE_REVIEW'


def existing_agent_socket(value):
    socket = Path(value)
    if any(p.is_symlink() for p in (socket, *socket.parents)):
        raise ConfigError('SSH agent socket has symlink ancestry')
    if not socket.is_socket():
        raise ConfigError('KeePass SSH agent socket is unavailable; start the existing agent bridge and unlock KeePass')
    return socket


def verify_ssh_identity(ssh):
    """Check availability without exporting private keys or printing identities."""
    if ssh.get('authentication', 'file') != 'agent':
        existing_file(ssh['privateKeyPath'])
        return
    public_key = existing_file(ssh['publicKeyPath'])
    socket = existing_agent_socket(ssh['agentSocket'])
    if public_key.stat().st_size > 16384:
        raise ConfigError('SSH public identity file is too large')
    public_text = public_key.read_text(encoding='ascii').strip()
    if len(public_text.splitlines()) != 1 or not re.fullmatch(r'(?:ssh-|ecdsa-|sk-)\S+\s+[A-Za-z0-9+/]+={0,2}(?:\s+[^\r\n]*)?', public_text):
        raise ConfigError('Agent mode requires a single public key; private key files are not accepted')
    fingerprint_text = run(['ssh-keygen', '-l', '-E', 'sha256', '-f', str(public_key)], timeout=10, capture=True)
    identities = [line.split() for line in fingerprint_text.splitlines() if line.strip()]
    if (len(identities) != 1 or len(identities[0]) < 2
            or not re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}', identities[0][1])):
        raise ConfigError('Cannot identify the configured SSH public key')
    env = dict(os.environ, SSH_AUTH_SOCK=str(socket))
    agent = subprocess.run(['ssh-add', '-l', '-E', 'sha256'], env=env, check=False,
                           capture_output=True, text=True, timeout=10)
    available = {fields[1] for line in agent.stdout.splitlines() if len(fields := line.split()) >= 2}
    if agent.returncode != 0 or identities[0][1] not in available:
        raise ConfigError('KeePass SSH agent is locked, unavailable, or missing the configured identity; unlock KeePass and confirm its key is loaded')


def prepare_credential_playbook(ssh, output):
    """Import an exact private helper snapshot, never materialize its credentials."""
    if not {'credentialPlaybookPath', 'credentialPlaybookSHA256'}.issubset(ssh):
        raise ConfigError('The selected profile does not pin a credential preparation playbook')
    source = existing_file(ssh['credentialPlaybookPath'])
    payload = source.read_bytes()
    if hashlib.sha256(payload).hexdigest() != ssh['credentialPlaybookSHA256']:
        raise ConfigError('Credential preparation playbook differs from its pinned SHA256')
    snapshot = output / 'credential-preparation.yml'
    fd = os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(payload)
    return snapshot


def ansible_check(profile, output, action='readiness', ask_become_pass=False, with_credentials=False):
    if action != 'readiness':
        raise ConfigError('Cluster verification uses the controller kubeconfig; guest mode is readiness only')
    if ask_become_pass and with_credentials:
        raise ConfigError('Choose either a sudo prompt or credential preparation, not both')
    if os.name != 'posix':
        raise ConfigError('Run guest checks from the existing Linux/WSL controller; do not translate key paths silently')
    ssh = profile['spec']['ssh']
    credential_playbook = prepare_credential_playbook(ssh, output) if with_credentials else None
    verify_ssh_identity(ssh)
    trust = existing_file(ssh['knownHostsPath'])
    for node in profile['spec']['nodes']:
        if node['guestManagement'] == 'ansible':
            run(['ssh-keygen', '-F', node['ip'], '-f', str(trust)], capture=True)
    (output / 'ansible.cfg').write_text('[defaults]\nhost_key_checking=True\nretry_files_enabled=False\n[ssh_connection]\nssh_args=-C -o ControlMaster=no\n')
    env = dict(os.environ, ANSIBLE_CONFIG=str(output / 'ansible.cfg'), ANSIBLE_HOST_KEY_CHECKING='True')
    if ssh.get('authentication', 'file') == 'agent':
        env['SSH_AUTH_SOCK'] = ssh['agentSocket']
    check_privilege = bool(ssh['requirePasswordlessSudo'] or ask_become_pass or with_credentials)
    readiness = ROOT / 'infrastructure/ansible/playbooks/00-readiness.yml'
    entrypoint = readiness
    if credential_playbook:
        entrypoint = output / 'readiness-with-credentials.yml'
        wrapper = [{'ansible.builtin.import_playbook': str(credential_playbook)},
                   {'ansible.builtin.import_playbook': str(readiness)}]
        fd = os.open(entrypoint, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(wrapper, stream, indent=2)
    command = ['ansible-playbook', '-i', str(output / 'inventory.yml'),
               '-e', '@' + str(output / 'vars.json'),
               '-e', json.dumps({'sentinel_check_privilege': check_privilege})]
    if ask_become_pass:
        command += ['--ask-become-pass']
    # One process is essential: private helper facts must survive into readiness.
    run(command + [str(entrypoint)], env=env)
    scope = ['ssh', 'hostname', 'network', 'python']
    if ssh['requireCloudInit']:
        scope.append('cloudInit')
    if check_privilege:
        scope.append('sudo')
    return {'status': 'READINESS_PASSED', 'scope': scope, 'sudoVerified': check_privilege}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['validate', 'render', 'readiness', 'verify', 'terraform-plan', 'hyperv-plan'])
    parser.add_argument('--config-repo', required=True)
    parser.add_argument('--revision', required=True, help='Full immutable private-config commit SHA')
    parser.add_argument('--environment', required=True, choices=['hyperv', 'dell'])
    parser.add_argument('--output', help='New private output directory, outside public checkout')
    credentials = parser.add_mutually_exclusive_group()
    credentials.add_argument('--ask-become-pass', action='store_true')
    credentials.add_argument('--with-credentials', action='store_true', help='Use the profile-pinned private credential helper for readiness')
    args = parser.parse_args()
    try:
        if (args.ask_become_pass or args.with_credentials) and args.action != 'readiness':
            raise ConfigError('Credential options apply only to guest readiness')
        profile = load_profile(args.config_repo, args.revision, args.environment)
        if args.action == 'validate':
            print(json.dumps({'cluster':args.environment,'status':'VALID','deploymentPermitted':False}))
            return
        if not args.output:
            raise ConfigError('An explicit new private --output directory is required')
        output = Path(args.output).absolute()
        write_bundle(profile, args.revision, output)
        status = 'RENDERED'
        details = {}
        if args.action == 'terraform-plan': status = terraform_plan(profile, output)
        elif args.action == 'readiness':
            details = ansible_check(profile, output, args.action, args.ask_become_pass, args.with_credentials)
            status = details.pop('status')
        elif args.action == 'verify':
            details = verify_cluster(profile)
            status = details.pop('status')
        elif args.action == 'hyperv-plan':
            if args.environment != 'hyperv' or os.name != 'nt':
                raise ConfigError('Hyper-V host inspection requires the hyperv profile on Windows')
            run(['powershell.exe','-NoProfile','-File',str(ROOT/'infrastructure/hyperv/tools/Get-SentinelProfilePlan.ps1'),
                 '-ConfigRepo',args.config_repo,'-Revision',args.revision,'-Environment','hyperv'])
            status = 'HOST_INSPECTED'
        print(json.dumps({'cluster':args.environment,'configRevision':args.revision,'status':status,'deploymentPermitted':False, **details}))
    except (ConfigError, OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(2, f'BLOCKED: {exc}\n')

if __name__ == '__main__': main()
