"""Backend-only configuration. Never include this file in API responses."""
import json
import os
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent / 'config.local.json'


def _read_config(path):
    config_path = Path(path) if path is not None else CONFIG_PATH
    if not config_path.exists():
        return {}
    try:
        config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError('config.local.jsonを読み込めません。UTF-8のJSON形式を確認してください。') from None
    if not isinstance(config, dict):
        raise ValueError('config.local.jsonはJSONオブジェクトで指定してください。')
    return config


def _key(field,environment,path=None):
    key = _read_config(path).get(field, '')
    if not isinstance(key, str):
        raise ValueError('config.local.jsonの'+field+'は文字列で指定してください。')
    return key.strip() or os.environ.get(environment, '').strip()

def api_key(path=None):return _key('openai_api_key','OPENAI_API_KEY',path)

def strata_api_key(path=None):return _key('strata_api_key','STRATA_API_KEY',path)


def openai_ca_store(path=None):
    mode = _read_config(path).get('openai_ca_store', 'certifi')
    if mode not in ('certifi', 'windows'):
        raise ValueError('config.local.jsonのopenai_ca_storeはcertifiまたはwindowsを指定してください。')
    return mode
