"""Công tắc tắt/bật phân tích (FR-ADM-005). Tắt: redis-cli set lungassist:enabled 0"""
import redis

from . import config


def is_enabled(client=None) -> bool:
    client = client or redis.Redis.from_url(config.REDIS_URL)
    value = client.get(config.KILL_SWITCH_KEY)
    if value is None:
        return True            # chưa đặt thì coi là đang bật
    if isinstance(value, bytes):
        value = value.decode()
    return value != "0"
