"""Local Roundtable adapter. No orchestration or model selection lives here."""
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE if (HERE/'bridge.py').is_file() else HERE.parent))
from bridge import check, main


def scope(desktop):
    platform = os.getenv('HERMES_SESSION_PLATFORM','')
    session = os.getenv('HERMES_SESSION_ID')
    profile = os.getenv('HERMES_SESSION_PROFILE') or 'default'
    home = Path(os.getenv('HERMES_HOME') or Path.home()/'.hermes').resolve()
    if desktop:
        check(platform in ('','local','cli','gui','desktop','webapp'), '仅本机可访问面板场次')
        return ['hermes','desktop',str(home)]
    check(platform in ('','local','cli') or session, '缺少会话标识')
    return ['hermes','chat',str(home),profile,session or 'local-cli']


if __name__ == '__main__':
    main(scope, desktop=True)
