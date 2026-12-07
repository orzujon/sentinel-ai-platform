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
