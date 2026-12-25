"""Protocol v1. Called by a trusted local adapter, or directly by a pinned worker."""
import json
from pathlib import Path
import sys
import time

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.controller import Controller, ID, require, work
from core.protocol import PROTOCOL, VERSION


def dispatch(scope, args):
    root = Path.home() / '.local/state/roundtable'
    controller = Controller(root, scope)
    op = args['op']
    if op in ('wait', 'report', 'brief'):
        while True:
            _, data = controller.locate(args['id'])
            if op != 'wait' or data['status'] != 'running':
                break
            time.sleep(3)
        args = {'op': 'show', 'id': args['id']}
    result = controller.handle(args)
    if result.get('run', {}).get('status') == 'done':
        result['file'] = str(root / result['run']['id'] / 'report.md')
    if op in ('wait', 'start', 'resume', 'stop', 'finish'):
        result = {k: v for k, v in result.items() if k in ('ok', 'run', 'file', 'summary')}
    elif op == 'brief':
        result = {k: v for k, v in result.items() if k in ('ok', 'brief', 'audit')}
    return result


def self_test():
    # No credentials or model calls; run after building and before activating a release.
    from core.controller import plan
    from core.engines import rt, SKILL, plus_output_template
    from core.evidence import ledger
    sys.path.insert(0, str(SKILL/'engines/lite/scripts'))
    import rtl
    for mode in ('lite','plus','pro'):
        p = plan({'mode':mode, 'question':'安装检查'}, 'offline')
        require(p['mode'] == mode and p['budget'] >= 2, '核心计划自检失败')
    require(rt.load_settings() and rtl.parse_answer('## 结论\n甲\n## 完整回答\n乙')['结论'], '模板解析失败')
    for name in ('round1.md', 'revise.md'):
        require('自检问题' in rtl.render(name, {'QUESTION': '自检问题'}), 'Lite 问题模板不可用')
    for n in (1, 2):
        plus_output_template(n)
    for name in ('rules.md', 'focus.md'):
        require((rt.TEMPLATES / name).read_text(encoding='utf-8').strip(), 'Plus 规则或分工模板为空')
    _, labels = ledger([{'claim':'自检', 'for':[], 'against':[]}], '')
    require('K1' in labels, '裁判自检失败')
    return {'ok':True, 'protocol':PROTOCOL, 'version':VERSION}


if __name__ == '__main__':
    args = sys.argv[1:]
    if args == ['self-test']:
        print(json.dumps(self_test()))
    elif len(args) == 3 and args[0] == '_work' and all(ID.fullmatch(x) for x in args[1:]):
        work(Path.home()/'.local/state/roundtable'/args[1], args[2])
    else:
        raise SystemExit('Use a host adapter to start a discussion.')
