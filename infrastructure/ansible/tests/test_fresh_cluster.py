"""Offline profile, identity and approval checks; never contact guests."""
import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
import unittest
from unittest.mock import patch
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fresh_cluster as fresh
REVISION = 'a' * 40


def profile():
    return yaml.safe_load((Path(__file__).resolve().parents[2] / 'config/fixtures/hyperv.example.yaml').read_text())


def binding(worker=False, selected=None, provenance=False):
    selected = selected or profile()
    node = next(n for n in selected['spec']['nodes'] if n['role'] == ('worker' if worker else 'control-plane'))
    manifest = dict(schema=3, purpose='sentinel-fresh-cluster-v1', node=node['name'],
                    privateIP=node['ip'], managementMAC=node['managementMAC'], privateMAC=node['privateMAC'],
                    kubernetesInstall=False, nonce=('b' if worker else 'a') * 64,
                    sourceImageSHA256=selected['spec']['provisioning']['image']['sha256'],
                    vmId='11111111-1111-4111-8111-11111111111' + ('2' if worker else '1'))
    if provenance: manifest.update(configRevision=REVISION, profileSHA256=fresh.profile_sha256(selected))
    wire = b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + bytes([2 if worker else 1]) * 32
    line = node['ip'] + ' ssh-ed25519 ' + base64.b64encode(wire).decode() + '\n'
    return fresh.validate_binding(selected, REVISION, node['name'], manifest, line)


class FreshClusterTests(unittest.TestCase):
    def test_legacy_schema3_and_new_provenance_stay_bound_to_selected_profile(self):
        for provenance in (False, True):
            fresh.validate_pair(profile(), [binding(provenance=provenance), binding(True, provenance=provenance)])
        original = binding(provenance=True)
        fresh.validate_binding(profile(), 'b' * 40, original['node'], original, original['trustedLine'])
        for field, value in (('configRevision', 'main'), ('profileSHA256', 'not-a-digest')):
            changed = dict(original, **{field: value})
            with self.assertRaisesRegex(fresh.Blocked, 'provenance'):
                fresh.validate_binding(profile(), REVISION, changed['node'], changed, changed['trustedLine'])
        del original['profileSHA256']
        with self.assertRaisesRegex(fresh.Blocked, 'provenance'):
            fresh.validate_binding(profile(), REVISION, original['node'], original, original['trustedLine'])

    def test_manifest_scope_image_mac_and_vm_identity_changes_block(self):
        original = binding()
        for field, value in [('purpose', 'old'), ('schema', 2), ('kubernetesInstall', 0),
                             ('privateIP', '192.0.2.99'), ('managementMAC', '02FFFFFF0000'),
                             ('sourceImageSHA256', 'f' * 64), ('vmId', '00000000-0000-0000-0000-000000000000')]:
            changed = dict(original, **{field: value})
            with self.subTest(field=field), self.assertRaises((fresh.Blocked, ValueError)):
                fresh.validate_binding(profile(), REVISION, changed['node'], changed, changed['trustedLine'])

    def test_pair_requires_distinct_nonce_vm_host_key_and_matching_image(self):
        for field in ('nonce', 'vmId'):
            first, second = binding(), binding(True)
            second[field] = first[field]
            with self.assertRaises(fresh.Blocked): fresh.validate_pair(profile(), [first, second])
        first, second = binding(), binding(True)
        second['trustedLine'] = second['privateIP'] + ' ' + ' '.join(first['trustedLine'].split()[1:]) + '\n'
        with self.assertRaises(fresh.Blocked): fresh.validate_pair(profile(), [first, second])
        second = binding(True)
        second['sourceImageSHA256'] = 'f' * 64
        with self.assertRaises(fresh.Blocked): fresh.validate_pair(profile(), [first, second])
        with self.assertRaises(fresh.Blocked): fresh.validate_pair(profile(), [first])

    def test_trust_rejects_multiple_foreign_and_wrong_algorithm_records(self):
        original = binding()
        for line in (original['trustedLine'] * 2, original['trustedLine'].replace('192.0.2.10', '192.0.2.99'),
                     original['trustedLine'].replace('ssh-ed25519', 'ssh-rsa')):
            with self.assertRaises(fresh.Blocked):
                fresh.validate_binding(profile(), REVISION, original['node'], original, line)

    def test_approvals_cannot_cross_stages(self):
        for stage in fresh.STAGES:
            if stage in fresh.READ_ONLY:
                fresh.require_approval(stage, None)
                with self.assertRaises(fresh.Blocked): fresh.require_approval(stage, 'FRESH_BASELINE')
            else:
                for token in (None, 'wrong', 'FRESH_CREATE_CONTROL_PLANE'):
                    with self.assertRaises(fresh.Blocked): fresh.require_approval(stage, token)
                fresh.require_approval(stage, 'FRESH_' + stage.upper().replace('-', '_'))

    def test_inventory_and_stage_inputs_follow_different_profile_without_source_edits(self):
        p = profile()
        p['spec']['nodes'][0]['name'] = 'another-controller'
        p['spec']['nodes'][1]['name'] = 'another-worker'
        p['spec']['ssh'].update(user='operator', privateKeyPath='/home/operator/keys/cluster-key')
        p['spec']['network']['privateInterface'] = 'private1'
        p['spec']['kubernetes'].update(version='v1.38.1', packageVersion='1.38.1-2.1', containerdVersion='2.3.1-1')
        p['spec']['provisioning']['networkTestImage'] = 'example.invalid/diagnostic:2.0'
        inventory = fresh.build_inventory(p, [binding(selected=p), binding(True, p)], PurePosixPath('/home/operator/run/trust'))
        groups = inventory['all']['children']['sentinel_sandbox']['children']
        self.assertEqual(set(groups['sentinel_control_plane']['hosts']), {'another-controller'})
        host = groups['sentinel_workers']['hosts']['another-worker']
        self.assertEqual(host['ansible_user'], 'operator')
        self.assertEqual(host['ansible_ssh_private_key_file'], p['spec']['ssh']['privateKeyPath'])
        for option in ('StrictHostKeyChecking=yes', 'GlobalKnownHostsFile=/dev/null', 'IdentityAgent=none', 'ForwardAgent=no'):
            self.assertIn(option, host['ansible_ssh_common_args'])
        values = fresh.stage_variables(p, 'packages', Path('/private/run'))
        self.assertEqual(values['sentinel_expected_cp'], 'another-controller')
        self.assertEqual(values['sentinel_private_interface'], 'private1')
        self.assertEqual(values['sentinel_k8s_version'], '1.38.1-2.1')
        self.assertEqual(values['sentinel_expected_containerd'], '2.3.1-1')
        self.assertEqual(values['sentinel_netcheck_image'], 'example.invalid/diagnostic:2.0')

    def test_missing_private_revision_prevents_runtime(self):
        with patch.object(sys, 'argv', ['fresh_cluster.py', '--stage', 'readiness']), patch.object(fresh, 'load_bindings') as load:
            with self.assertRaises(SystemExit): fresh.main()
            load.assert_not_called()

    def test_real_playbooks_are_not_rewritten_and_identity_gate_covers_all_stages(self):
        import ast
        for stage, path in fresh.STAGES.items():
            source = (fresh.PLAYBOOKS / path).read_text()
            self.assertIsInstance(yaml.safe_load(fresh.render_playbook(stage, source)), list)
            self.assertEqual(fresh.render_playbook(stage, source), source)
        with self.assertRaises(fresh.Blocked): fresh.render_playbook('unknown', '---')
        plays = yaml.safe_load((fresh.PLAYBOOKS / '05-fresh-identity.yml').read_text())
        checks = plays[0]['tasks'][0]['ansible.builtin.assert']['that']
        allowed = next(check for check in checks if check.startswith('sentinel_fresh_stage in '))
        self.assertEqual(set(ast.literal_eval(allowed.split(' in ', 1)[1])), set(fresh.STAGES))
        for task in plays[1]['tasks']:
            self.assertIn('reboot-test', ast.literal_eval(task['when'].split(' in ', 1)[1]))

    def flannel(self):
        return yaml.safe_dump_all([
            {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'kube-flannel-cfg'},
             'data': {'net-conf.json': json.dumps({'Network': '10.244.0.0/16', 'Backend': {'Type': 'vxlan'}})}},
            {'apiVersion': 'apps/v1', 'kind': 'DaemonSet', 'metadata': {'name': 'kube-flannel-ds'},
             'spec': {'template': {'spec': {'containers': [{'name': 'kube-flannel',
                 'image': 'ghcr.io/flannel-io/flannel:v0.28.10', 'args': ['--ip-masq', '--kube-subnet-mgr']}]}}}}
        ], sort_keys=False).encode()

    def test_flannel_uses_profile_network_interface_and_preserves_upstream(self):
        p = profile()
        payload = self.flannel()
        rendered = fresh.render_flannel(p, payload, hashlib.sha256(payload).hexdigest())
        docs = list(yaml.safe_load_all(rendered))
        self.assertEqual(json.loads(docs[0]['data']['net-conf.json'])['Network'], p['spec']['network']['podCIDR'])
        self.assertIn('--iface=example0', docs[1]['spec']['template']['spec']['containers'][0]['args'])
        self.assertIn(b'10.244.0.0/16', payload)
        self.assertNotEqual(hashlib.sha256(rendered).hexdigest(), hashlib.sha256(payload).hexdigest())

    def test_flannel_wrong_hash_version_and_existing_interface_are_rejected(self):
        payload = self.flannel()
        with self.assertRaises(fresh.Blocked): fresh.render_flannel(profile(), payload, '0' * 64)
        changed = payload.replace(b'--ip-masq', b'--iface=eth0')
        with self.assertRaises(fresh.Blocked): fresh.render_flannel(profile(), changed, hashlib.sha256(changed).hexdigest())
        p = profile()
        p['spec']['kubernetes']['flannelVersion'] = 'v0.99.1'
        with self.assertRaises(fresh.Blocked): fresh.render_flannel(p, payload, hashlib.sha256(payload).hexdigest())


if __name__ == '__main__': unittest.main()
