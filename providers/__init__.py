"""Subscription providers. No model is called on import, plan or self-test."""
from .subscriptions import DEFAULTS, valid_route


def adapt(call):
    """Bind a synchronous, one-call transport to the corresponding task."""
    from core.protocol import Receipt

    def execute(task, *, cancelled):
        value = call(task.model, task.prompt, timeout=task.timeout, cancelled=cancelled)
        return Receipt(task.run_id, task.task_id, value['model'], value['id'], value['text'], task.attempt)
    return execute


def execute(task, *, cancelled):
    from .subscriptions import call
    return adapt(call)(task, cancelled=cancelled)
