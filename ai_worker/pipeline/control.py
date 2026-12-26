"""Công tắc tắt/bật phân tích (FR-ADM-005). Tắt: redis-cli set lungassist:enabled 0"""
import redis

from . import config


def is_enabled(client=None) -> bool:
    owned = client is None
    if owned:
        client = redis.Redis.from_url(config.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    try:
        value = client.get(config.KILL_SWITCH_KEY)
    finally:
        if owned:
            client.close()
    if value is None:
        return True            # chưa đặt thì coi là đang bật
    if isinstance(value, bytes):
        value = value.decode()
    return value.strip().lower() not in ("0", "false", "off")
