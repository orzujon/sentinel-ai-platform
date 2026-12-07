#!/usr/bin/env python3
"""One explicit cluster selection for configuration, readiness and Terraform plans.

This migration entry point deliberately has no apply, import, reset or delete command.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'infrastructure/config'))
from cluster import ConfigError, load_profile, write_bundle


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
    return state_path


def run(command, *, env=None, timeout=180, capture=False):
    result = subprocess.run(command, env=env, check=False, timeout=timeout,
                            capture_output=capture, text=True)
    if result.returncode:
        # Do not echo captured kubeconfig/host inventory output in errors.
        raise ConfigError(f'{Path(command[0]).name} failed; no subsequent operation executed')
    return result.stdout if capture else None


def verify_context(profile):
    tf = profile['spec']['terraform']; values = tf['inputs']
    existing_file(values['kubeconfig_path'])
    command = ['kubectl', '--kubeconfig=' + values['kubeconfig_path'],
               '--context=' + values['kube_context'], '--request-timeout=8s',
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
               '--context=' + values['kube_context'], '--request-timeout=8s', 'get']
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
                            '-var-file=' + str(output / 'terraform.tfvars.json')], env=env, check=False, timeout=600)
    if result.returncode not in (0, 2):
        raise ConfigError('Terraform plan failed')
    return 'NO_CHANGES' if result.returncode == 0 else 'CHANGES_REQUIRE_REVIEW'


def ansible_check(profile, output, action, ask_become_pass=False):
    if os.name != 'posix':
        raise ConfigError('Run guest checks from the existing Linux/WSL controller; do not translate key paths silently')
    ssh = profile['spec']['ssh']
    existing_file(ssh['privateKeyPath']); trust = existing_file(ssh['knownHostsPath'])
    for node in profile['spec']['nodes']:
        if node['guestManagement'] == 'ansible':
            run(['ssh-keygen', '-F', node['ip'], '-f', str(trust)], capture=True)
    (output / 'ansible.cfg').write_text('[defaults]\nhost_key_checking=True\nretry_files_enabled=False\n[ssh_connection]\nssh_args=-C -o ControlMaster=no\n')
    env = dict(os.environ, ANSIBLE_CONFIG=str(output / 'ansible.cfg'), ANSIBLE_HOST_KEY_CHECKING='True')
    plays = ['00-readiness.yml']
    if action == 'verify': plays += ['145-profile-verify.yml']
    for play in plays:
        command = ['ansible-playbook', '-i', str(output / 'inventory.yml'),
                   '-e', '@' + str(output / 'vars.json')]
        if ask_become_pass: command += ['--ask-become-pass']
        run(command + [str(ROOT / 'infrastructure/ansible/playbooks' / play)], env=env)
    return 'READ_ONLY_CHECKS_PASSED'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['validate', 'render', 'readiness', 'verify', 'terraform-plan', 'hyperv-plan'])
    parser.add_argument('--config-repo', required=True)
    parser.add_argument('--revision', required=True, help='Full immutable private-config commit SHA')
    parser.add_argument('--environment', required=True, choices=['hyperv', 'dell'])
    parser.add_argument('--output', help='New private output directory, outside public checkout')
    parser.add_argument('--ask-become-pass', action='store_true')
    args = parser.parse_args()
    try:
        if args.ask_become_pass and args.action not in {'readiness','verify'}:
            raise ConfigError('Sudo prompt applies only to guest checks')
        profile = load_profile(args.config_repo, args.revision, args.environment)
        if args.action == 'validate':
            print(json.dumps({'cluster':args.environment,'status':'VALID','deploymentPermitted':False}))
            return
        if not args.output:
            raise ConfigError('An explicit new private --output directory is required')
        output = Path(args.output).absolute()
        write_bundle(profile, args.revision, output)
        status = 'RENDERED'
        if args.action == 'terraform-plan': status = terraform_plan(profile, output)
        elif args.action in {'readiness','verify'}:
            status = ansible_check(profile, output, args.action, args.ask_become_pass)
        elif args.action == 'hyperv-plan':
            if args.environment != 'hyperv' or os.name != 'nt':
                raise ConfigError('Hyper-V host inspection requires the hyperv profile on Windows')
            run(['powershell.exe','-NoProfile','-File',str(ROOT/'infrastructure/level1/tools/Get-SentinelProfilePlan.ps1'),'-ProfilePath',str(output/'profile.json')])
            status = 'HOST_INSPECTED'
        print(json.dumps({'cluster':args.environment,'configRevision':args.revision,'status':status,'deploymentPermitted':False}))
    except (ConfigError, OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(2, f'BLOCKED: {exc}\n')

if __name__ == '__main__': main()
