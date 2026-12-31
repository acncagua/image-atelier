"""Local credential editor. Reads outstanding job counts only before disruptive changes."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import messagebox, ttk

import qwen_cloud as cloud

DATA = Path(__file__).resolve().parent / 'data'
LOCATIONS = {'ap-northeast-1': '日本（東京）', 'ap-southeast-1': 'シンガポール'}


class Setup:
    def __init__(self, root, folder=DATA):
        self.root, self.folder = root, folder
        root.title('Image Atelier ｜ Qwen-Image-3.5 接続設定')
        root.resizable(False, False)
        panel = ttk.Frame(root, padding=20)
        panel.grid()
        intro = 'Qwen-Image-3.5　接続設定'
        ttk.Label(panel, text=intro, font=('Yu Gothic UI', 14, 'bold')).grid(
            row=0, columnspan=2, sticky='w')
        ttk.Label(panel, text='有料生成にはWindows資格情報が必要です。保存時に外部通信は行いません。').grid(
            row=1, columnspan=2, sticky='w', pady=(5, 14))
        self.fields = {}
        self.inputs = {}
        self.labels = {'service': cloud.SERVICES, 'region': LOCATIONS, 'source': cloud.SOURCES}
        for row, (key, title) in enumerate([
                ('service', 'サービス'), ('region', '接続地域'), ('scope', '推論範囲'),
                ('workspace', 'Workspace ID'), ('name', '設定名'), ('source', 'キーの保存先'),
                ('key', '新しいAPIキー')], start=2):
            ttk.Label(panel, text=title).grid(row=row, column=0, sticky='w', padx=(0, 18))
            var = self.fields[key] = tk.StringVar(root)
            if key in self.labels or key == 'scope':
                widget = ttk.Combobox(panel, textvariable=var, state='readonly',
                                      values=list(self.labels.get(key, {}).values()), width=43)
            else:
                widget = ttk.Entry(panel, textvariable=var, show='●' if key == 'key' else '', width=45)
            self.inputs[key] = widget
            widget.grid(row=row, column=1, sticky='ew', pady=4)
        self.hint = tk.StringVar(root)
        self.result = tk.StringVar(root)
        ttk.Label(panel, textvariable=self.hint, wraplength=490, justify='left').grid(
            row=9, columnspan=2, sticky='w', pady=(6, 8))
        ttk.Label(panel, text='Globalでは日本国外でも推論されます。別アカウントは「新規設定」で作成してください。',
                  wraplength=490).grid(row=10, columnspan=2, sticky='w')
        buttons = ttk.Frame(panel)
        buttons.grid(row=11, columnspan=2, sticky='ew', pady=12)
        for name, action in [('新規設定', self.create), ('設定を保存', self.save), ('登録状態を確認', self.inspect),
                             ('閉じる', root.destroy)]:
            ttk.Button(buttons, text=name, command=action).pack(side='left', padx=(0, 6))
        self.manage = ttk.Button(panel)
        self.manage.grid(row=15, columnspan=2, sticky='w', pady=(10,0))
        ttk.Label(panel, textvariable=self.result, wraplength=490, foreground='#145774',
                  justify='left').grid(row=12, columnspan=2, sticky='w')
        self.check_button = ttk.Button(panel, text='Model Studioのモデル一覧を照会（生成なし）',
                                       command=self.check)
        self.check_button.grid(row=13, columnspan=2, sticky='w', pady=(10, 0))
        access = ttk.LabelFrame(panel, text='Qwen専用の許可（設定を保存すると反映）', padding=8)
        access.grid(row=14, columnspan=2, sticky='ew', pady=(10, 0))
        self.flags = {}
        for key, label in [('network', 'クラウド通信（モデル一覧の照会を含む）'),
                           ('paid', '有料生成（クラウド通信が必要）'),
                           ('mcp', 'MCPからの有料生成（上の2項目も必要）')]:
            self.flags[key] = tk.BooleanVar(root)
            ttk.Checkbutton(access, text=label, variable=self.flags[key],
                            command=self.changed).pack(anchor='w')
        self.new = False
        try:
            self.config = cloud.read_config(folder)
        except ValueError as error:
            self.config = cloud.Config()
            self.result.set(str(error))
        saved = self.config.current
        initial = dict(service='modelstudio', region='ap-northeast-1', scope='global',
                       workspace='', name='default', source='windows')
        for key, value in initial.items():
            if saved:
                value = getattr(saved, key)
            self.fields[key].set(self.labels.get(key, {}).get(value, value))
        for key, value in cloud.asdict(self.config.permissions).items():
            self.flags[key].set(value)
        self.refresh()
        for key, var in self.fields.items():
            if key != 'key':
                var.trace_add('write', self.changed)
        if self.config.pending:
            self.result.set('更新が未完了です。同じ設定でキーを再登録または削除してください。')
        elif self.config.legacy:
            self.result.set('旧設定です。キーを空欄のまま保存し、既存の参照先を引き継げます。')
        elif saved:
            self.result.set(f'接続設定 v{saved.version}。登録状態の確認は手動で行えます。')

    def changed(self, *_):
        self.fields['key'].set('')
        self.result.set('設定を変更しました。キーは最後に入力してください。')
        self.refresh()

    def create(self):
        self.new = True
        self.fields['key'].set('')
        self.fields['name'].set('default')
        self.fields['workspace'].set('')
        for flag in self.flags.values():
            flag.set(False)
        self.refresh()
        self.result.set('保存すると別のIDを作成します。以前のキーは引き継ぎません。中止するには閉じてください。')

    def refresh(self):
        scopes = cloud.REGIONS[self.value('region')]
        self.inputs['scope'].configure(values=scopes)
        if self.value('scope') not in scopes:
            self.fields['scope'].set(scopes[0])
        studio = self.value('service') == 'modelstudio'
        allowed = (self.flags['network'].get() and self.config.permissions.network
                   and not self.new and not self.config.pending and not self.config.legacy)
        self.check_button.configure(state='normal' if studio and allowed else 'disabled')
        if not studio and self.value('workspace'):
            self.fields['workspace'].set('')
        self.inputs['workspace'].configure(state='normal' if studio else 'disabled')
        windows = self.value('source') == 'windows'
        self.manage.configure(text='Windowsから削除' if windows else '新しいキー用の項目名を発行',
                              command=self.remove if windows else lambda: self.save(rotate=True))
        self.inputs['key'].configure(state='normal' if windows else 'disabled')
        if windows:
            self.hint.set('キーは最後に入力します。同じ接続先で空欄のまま保存すると既存キーを維持します。')
        elif self.same():
            self.hint.set('選択した保存先で次の項目名を使用します。' + self.config.current.variable)
        else:
            self.hint.set('設定を保存すると専用の項目名を表示します。')

    def value(self, key):
        selected = self.fields[key].get().strip()
        for value, label in self.labels.get(key, {}).items():
            if selected == label:
                return value
        return selected

    def profile(self):
        return cloud.Profile(**{key: self.value(key) for key in self.fields if key != 'key'})

    def same(self):
        p = self.config.current
        try:
            return not self.new and p is not None and self.profile().destination() == p.destination()
        except ValueError:
            return False

    def permissions(self):
        return cloud.Permissions(**{k: v.get() for k,v in self.flags.items()})

    def save(self, remove=False, rotate=False):
        try:
            fields = self.profile()
            key = '' if remove else self.value('key')
            previous = self.config
            permissions = self.permissions()
            warnings = []
            if previous.legacy and self.same():
                warnings.append('旧設定の資格情報の参照先を引き継ぎます。')
            if previous.current and not self.same():
                warnings.append('別の接続先または新規設定に切り替えます。以前のキーは使用しません。')
            if rotate:
                warnings.append('新しい項目名を発行します。元の項目は削除せず、以後の照会には使用しません。')
            if remove:
                warnings.append('この設定のキーをWindowsから削除します。クラウド側では失効しません。')
            elif key and self.same():
                warnings.append('保存済みキーを更新すると、以前の世代での回収はできません。')
            if previous.permissions.network and not permissions.network:
                warnings.append('通信を停止すると、送信済みタスクの結果を取得できません。')
            if warnings:
                warnings.extend([cloud.pending_summary(self.folder),
                                 '送信済みの処理は課金される可能性があります。回収期限は24時間です。'])
            if permissions.network and (not previous.permissions.network or not self.same()):
                warnings.append('クラウド通信を許可します。Globalでは国外でも推論されます。')
            if permissions.network and permissions.paid and (not self.same() or
                    not previous.permissions.network or not previous.permissions.paid or
                    (permissions.mcp and not previous.permissions.mcp)):
                scope = 'IAとMCP' if permissions.mcp else 'IA'
                warnings.append(scope + 'からの生成を許可します。実行すると利用料金が発生します。')
            if warnings and not messagebox.askyesno('接続設定の確認', '\n'.join(warnings)+'\n続けますか？',
                                                    parent=self.root):
                return
            self.config = cloud.save_config(self.folder, previous, fields, permissions, new_key=key,
                                            remove=remove, create=self.new, adopt=previous.legacy, rotate=rotate)
            self.new = False
            self.refresh()
            if key:
                detail = 'キー登録済み（認証未確認）'
            elif remove:
                detail = 'Windowsから削除しました。'
            elif rotate:
                detail = '新しい項目名でキーを設定してください。'
            else:
                detail = 'キーは変更していません。'
            self.result.set('接続設定を保存しました。' + detail)
        except ValueError as error:
            self.result.set(str(error))
        except OSError:
            self.result.set('保存に失敗しました。設定を開き直し、キーの登録状態を確認してください。')
        finally:
            self.fields['key'].set('')

    def current(self):
        if (not self.same() or self.config.current.name != self.value('name')
                or self.value('key') or self.config.permissions != self.permissions()
                or self.config != cloud.read_config(self.folder)):
            raise ValueError('設定を保存するか、画面を開き直してください。')
        if self.config.pending:
            raise ValueError('更新が未完了です。キーを再登録または削除してください。')
        return self.config.current

    def inspect(self):
        try:
            self.result.set('キー登録済み（認証未確認）' if self.current().key() else 'キー未登録')
        except ValueError as error:
            self.result.set(str(error))

    def check(self):
        try:
            profile = self.current()
            if not self.config.permissions.network:
                raise ValueError('クラウド通信はOFFです。')
        except ValueError as error:
            self.result.set(str(error))
            return
        if not messagebox.askyesno('モデル一覧を照会', f'{profile.host} に保存済みキーを使って接続します。\n'
                                  '画像や指示文は送信しません。照会しますか？', parent=self.root):
            return
        self.root.attributes('-disabled', True)
        self.result.set('モデル一覧を確認中です。')
        pool = ThreadPoolExecutor(max_workers=1)
        task = pool.submit(cloud.check, self.folder, self.config.check_params,
                           explicit=True, origin='setup')

        def finish():
            if not task.done():
                self.root.after(100, finish)
                return
            pool.shutdown()
            self.root.attributes('-disabled', False)
            try:
                self.result.set(task.result())
            except ValueError as error:
                self.result.set(str(error))
            except Exception:
                self.result.set('照会に失敗しました。接続設定を確認してください。')
        finish()

    def remove(self):
        if not self.same() or self.value('source') != 'windows':
            self.result.set('保存済みのWindows資格情報を選んでください。')
            return
        self.save(remove=True)


if __name__ == '__main__':
    window = tk.Tk()
    Setup(window)
    window.mainloop()
