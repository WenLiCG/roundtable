"""Roundtable 话题设置（schema 2）：讨论模式、A–F 席位、总轮数、Pro 裁判与终稿复查。

skills/roundtable 下三个引擎共用这一份；Control UI 插件按同一格式写入 <工作区>/.roundtable/<sha256(会话键)>.json。
优先级：文字明确指定 > 本话题下拉框 > 默认设置。
"""
import hashlib
import json
import re
from pathlib import Path

AGENT_ID = "roundtable"
SESSION_KEY_RE = re.compile(r"^agent:[a-z0-9][a-z0-9-]*:[A-Za-z0-9:._-]+$")
MODES = ("lite", "plus", "pro")
MODE_NAMES = {"lite": "Lite", "plus": "Plus", "pro": "Pro"}
SEAT_LETTERS = "ABCDEF"
MIN_SEATS, MAX_SEATS = 2, len(SEAT_LETTERS)
MAX_ROUNDS = 5
MODEL_RE = r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_./:-]+"
ROLE_LABELS = {"judge": "裁判", "review": "终稿复查"}
SCHEMA = 2


def read_settings(path):
    """读默认设置，再叠加同目录的 <名字>.local.json。本机改动只写后者（不进 Git），更新代码时不会冲突。

    两边都有的分组逐项合并；seats 整组替换，否则没法减少席位。
    """
    def merge(base, extra):
        return {**base, **{k: merge(base[k], v) if k != "seats" and isinstance(v, dict) and isinstance(base.get(k), dict) else v
                           for k, v in extra.items()}}
    def load(file):
        try:
            data = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
        except ValueError as exc:
            raise ValueError(f"{file} 不是有效的 JSON：{exc}") from None
        if not isinstance(data, dict):
            raise ValueError(f"{file} 的内容应该是一个 JSON 对象")
        return data
    path = Path(path)
    return merge(load(path), load(path.with_name(path.stem + ".local.json")))


def validate(seats, rounds):
    """返回按席位字母排序的 {席位: 模型}；2–6 个不同模型，总轮数 1–5。"""
    if type(rounds) is not int or not 1 <= rounds <= MAX_ROUNDS:
        raise ValueError(f"讨论总轮数必须为 1–{MAX_ROUNDS}")
    if not isinstance(seats, dict) or set(seats) - set(SEAT_LETTERS):
        raise ValueError(f"讨论席位只能是 {SEAT_LETTERS[0]}–{SEAT_LETTERS[-1]}")
    chosen = {s: m.strip() for s, m in sorted(seats.items()) if isinstance(m, str) and m.strip()}
    if len(chosen) < MIN_SEATS or len(set(chosen.values())) != len(chosen):
        raise ValueError(f"至少选择 {MIN_SEATS} 个不同的 AI 模型；不参加的席位不写")
    if any(not re.fullmatch(MODEL_RE, m) for m in chosen.values()):
        raise ValueError("模型标识必须是 provider/model")
    return chosen


def validate_mode(mode):
    if mode not in MODES:
        raise ValueError("讨论模式只能是 " + " / ".join(MODES))
    return mode


def validate_roles(roles):
    """可选的 Pro 角色；空值表示沿用默认设置。其他模式保存但不使用。"""
    if roles is None:
        return {}
    if not isinstance(roles, dict) or set(roles) - set(ROLE_LABELS):
        raise ValueError("可单独设置的角色只有裁判（judge）和终稿复查（review）")
    chosen = {}
    for key, model in roles.items():
        if model is None or (isinstance(model, str) and not model.strip()):
            continue
        if not isinstance(model, str) or not re.fullmatch(MODEL_RE, model.strip()):
            raise ValueError(f"{ROLE_LABELS[key]}的模型标识必须是 provider/model")
        chosen[key] = model.strip()
    return dict(sorted(chosen.items()))


def selection_path(workspace, session_key, agent_id=AGENT_ID):
    if (not isinstance(session_key, str) or len(session_key) > 512
            or not session_key.startswith(f"agent:{agent_id}:") or not SESSION_KEY_RE.fullmatch(session_key)):
        raise ValueError("话题与 Roundtable 入口不匹配")
    return Path(workspace) / ".roundtable" / (hashlib.sha256(session_key.encode()).hexdigest() + ".json")


def load_selection(workspace, agent_id, session_key):
    """读取本话题的下拉框设置；没有会话键或没有记录时返回 None，记录损坏时报错而不是静默用默认。"""
    if session_key is None:
        return None
    path = selection_path(workspace, session_key, agent_id)
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema") != SCHEMA or value.get("session_key") != session_key or value.get("agent_id") != agent_id:
        raise ValueError("话题设置身份或版本无效")
    if type(value.get("revision")) is not int or value["revision"] < 1:
        raise ValueError("话题设置 revision 无效")
    value["mode"] = validate_mode(value.get("mode"))
    value["seats"] = validate(value.get("seats"), value.get("rounds"))
    value["roles"] = validate_roles(value.get("roles"))
    return value


def default_mode(workspace):
    """工作区根目录 settings.json 的 default_mode；缺省为 plus。"""
    return validate_mode(read_settings(Path(workspace) / "settings.json").get("default_mode", "plus"))


def resolve_mode(default, selection=None, override=None):
    return validate_mode(override or (selection or {}).get("mode") or default)


def resolve(defaults, selection=None, seats=None, models=None, rounds=None):
    """合并默认设置、本话题设置与文字指定（--seats A,B,D / --model D=provider/model / --rounds N）。"""
    configured = {**defaults["seats"], **(selection or {}).get("seats", {})}
    overrides = {}
    for item in models or []:
        seat, sep, model = item.partition("=")
        seat = seat.strip().upper()
        if not sep or seat not in SEAT_LETTERS or len(seat) != 1:
            raise ValueError(f"--model 应写成 席位=provider/model，席位为 {SEAT_LETTERS[0]}–{SEAT_LETTERS[-1]}")
        overrides[seat] = model.strip()
    if seats is not None:
        keys = [s.strip().upper() for s in seats.split(",") if s.strip()]
        if len(set(keys)) != len(keys) or any(len(s) != 1 or s not in SEAT_LETTERS for s in keys):
            raise ValueError(f"席位重复或不是 {SEAT_LETTERS[0]}–{SEAT_LETTERS[-1]}")
        stray = [s for s in overrides if s not in keys]
        if stray:
            raise ValueError("--model 指定的席位不在 --seats 里：" + "、".join(stray))
    else:
        keys = list((selection or defaults)["seats"]) + [s for s in overrides if s not in (selection or defaults)["seats"]]
    missing = [s for s in keys if s not in configured and s not in overrides]
    if missing:
        raise ValueError(f"席位 {'、'.join(missing)} 没有模型：用 --model {missing[0]}=provider/model 指定")
    chosen = {s: overrides.get(s, configured.get(s)) for s in keys}
    total = rounds if rounds is not None else (selection or defaults)["rounds"]
    return validate(chosen, total), total


def resolve_roles(defaults, selection=None, overrides=None):
    """文字指定 > 本话题设置 > team-settings.json 默认；仍只有一位裁判。"""
    chosen = {key: defaults.get(key) for key in ROLE_LABELS}
    chosen.update(validate_roles((selection or {}).get("roles")))
    chosen.update(validate_roles({k: v for k, v in (overrides or {}).items() if v}))
    missing = [ROLE_LABELS[k] for k, v in chosen.items() if not v]
    if missing:
        raise ValueError("缺少" + "、".join(missing) + "模型")
    return chosen
