"""圆桌设置页的后端。只把请求转给 discuss.py：规则都在共用核心里，更新仓库就生效；改了这个文件，才要在插件页关掉再打开一次。"""
import json
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException

router = APIRouter()
DISCUSS = Path(__file__).resolve().parents[4] / "skills/roundtable/scripts/discuss.py"


def discuss(*args):
    proc = subprocess.run([sys.executable, "-I", str(DISCUSS), *args, "--json"], capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    if proc.returncode:
        raise HTTPException(422, proc.stderr.strip()[-500:].removeprefix("错误："))
    return json.loads(proc.stdout)


@router.get("/models")
def models():
    return discuss("models")


@router.get("/config")
def read_config():
    return discuss("config")


@router.post("/config")
def write_config(body: dict):
    """只改 body 里写了的项，其余沿用已保存的。"""
    seats = body.pop("seats", {})
    return discuss("config", *(f"--{name}={value}" for name, value in body.items()), *(f"--seat={seat}={model}" for seat, model in seats.items()))
