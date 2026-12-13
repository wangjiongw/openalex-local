import importlib
from pathlib import Path
from unittest.mock import Mock
import pytest

cfg = importlib.import_module('openalex_api.config')


def test_config_recovers_missing_read_without_falling_back_to_defaults(monkeypatch):
    read = Mock(side_effect=[FileNotFoundError(), '{"port": 8089, "api_keys": ["fixture"]}'])
    sleep = Mock()
    monkeypatch.setattr(Path, 'read_text', read)
    monkeypatch.setattr(cfg.time, 'sleep', sleep)
    value = cfg.config()
    assert value['port'] == 8089 and value['api_keys'] == ['fixture']
    assert read.call_count == 2
    sleep.assert_called_once_with(.05)


def test_persistently_missing_config_fails_after_bounded_retries(monkeypatch):
    read = Mock(side_effect=FileNotFoundError())
    sleep = Mock()
    monkeypatch.setattr(Path, 'read_text', read)
    monkeypatch.setattr(cfg.time, 'sleep', sleep)
    with pytest.raises(RuntimeError, match='unavailable'):
        cfg.config()
    assert read.call_count == 4 and sleep.call_count == 3


def test_malformed_config_is_not_retried(monkeypatch):
    read = Mock(return_value='{')
    monkeypatch.setattr(Path, 'read_text', read)
    with pytest.raises(ValueError):
        cfg.config()
    assert read.call_count == 1


@pytest.mark.parametrize('value', ['false', 0, None])
def test_authentication_flag_rejects_non_boolean_values(monkeypatch, value):
    import json
    monkeypatch.setattr(Path,'read_text',lambda _:json.dumps({'auth_required':value}))
    with pytest.raises(ValueError,match='auth_required must be a boolean'):
        cfg.config()


def test_cached_config_hits_cache_and_invalidates_on_atomic_write(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, 'ROOT', tmp_path)
    cfg.clear_config_cache()
    cfg.atomic_json(tmp_path / 'config/local.json', {'port': 8088, 'api_keys': ['k1'], 'config_cache_ttl': 60.0})
    first = cfg.cached_config()
    assert first['port'] == 8088
    # Mutating returned copy must not pollute cache
    first['port'] = 9999
    assert cfg.cached_config()['port'] == 8088
    # atomic_json invalidates cache immediately
    cfg.atomic_json(tmp_path / 'config/local.json', {'port': 8091, 'api_keys': ['k1'], 'config_cache_ttl': 60.0})
    assert cfg.cached_config()['port'] == 8091


def test_audit_config_flags_errors_and_deprecated_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, 'ROOT', tmp_path)
    raw = {
        'port': 8088,
        'api_workers': 4,
        'qps': 10,
        'concurrency': 0,
        'search_engine': 'manticore',
        'opensearch_heap_gib': 31,
        'disk_emergency_stop_engines': True,
        'manticore_query_log': True,
    }
    res = cfg.audit_config(cfg.DEFAULT | raw, raw=raw)
    assert not res['ok']
    assert any('api_workers > 1' in e for e in res['errors'])
    assert 'opensearch_heap_gib' in res['deprecated']
    assert any('disk_emergency_stop_engines' in w for w in res['warnings'])
    assert any('manticore_query_log' in w for w in res['warnings'])

    clean_raw = {'port': 8088, 'api_workers': 4, 'qps': 0, 'concurrency': 0, 'per_worker_concurrency': 16, 'search_engine': 'manticore'}
    res_ok = cfg.audit_config(cfg.DEFAULT | clean_raw, raw=clean_raw)
    assert res_ok['ok'] and not res_ok['errors'] and not res_ok['deprecated']
