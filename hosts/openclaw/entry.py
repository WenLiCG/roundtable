"""Local Roundtable adapter. No orchestration or model selection lives here."""
from pathlib import Path
import argparse
import re
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE if (HERE/'bridge.py').is_file() else HERE.parent))
from bridge import main


if __name__ == '__main__':
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument('--session-key', required=True, dest='identity')
    args, rest = parser.parse_known_args()
    if not re.fullmatch('agent:roundtable:[A-Za-z0-9:._-]{1,240}', args.identity):
        parser.error('invalid --session-key')
    sys.argv[1:] = rest
    main(lambda desktop: ['openclaw',args.identity])
