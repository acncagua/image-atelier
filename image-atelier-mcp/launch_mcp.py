"""Start the IA MCP process with only its own environment, preserving stdio."""
import os
from pathlib import Path
import subprocess
import sys


def client_env(web):
    allowed = {'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'COMSPEC', 'PATH', 'PATHEXT',
               'TEMP', 'TMP', 'TMPDIR', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'HOME',
               'LOCALAPPDATA', 'APPDATA', 'PROGRAMFILES', 'PROGRAMDATA', 'PLUGIN_DATA',
               'LANG', 'LC_ALL', 'LD_LIBRARY_PATH'}
    if web:
        allowed.update({'CONTROL_PLANE_TUNNEL_ID', 'CONTROL_PLANE_API_KEY', 'IA_MCP_TOKEN'})
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


if __name__ == '__main__':
    web = sys.argv[1:2] == ['--web']
    script = Path(__file__).with_name('start_chatgpt.py' if web else 'ia_mcp.py')
    args = sys.argv[2:] if web else sys.argv[1:]
    try:
        raise SystemExit(subprocess.call([sys.executable, '-X', 'utf8', str(script), *args],
                                        env=client_env(web)))
    except KeyboardInterrupt:
        raise SystemExit(130)
