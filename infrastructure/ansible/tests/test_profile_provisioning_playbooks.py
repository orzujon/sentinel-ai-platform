"""Execute profile-driven playbook expressions and scripts without contacting guests."""
import base64
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment
import yaml


PLAYBOOKS = Path(__file__).resolve().parents[1] / 'playbooks'
ENV = NativeEnvironment(undefined=StrictUndefined, keep_trailing_newline=True)
ENV.filters.update({
    'from_json': json.loads, 'from_yaml': yaml.safe_load,
    'b64decode': lambda value: base64.b64decode(value).decode(),
    'difference': lambda left, right: [item for item in left if item not in right],
    'regex_escape': re.escape,
})
ENV.tests.update({
    'match': lambda value, pattern: re.match(pattern, value) is not None,
    'search': lambda value, pattern: re.search(pattern, value) is not None,
})


def plays(filename):
    return yaml.safe_load((PLAYBOOKS / filename).read_text(encoding='utf-8'))


def task(filename, name):
    return next(task for play in plays(filename) for task in play['tasks'] if task['name'] == name)


def render(value, variables):
    return ENV.from_string(value).render(variables)


def assertions(check, variables):
    return all(ENV.compile_expression(expression)(**variables) is True
               for expression in check['ansible.builtin.assert']['that'])


def profile_vars():
    # Deliberately different names, addresses, networks and versions; CP sorts last.
    return {
        'sentinel_expected_cp': 'z-control', 'sentinel_expected_worker': 'a-worker',
        'sentinel_expected_nodes': ['z-control', 'a-worker'],
        'sentinel_expected_node_ips': {'z-control': '192.0.2.40', 'a-worker': '192.0.2.41'},
        'groups': {'sentinel_sandbox': ['z-control', 'a-worker'],
                   'sentinel_control_plane': ['z-control'], 'sentinel_workers': ['a-worker']},
        'inventory_hostname': 'z-control', 'ansible_host': '192.0.2.40',
        'sentinel_pod_cidr': '10.203.0.0/16', 'sentinel_service_cidr': '10.213.0.0/16',
        'sentinel_kubernetes_version': 'v1.38.3', 'sentinel_k8s_version': '1.38.3-2.1',
        'sentinel_containerd_version': '2.3.1-0ubuntu1.4',
        'sentinel_expected_containerd': '2.3.1-0ubuntu1.4',
        'sentinel_fresh_stage': 'verify', 'sentinel_expected_nonce': 'a' * 64,
    }


class ProfileProvisioningPlaybooks(unittest.TestCase):
    def test_inventory_gate_accepts_renamed_profile_and_rejects_misbinding(self):
        check = task('05-fresh-identity.yml', 'Require exactly the new cluster inventory')
        variables = profile_vars()
        self.assertTrue(assertions(check, variables))
        for changes in ({'ansible_host': '192.0.2.99'},
                        {'sentinel_expected_cp': 'unexpected-control'},
                        {'sentinel_expected_nodes': ['z-control', 'unexpected-worker']},
                        {'sentinel_expected_node_ips': {'z-control': '192.0.2.40'}}):
            with self.subTest(changes=changes):
                self.assertFalse(assertions(check, variables | changes))

    def test_firstboot_schema_node_address_and_nonce_checks_are_preserved(self):
        check = task('05-fresh-identity.yml', 'Require independently pinned nonce and node identity')
        variables = profile_vars()
        seed = {'schema': 3, 'node': variables['inventory_hostname'],
                'ip': variables['ansible_host'], 'nonce': variables['sentinel_expected_nonce']}
        def evidence(value):
            return variables | {'fresh_seed': {'content': base64.b64encode(json.dumps(value).encode()).decode()}}
        self.assertTrue(assertions(check, evidence(seed)))
        self.assertTrue(check['no_log'])
        for field, value in [('schema', 2), ('node', 'unexpected'), ('ip', '192.0.2.99'), ('nonce', 'b' * 64)]:
            with self.subTest(field=field):
                self.assertFalse(assertions(check, evidence(seed | {field: value})))

    def test_post_init_gate_uses_selected_nodes_and_cluster_networks(self):
        check = task('05-fresh-identity.yml', 'Reject old clusters and unexpected node registrations')
        variables = profile_vars()
        cluster_config = {'networking': {'podSubnet': variables['sentinel_pod_cidr'],
                                         'serviceSubnet': variables['sentinel_service_cidr']}}
        variables.update(fresh_nodes={'stdout': json.dumps({'items': [
            {'metadata': {'name': name}} for name in variables['sentinel_expected_nodes']]})},
            fresh_cluster_config={'stdout': json.dumps({'data': {
                'ClusterConfiguration': yaml.safe_dump(cluster_config)}})})
        self.assertTrue(assertions(check, variables))
        for field in ('sentinel_expected_cp', 'sentinel_pod_cidr', 'sentinel_service_cidr'):
            with self.subTest(field=field):
                self.assertFalse(assertions(check, variables | {field: 'mismatch'}))
        unknown_node = {'stdout': json.dumps({'items': [{'metadata': {'name': 'z-control'}},
                                                       {'metadata': {'name': 'other-worker'}}]})}
        self.assertFalse(assertions(check, variables | {'fresh_nodes': unknown_node}))

    def test_route_overlap_script_checks_the_profile_networks(self):
        check = task('05-fresh-identity.yml', 'Reject existing guest route overlap before first cluster installation')
        command = check['ansible.builtin.command']['argv']
        variables = profile_vars()
        argv = [sys.executable, *[render(arg, variables) for arg in command[1:]]]
        for destination, expected in [('192.0.2.0/24', 0), ('10.203.2.0/24', 1), ('10.213.0.1/32', 1)]:
            with self.subTest(destination=destination):
                result = subprocess.run(argv, input=json.dumps([{'dst': 'default'}, {'dst': destination}]),
                                        text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_repository_and_exact_package_versions_follow_profile(self):
        variables = profile_vars()
        source = 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.38/deb/ /'
        repo = task('60-kubernetes-repository.yml', 'Register only the version-scoped Kubernetes repository')
        self.assertEqual(render(repo['ansible.builtin.copy']['content'], variables), source + '\n')
        key = task('60-kubernetes-repository.yml', 'Download the HTTPS Release key into Ansible memory only')
        self.assertEqual(render(key['ansible.builtin.uri']['url'], variables),
                         'https://pkgs.k8s.io/core:/stable:/v1.38/deb/Release.key')
        source_check = task('80-kubernetes-package-install.yml', 'Check source')
        self.assertTrue(assertions(source_check, variables | {'source': {'stdout': source}}))
        self.assertFalse(assertions(source_check, variables | {'source': {'stdout': source.replace('v1.38', 'v1.39')}}))
        install = task('80-kubernetes-package-install.yml', 'Install reviewed exact Kubernetes packages')
        expected = [name + '=1.38.3-2.1' for name in ('kubeadm', 'kubelet', 'kubectl')]
        self.assertEqual([render(value, variables) for value in install['ansible.builtin.apt']['name']], expected)
        simulate = task('80-kubernetes-package-install.yml', 'Simulate pinned installation')
        self.assertEqual([render(value, variables) for value in simulate['ansible.builtin.command']['argv'][-3:]], expected)

    def test_package_candidate_gate_rejects_wrong_revision_or_repository(self):
        check = task('80-kubernetes-package-install.yml', 'Assert exact signed candidate exists')
        variables = profile_vars()
        policy = '  Candidate: 1.38.3-2.1\n  500 https://pkgs.k8s.io/core:/stable:/v1.38/deb/ Packages\n'
        self.assertTrue(assertions(check, variables | {'item': {'stdout': policy}}))
        for wrong in (policy.replace('2.1', '2.10'), policy.replace('v1.38', 'v1.39')):
            self.assertFalse(assertions(check, variables | {'item': {'stdout': wrong}}))

    def test_kubeadm_configuration_has_selected_identity_networks_and_version(self):
        variables = profile_vars()
        template = plays('90-kubeadm-control-plane.yml')[1]['vars']['sentinel_kubeadm_config']
        init, cluster = list(yaml.safe_load_all(render(template, variables)))
        self.assertEqual(init['nodeRegistration']['name'], 'z-control')
        self.assertEqual(init['localAPIEndpoint']['advertiseAddress'], '192.0.2.40')
        self.assertEqual(cluster['kubernetesVersion'], 'v1.38.3')
        self.assertEqual(cluster['networking']['podSubnet'], '10.203.0.0/16')
        self.assertEqual(cluster['networking']['serviceSubnet'], '10.213.0.0/16')
        self.assertEqual(cluster['apiServer']['certSANs'], ['192.0.2.40'])

    def test_runtime_and_worker_version_checks_use_selected_revision(self):
        variables = profile_vars()
        install = task('20-containerd-baseline.yml', 'Install exact Ubuntu containerd revision without upgrading others')
        self.assertEqual(render(install['ansible.builtin.apt']['name'], variables), 'containerd=2.3.1-0ubuntu1.4')
        check = task('130-reconcile-worker.yml', 'Require matching worker Kubernetes installation')
        self.assertTrue(assertions(check, variables | {'package': {'stdout': '1.38.3-2.1'}}))
        self.assertFalse(assertions(check, variables | {'package': {'stdout': '1.38.3-2.10'}}))

    def test_reboot_order_is_explicit_and_independent_of_node_sort_order(self):
        reboot = plays('170-fresh-reboot-persistence.yml')
        self.assertEqual([play['hosts'] for play in reboot],
                         ['sentinel_sandbox', 'sentinel_workers', 'sentinel_control_plane'])
        self.assertEqual(reboot[1]['tasks'], reboot[2]['tasks'])
        for play in reboot[1:]:
            self.assertEqual(play['serial'], 1)
            self.assertTrue(play['any_errors_fatal'])
            ready = next(task for task in play['tasks'] if task['name'] ==
                         'Require recovered Kubernetes Node Ready before next guest reboot')
            self.assertEqual(render(ready['delegate_to'], profile_vars()), 'z-control')
            self.assertEqual(ready['until'], 'after_node_ready.rc == 0')
        gate = reboot[0]['tasks'][0]
        variables = profile_vars() | {'sentinel_fresh_stage': 'reboot-test'}
        self.assertTrue(assertions(gate, variables))
        self.assertFalse(assertions(gate, variables | {'ansible_host': '192.0.2.99'}))

    def test_no_profile_settings_have_implicit_network_or_version_fallbacks(self):
        filenames = ['05-fresh-identity.yml', '20-containerd-baseline.yml', '60-kubernetes-repository.yml',
                     '80-kubernetes-package-install.yml', '90-kubeadm-control-plane.yml',
                     '120-reconcile-flannel.yml', '130-reconcile-worker.yml', '140-cluster-validate.yml',
                     '150-active-network.yml', '170-fresh-reboot-persistence.yml']
        for filename in filenames:
            text = (PLAYBOOKS / filename).read_text(encoding='utf-8')
            with self.subTest(filename=filename):
                self.assertNotRegex(text, r"sentinel_(?:pod_cidr|service_cidr|kubernetes_version|k8s_version)\s*\|\s*default")
                self.assertNotRegex(text, r'\b(?:cp01|w01|10\.78\.0\.(?:30|31)|10\.245\.0\.0|10\.112\.0\.0|1\.37\.2|2\.2\.2-0ubuntu1\.2)\b')


if __name__ == '__main__':
    unittest.main()
