from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parent))
from test_cluster import profile
spec=importlib.util.spec_from_file_location('sentinel_controller',HERE.parents[3]/'sentinel.py')
controller=importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)

class ControllerBinding(unittest.TestCase):
    def bound_kubeconfig(self, p):
        tf = p['spec']['terraform']
        contexts = [{'name': tf['inputs']['kube_context'], 'context': {'cluster': 'shared', 'user': 'terraform'}}]
        if tf.get('verificationContext'):
            contexts.append({'name': tf['verificationContext'], 'context': {'cluster': 'shared', 'user': 'verifier'}})
        return {'apiVersion': 'v1', 'kind': 'Config', 'contexts': contexts,
                'clusters': [{'name': 'shared', 'cluster': {'server': 'https://example.invalid'}}],
                'users': [{'name': 'terraform', 'user': {'token': 'synthetic-terraform-token'}},
                          {'name': 'verifier', 'user': {'token': 'synthetic-verifier-token'}}]}

    def test_verification_context_does_not_replace_terraform_identity(self):
        p = profile()
        p['spec']['terraform']['verificationContext'] = 'existing-verifier'
        with tempfile.TemporaryDirectory() as tmp, patch.object(controller, 'run', return_value=json.dumps({'metadata': {'uid': p['spec']['terraform']['clusterUID']}})) as call:
            path = Path(tmp) / 'synthetic-kubeconfig.json'
            p['spec']['terraform']['inputs']['kubeconfig_path'] = str(path)
            original_inputs = dict(p['spec']['terraform']['inputs'])
            original_config = json.dumps(self.bound_kubeconfig(p))
            path.write_text(original_config, encoding='utf-8')
            controller.verify_context(p)
            self.assertIn('--context=existing-verifier', call.call_args.args[0])
            self.assertIn('--kubeconfig=' + str(path), call.call_args.args[0])
            self.assertEqual(p['spec']['terraform']['inputs'], original_inputs)
            self.assertEqual(path.read_text(encoding='utf-8'), original_config)
            self.assertEqual(original_inputs['kube_context'], 'example-dell')

    def test_verifier_cluster_mismatch_blocks_before_any_subprocess(self):
        p = profile()
        p['spec']['terraform']['verificationContext'] = 'existing-verifier'
        configuration = self.bound_kubeconfig(p)
        configuration['contexts'][1]['context']['cluster'] = 'other'
        # Even aliases pointing at the same server are not the same cluster entry.
        configuration['clusters'].append({'name': 'other', 'cluster': {'server': 'https://example.invalid'}})
        with tempfile.TemporaryDirectory() as tmp, patch.object(controller.subprocess, 'run') as call:
            path = Path(tmp) / 'synthetic-kubeconfig.json'
            path.write_text(json.dumps(configuration), encoding='utf-8')
            p['spec']['terraform']['inputs']['kubeconfig_path'] = str(path)
            with self.assertRaisesRegex(controller.ConfigError, 'same kubeconfig cluster entry'):
                controller.verify_context(p)
            call.assert_not_called()

    def test_missing_or_duplicate_selected_context_and_cluster_entries_are_rejected(self):
        for section, selected, change in (('contexts', 0, 'duplicate'), ('contexts', 1, 'duplicate'),
                                          ('contexts', 0, 'missing'), ('contexts', 1, 'missing'),
                                          ('clusters', 0, 'duplicate'), ('clusters', 0, 'missing')):
            with self.subTest(section=section, selected=selected, change=change):
                p = profile()
                p['spec']['terraform']['verificationContext'] = 'existing-verifier'
                configuration = self.bound_kubeconfig(p)
                if change == 'duplicate': configuration[section].append(configuration[section][selected])
                else: configuration[section].pop(selected)
                with tempfile.TemporaryDirectory() as tmp, patch.object(controller.subprocess, 'run') as call:
                    path = Path(tmp) / 'synthetic-kubeconfig.json'
                    path.write_text(json.dumps(configuration), encoding='utf-8')
                    p['spec']['terraform']['inputs']['kubeconfig_path'] = str(path)
                    with self.assertRaises(controller.ConfigError): controller.verify_context(p)
                    call.assert_not_called()

    def test_kubeconfig_parse_errors_do_not_expose_credentials(self):
        marker = 'SYNTHETIC-SECRET-MUST-NOT-BE-DISPLAYED'
        with tempfile.TemporaryDirectory() as tmp, patch.object(controller.subprocess, 'run') as call:
            p = profile()
            path = Path(tmp) / 'synthetic-kubeconfig.yaml'
            path.write_text('users: [\n  token: ' + marker + '\n', encoding='utf-8')
            p['spec']['terraform']['inputs']['kubeconfig_path'] = str(path)
            with self.assertRaisesRegex(controller.ConfigError, 'read safely') as raised:
                controller.verify_context(p)
            self.assertNotIn(marker, str(raised.exception))
            self.assertTrue(raised.exception.__suppress_context__)
            call.assert_not_called()

    def test_duplicate_kubeconfig_yaml_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(controller.subprocess, 'run') as call:
            p = profile()
            path = Path(tmp) / 'synthetic-kubeconfig.yaml'
            path.write_text('contexts: []\ncontexts: []\nclusters: []\n', encoding='utf-8')
            p['spec']['terraform']['inputs']['kubeconfig_path'] = str(path)
            with self.assertRaisesRegex(controller.ConfigError, 'read safely'):
                controller.verify_context(p)
            call.assert_not_called()

    def test_disabling_managed_advanced_vllm_is_blocked_without_changing_state(self):
        for index in (None, 0):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as tmp:
                p = profile()
                state = Path(tmp) / 'terraform.tfstate'
                instance = {'attributes': {'name': 'sentinel-vllm-advanced'}}
                if index is not None:
                    instance['index_key'] = index
                contents = json.dumps({'lineage': p['spec']['terraform']['stateLineage'], 'resources': [{
                    'mode': 'managed', 'type': 'helm_release', 'name': 'sentinel_vllm_advanced', 'instances': [instance]}]})
                state.write_text(contents)
                p['spec']['terraform']['statePath'] = str(state)
                p['spec']['terraform']['inputs']['enable_advanced_vllm'] = False
                with self.assertRaisesRegex(controller.ConfigError, 'explicit retirement'):
                    controller.check_state(p)
                self.assertEqual(state.read_text(), contents)
                p['spec']['terraform']['inputs']['enable_advanced_vllm'] = True
                self.assertEqual(controller.check_state(p), state)

    def test_ambient_workspace_cannot_redirect_checked_state(self):
        with patch.dict(controller.os.environ, {'TF_WORKSPACE': 'other-cluster'}), patch.object(controller.subprocess, 'run') as call:
            with self.assertRaises(controller.ConfigError):
                controller.terraform_plan(profile(), Path('/unused'))
            call.assert_not_called()

    def test_plan_pins_default_workspace_and_existing_state(self):
        p = profile()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(controller.os.environ, {}, clear=True):
            output = Path(tmp)
            state = output / 'terraform.tfstate'
            state.write_text(json.dumps({'lineage': p['spec']['terraform']['stateLineage'], 'resources': [{}]}))
            p['spec']['terraform']['statePath'] = str(state)
            with patch.object(controller, 'verify_context'), patch.object(controller, 'verify_gpu_runtime'), patch.object(controller, 'run') as init, patch.object(controller.subprocess, 'run') as plan:
                plan.return_value.returncode = 2
                self.assertEqual(controller.terraform_plan(p, output), 'CHANGES_REQUIRE_REVIEW')
                self.assertIn('-backend-config=path=' + str(state), init.call_args.args[0])
                self.assertEqual(init.call_args.kwargs['env']['TF_WORKSPACE'], 'default')
                self.assertEqual(plan.call_args.kwargs['env']['TF_WORKSPACE'], 'default')
                self.assertIn('-var-file=' + str(output / 'terraform.tfvars.json'), plan.call_args.args[0])

    def test_state_lineage_rejects_other_cluster_before_any_subprocess(self):
        p=profile()
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'terraform.tfstate'
            path.write_text(json.dumps({'lineage':'other-cluster','resources':[{}]}))
            p['spec']['terraform']['statePath']=str(path)
            with patch.object(controller.subprocess,'run') as call:
                with self.assertRaises(controller.ConfigError):controller.check_state(p)
                call.assert_not_called()
    def test_existing_state_required_no_creation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=profile();p['spec']['terraform']['statePath']=str(Path(tmp)/'missing.tfstate')
            with self.assertRaises(controller.ConfigError):controller.check_state(p)
            self.assertFalse(Path(p['spec']['terraform']['statePath']).exists())
    def test_state_is_read_without_changes(self):
        p=profile()
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'terraform.tfstate'
            text=json.dumps({'lineage':p['spec']['terraform']['stateLineage'],'resources':[{'type':'helm_release'}]})
            path.write_text(text)
            p['spec']['terraform']['statePath']=str(path)
            self.assertEqual(controller.check_state(p),path)
            self.assertEqual(path.read_text(),text)
    def test_wrong_live_cluster_blocks_plan(self):
        p=profile()
        with patch.object(controller,'verify_context_binding'),patch.object(controller,'run',return_value=json.dumps({'metadata':{'uid':'another-cluster'}})) as call:
            with self.assertRaises(controller.ConfigError):controller.verify_context(p)
            self.assertIn('--context=example-dell',call.call_args.args[0])
            self.assertIn('--kubeconfig=C:/Private/example-kubeconfig',call.call_args.args[0])
    def test_no_mutation_actions_are_exposed(self):
        source=(HERE.parents[3]/'sentinel.py').read_text()
        self.assertNotIn("'apply'",source)
        self.assertNotIn("'import'",source)
        self.assertNotIn("'destroy'",source)


class RuntimeClassPreflight(unittest.TestCase):
    def evidence(self, selector=None):
        runtime = {'kind': 'RuntimeClass', 'metadata': {'name': 'nvidia'}, 'handler': 'nvidia'}
        if selector is not None:
            runtime['scheduling'] = {'nodeSelector': selector}
        node = {'kind': 'Node', 'metadata': {'name': 'example-gpu', 'labels': {
            'kubernetes.io/hostname': 'example-gpu', 'sentinel.dev/role': 'gpu'}}}
        return runtime, node

    def test_matching_runtime_selector_and_explicit_context(self):
        runtime, node = self.evidence({'kubernetes.io/hostname': 'example-gpu', 'sentinel.dev/role': 'gpu'})
        with patch.object(controller, 'run', side_effect=[json.dumps(runtime), json.dumps(node)]) as call:
            controller.verify_gpu_runtime(profile())
            self.assertEqual(call.call_count, 2)
            for invocation in call.call_args_list:
                command = invocation.args[0]
                self.assertIn('--context=example-dell', command)
                self.assertIn('--kubeconfig=C:/Private/example-kubeconfig', command)
                self.assertEqual(command[4], 'get')
                self.assertTrue(invocation.kwargs['capture'])

    def test_no_selector_does_not_restrict_gpu_placement(self):
        for selector in (None, {}):
            with self.subTest(selector=selector):
                runtime, node = self.evidence(selector)
                with patch.object(controller, 'run', side_effect=[json.dumps(runtime), json.dumps(node)]):
                    controller.verify_gpu_runtime(profile())

    def test_runtime_selector_excluding_gpu_node_blocks(self):
        for selector in ({'kubernetes.io/hostname': 'another-node'}, {'missing-label': 'required'}):
            with self.subTest(selector=selector):
                runtime, node = self.evidence(selector)
                with patch.object(controller, 'run', side_effect=[json.dumps(runtime), json.dumps(node)]):
                    with self.assertRaisesRegex(controller.ConfigError, 'scheduling excludes'):
                        controller.verify_gpu_runtime(profile())

    def test_wrong_handler_or_object_identity_blocks(self):
        for target, key, value in (('runtime', 'handler', 'runc'), ('runtime', 'name', 'other-class'),
                                   ('node', 'name', 'other-node')):
            with self.subTest(target=target, key=key):
                runtime, node = self.evidence()
                obj = runtime if target == 'runtime' else node
                if key == 'name': obj['metadata']['name'] = value
                else: obj[key] = value
                with patch.object(controller, 'run', side_effect=[json.dumps(runtime), json.dumps(node)]):
                    with self.assertRaises(controller.ConfigError):
                        controller.verify_gpu_runtime(profile())

    def test_missing_runtime_class_stops_before_initialization(self):
        with patch.dict(controller.os.environ, {}, clear=True), patch.object(controller, 'check_state'), \
                patch.object(controller, 'verify_context'), \
                patch.object(controller, 'run', side_effect=controller.ConfigError('kubectl failed')) as call, \
                patch.object(controller.subprocess, 'run') as subprocess_call:
            with self.assertRaises(controller.ConfigError):
                controller.terraform_plan(profile(), Path('/unused'))
            self.assertEqual(call.call_count, 1)
            self.assertEqual(call.call_args.args[0][0], 'kubectl')
            subprocess_call.assert_not_called()

    def test_windows_cluster_skips_gpu_query(self):
        p = profile(); p['metadata']['name'] = 'hyperv'
        with patch.object(controller, 'run') as call:
            controller.verify_gpu_runtime(p)
            call.assert_not_called()


class AgentIdentityPreflight(unittest.TestCase):
    fingerprint = 'SHA256:' + 'A' * 43

    def setup_identity(self, folder):
        public = Path(folder) / 'identity.pub'
        public.write_text('ssh-ed25519 AAAA synthetic-test\n', encoding='ascii')
        return {'authentication': 'agent', 'publicKeyPath': str(public),
                'agentSocket': str(Path(folder) / 'agent.sock')}

    def test_file_identity_does_not_query_agent(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(controller.subprocess, 'run') as call:
            key = Path(tmp) / 'key'
            key.write_text('synthetic file; no key parsing occurs here')
            controller.verify_ssh_identity({'privateKeyPath': str(key)})
            call.assert_not_called()

    def test_missing_socket_stops_before_key_or_agent_commands(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(controller.subprocess, 'run') as call:
            ssh = self.setup_identity(tmp)
            with self.assertRaisesRegex(controller.ConfigError, 'socket is unavailable'):
                controller.verify_ssh_identity(ssh)
            call.assert_not_called()

    def test_regular_file_cannot_replace_agent_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'not-a-socket'
            path.write_text('synthetic')
            with self.assertRaisesRegex(controller.ConfigError, 'socket is unavailable'):
                controller.existing_agent_socket(path)

    def test_matching_agent_identity_uses_explicit_socket_without_echoing_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            ssh = self.setup_identity(tmp)
            with patch.object(controller, 'existing_agent_socket', return_value=Path(ssh['agentSocket'])), \
                    patch.object(controller, 'run', return_value=f'256 {self.fingerprint} synthetic (ED25519)\n') as keygen, \
                    patch.object(controller.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=f'256 {self.fingerprint} loaded (ED25519)\n')) as agent:
                controller.verify_ssh_identity(ssh)
                self.assertEqual(keygen.call_args.args[0], ['ssh-keygen', '-l', '-E', 'sha256', '-f', ssh['publicKeyPath']])
                self.assertEqual(agent.call_args.args[0], ['ssh-add', '-l', '-E', 'sha256'])
                self.assertEqual(agent.call_args.kwargs['env']['SSH_AUTH_SOCK'], ssh['agentSocket'])
                self.assertTrue(agent.call_args.kwargs['capture_output'])

    def test_locked_empty_or_mismatched_agent_stops_with_useful_redacted_message(self):
        for code, stdout in ((1, 'The agent has no identities.'), (2, ''),
                             (0, '256 SHA256:' + 'B' * 43 + ' other (ED25519)\n')):
            with self.subTest(code=code, stdout=stdout), tempfile.TemporaryDirectory() as tmp:
                ssh = self.setup_identity(tmp)
                with patch.object(controller, 'existing_agent_socket', return_value=Path(ssh['agentSocket'])), \
                        patch.object(controller, 'run', return_value=f'256 {self.fingerprint} synthetic (ED25519)\n'), \
                        patch.object(controller.subprocess, 'run', return_value=SimpleNamespace(returncode=code, stdout=stdout)):
                    with self.assertRaisesRegex(controller.ConfigError, 'unlock KeePass') as raised:
                        controller.verify_ssh_identity(ssh)
                    self.assertNotIn(self.fingerprint, str(raised.exception))

    def test_agent_mode_rejects_private_key_file_before_any_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            ssh = self.setup_identity(tmp)
            Path(ssh['publicKeyPath']).write_text('-----BEGIN OPENSSH PRIVATE KEY-----\nsynthetic\n', encoding='ascii')
            with patch.object(controller, 'existing_agent_socket', return_value=Path(ssh['agentSocket'])), \
                    patch.object(controller.subprocess, 'run') as call:
                with self.assertRaisesRegex(controller.ConfigError, 'single public key'):
                    controller.verify_ssh_identity(ssh)
                call.assert_not_called()


class ControllerClusterVerification(unittest.TestCase):
    def evidence(self):
        p = profile()
        spec = p['spec']
        nodes = [{'metadata': {'name': item['name']}, 'status': {
            'nodeInfo': {'kubeletVersion': spec['kubernetes']['version']},
            'conditions': [{'type': 'Ready', 'status': 'True'}],
            'addresses': [{'type': 'InternalIP', 'address': item['ip']}],
        }} for item in spec['nodes']]
        networks = f"networking:\n  podSubnet: {spec['network']['podCIDR']}\n  serviceSubnet: {spec['network']['serviceCIDR']}\n"
        runtime = {'kind': 'RuntimeClass', 'metadata': {'name': 'nvidia'}, 'handler': 'nvidia',
                   'scheduling': {'nodeSelector': {'kubernetes.io/hostname': 'example-gpu'}}}
        gpu = {'kind': 'Node', 'metadata': {'name': 'example-gpu', 'labels': {'kubernetes.io/hostname': 'example-gpu'}}}
        return p, [json.dumps({'metadata': {'uid': spec['terraform']['clusterUID']}}), 'ok\n',
                   json.dumps({'items': nodes}), json.dumps({'data': {'ClusterConfiguration': networks}}),
                   json.dumps(runtime), json.dumps(gpu)]

    def test_existing_cluster_verifies_through_explicit_controller_context_without_ssh(self):
        p, responses = self.evidence()
        with patch.object(controller, 'verify_context_binding'), patch.object(controller, 'run', side_effect=responses) as run, \
                patch.object(controller, 'ansible_check') as guests:
            result = controller.verify_cluster(p)
            self.assertEqual(result['status'], 'CLUSTER_VERIFIED')
            self.assertFalse(result['guestSudoUsed'])
            self.assertIn('gpuRuntimeClass', result['scope'])
            guests.assert_not_called()
            self.assertEqual(run.call_count, 6)
            for call in run.call_args_list:
                argv = call.args[0]
                self.assertEqual(argv[0], 'kubectl')
                self.assertEqual(argv[4], 'get')
                self.assertIn('--kubeconfig=C:/Private/example-kubeconfig', argv)
                self.assertIn('--context=example-dell', argv)
                self.assertTrue(call.kwargs['capture'])

    def test_wrong_uid_blocks_before_reading_members(self):
        p, responses = self.evidence()
        responses[0] = json.dumps({'metadata': {'uid': 'wrong-cluster'}})
        with patch.object(controller, 'verify_context_binding'), patch.object(controller, 'run', side_effect=responses) as run:
            with self.assertRaisesRegex(controller.ConfigError, 'cluster identity'):
                controller.verify_cluster(p)
            self.assertEqual(run.call_count, 1)

    def test_missing_duplicate_unready_wrong_ip_or_wrong_version_member_is_rejected(self):
        for change in ('missing', 'duplicate', 'not-ready', 'address', 'version'):
            with self.subTest(change=change):
                p, responses = self.evidence()
                nodes = json.loads(responses[2])['items']
                if change == 'missing': nodes.pop()
                elif change == 'duplicate': nodes[2] = nodes[1]
                elif change == 'not-ready': nodes[2]['status']['conditions'][0]['status'] = 'False'
                elif change == 'address': nodes[2]['status']['addresses'][0]['address'] = '203.0.113.1'
                else: nodes[2]['status']['nodeInfo']['kubeletVersion'] = 'v0.0.1'
                responses[2] = json.dumps({'items': nodes})
                with patch.object(controller, 'verify_context_binding'), patch.object(controller, 'run', side_effect=responses) as run:
                    with self.assertRaises(controller.ConfigError): controller.verify_cluster(p)
                    self.assertEqual(run.call_count, 3)

    def test_mismatched_cluster_network_stops_before_gpu_query(self):
        p, responses = self.evidence()
        responses[3] = json.dumps({'data': {'ClusterConfiguration': 'networking:\n  podSubnet: 203.0.113.0/24\n'}})
        with patch.object(controller, 'verify_context_binding'), patch.object(controller, 'run', side_effect=responses) as run:
            with self.assertRaisesRegex(controller.ConfigError, 'pod/service networks'):
                controller.verify_cluster(p)
            self.assertEqual(run.call_count, 4)

    def test_verify_cli_does_not_call_guest_readiness(self):
        argv = ['sentinel.py', 'verify', '--config-repo', '/private/config', '--revision', 'a' * 40,
                '--environment', 'dell', '--output', '/private/output']
        with patch.object(controller.sys, 'argv', argv), patch.object(controller, 'load_profile', return_value=profile()), \
                patch.object(controller, 'write_bundle'), patch.object(controller, 'verify_cluster', return_value={
                    'status': 'CLUSTER_VERIFIED', 'guestSudoUsed': False}) as verify, \
                patch.object(controller, 'ansible_check') as guests, redirect_stdout(io.StringIO()) as stdout:
            controller.main()
            verify.assert_called_once()
            guests.assert_not_called()
            self.assertFalse(json.loads(stdout.getvalue())['guestSudoUsed'])

    def test_credentials_are_only_for_readiness_and_are_mutually_exclusive(self):
        base = ['sentinel.py', 'verify', '--config-repo', '/private/config', '--revision', 'a' * 40,
                '--environment', 'dell']
        for options in (['--with-credentials'], ['--ask-become-pass'], ['--with-credentials', '--ask-become-pass']):
            with self.subTest(options=options), patch.object(controller.sys, 'argv', base + options), \
                    patch.object(controller, 'load_profile') as load, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised: controller.main()
                self.assertEqual(raised.exception.code, 2)
                load.assert_not_called()


@unittest.skipUnless(os.name == 'posix', 'Guest controller runs on Linux/WSL')
class GuestCredentialPreparation(unittest.TestCase):
    def setup_profile(self, folder, helper=False):
        p = profile()
        trust = Path(folder) / 'known_hosts'
        trust.write_text('synthetic trust, command mocked')
        p['spec']['ssh']['knownHostsPath'] = str(trust)
        if helper:
            source = Path(folder) / 'private-helper.yml'
            source.write_text('- hosts: sentinel_sandbox\n  gather_facts: false\n  tasks: []\n')
            p['spec']['ssh'].update(credentialPlaybookPath=str(source),
                                   credentialPlaybookSHA256=hashlib.sha256(source.read_bytes()).hexdigest())
        return p

    def ansible_call(self, run):
        calls = [item for item in run.call_args_list if item.args[0][0] == 'ansible-playbook']
        self.assertEqual(len(calls), 1)
        return calls[0].args[0]

    def test_default_password_sudo_profile_reports_ssh_scope_and_skips_sudo(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.setup_profile(tmp)
            with patch.object(controller, 'verify_ssh_identity'), patch.object(controller, 'run') as run:
                result = controller.ansible_check(p, Path(tmp))
            self.assertFalse(result['sudoVerified'])
            self.assertEqual(result['scope'], ['ssh', 'hostname', 'network', 'python'])
            command = self.ansible_call(run)
            self.assertIn(json.dumps({'sentinel_check_privilege': False}), command)
            self.assertNotIn('--ask-become-pass', command)
            self.assertEqual(Path(command[-1]).name, '00-readiness.yml')

    def test_passwordless_and_explicit_prompt_readiness_check_sudo(self):
        for passwordless, prompt in ((True, False), (False, True)):
            with self.subTest(passwordless=passwordless, prompt=prompt), tempfile.TemporaryDirectory() as tmp:
                p = self.setup_profile(tmp)
                p['spec']['ssh']['requirePasswordlessSudo'] = passwordless
                with patch.object(controller, 'verify_ssh_identity'), patch.object(controller, 'run') as run:
                    result = controller.ansible_check(p, Path(tmp), ask_become_pass=prompt)
                self.assertTrue(result['sudoVerified'])
                command = self.ansible_call(run)
                self.assertIn(json.dumps({'sentinel_check_privilege': True}), command)
                self.assertEqual('--ask-become-pass' in command, prompt)

    def test_pinned_helper_and_readiness_share_one_private_wrapper_invocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.setup_profile(tmp, helper=True)
            source = Path(p['spec']['ssh']['credentialPlaybookPath'])
            with patch.object(controller, 'verify_ssh_identity'), patch.object(controller, 'run') as run:
                result = controller.ansible_check(p, Path(tmp), with_credentials=True)
            self.assertTrue(result['sudoVerified'])
            command = self.ansible_call(run)
            wrapper = json.loads(Path(command[-1]).read_text())
            self.assertEqual(len(wrapper), 2)
            snapshot = Path(wrapper[0]['ansible.builtin.import_playbook'])
            self.assertEqual(snapshot.read_bytes(), source.read_bytes())
            self.assertEqual(snapshot.stat().st_mode & 0o077, 0)
            self.assertEqual(Path(wrapper[1]['ansible.builtin.import_playbook']).name, '00-readiness.yml')
            self.assertNotIn('--ask-become-pass', command)

    def test_changed_helper_is_rejected_before_guest_or_credential_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.setup_profile(tmp, helper=True)
            Path(p['spec']['ssh']['credentialPlaybookPath']).write_text('changed helper')
            with patch.object(controller, 'verify_ssh_identity') as identity, patch.object(controller, 'run') as run:
                with self.assertRaisesRegex(controller.ConfigError, 'pinned SHA256'):
                    controller.ansible_check(p, Path(tmp), with_credentials=True)
                identity.assert_not_called()
                run.assert_not_called()
            self.assertFalse((Path(tmp) / 'credential-preparation.yml').exists())

    def test_helper_is_never_used_without_explicit_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.setup_profile(tmp, helper=True)
            with patch.object(controller, 'verify_ssh_identity'), patch.object(controller, 'run') as run, \
                    patch.object(controller, 'prepare_credential_playbook') as prepare:
                controller.ansible_check(p, Path(tmp))
                prepare.assert_not_called()
                self.ansible_call(run)

if __name__=='__main__':unittest.main()
