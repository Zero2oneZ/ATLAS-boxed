"""registry.py — Map platform slugs to connector classes + OAuth helpers.

Owner: Tom Lee (Zero2oneZ) | IP Confidential
"""
from __future__ import annotations

from .twitch import TwitchConnector
from .discord import DiscordConnector
from .telegram import TelegramConnector
from .twitter import TwitterConnector
from .snapchat import SnapchatConnector
from .youtube import YouTubeConnector
from .instagram import InstagramConnector
from .facebook import FacebookConnector
from .tiktok import TikTokConnector
from .twilio import TwilioConnector
from .nixstring import NixstringConnector

CONNECTORS = {
    "twitch": TwitchConnector,
    "discord": DiscordConnector,
    "telegram": TelegramConnector,
    "twitter": TwitterConnector,
    "snapchat": SnapchatConnector,
    "youtube": YouTubeConnector,
    "instagram": InstagramConnector,
    "facebook": FacebookConnector,
    "tiktok": TikTokConnector,
    "twilio": TwilioConnector,
    "nixstring": NixstringConnector,
}


def get_connector(platform: str):
    cls = CONNECTORS.get(platform)
    if not cls:
        raise ValueError(f"unsupported platform: {platform}")
    return cls()


def list_platforms():
    return [{"slug": s, "name": c.name} for s, c in CONNECTORS.items()]
