"""Shared strict YAML and immutable private-repository input loading."""
import re
import subprocess

import yaml

HEX_SHA = re.compile(r'^[a-fA-F0-9]{40}$')
ENV_NAME = re.compile(r'^[a-z][a-z0-9-]{0,39}$')
CONFIG_REMOTE_URLS = frozenset({
    'https://github.com/orzujon/sentinel-environment-config.git',
    'git@github.com:orzujon/sentinel-environment-config.git',
    'ssh://git@github.com/orzujon/sentinel-environment-config.git',
})


class ConfigError(ValueError):
    """A configuration error that is safe to display."""


class StrictLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, str) or key in result:
            raise ConfigError('YAML keys must be unique strings')
        result[key] = loader.construct_object(value_node, deep=True)
    return result


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def require_keys(obj, required, optional=(), label='section'):
    if not isinstance(obj, dict):
        raise ConfigError(f'{label} must be a mapping')
    if set(required) - obj.keys() or obj.keys() - set(required) - set(optional):
        raise ConfigError(f'{label} has missing or unsupported fields')
    return obj


def parse_yaml(source):
    if len(source.encode('utf-8')) > 65536:
        raise ConfigError('Configuration is larger than the permitted limit')
    try:
        return yaml.load(source, Loader=StrictLoader)
    except (yaml.YAMLError, RecursionError):
        raise ConfigError('Invalid YAML document') from None


def read_pinned_config(repo, revision, environment):
    """Read git objects only; working-tree edits and branch names cannot select inputs."""
    if not isinstance(environment, str) or not ENV_NAME.fullmatch(environment):
        raise ConfigError('Invalid environment name')
    if not isinstance(revision, str) or not HEX_SHA.fullmatch(revision):
        raise ConfigError('An immutable 40-character configuration revision is required')

    def git(*args):
        proc = subprocess.run(['git', '-C', str(repo), *args], capture_output=True,
                              text=True, encoding='utf-8', timeout=12, check=False)
        if proc.returncode:
            raise ConfigError('Cannot read the approved local config clone/revision')
        return proc.stdout.strip()

    if git('remote', 'get-url', 'origin') not in CONFIG_REMOTE_URLS:
        raise ConfigError('Configuration clone origin is not the approved private repository')
    if git('rev-parse', '--verify', revision + '^{commit}').lower() != revision.lower():
        raise ConfigError('Configuration revision must identify an immutable commit')
    return git('show', f'{revision}:environments/{environment}.yaml')
