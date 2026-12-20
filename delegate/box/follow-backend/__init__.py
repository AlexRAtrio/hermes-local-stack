"""Hermes plugin: chats follow the backend selected in hermes-console.

Hermes freezes a chat's model and provider when the chat is created, except for a few kinds of session that re-read
them from config.yaml at every turn. This makes the owner's own chats (Webapp, terminal, console) do the same.
Delegated tasks (source "tool") are left alone: they name their backend and must finish where they started.
Written for Hermes 0.23.5; if its internals changed, it does nothing and says so in the log.
"""
import logging

log = logging.getLogger(__name__)
CHATS = {"cli", "tui", "gui", "local", "oneshot"}


def register(ctx):
    try:
        from gateway import session_policy as sp
        original = sp.LocalSessionPolicy.followed_sections.fget
        model_sections = sp.FOLLOW_MODEL_SECTIONS
    except (ImportError, AttributeError) as e:
        log.warning("follow-backend: not active, Hermes's session policy changed (%s)", e)
        return
    if getattr(original, "_follow_backend", False):
        return

    def followed_sections(self):
        sections = original(self)
        if not sections and self.source in CHATS and not self.ignore_user_config:
            return model_sections
        return sections

    followed_sections._follow_backend = True
    sp.LocalSessionPolicy.followed_sections = property(followed_sections)
    log.info("follow-backend: chats use the backend selected in hermes-console")
