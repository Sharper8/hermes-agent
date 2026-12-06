"""Regression: pings of the bot's OWN roles count as explicit mentions.

Originally carried as a local patch (commit 0a5e0e4a, ``local/pai-patches``):
``@BotRole``-style pings (the bot's managed role is exclusive to it) must wake
the bot under ``require_mention``; upstream ``_self_is_explicitly_mentioned``
only looked at user mentions, so role pings were silently dropped.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from gateway.config import PlatformConfig
from plugins.platforms.discord.adapter import DiscordAdapter

_BOT_ID = 111
_BOT_ROLE_ID = 222
_OTHER_ROLE_ID = 333


def _adapter() -> DiscordAdapter:
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="token"))
    client = MagicMock()
    client.user = SimpleNamespace(id=_BOT_ID)
    adapter._client = client
    return adapter


def _guild_with_bot_roles(*role_ids: int):
    member = SimpleNamespace(roles=[SimpleNamespace(id=r) for r in role_ids])
    guild = MagicMock()
    guild.get_member = lambda user_id: member if user_id == _BOT_ID else None
    return guild


def _message(*, content="", mentions=(), raw_role_mentions=(), guild=None):
    return SimpleNamespace(
        content=content,
        mentions=list(mentions),
        raw_role_mentions=list(raw_role_mentions),
        guild=guild,
    )


def test_user_mention_object_still_counts():
    adapter = _adapter()
    assert adapter._client is not None
    msg = _message(mentions=[adapter._client.user])
    assert adapter._self_is_explicitly_mentioned(msg) is True


def test_raw_user_mention_token_still_counts():
    adapter = _adapter()
    msg = _message(content=f"hey <@{_BOT_ID}> ping")
    assert adapter._self_is_explicitly_mentioned(msg) is True


def test_own_role_ping_counts_as_mention():
    adapter = _adapter()
    guild = _guild_with_bot_roles(_BOT_ROLE_ID)
    msg = _message(
        content=f"hey <@&{_BOT_ROLE_ID}> wake up",
        raw_role_mentions=[_BOT_ROLE_ID],
        guild=guild,
    )
    assert adapter._self_is_explicitly_mentioned(msg) is True


def test_other_role_ping_does_not_count():
    adapter = _adapter()
    guild = _guild_with_bot_roles(_BOT_ROLE_ID)
    msg = _message(
        content=f"ping <@&{_OTHER_ROLE_ID}>",
        raw_role_mentions=[_OTHER_ROLE_ID],
        guild=guild,
    )
    assert adapter._self_is_explicitly_mentioned(msg) is False


def test_role_ping_without_guild_context_does_not_count():
    # DMs have no guild; role mentions there cannot be resolved to the bot.
    adapter = _adapter()
    msg = _message(raw_role_mentions=[_BOT_ROLE_ID], guild=None)
    assert adapter._self_is_explicitly_mentioned(msg) is False


def test_no_client_never_mentioned():
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="token"))
    guild = _guild_with_bot_roles(_BOT_ROLE_ID)
    msg = _message(raw_role_mentions=[_BOT_ROLE_ID], guild=guild)
    assert adapter._self_is_explicitly_mentioned(msg) is False


def test_missing_raw_role_mentions_attr_is_safe():
    # Stubbed/relayed messages may lack the attribute entirely.
    adapter = _adapter()
    guild = _guild_with_bot_roles(_BOT_ROLE_ID)
    msg = SimpleNamespace(content="hello", mentions=[], guild=guild)
    assert adapter._self_is_explicitly_mentioned(msg) is False


def test_member_lookup_failure_falls_back_safely():
    # guild.get_member raising must degrade to "not mentioned", never crash admission.
    adapter = _adapter()
    guild = MagicMock()
    guild.get_member.side_effect = RuntimeError("cache exploded")
    guild.me = None
    msg = _message(raw_role_mentions=[_BOT_ROLE_ID], guild=guild)
    assert adapter._self_is_explicitly_mentioned(msg) is False
