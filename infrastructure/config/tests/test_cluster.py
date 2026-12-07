import copy
import importlib.util
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import yaml

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import cluster

def profile(name='dell'):
    return yaml.safe_load((ROOT/'fixtures'/f'{name}.example.yaml').read_text())

class ClusterContract(unittest.TestCase):
    def agent_profile(self):
        p = profile()
        ssh = p['spec']['ssh']
        ssh.pop('privateKeyPath')
        ssh.update(authentication='agent', publicKeyPath='/home/example/.ssh/dell.pub',
                   agentSocket='/home/example/.ssh/agent.sock')
        return p

    def test_legacy_file_identity_remains_supported_and_disables_ambient_agent(self):
        p = profile()
        hosts = cluster.render_inventory(p)['all']['children']['sentinel_sandbox']['children']['sentinel_control_plane']['hosts']
        self.assertEqual(hosts['example-cp']['ansible_ssh_private_key_file'], p['spec']['ssh']['privateKeyPath'])
        self.assertIn('IdentityAgent=none', hosts['example-cp']['ansible_ssh_common_args'])

    def test_agent_identity_is_public_selector_with_explicit_socket_and_strict_trust(self):
        p = self.agent_profile()
        hosts = cluster.render_inventory(p)['all']['children']['sentinel_sandbox']['children']['sentinel_control_plane']['hosts']
        host = hosts['example-cp']
        self.assertEqual(host['ansible_ssh_private_key_file'], p['spec']['ssh']['publicKeyPath'])
        args = host['ansible_ssh_common_args']
        for expected in ('IdentityAgent=/home/example/.ssh/agent.sock', 'IdentitiesOnly=yes',
                         'StrictHostKeyChecking=yes', 'ForwardAgent=no', 'PasswordAuthentication=no'):
            self.assertIn(expected, args)
        self.assertNotIn('privateKeyPath', p['spec']['ssh'])

    def test_agent_requires_public_key_and_socket_without_private_key(self):
        for missing in ('publicKeyPath', 'agentSocket'):
            p = self.agent_profile()
            p['spec']['ssh'].pop(missing)
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
        p = self.agent_profile()
        p['spec']['ssh']['privateKeyPath'] = '/home/example/.ssh/private'
        with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)

    def test_agent_socket_must_be_absolute_and_distinct(self):
        for socket in ('relative.sock', '/home/example/.ssh/dell.pub', '/home/example/.ssh/known_hosts'):
            p = self.agent_profile()
            p['spec']['ssh']['agentSocket'] = socket
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)

    def test_file_mode_rejects_agent_settings_and_unknown_mode(self):
        for field, value in (('agentSocket', '/home/example/.ssh/agent.sock'),
                             ('publicKeyPath', '/home/example/.ssh/dell.pub'), ('authentication', 'automatic')):
            p = profile()
            p['spec']['ssh'][field] = value
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)

    def test_credential_helper_requires_an_absolute_path_and_digest_together(self):
        p = profile()
        p['spec']['ssh'].update(credentialPlaybookPath='/home/example/private/credentials.yml', credentialPlaybookSHA256='a' * 64)
        self.assertEqual(cluster.validate_profile(p), p)
        for missing in ('credentialPlaybookPath', 'credentialPlaybookSHA256'):
            incomplete = copy.deepcopy(p)
            incomplete['spec']['ssh'].pop(missing)
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(incomplete)
        for field, value in (('credentialPlaybookPath', 'relative.yml'), ('credentialPlaybookSHA256', 'not-a-digest')):
            invalid = copy.deepcopy(p)
            invalid['spec']['ssh'][field] = value
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(invalid)

    def test_dell_advanced_vllm_choice_is_explicit_and_boolean(self):
        for value in (None, 'false', 0, 1):
            p = profile()
            p['spec']['terraform']['inputs']['enable_advanced_vllm'] = value
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
        p = profile()
        del p['spec']['terraform']['inputs']['enable_advanced_vllm']
        with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
        for enabled in (True, False):
            p = profile()
            p['spec']['terraform']['inputs']['enable_advanced_vllm'] = enabled
            self.assertEqual(cluster.validate_profile(p), p)

    def test_two_profiles_have_distinct_inventory_and_state(self):
        h,d=map(cluster.validate_profile,(profile('hyperv'),profile()))
        self.assertNotEqual(h['spec']['terraform']['statePath'],d['spec']['terraform']['statePath'])
        self.assertNotEqual(h['spec']['terraform']['stateLineage'],d['spec']['terraform']['stateLineage'])
        self.assertNotEqual(h['spec']['terraform']['clusterUID'],d['spec']['terraform']['clusterUID'])
        self.assertNotEqual(cluster.render_inventory(h),cluster.render_inventory(d))
    def test_external_gpu_is_expected_in_cluster_but_not_guest_management(self):
        p=profile(); inv=cluster.render_inventory(p)
        groups=inv['all']['children']['sentinel_sandbox']['children']
        self.assertNotIn('example-gpu',groups['sentinel_workers']['hosts'])
        self.assertIn('example-gpu',inv['all']['vars']['sentinel_expected_nodes'])
    def test_wrong_provider_and_state_root_are_rejected(self):
        for section,key,value in [('spec','provider','hyperv'),('terraform','root','windows')]:
            p=profile(); target=p['spec'] if section=='spec' else p['spec'][section]
            target[key]=value
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
    def test_network_overlaps_and_duplicate_ips_rejected(self):
        p=profile(); p['spec']['network']['podCIDR']=p['spec']['network']['nodeCIDR']
        with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
        p=profile(); p['spec']['nodes'][1]['ip']=p['spec']['nodes'][0]['ip']
        with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
    def test_inline_credentials_and_template_expressions_rejected(self):
        for key,value in [('apiKey','secret'),('appKey','secret'),('site','{{ lookup("pipe", "id") }}')]:
            p=profile(); p['spec']['terraform']['inputs']['datadog_values']['datadog'][key]=value
            with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
    def test_nonlocal_gpu_selection_rejected(self):
        p=profile(); p['spec']['terraform']['inputs']['gpu_node_name']='wrong-node'
        with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
    def test_vmware_url_cannot_contain_credentials(self):
        p=profile(); p['spec']['vmware']['endpoint']='https://admin:secret@example.invalid'
        with self.assertRaises(cluster.ConfigError): cluster.validate_profile(p)
    def test_custom_sudo_reference_preserved(self):
        p=profile();p['spec']['ssh']['becomeExe']='/usr/bin/sudo.example';p['spec']['nodes'][0]['sudoEntry']='/Example/host'
        host=cluster.render_inventory(p)['all']['children']['sentinel_sandbox']['children']['sentinel_control_plane']['hosts']['example-cp']
        self.assertEqual(host['ansible_become_exe'],'/usr/bin/sudo.example')
        self.assertEqual(host['sentinel_sudo_entry'],'/Example/host')
    def test_unknown_fields_rejected(self):
        p=profile();p['spec']['dangerous']='ignored?'
        with self.assertRaises(cluster.ConfigError):cluster.validate_profile(p)
    def test_local_source_cannot_be_used_as_private_revision(self):
        with self.assertRaises(cluster.ConfigError):cluster.load_profile(ROOT,'main','dell')
    def test_profile_reads_pinned_commit_and_ignores_worktree_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            def git(*args):
                return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()
            git('init')
            git('remote', 'add', 'origin', 'https://github.com/orzujon/sentinel-environment-config.git')
            (repo / 'environments').mkdir()
            path = repo / 'environments/dell.yaml'
            path.write_text(yaml.safe_dump(profile()), encoding='utf-8')
            git('add', 'environments/dell.yaml')
            git('-c', 'user.name=Offline Test', '-c', 'user.email=test@example.invalid', 'commit', '-m', 'Synthetic profile')
            revision = git('rev-parse', 'HEAD')
            path.write_text('invalid uncommitted edit', encoding='utf-8')
            self.assertEqual(cluster.load_profile(repo, revision, 'dell'), profile())
            with self.assertRaises(cluster.ConfigError): cluster.load_profile(repo, revision, 'hyperv')
    def test_bundle_private_outside_checkout_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(cluster,'_protect_directory') as protect:
            path=Path(tmp)/'bundle';b=cluster.write_bundle(profile(),'a'*40,path)
            protect.assert_called_once_with(path)
            self.assertFalse(b['deploymentPermitted'])
            self.assertEqual(set(b['filesSHA256']),{'profile.json','inventory.yml','vars.json','terraform.tfvars.json'})
            with self.assertRaises(cluster.ConfigError):cluster.write_bundle(profile(),'a'*40,path)
        with self.assertRaises(cluster.ConfigError):cluster.write_bundle(profile(),'a'*40,ROOT/'private-output')

if __name__=='__main__':unittest.main()
