"""Qwen-Image-3.5 profile and read-only Model Studio checks."""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

import httpx

import credentials
from local_config import _read_config
from persistence import atomic_write
from qwen_policy import Permissions, decide

MODEL = 'qwen-image-3.5'
PROVIDER = 'qwen_cloud'
LIMITS = dict(max_images=10, max_outputs=6, max_file_bytes=10_000_000,
              min_pixels=512**2, max_pixels=2048**2, max_ratio=8, formats=['png'])
REGIONS = {'ap-northeast-1': ('global',), 'ap-southeast-1': ('global', 'international')}
SERVICES = {'modelstudio': 'Alibaba Cloud Model Studio', 'qwencloud': 'QwenCloud'}
SOURCES = {'windows': 'Windows 資格情報マネージャー', 'env': '環境変数', 'file': 'config.local.json（平文保存）'}
PROFILE = 'qwen-cloud.json'


def validated_options(p):
    w, h = p.get('width', 1920), p.get('height', 1088)
    if p.get('auto_size') is not True and (type(w) is not int or type(h) is not int or min(w, h) < 1
            or not LIMITS['min_pixels'] <= w*h <= LIMITS['max_pixels']
            or max(w, h) > LIMITS['max_ratio'] * min(w, h)):
        raise ValueError('Qwenの出力は262,144〜4,194,304画素、縦横比1対8〜8対1です。')
    if p.get('format', 'png') != 'png':
        raise ValueError('Qwen-Image-3.5の出力はPNGのみです。')
    n = p.get('n', 1)
    if type(n) is not int or not 1 <= n <= LIMITS['max_outputs']:
        raise ValueError('生成枚数は1〜6枚です。')
    guided = p.get('guide_from_mask',False)
    if type(guided) is not bool or (guided and (p.get('mode')!='inpaint' or p.get('guide_id') is not None)):
        raise ValueError('着色ガイドは部分修正で1枚だけ指定してください。')
    options = {'guide_from_mask':True} if guided else {}
    rewrite = not (guided or p.get('guide_id') or p.get('consistent_edit',False))
    for field, default in [('prompt_extend', rewrite), ('enable_thinking', True),
                           ('consistent_edit', False), ('force_rgba', False), ('watermark', False)]:
        value = p.get(field, default)
        if type(value) is not bool:
            raise ValueError('Qwenの設定は真偽値で指定してください。')
        options[field] = value
    if options['consistent_edit'] and (options['force_rgba'] or not p.get('target') or p.get('mode') == 'generate'):
        raise ValueError('継続編集には元画像が必要です。RGBA強制出力とは併用できません。')
    if options['prompt_extend']:
        default='agent' if p.get('mode')=='generate' or options['force_rgba'] else 'direct'
        options['prompt_extend_mode'] = p.get('prompt_extend_mode', default)
        if options['prompt_extend_mode'] not in ('agent', 'direct'):
            raise ValueError('補強方式が不正です。')
    else:
        del options['enable_thinking']
    if 'seed' in p:
        if type(p['seed']) is not int or not 0 <= p['seed'] <= 2147483647:
            raise ValueError('Seedは0〜2147483647の整数です。')
        options['seed'] = p['seed']
    return options


@dataclass(frozen=True)
class Profile:
    service: str
    region: str
    scope: str
    workspace: str
    name: str
    source: str
    profile_id: str = ''
    version: int = 0
    reference: str = ''
    generation: int = 0
    recorded: bool = False

    def __post_init__(self):
        if (not all(isinstance(v, str) for v in (self.service, self.region, self.scope, self.workspace,
                                                 self.name, self.source, self.profile_id, self.reference))
                or type(self.version) is not int or type(self.generation) is not int
                or type(self.recorded) is not bool
                or self.service not in SERVICES or self.source not in SOURCES
                or self.scope not in REGIONS.get(self.region, ())):
            raise ValueError('サービス、地域、推論範囲、保存先の組み合わせを確認してください。')
        if self.profile_id:
            if (not re.fullmatch('[a-f0-9]{32}', self.profile_id)
                    or not re.fullmatch('[A-F0-9]{24}', self.reference)
                    or self.version < 1 or not 0 <= self.generation <= self.version):
                raise ValueError('接続設定の版が不正です。')
        elif self.version or self.reference or self.generation or self.recorded:
            raise ValueError('接続設定の識別子がありません。')
        if not re.fullmatch('[a-zA-Z0-9_-]{1,32}', self.name) or self.name.lower().startswith('sk-'):
            raise ValueError('設定名は半角英数字、ハイフン、下線で1〜32文字です。')
        if self.service == 'modelstudio':
            if not re.fullmatch(r'ws-[a-z0-9][a-z0-9-]{0,58}[a-z0-9]', self.workspace):
                raise ValueError('Model StudioのWorkspace ID（ws-から始まる値）を確認してください。')
        elif self.workspace:
            raise ValueError('QwenCloudではWorkspace ID欄を空にしてください。')

    @property
    def host(self):
        if self.service == 'qwencloud':
            return f'{self.region}.maas.qwencloudapi.com'
        return f'{self.workspace}.{self.region}.maas.aliyuncs.com'

    @property
    def identifier(self):
        if self.reference:
            return self.reference
        # Preserve the original credential address until explicit adoption.
        raw = '/'.join((self.host, self.scope, self.name))
        return hashlib.sha256(raw.encode()).hexdigest()[:24].upper()

    @property
    def target(self):
        return f'ImageAtelier/Qwen/{self.service}/{self.region}/{self.identifier}'

    @property
    def variable(self):
        return 'IA_QWEN_API_KEY_' + self.identifier

    def key(self):
        if self.source == 'windows':
            if self.generation and not self.recorded:
                return ''
            value = credentials.read(self.target)
            if value and self.generation:
                prefix = f'IA/{self.profile_id}/{self.generation}/'
                if not value.startswith(prefix):
                    raise ValueError('登録時の認証世代と一致しません。キーを再登録してください。')
                value = value[len(prefix):]
        elif self.source == 'env':
            value = os.environ.get(self.variable, '')
        else:
            value = _read_config(None).get(self.variable, '')
        return validate_key(value) if value != '' else ''

    def snapshot(self):
        data = asdict(self)
        del data['name'], data['recorded']
        data['host'] = self.host
        return data

    def destination(self):
        return self.service, self.region, self.scope, self.workspace, self.source


def validate_key(value):
    if (not isinstance(value, str) or not re.fullmatch(r'sk-[!-~]{8,1200}', value.strip())
            or value.strip().startswith('sk-sp-')):
        raise ValueError('選択したサービスの従量課金APIキーを確認してください。Token Planは対象外です。')
    return value.strip()


@dataclass(frozen=True)
class Config:
    current: Profile | None = None
    history: tuple = ()
    permissions: Permissions = Permissions()
    epoch: int = 0
    revision: int = 0
    pending: bool = False

    @property
    def legacy(self):
        return bool(self.current and not self.current.profile_id)

    @property
    def check_params(self):
        if not self.current:
            return {}
        return dict(profile=self.current.profile_id, version=self.current.version, revision=self.revision)

    def resolve(self, snapshot):
        # Only the latest generation of each referenced slot is eligible.
        if self.pending or self.legacy or not self.current or not isinstance(snapshot, dict):
            return None
        for p in (self.current, *reversed(self.history)):
            if p.reference == snapshot.get('reference'):
                if p.snapshot() == snapshot and (p.source!='windows' or p.recorded or not p.generation):
                    return p
                return None
        return None

    def store(self, folder):
        data = dict(schema=2, current=asdict(self.current), history=[asdict(p) for p in self.history],
                    permissions=asdict(self.permissions), epoch=self.epoch, revision=self.revision,
                    pending=self.pending)
        atomic_write(folder / PROFILE, json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))


def read_config(folder: Path):
    path = folder / PROFILE
    if not path.exists():
        return Config()
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        if 'schema' not in raw:
            profile = Profile(**raw)
            if profile.profile_id:
                raise ValueError
            return Config(current=profile)
        if (raw['schema'] != 2 or type(raw['pending']) is not bool
                or type(raw['revision']) is not int or raw['revision'] < 1
                or type(raw['epoch']) is not int or raw['epoch'] < 0):
            raise ValueError
        current = Profile(**raw['current'])
        history = tuple(Profile(**p) for p in raw['history'])
        if not current.profile_id or any(not p.profile_id for p in history):
            raise ValueError
        return Config(current, history, Permissions.parse(raw.get('permissions')),
                      raw['epoch'], raw['revision'], raw['pending'])
    except (KeyError, TypeError, ValueError, OSError):
        raise ValueError('Qwen接続設定を読み込めません。専用ツールで設定を確認してください。') from None


def load(folder: Path):
    return read_config(folder).current


def job_decision(folder, job, operation, *, access=False, **conditions):
    """Recheck pinned conditions without sending anything or exposing credentials."""
    if operation == 'local':
        return decide(None,None,operation)
    params = job['params']
    binding = job.get('cloud_binding')
    if params.get('provider') == 'mock':
        # Older Qwen mocks predate the envelope. They must remain local.
        if binding is None:
            binding = {'mode':'mock', 'origin':'api'}
        return decide(None, binding, operation)
    if (params.get('provider') != PROVIDER or params.get('model') != MODEL
            or not isinstance(binding,dict) or binding.get('mode') != 'live'):
        return decide(None,None,operation)
    args = dict(task_id=job.get('task_id'), deadline=job.get('cloud_deadline',''),
                attempted=job.get('status')=='sending', access=access, **conditions)
    with _exclusive(folder):
        config = read_config(folder)
        decision = decide(config,binding,operation,credentials_available=True,**args)
        if not decision.endpoint:
            return decision
        profile = config.resolve(binding.get('connection'))
        try:
            if profile and profile.source == 'windows' and not profile.generation:
                value,stamp=credentials.read_entry(profile.target)
                available=bool(stamp and stamp==binding.get('windows_written') and validate_key(value))
            else:
                available = bool(profile and profile.key())
        except (ValueError,OSError):
            available = False
        return decide(config,binding,operation,credentials_available=available,**args)


@contextmanager
def _exclusive(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / 'qwen-cloud.lock').open('a+b') as guard:
        try:
            if os.name == 'nt':
                import msvcrt
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError('別の画面が接続設定を使用中です。少し待ってください。') from None
        yield


def save_config(folder, previous, fields, permissions, *, new_key='', remove=False, create=False,
                adopt=False, rotate=False):
    """Atomic settings with a durable blocked state around non-transactional WinCred writes."""
    old = previous.current
    if fields.profile_id or not isinstance(permissions, Permissions):
        raise ValueError('接続設定の入力が不正です。')
    if new_key:
        new_key = validate_key(new_key)
    same = bool(old and not create and old.destination() == fields.destination())
    if previous.legacy and same and not adopt:
        raise ValueError('旧設定からの引き継ぎを確認してください。')
    if remove and (not same or new_key):
        raise ValueError('保存済みの接続設定を選んでください。')
    if (new_key or remove) and fields.source != 'windows':
        raise ValueError('Windows資格情報を選んでください。')
    if rotate and (not same or fields.source=='windows'):
        raise ValueError('保存済みの環境変数またはファイル設定を選択してください。')
    if previous.pending and not (same and (new_key or remove)):
        raise ValueError('前回の更新が未完了です。同じ設定でキーを再登録または削除してください。')
    pid = old.profile_id if old and not create and old.profile_id else uuid.uuid4().hex
    history = previous.history
    changing = bool(new_key or remove)
    advance = bool(not same or changing or rotate or previous.legacy)
    if advance and old and old.profile_id:
        history += (old,)
    version = (old.version if old and not create else 0) + int(advance)
    ref = old.identifier if same and not rotate else uuid.uuid4().hex[:24].upper()
    generation = (old.generation if same else 0) + int(changing or rotate)
    recorded = (old.recorded if same else False) if not changing else bool(new_key)
    profile = replace(fields, profile_id=pid, version=version, reference=ref,
                      generation=generation, recorded=recorded)
    config = Config(profile, history, permissions,
                    previous.epoch + int(permissions != previous.permissions or advance),
                    previous.revision+1)
    with _exclusive(folder):
        if read_config(folder) != previous:
            raise ValueError('別の画面で設定が変わりました。開き直してください。')
        if changing:
            replace(config, pending=True, permissions=Permissions()).store(folder)
            if remove:
                credentials.delete(profile.target)
            else:
                credentials.write(profile.target, f'IA/{pid}/{generation}/{new_key}')
        config.store(folder)
    return config


def pending_summary(folder):
    """Read only the minimal metadata for the setup warning. Never initialize/migrate IA."""
    path = folder / 'history.sqlite3'
    if not path.is_file():
        return '未完了のQwenジョブはありません。'
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=1)) as db:
            rows = db.execute("""
                SELECT json_extract(body,'$.status'),json_extract(body,'$.cloud_deadline')
                FROM jobs WHERE json_extract(body,'$.params.provider')='qwen_cloud'
                AND json_extract(body,'$.status') NOT IN ('completed','cancelled','failed')
            """).fetchall()
    except sqlite3.Error:
        return '未完了ジョブを確認できません。変更前に履歴を確認してください。'
    queued = sum(state == 'queued' for state, _ in rows)
    limit = min((d for _, d in rows if isinstance(d, str) and re.fullmatch(r'[0-9T:+.Z-]{10,40}', d)),
                default='未確認' if rows else 'なし')
    return f'未送信 {queued}件、送信済み・不明 {len(rows)-queued}件。最短の回収期限 {limit}'


def status(folder: Path, isolated: bool, *, live_ui=False, live_mcp=False, fault=False):
    from qwen_cloud_billing import rates_for
    public = dict(model=MODEL, provider=PROVIDER, limits=LIMITS, live=False, mcp=False,
                  key_set=False, profile=None, permissions=asdict(Permissions()))
    try:
        config = read_config(folder)
        p = config.current
        if p:
            rates=rates_for(p)
            public['guide_cost']=rates.cost(1,0,False) if rates else None
            if not isolated and not config.pending:
                public['permissions'] = asdict(config.permissions)
                # Do not read the key here. Registration verifies it, including adopted slots.
                eligible = bool(not fault and rates and not config.legacy and p.source == 'windows'
                                and (p.recorded or not p.generation)
                                and config.permissions.network and config.permissions.paid)
                public['live'] = eligible and live_ui
                public['mcp'] = eligible and live_mcp and config.permissions.mcp
            public['profile'] = dict(service=SERVICES[p.service], region=p.region,
                                     scope=p.scope, source=SOURCES[p.source], name=p.name,
                                     version=p.version, legacy=config.legacy, pending=config.pending,
                                     can_check=p.service == 'modelstudio', check_params=config.check_params)
            public['key_set'] = p.recorded and not config.pending and not isolated
    except ValueError as exc:
        public['error'] = str(exc)
    return public


def check(folder, expected, *, explicit=False, origin=None, offline=False, transport=None):
    if offline:
        raise ValueError('隔離試験環境では外部通信を行いません。')
    with _exclusive(folder):
        config = read_config(folder)
        if not config.current or config.pending or config.legacy or config.check_params != expected:
            raise ValueError('接続設定を確認し、登録状態を更新してください。')
        if not config.permissions.allows('check', mode='live', origin=origin, explicit=explicit):
            raise ValueError('クラウド通信が許可されていません。')
        return _lookup(config.current, transport)


def _lookup(profile, transport):
    if profile.service != 'modelstudio':
        return 'QwenCloudのモデル一覧照会は未対応です。認証は未確認です。'
    key = profile.key()
    if not key:
        raise ValueError('この接続設定にはキーが未登録です。')
    try:
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False, transport=transport) as client:
            response = client.get(f'https://{profile.host}/api/v1/models',
                                  params={'model': MODEL, 'language': 'en-US'},
                                  headers={'Authorization': 'Bearer ' + key})
        if response.status_code in (401, 403):
            raise ValueError('認証または権限のエラーです。地域、Workspace ID、キーの権限を確認してください。')
        if response.status_code != 200:
            raise ValueError(f'モデル照会に失敗しました（HTTP {response.status_code}）。')
        data = response.json()
        models = data['output']['models']
        if data.get('success') is False or not isinstance(models, list):
            raise TypeError
        found = any(item['model'] == MODEL for item in models)
    except (httpx.HTTPError, OSError, json.JSONDecodeError, UnicodeError, TypeError, KeyError, AttributeError):
        raise ValueError('モデル一覧を取得できません。通信状況と接続設定を確認してください。') from None
    if found:
        return 'モデル一覧でQwen-Image-3.5を確認しました。生成権限と残高は未確認です。'
    return '一覧は取得できましたが、Qwen-Image-3.5は見つかりません。地域と権限を確認してください。'
