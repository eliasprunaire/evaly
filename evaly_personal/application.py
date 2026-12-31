"""Orchestration de lecture. La présentation ignore le stockage et les producteurs."""

from . import store, views


def page_for(home, dossier, revision=None, selected=None):
    with store.connection(home) as db:
        data = store.load(db, dossier, revision)
        history = store.history(db, dossier)
    return views.render(data, history=history, selected=selected)
