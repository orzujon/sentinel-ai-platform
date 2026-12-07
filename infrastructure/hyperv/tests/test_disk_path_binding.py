"""Offline WSL path binding checks; fake tools never invoke disk conversion."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'src' / 'prepare-disk-and-seed.sh'


@unittest.skipUnless(sys.platform.startswith('linux'), 'Bash and POSIX filesystem fixture')
class DiskBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.img'
        self.target = self.root / 'disk.vhdx'
        self.source.write_bytes(b'synthetic-image')
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.calls = self.root / 'calls'
        for name, text in {
            'wslpath': '#!/bin/bash\nprintf "C:/%s/%s\\n" "${BINDING_ROOT:-Fixture}" "$(basename -- "$2")"\n',
            'qemu-img': '#!/bin/bash\nprintf "%s\\n" "$1" >> "$TOOL_CALLS"\n',
        }.items():
            path = self.root / name
            path.write_text(text)
            path.chmod(0o700)
        self.env = {**os.environ, 'PATH': str(self.root)+os.pathsep+os.environ['PATH'], 'TOOL_CALLS': str(self.calls)}

    def run_disk(self):
        return subprocess.run(['bash', str(SCRIPT), 'disk', str(self.source), str(self.target), self.digest,
                               'C:/Fixture/source.img', 'C:/Fixture/disk.vhdx'], env=self.env,
                              capture_output=True, text=True, timeout=10)

    def test_valid_roundtrip_reaches_mocked_converter(self):
        result = self.run_disk()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('convert', self.calls.read_text())

    def test_wrong_mount_binding_blocks_before_converter(self):
        self.env['BINDING_ROOT'] = 'Unexpected'
        self.assertNotEqual(self.run_disk().returncode, 0)
        self.assertFalse(self.calls.exists())

    def test_existing_target_is_not_overwritten(self):
        self.target.write_bytes(b'preserve')
        self.assertNotEqual(self.run_disk().returncode, 0)
        self.assertEqual(self.target.read_bytes(), b'preserve')
        self.assertFalse(self.calls.exists())

    def test_wrong_source_digest_blocks_before_converter(self):
        self.digest = 'f'*64
        self.assertNotEqual(self.run_disk().returncode, 0)
        self.assertFalse(self.calls.exists())

    def test_symlink_source_is_rejected(self):
        actual = self.root/'actual.img'
        self.source.rename(actual)
        self.source.symlink_to(actual)
        self.assertNotEqual(self.run_disk().returncode, 0)
        self.assertFalse(self.calls.exists())
