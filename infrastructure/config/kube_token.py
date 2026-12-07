#!/usr/bin/env python3
"""Issue an in-memory service-account credential using an existing issuer context.

Configure this script as a kubeconfig exec plugin with apiVersion
client.authentication.k8s.io/v1 and interactiveMode: Never. The issuer must use
existing credentials, not an exec plugin. Nothing is cached or written to disk.

Protocol: https://kubernetes.io/docs/reference/access-authn-authz/authentication/#client-go-credential-plugins
TokenRequest: https://kubernetes.io/docs/reference/kubectl/generated/kubectl_create/kubectl_create_token/
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

import yaml


API_VERSION = "client.authentication.k8s.io/v1"
ACTIVE_ENV = "SENTINEL_KUBE_TOKEN_ACTIVE"
MAX_CONFIG_BYTES = 1024 * 1024
PROCESS_TIMEOUT = 15


class CredentialError(ValueError):
    """A safe error message that contains no credentials or subprocess output."""


class UniqueLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader, node):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, str) or key in result:
            raise CredentialError("Kubeconfig contains ambiguous mapping keys.")
        result[key] = loader.construct_object(value_node, deep=True)
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def _named_entry(document, section, name, field):
    entries = document.get(section)
    if not isinstance(entries, list) or not isinstance(name, str) or not name:
        raise CredentialError("Issuer context, user, or cluster is missing from kubeconfig.")
    matches = [entry for entry in entries if isinstance(entry, dict) and entry.get("name") == name]
    if len(matches) != 1 or not isinstance(matches[0].get(field), dict):
        raise CredentialError("Issuer context, user, or cluster is missing or ambiguous.")
    return matches[0][field]


def validate_issuer(kubeconfig, issuer_context):
    path = Path(kubeconfig)
    if not path.is_absolute():
        raise CredentialError("Use an absolute kubeconfig path.")
    if not issuer_context or any(ord(char) < 32 for char in issuer_context):
        raise CredentialError("Provide an explicit issuer context.")
    try:
        if not path.is_file() or path.stat().st_size > MAX_CONFIG_BYTES:
            raise CredentialError("Kubeconfig is unavailable or too large.")
        document = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=UniqueLoader)
    except (OSError, UnicodeError, yaml.YAMLError, RecursionError):
        raise CredentialError("Kubeconfig could not be read safely.") from None
    if not isinstance(document, dict):
        raise CredentialError("Kubeconfig must contain a configuration mapping.")
    context = _named_entry(document, "contexts", issuer_context, "context")
    user = _named_entry(document, "users", context.get("user"), "user")
    _named_entry(document, "clusters", context.get("cluster"), "cluster")
    if "exec" in user:
        raise CredentialError("Issuer context must use existing credentials, not an exec plugin.")
    return path


def _validate_inputs(namespace, service_account, expected_cluster_uid):
    label = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
    if len(namespace) > 63 or not re.fullmatch(label, namespace):
        raise CredentialError("Namespace must be a valid Kubernetes namespace name.")
    if len(service_account) > 253 or not re.fullmatch(label + r"(?:\." + label + r")*", service_account):
        raise CredentialError("Service account must be a valid Kubernetes service-account name.")
    try:
        if str(uuid.UUID(expected_cluster_uid)) != expected_cluster_uid:
            raise ValueError
    except (ValueError, AttributeError):
        raise CredentialError("Expected cluster UID must be an explicit UUID.") from None


def _kubectl_json(command, env, operation):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, encoding="utf-8", timeout=PROCESS_TIMEOUT,
                                check=False, env=env)
    except subprocess.TimeoutExpired:
        raise CredentialError(operation + " timed out; check the issuer context and API connection.") from None
    except (OSError, UnicodeError):
        raise CredentialError(operation + " could not run; check kubectl and the issuer context.") from None
    if result.returncode != 0:
        raise CredentialError(operation + " failed; check issuer access and its credentials.")
    try:
        document = json.loads(result.stdout)
    except (ValueError, TypeError):
        raise CredentialError(operation + " returned an invalid response.") from None
    if not isinstance(document, dict):
        raise CredentialError(operation + " returned an invalid response.")
    return document


def utc_now():
    return datetime.now(timezone.utc)


def _credential(response):
    if response.get("apiVersion") != "authentication.k8s.io/v1" or response.get("kind") != "TokenRequest":
        raise CredentialError("Token request returned an unexpected response type.")
    status = response.get("status")
    if not isinstance(status, dict):
        raise CredentialError("Token request did not return credential status.")
    token = status.get("token")
    if not isinstance(token, str) or len(token) > 65536 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise CredentialError("Token request returned an invalid token.")
    timestamp = status.get("expirationTimestamp")
    if not isinstance(timestamp, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", timestamp):
        raise CredentialError("Token request returned an invalid expiration time.")
    try:
        expiry = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        raise CredentialError("Token request returned an invalid expiration time.") from None
    if expiry <= utc_now() + timedelta(seconds=30):
        raise CredentialError("Token request returned an expired or nearly expired token.")
    # The API server may grant a different lifetime than the requested hour.
    return {"apiVersion": API_VERSION, "kind": "ExecCredential", "status": {
        "token": token, "expirationTimestamp": expiry.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}}


def issue_credential(kubeconfig, issuer_context, namespace, service_account, expected_cluster_uid):
    if os.environ.get(ACTIVE_ENV):
        raise CredentialError("Recursive credential invocation blocked; use a non-exec issuer context.")
    _validate_inputs(namespace, service_account, expected_cluster_uid)
    path = validate_issuer(kubeconfig, issuer_context)
    env = os.environ.copy()
    env[ACTIVE_ENV] = "1"
    env.pop("KUBERNETES_EXEC_INFO", None)
    command = ["kubectl", "--kubeconfig=" + str(path), "--context=" + issuer_context, "--request-timeout=8s"]
    cluster = _kubectl_json(command + ["get", "--raw=/api/v1/namespaces/kube-system"], env, "Cluster identity check")
    metadata = cluster.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("uid") != expected_cluster_uid:
        raise CredentialError("Cluster UID does not match; no token was requested.")
    response = _kubectl_json(command + ["create", "token", service_account, "--namespace=" + namespace,
                                       "--duration=1h", "-o", "json"], env, "Service-account token request")
    return _credential(response)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Return a short-lived Kubernetes exec credential using an existing issuer.")
    parser.add_argument("--kubeconfig", required=True)
    parser.add_argument("--issuer-context", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--service-account", required=True)
    parser.add_argument("--expected-cluster-uid", required=True)
    args = parser.parse_args(argv)
    try:
        credential = issue_credential(args.kubeconfig, args.issuer_context, args.namespace,
                                      args.service_account, args.expected_cluster_uid)
    except CredentialError as exc:
        print("BLOCKED: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(credential, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
