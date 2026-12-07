"""Immutable input and strict parsing checks without network access."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import source


class PrivateSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git('init')
        self.git('remote', 'add', 'origin', 'https://github.com/orzujon/sentinel-environment-config.git')
        (self.repo / 'environments').mkdir()
        self.path = self.repo / 'environments/hyperv.yaml'
        self.path.write_text('pinned: value\n', encoding='utf-8')
        self.git('add', 'environments/hyperv.yaml')
        self.git('-c', 'user.name=Synthetic Test', '-c', 'user.email=test@example.invalid', 'commit', '-m', 'Synthetic input')
        self.revision = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True, text=True).stdout.strip()

    def test_pinned_object_ignores_worktree_edits(self):
        self.path.write_text('uncommitted: edit\n', encoding='utf-8')
        self.assertEqual(source.read_pinned_config(self.repo, self.revision, 'hyperv'), 'pinned: value')

    def test_wrong_origin_is_rejected(self):
        self.git('remote', 'set-url', 'origin', 'https://example.invalid/other.git')
        with self.assertRaisesRegex(source.ConfigError, 'origin'):
            source.read_pinned_config(self.repo, self.revision, 'hyperv')

    def test_branch_names_short_shas_missing_objects_and_path_traversal_are_rejected(self):
        for revision in ('HEAD', 'main', self.revision[:8], '0' * 40, None):
            with self.subTest(revision=revision), self.assertRaises(source.ConfigError):
                source.read_pinned_config(self.repo, revision, 'hyperv')
        for name in ('../hyperv', 'hyperv.yaml', 'HyperV', ''):
            with self.assertRaises(source.ConfigError): source.read_pinned_config(self.repo, self.revision, name)

    def test_yaml_rejects_duplicates_unsafe_tags_and_oversized_inputs(self):
        for content in ('same: 1\nsame: 2\n', '!!python/object/apply:os.system [echo unsafe]', 'x' * 65537):
            with self.subTest(content=content[:20]), self.assertRaises(source.ConfigError): source.parse_yaml(content)


if __name__ == '__main__': unittest.main()
