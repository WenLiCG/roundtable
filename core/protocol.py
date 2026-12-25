"""Stable execution boundary. A task contains no host session, file path or login."""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

HERE = Path(__file__).resolve().parent
VERSION = (HERE / 'VERSION').read_text(encoding='utf-8').strip()
PROTOCOL = int((HERE / 'PROTOCOL').read_text(encoding='utf-8'))
DEFAULT_ROUNDS = 2


@dataclass(frozen=True, slots=True)
class Task:
    run_id: str
    task_id: str
    model: str
    prompt: str
    timeout: int
    attempt: int
    protocol: int = PROTOCOL


@dataclass(frozen=True, slots=True)
class Receipt:
    run_id: str
    task_id: str
    model: str  # resolved model, not a copy of the requested model
    id: str     # provider execution ID
    text: str
    attempt: int = 1
    protocol: int = PROTOCOL

    def matches(self, task):
        return (self.run_id, self.task_id, self.model, self.attempt, self.protocol) == (
            task.run_id, task.task_id, task.model, task.attempt, task.protocol)


class Executor(Protocol):
    def __call__(self, task: Task, *, cancelled: Callable[[], bool]) -> Receipt: ...
