"""Roundtable's UI and router are discovered separately by Hermes."""


def register(ctx):
    """Do not expose controller actions to tools, hooks or other conversations."""
