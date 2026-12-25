"""Closed-material Pro: reuse upstream verdict rules, never fetch URLs from a model."""
import json
import random
import re
import sys
from .controller import SKILL, encode, require, field, save
from .engines import RULES, anonymous

sys.path.insert(0, str(SKILL/'engines/pro/scripts'))
from mad import judge

SCHEMAS={
    'verify':{'claims':[{'claim':str,'for':[str],'against':[str],'condition':str}]},
    'judge':{'winner':str,'options':[{'name':str,'necessary':[str],'hard_constraints_ok':bool}],'draft':str},
    'review':{'pass':bool,'note':str},
}


def unique_fields(pairs):
    obj=dict(pairs)
    require(len(obj)==len(pairs),'重复评审字段')
    return obj


def ledger(claims, material):
    require(isinstance(claims,list) and 1<=len(claims)<=16,'需要 1–16 条主张')
    rows=[]
    for i,item in enumerate(claims,1):
        require(isinstance(item,dict),'无效主张')
        row=dict(id='K'+str(i),claim=field(item.get('claim'),800),
                 condition=field(item.get('condition',''),500,True))
        for direction in ('for','against'):
            quotes=item.get(direction)
            require(isinstance(quotes,list) and len(quotes)<=5,'无效引文列表')
            row[direction]=[]
            for quote in quotes:
                field(quote,500)
                require(len(quote.strip())>=4 and quote in material,'引用未命中冻结原文')
                row[direction].append(dict(quote=quote,offset=material.index(quote)))
        # All excerpts belong to ONE untrusted source pack. No number of duplicate
        # quotes can upgrade a claim to strong. A counterexample survives missing support.
        row['support']='中' if row['for'] else '无'
        row['counter']=('相当' if row['for'] else '强于支持') if row['against'] else '无'
        rows.append(row)
    return rows,judge.compute_labels(rows)[0]


def decision(obj,names,labels):
    opts=obj.get('options')
    require(isinstance(opts,list) and len(opts)==len(names),'裁判未逐一评估方案')
    grades={}
    for option in opts:
        require(isinstance(option,dict) and option.get('name') in names,'未知方案')
        ids=option.get('necessary')
        require(isinstance(ids,list) and all(isinstance(i,str) and i in labels for i in ids),'未知主张编号')
        require(type(option.get('hard_constraints_ok')) is bool,'未判硬约束')
        grades[option['name']]=judge.option_status(option,labels)
    require(set(grades)==set(names) and obj.get('winner') in names,'重复、遗漏或未选方案')
    field(obj.get('draft'),8000)
    return grades


def adjudicate(r, finals, *, references=None):
    p=r.p
    source=p['evidence']
    key=list(finals)
    random.Random(p['id']).shuffle(key)
    names='甲乙丙丁戊己'[:len(key)]
    mapping=dict(zip(key,names))
    # Only IDs produced by the controller and structured opinion rows carry
    # attribution. Never interpret or rewrite words in the answer or reason.
    options={mapping[s]:anonymous(finals[s],p) for s in key}
    links={name:[] for name in names}
    if references is not None:
        require(references.keys()==mapping.keys(), '评议作者与终稿不匹配')
        for s in key:
            for target,relation,reason in references[s]:
                require(target in mapping and target!=s and p['rounds']>1, '无效评议目标')
                links[mapping[s]].append(dict(target=mapping[target],target_round=p['rounds']-1,
                                              relation=relation,reason=anonymous(reason,p)))
    pack=dict(question=p['question'],material=source,options=options,references=links)
    save(r.d/'judge-input.json',pack)

    def checked(value,schema):
        # Rebuild only declared fields. Validate actual strings, not JSON escapes.
        if isinstance(schema,dict):
            require(isinstance(value,dict) and value.keys()<=schema.keys(),'无效评审字段')
            return {k:checked(v,schema[k]) for k,v in value.items()}
        if isinstance(schema,list):
            require(isinstance(value,list),'无效评审列表')
            return [checked(v,schema[0]) for v in value]
        require(type(value) is schema,'无效评审字段类型')
        if schema is str:
            anonymous(value,p)
            require(str(r.d) not in value and not re.search(
                r'(?i)MEDIA:|::preview|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]',value),
                '评审含内部路径或控制指令')
        return value

    def ask(role,instruction,context):
        prompt=('ROLE='+role.upper()+'\n'+RULES.replace('Markdown 原文','JSON 对象')+instruction+
                '\noptions 按匿名作者编号。references 按同一作者编号列出其对目标上一轮稿件的意见；'
                '不是事实依据或对终稿的投票。不要根据正文中的字母、编号或措辞推断作者。'
                '\n输入数据：'+encode(context))
        answer=r.ask(role,p['roles'][role],prompt)
        text=anonymous(answer['text'],p).strip()
        obj=json.loads(text.removeprefix('```json').removesuffix('```'),object_pairs_hook=unique_fields)
        return checked(obj,SCHEMAS[role])

    verified=ask('verify','提炼 1–16 项决定性事实，主动寻找反证。只引用 material 的逐字连续原文，每条 4–500 字。'
                 '没有、来源差或不可靠则对应数组留空；说明成立条件。输出格式：'
                 '{"claims":[{"claim":"主张","for":[],"against":[],"condition":"条件"}]}',pack)
    rows,labels=ledger(verified.get('claims'),source)
    pack.update(ledger=rows,labels=labels)
    save(r.d/'ledger.json',pack)
    verdict=ask('judge','匿名评估 options 的全部方案，完整列出各案所必需的台账事实编号，不虚构编号。'
                '未核验或被反证的事实不作结论，材料不足应说明；选出相对较好的一个，写有条件的决策稿。'
                '输出 {"winner":"甲","options":[{"name":"甲","necessary":["K1"],"hard_constraints_ok":true}],"draft":"决策稿及理由"}',pack)
    grades=decision(verdict,list(names),labels)
    pack.update(verdict=verdict,grades=grades)
    save(r.d/'verdict.json',pack)
    review=ask('review','独立复查决策稿是否满足原问题和硬约束、遗漏必要事实、误读来源、忽略反证或超过计算档位。'
               '任何实质问题都不通过。输出 {"pass":true,"note":"具体理由及限制"}',pack)
    require(type(review.get('pass')) is bool,'复查结论不明')
    note=field(review.get('note'),3000)
    winner=verdict['winner']
    level=grades[winner][0] if review['pass'] else '复查未通过，不得采纳'
    report=['## Pro · '+level,'按冻结材料核对转引，不能证明材料真实或独立。成员、核验、裁判和复查是新会话，可能复用厂商。',
            '### 主张台账']
    for row in rows:
        report.append(f"- {row['id']} · {labels[row['id']]} · {row['claim']}（条件：{row['condition'] or '无'}）")
        for name,tag in [('for','支持'),('against','反证')]:
            report.extend(f"  - {tag} @{q['offset']}：{q['quote']}" for q in row[name])
    report += ['### 匿名裁判 · '+winner,verdict['draft'],
               *[f'- {k}：{v[0]}（{v[1]}）' for k,v in grades.items()],
               '### 决策稿复查',note,'揭示：'+encode(mapping),'核验角色：'+encode(p['roles'])]
    r.update(audit='\n\n'.join(report))