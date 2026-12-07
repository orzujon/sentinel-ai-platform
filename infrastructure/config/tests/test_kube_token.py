from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kube_token


UID = "00000000-0000-4000-8000-000000000001"
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


class ExecCredentialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "synthetic-kubeconfig.yaml"
        self.config = {
            "apiVersion": "v1", "kind": "Config", "current-context": "target",
            "contexts": [
                {"name": "issuer", "context": {"cluster": "example", "user": "existing"}},
                {"name": "target", "context": {"cluster": "example", "user": "plugin"}}],
            "clusters": [{"name": "example", "cluster": {"server": "https://example.invalid"}}],
            "users": [{"name": "existing", "user": {"token": "synthetic-issuer-token"}},
                      {"name": "plugin", "user": {"exec": {"command": "unused"}}}]}
        self.write_config()
        self.response = {"apiVersion": "authentication.k8s.io/v1", "kind": "TokenRequest", "status": {
            "token": "synthetic.short-lived.token", "expirationTimestamp": "2030-01-01T01:00:00Z"}}
        self.clock = patch.object(kube_token, "utc_now", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.environ = patch.dict(kube_token.os.environ, {}, clear=True)
        self.environ.start()
        self.addCleanup(self.environ.stop)

    def write_config(self):
        self.path.write_text(yaml.safe_dump(self.config), encoding="utf-8")

    def result(self, response):
        return SimpleNamespace(returncode=0, stdout=json.dumps(response), stderr="")

    def responses(self):
        return [self.result({"metadata": {"uid": UID}}), self.result(self.response)]

    def issue(self):
        return kube_token.issue_credential(str(self.path), "issuer", "example-system", "example-sa", UID)

    def args(self):
        return ["--kubeconfig", str(self.path), "--issuer-context", "issuer", "--namespace", "example-system",
                "--service-account", "example-sa", "--expected-cluster-uid", UID]

    def test_success_pins_issuer_checks_uid_and_returns_actual_server_expiry(self):
        self.response["status"]["expirationTimestamp"] = "2030-01-01T02:30:00+01:00"
        original = self.path.read_bytes()
        with patch.object(kube_token.subprocess, "run", side_effect=self.responses()) as run:
            credential = self.issue()
        self.assertEqual(credential, {"apiVersion": kube_token.API_VERSION, "kind": "ExecCredential", "status": {
            "token": self.response["status"]["token"], "expirationTimestamp": "2030-01-01T01:30:00Z"}})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(run.call_count, 2)
        self.assertIn("--raw=/api/v1/namespaces/kube-system", run.call_args_list[0].args[0])
        self.assertEqual(run.call_args_list[1].args[0][4:],
                         ["create", "token", "example-sa", "--namespace=example-system", "--duration=1h", "-o", "json"])
        for call in run.call_args_list:
            self.assertIn("--kubeconfig=" + str(self.path), call.args[0])
            self.assertIn("--context=issuer", call.args[0])
            self.assertIn("--request-timeout=8s", call.args[0])
            self.assertTrue(call.kwargs["capture_output"])
            self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(call.kwargs["timeout"], 15)
            self.assertEqual(call.kwargs["env"][kube_token.ACTIVE_ENV], "1")

    def test_exec_issuer_rejected_even_with_other_credentials(self):
        self.config["users"][0]["user"]["exec"] = {"command": "must-not-run"}
        self.write_config()
        with patch.object(kube_token.subprocess, "run") as run:
            with self.assertRaisesRegex(kube_token.CredentialError, "not an exec"):
                self.issue()
            run.assert_not_called()

    def test_uid_mismatch_prevents_token_request(self):
        with patch.object(kube_token.subprocess, "run", return_value=self.result({"metadata": {"uid": "wrong"}})) as run:
            with self.assertRaisesRegex(kube_token.CredentialError, "UID does not match"):
                self.issue()
            self.assertEqual(run.call_count, 1)
            self.assertNotIn("create", run.call_args.args[0])

    def test_ambiguous_or_missing_issuer_rejected(self):
        for section, mutation in (("contexts", "duplicate"), ("users", "duplicate"), ("clusters", "missing")):
            with self.subTest(section=section), patch.object(kube_token.subprocess, "run") as run:
                saved = list(self.config[section])
                self.config[section] = saved + [saved[0]] if mutation == "duplicate" else []
                self.write_config()
                with self.assertRaises(kube_token.CredentialError):
                    self.issue()
                run.assert_not_called()
                self.config[section] = saved

    def test_duplicate_yaml_mapping_keys_rejected(self):
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write("current-context: issuer\n")
        with patch.object(kube_token.subprocess, "run") as run:
            with self.assertRaisesRegex(kube_token.CredentialError, "ambiguous mapping"):
                self.issue()
            run.assert_not_called()

    def test_recursive_invocation_rejected_and_parent_exec_info_not_forwarded(self):
        with patch.dict(kube_token.os.environ, {kube_token.ACTIVE_ENV: "1"}), patch.object(kube_token.subprocess, "run") as run:
            with self.assertRaisesRegex(kube_token.CredentialError, "Recursive"):
                self.issue()
            run.assert_not_called()
        with patch.dict(kube_token.os.environ, {"KUBERNETES_EXEC_INFO": "synthetic-parent-info"}), \
                patch.object(kube_token.subprocess, "run", side_effect=self.responses()) as run:
            self.issue()
            self.assertNotIn("KUBERNETES_EXEC_INFO", run.call_args.kwargs["env"])

    def test_invalid_or_expired_expiration_rejected(self):
        for expiry in (None, "not-a-date", "2030-01-01T01:00:00", "2030-02-31T00:00:00Z",
                       "2029-12-31T23:00:00Z", "2030-01-01T00:00:10Z"):
            with self.subTest(expiry=expiry):
                self.response["status"]["expirationTimestamp"] = expiry
                with patch.object(kube_token.subprocess, "run", side_effect=self.responses()):
                    with self.assertRaises(kube_token.CredentialError):
                        self.issue()

    def test_invalid_token_rejected(self):
        for token in (None, "", "contains whitespace", "secret\nsecond-line", "x" * 65537):
            with self.subTest(token_type=type(token).__name__):
                self.response["status"]["token"] = token
                with patch.object(kube_token.subprocess, "run", side_effect=self.responses()):
                    with self.assertRaisesRegex(kube_token.CredentialError, "invalid token"):
                        self.issue()

    def test_main_success_outputs_only_exec_credential(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(kube_token.subprocess, "run", side_effect=self.responses()), redirect_stdout(stdout), redirect_stderr(stderr):
            result = kube_token.main(self.args())
        self.assertEqual(result, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(json.loads(stdout.getvalue())["status"], self.response["status"])
        self.assertEqual(len(stdout.getvalue().splitlines()), 1)

    def test_subprocess_failures_never_expose_captured_secrets(self):
        marker = "SYNTHETIC-SECRET-DO-NOT-DISPLAY"
        failures = [SimpleNamespace(returncode=1, stdout=marker, stderr=marker),
                    subprocess.TimeoutExpired("kubectl", 15, output=marker, stderr=marker),
                    FileNotFoundError(marker)]
        for failure in failures:
            with self.subTest(failure_type=type(failure).__name__):
                stdout, stderr = io.StringIO(), io.StringIO()
                behavior = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
                with patch.object(kube_token.subprocess, "run", **behavior), redirect_stdout(stdout), redirect_stderr(stderr):
                    self.assertEqual(kube_token.main(self.args()), 1)
                self.assertEqual(stdout.getvalue(), "")
                self.assertNotIn(marker, stderr.getvalue())
                self.assertIn("BLOCKED:", stderr.getvalue())

    def test_invalid_names_prevent_any_subprocess(self):
        with patch.object(kube_token.subprocess, "run") as run:
            for namespace, account in (("-n=other", "example"), ("example", "--help")):
                with self.assertRaises(kube_token.CredentialError):
                    kube_token.issue_credential(str(self.path), "issuer", namespace, account, UID)
            run.assert_not_called()

    def test_token_request_failure_is_redacted_after_successful_uid_check(self):
        marker = "SYNTHETIC-TOKEN-IN-SERVER-ERROR"
        stdout, stderr = io.StringIO(), io.StringIO()
        responses = [self.result({"metadata": {"uid": UID}}), SimpleNamespace(returncode=1, stdout=marker, stderr=marker)]
        with patch.object(kube_token.subprocess, "run", side_effect=responses), redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(kube_token.main(self.args()), 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertNotIn(marker, stderr.getvalue())
        self.assertIn("Service-account token request failed", stderr.getvalue())

    def test_unexpected_response_never_outputs_token(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        self.response["kind"] = "Unexpected"
        with patch.object(kube_token.subprocess, "run", side_effect=self.responses()), redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(kube_token.main(self.args()), 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertNotIn(self.response["status"]["token"], stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
