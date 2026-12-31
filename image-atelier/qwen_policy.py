"""Qwen operation policy. No I/O, no implicit grant from OpenAI or a job body."""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Permissions:
    network: bool = False
    paid: bool = False
    mcp: bool = False

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict):
            return cls()
        return cls(**{field: data.get(field) is True for field in asdict(cls())})

    def allows(self, operation, *, origin, mode, offline=False, explicit=False,
               access=False, mcp_live=False, budget=False, pending=False):
        """Origin and access are supplied by the authenticated caller, never from JSON."""
        if (offline or self.network is not True or mode != 'live'
                or origin not in ('ui', 'api', 'setup', 'mcp')):
            return False
        if operation == 'check':
            return origin != 'mcp' and explicit is True
        if origin == 'setup' or access is not True or (origin == 'mcp' and mcp_live is not True):
            return False
        if operation in ('poll', 'download'):
            return True
        if operation == 'cancel':
            return explicit is True and pending is True
        if operation == 'submit':
            return self.paid is True and budget is True and (origin != 'mcp' or self.mcp is True)
        return False


@dataclass(frozen=True)
class Decision:
    state: str
    message: str
    endpoint: str = ''
    deadline: str = ''


def registration(config, mode, origin):
    if origin not in ('ui', 'api', 'mcp') or mode not in ('mock', 'live'):
        raise ValueError('実行モードまたは依頼元が不明です。')
    profile = config.current
    if mode == 'live' and (not profile or config.legacy or config.pending):
        raise ValueError('接続設定を確認して保存してください。')
    return dict(mode=mode, origin=origin, connection=profile.snapshot() if profile else None,
                profile_name=profile.name if profile else None,
                permission_epoch=config.epoch)


def decide(config, binding, operation, *, task_id=None, deadline='', expired=False,
           attempted=False, credentials_available=False, **conditions):
    """Determine the only permissible next action. No generation or task HTTP client here."""
    hold = Decision('hold', '通信許可と登録時の接続先・旧認証情報を確認して回収を再開してください。'
                    '復元できない場合は利用明細を照合してください。', deadline=deadline)
    review = Decision('review', '送信を保留しました。接続条件・権限・予算を再確認してください。')
    if operation == 'local':
        return Decision('local', '保存済みデータを使用します。')
    if not isinstance(binding, dict) or operation not in ('submit','poll','download','cancel'):
        return hold if task_id else review
    if binding.get('mode') == 'mock':
        if binding.get('origin') in ('ui','api','mcp') and operation == 'submit':
            return Decision('mock', 'モック処理のみです。')
        return review
    if task_id and expired:
        return Decision('expired', '取得期限を過ぎました。利用明細を照合してください。', deadline=deadline)
    if attempted and not task_id:
        return Decision('unknown', '受付結果が不明です。自動再送しません。')
    if task_id and operation == 'submit':
        return hold
    if not task_id and operation != 'submit':
        return review
    if not config or not config.permissions.allows(operation, mode=binding.get('mode'),
                                     origin=binding.get('origin'), **conditions):
        return hold if task_id else review
    profile = config.resolve(binding.get('connection'))
    if not profile or credentials_available is not True:
        return hold if task_id else review
    if task_id:
        if profile.source != 'windows' or (profile.generation == 0 and not binding.get('windows_written')):
            return Decision('hold', '登録時のキー世代を確認できません。元の接続条件と利用明細を確認してください。',
                            deadline=deadline)
    elif (profile != config.current or binding.get('permission_epoch') != config.epoch):
        return review
    return Decision(operation, '接続条件を確認しました。', profile.host, deadline)
