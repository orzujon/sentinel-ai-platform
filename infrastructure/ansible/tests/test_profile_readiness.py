"""Offline checks for exact guest addressing and profile-verification expressions."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

PLAYBOOKS = Path(__file__).resolve().parents[1] / 'playbooks'


class ExactGuestAddress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tasks = yaml.safe_load((PLAYBOOKS / '00-readiness.yml').read_text())[0]['tasks']
        cls.inspect = next(task for task in tasks if task['name'] == 'Inspect guest IPv4 addresses')
        cls.check = next(task for task in tasks if task['name'] == 'Require exact inventory address and optional profile network')
        cls.script = cls.check['ansible.builtin.command']['argv'][2]

    def inspect_network(self, address='192.0.2.10', interface='example0', prefix=24):
        return [{'ifname': 'lo', 'addr_info': [{'family': 'inet', 'local': '127.0.0.1', 'prefixlen': 8}]},
                {'ifname': interface, 'addr_info': [{'family': 'inet', 'local': address, 'prefixlen': prefix}]}]

    def run_check(self, observed, address='192.0.2.10', interface='', cidr=''):
        return subprocess.run([sys.executable, '-c', self.script, address, interface, cidr],
                              input=json.dumps(observed), capture_output=True, text=True)

    def test_reads_json_and_runs_without_mutation(self):
        self.assertEqual(self.inspect['ansible.builtin.command']['argv'], ['ip', '-j', '-4', 'addr', 'show'])
        self.assertFalse(self.inspect['changed_when'])
        self.assertFalse(self.check['changed_when'])
        self.assertEqual(self.check['ansible.builtin.command']['stdin'], '{{ sentinel_guest_ips.stdout }}')

    def test_legacy_inventory_accepts_exact_address_without_network_hints(self):
        result = self.run_check(self.inspect_network(interface='ens33', prefix=16))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_address_substring_cannot_pass_as_exact_address(self):
        result = self.run_check(self.inspect_network(address='192.0.2.100'))
        self.assertNotEqual(result.returncode, 0)

    def test_profile_requires_the_selected_address_on_selected_interface_and_prefix(self):
        result = self.run_check(self.inspect_network(), interface='example0', cidr='192.0.2.0/24')
        self.assertEqual(result.returncode, 0, result.stderr)
        for observed in (self.inspect_network(interface='wrong0'), self.inspect_network(prefix=16)):
            with self.subTest(observed=observed):
                self.assertNotEqual(self.run_check(observed, interface='example0', cidr='192.0.2.0/24').returncode, 0)

    def test_same_prefix_in_another_network_does_not_pass(self):
        result = self.run_check(self.inspect_network(), interface='example0', cidr='198.51.100.0/24')
        self.assertNotEqual(result.returncode, 0)

    def test_matching_address_on_another_interface_does_not_hide_mismatch(self):
        observed = self.inspect_network()
        observed.append({'ifname': 'selected0', 'addr_info': [{'family': 'inet', 'local': '198.51.100.10', 'prefixlen': 24}]})
        self.assertNotEqual(self.run_check(observed, interface='selected0', cidr='192.0.2.0/24').returncode, 0)

    def test_partial_optional_network_hints_are_checked_independently(self):
        self.assertEqual(self.run_check(self.inspect_network(), interface='example0').returncode, 0)
        self.assertEqual(self.run_check(self.inspect_network(), cidr='192.0.2.0/24').returncode, 0)
        self.assertNotEqual(self.run_check(self.inspect_network(), interface='other0').returncode, 0)

    def test_invalid_address_data_fails_closed(self):
        for observed in ({'not': 'a list'}, [{'ifname': 'example0', 'addr_info': [{'family': 'inet', 'local': 'invalid'}]}]):
            with self.subTest(observed=observed):
                self.assertNotEqual(self.run_check(observed).returncode, 0)


@unittest.skipUnless(shutil.which('ansible-playbook'), 'Ansible controller is not installed on this platform')
class ProfileVerificationExpressions(unittest.TestCase):
    """Execute only existing assert tasks on synthetic localhost evidence, never kubectl."""
    def evidence(self):
        names = ['example-cp', 'example-worker', 'example-gpu']
        addresses = dict(zip(names, ['192.0.2.10', '192.0.2.11', '192.0.2.12']))
        nodes = [{'metadata': {'name': name}, 'status': {
            'nodeInfo': {'kubeletVersion': 'v1.37.2'},
            'conditions': [{'type': 'Ready', 'status': 'True'}],
            'addresses': [{'type': 'InternalIP', 'address': addresses[name]}],
        }} for name in names]
        return {'sentinel_cluster': 'dell', 'sentinel_expected_nodes': names,
                'sentinel_expected_node_ips': addresses, 'sentinel_cluster_uid': 'synthetic-cluster-uid',
                'sentinel_kubernetes_version': 'v1.37.2', 'sentinel_pod_cidr': '10.202.0.0/16',
                'sentinel_service_cidr': '10.212.0.0/16',
                'identity': {'stdout': json.dumps({'metadata': {'uid': 'synthetic-cluster-uid'}})},
                'api': {'stdout': 'ok'}, 'nodes': {'stdout': json.dumps({'items': nodes})},
                'kubeadm': {'stdout': json.dumps({'data': {'ClusterConfiguration': yaml.safe_dump({
                    'networking': {'podSubnet': '10.202.0.0/16', 'serviceSubnet': '10.212.0.0/16'}})}})}}

    def run_assertions(self, evidence):
        play = copy.deepcopy(yaml.safe_load((PLAYBOOKS / '145-profile-verify.yml').read_text())[0])
        play.update(become=False, connection='local', vars=evidence)
        play['tasks'] = [task for task in play['tasks'] if 'ansible.builtin.assert' in task]
        self.assertTrue(play['tasks'])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            playbook = folder / 'verify.yml'
            inventory = folder / 'inventory.yml'
            config = folder / 'ansible.cfg'
            playbook.write_text(yaml.safe_dump([play], sort_keys=False))
            inventory.write_text(yaml.safe_dump({'all': {'children': {'sentinel_control_plane': {
                'hosts': {'example-cp': {'ansible_connection': 'local'}}}}}}))
            config.write_text('[defaults]\nretry_files_enabled=False\n')
            return subprocess.run(['ansible-playbook', '-i', str(inventory), str(playbook)],
                                  env=dict(os.environ, ANSIBLE_CONFIG=str(config), ANSIBLE_NOCOLOR='1'),
                                  capture_output=True, text=True, timeout=40)

    def test_three_node_profile_expressions_accept_matching_evidence(self):
        result = self.run_assertions(self.evidence())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_mismatched_identity_or_network_is_rejected(self):
        for field in ('sentinel_cluster_uid', 'sentinel_service_cidr'):
            with self.subTest(field=field):
                evidence = self.evidence()
                evidence[field] = 'mismatch'
                result = self.run_assertions(evidence)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Assertion failed', result.stdout)


if __name__ == '__main__':
    unittest.main()
