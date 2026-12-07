from pathlib import Path
import importlib.util
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parent))
from test_cluster import profile
spec=importlib.util.spec_from_file_location('sentinel_controller',HERE.parents[3]/'sentinel.py')
controller=importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)

class ControllerBinding(unittest.TestCase):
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
        with patch.object(controller,'existing_file'),patch.object(controller,'run',return_value=json.dumps({'metadata':{'uid':'another-cluster'}})) as call:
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

if __name__=='__main__':unittest.main()
