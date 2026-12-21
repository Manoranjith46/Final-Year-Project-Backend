"""Redis cache and future Redis Streams connectivity foundation."""

from ev_masre_core.cache.redis import RedisClientProtocol, RedisManager

__all__ = [
    "RedisClientProtocol",
    "RedisManager",
]
