from contextlib import redirect_stderr, redirect_stdout
import copy
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cluster


def profile():
    return yaml.safe_load((Path(__file__).resolve().parents[1] / 'fixtures/hyperv.example.yaml').read_text())


class ProvisioningContractTests(unittest.TestCase):
    def test_mac_normalization_matches_hyperv_without_changing_source(self):
        p = profile()
        for node in p['spec']['nodes']:
            node['managementMAC'] = node['managementMAC'].lower()
            node['privateMAC'] = node['privateMAC'].lower()
        original = copy.deepcopy(p)
        normalized = cluster.require_provisioning(p)
        self.assertEqual(p, original)
        for original_node, node in zip(p['spec']['nodes'], normalized['spec']['nodes']):
            self.assertEqual(node['managementMAC'], original_node['managementMAC'].upper())
            self.assertEqual(node['privateMAC'], original_node['privateMAC'].upper())

    def test_controller_state_must_match_linux_native_playbook_contract(self):
        for state_root in ('/var/private-state', '/mnt/c/private-state', '/home', '/home/example'):
            p = profile()
            p['spec']['provisioning']['controllerStateRoot'] = state_root
            with self.subTest(state_root=state_root), self.assertRaisesRegex(cluster.ConfigError, 'below /home'):
                cluster.require_provisioning(p)
        self.assertEqual(cluster.require_provisioning(profile()), profile())

    def test_old_profiles_remain_valid_for_existing_cluster_checks(self):
        p = profile()
        del p['spec']['provisioning']
        self.assertEqual(cluster.validate_profile(p), p)
        with self.assertRaisesRegex(cluster.ConfigError, 'provisioning section'): cluster.require_provisioning(p)

    def test_provisioning_is_explicit_two_node_file_identity_passwordless_contract(self):
        cluster.require_provisioning(profile())
        for mutation in ('third-node', 'password', 'external'):
            p = profile()
            if mutation == 'password': p['spec']['ssh']['requirePasswordlessSudo'] = False
            elif mutation == 'external': p['spec']['nodes'][1]['guestManagement'] = 'external'
            else:
                node = dict(p['spec']['nodes'][1], name='third', ip='192.0.2.12', managementMAC='02AABB000002', privateMAC='02AACC000002')
                p['spec']['nodes'].append(node)
            with self.subTest(mutation=mutation), self.assertRaises(cluster.ConfigError): cluster.require_provisioning(p)

    def test_paths_network_image_and_resource_mismatches_rejected(self):
        cases = [('controllerVmRoot', '/mnt/c/Other/VMs'), ('hostAddress', '192.0.2.10'),
                 ('hostAddress', '198.51.100.1'), ('dnsServers', ['127.0.0.1']),
                 ('networkTestImage', 'busybox:latest'), ('windowsPublicKeyPath', '/home/example/key.pub'),
                 ('hostMemoryReserveGB', True), ('flannelUpstreamSHA256', 'not-a-digest')]
        for key, value in cases:
            p = profile()
            p['spec']['provisioning'][key] = value
            with self.subTest(key=key), self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
        p = profile()
        p['spec']['provisioning']['image']['path'] = 'C:/Elsewhere/image.img'
        with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)

    def test_source_url_must_match_dated_build_and_contain_no_credentials(self):
        for url in ('https://user:secret@cloud-images.ubuntu.com/releases/26.04/release-20261016/image.img',
                    'https://cloud-images.ubuntu.com/releases/26.04/release-20260101/image.img'):
            p = profile()
            p['spec']['provisioning']['image']['sourceUrl'] = url
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)

    def test_emit_requires_pinned_source_and_never_accepts_offline_file(self):
        args = ['cluster.py', '--config-file', 'unused.yaml', '--environment', 'hyperv', '--emit-profile']
        with patch.object(sys, 'argv', args), redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit): cluster.main()
            self.assertEqual(output.getvalue(), '')

    def test_emit_pinned_profile_has_hash_of_exact_validated_fields(self):
        p = profile()
        args = ['cluster.py', '--config-repo', '/private/config', '--revision', 'a' * 40,
                '--environment', 'hyperv', '--emit-profile', '--require-provisioning']
        with patch.object(sys, 'argv', args), patch.object(cluster, 'load_profile', return_value=p) as load, \
                redirect_stdout(io.StringIO()) as output:
            cluster.main()
        emitted = json.loads(output.getvalue())
        resolved = emitted.pop('_resolved')
        self.assertEqual(emitted, p)
        self.assertEqual(resolved, {'configRevision': 'a' * 40, 'profileSHA256': cluster.profile_sha256(p)})
        load.assert_called_once_with('/private/config', 'a' * 40, 'hyperv')


if __name__ == '__main__': unittest.main()
