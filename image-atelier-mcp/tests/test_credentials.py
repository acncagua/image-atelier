"""起動時の認証情報の復元を、実ユーザーの資格情報から隔離して検証する。"""

from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tunnel_credentials as auth


@unittest.skipUnless(os.name == "nt", "Windows資格情報マネージャー専用")
class Credentials(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self.pair = ("test-bearer-" + "a" * 32, "test-runtime-key")
        self.enterContext(patch.dict(os.environ, {"IA_MCP_TOKEN": "", "CONTROL_PLANE_API_KEY": ""}))
        self.enterContext(patch.object(auth.win32cred, "CredRead", self.read))
        self.enterContext(patch.object(auth.win32cred, "CredWrite", self.write))
        self.enterContext(patch.object(sys.stdin, "isatty", return_value=True))
        self.console = self.enterContext(redirect_stdout(StringIO()))

    def read(self, target, kind):
        if target not in self.store:
            raise auth.pywintypes.error(auth.winerror.ERROR_NOT_FOUND, "CredRead", "未登録")
        return {"CredentialBlob": self.store[target]}

    def write(self, entry):
        self.assertEqual(entry["Persist"], auth.win32cred.CRED_PERSIST_LOCAL_MACHINE)
        self.store[entry["TargetName"]] = entry["CredentialBlob"].encode("utf-16-le")

    def test_first_start_then_unattended_reload(self):
        with patch.object(auth, "getpass", side_effect=self.pair) as prompt:
            self.assertEqual(auth.credentials("first"), self.pair)
            self.assertEqual(auth.credentials("first"), self.pair)
            self.assertEqual(prompt.call_count, 2)
        self.assertIsNone(auth.read_pair("ImageAtelierMCP/second"))
        for secret in self.pair:
            self.assertNotIn(secret, self.console.getvalue())

    def test_cancelled_update_and_environment_override(self):
        with patch.object(auth, "getpass", side_effect=self.pair):
            auth.credentials("first", replace=True)
        with patch.object(auth, "getpass", side_effect=["b" * 36, KeyboardInterrupt]):
            with self.assertRaises(KeyboardInterrupt):
                auth.credentials("first", replace=True)
        with patch.dict(os.environ, {"CONTROL_PLANE_API_KEY": "override"}):
            self.assertEqual(auth.credentials("first"), (self.pair[0], "override"))
        self.assertEqual(auth.credentials("first"), self.pair)

    def test_invalid_key_never_written(self):
        with patch.object(auth, "getpass", side_effect=[self.pair[0], self.pair[0]]):
            with self.assertRaises(ValueError):
                auth.credentials("first", replace=True)
        self.assertFalse(self.store)
