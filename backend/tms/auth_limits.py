"""Shared, bounded authentication budgets. Redis keys contain only keyed digests."""
import ipaddress
import os
import unicodedata
from functools import lru_cache

from .presentation import msg
from django.conf import settings
from django.core import signing
from django.utils.crypto import salted_hmac
from redis import Redis
from redis.exceptions import RedisError
from rest_framework.exceptions import APIException, Throttled

TRUSTED_PROXY = os.environ.get('TMS_AUTH_PROXY_IP', '')
DEVICE_COOKIE = '__Host-tms-login-device'
DEVICE_AGE = 30 * 86400

# Charge the source even when the account is at capacity. Rejections never
# extend either window. Both decisions happen in a single Redis operation.
BUDGET = """
local function take(key, limit)
    local count = tonumber(redis.call('GET', key) or '0')
    if count >= limit then
        return math.max(1, redis.call('PTTL', key))
    end
    if redis.call('INCR', key) == 1 then
        redis.call('PEXPIRE', key, ARGV[3])
    end
    return 0
end
local wait = take(KEYS[1], tonumber(ARGV[1]))
if wait > 0 or #KEYS == 1 then return wait end
return take(KEYS[2], tonumber(ARGV[2]))
"""


class AuthUnavailable(APIException):
    status_code = 503
    default_detail = msg('auth.unavailable')


def client_ip(request):
    peer = request.META.get('REMOTE_ADDR', '')
    if TRUSTED_PROXY and peer == TRUSTED_PROXY:
        peer = request.META.get('HTTP_X_REAL_IP', '')
    try:
        addr = ipaddress.ip_address(peer)
    except ValueError:
        return 'unresolved'
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network((addr, 64), strict=False))
    return str(addr)


def identity(value):
    name = unicodedata.normalize('NFKC', value).strip().casefold() if isinstance(value, str) else ''
    return salted_hmac('ocean-tms.auth-limit', name, algorithm='sha256').hexdigest()


@lru_cache(maxsize=1)
def store():
    url = settings.CACHES['default']['LOCATION']
    return Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)


def protect(request, scope, account, source_limit, account_limit, seconds, known=False):
    prefix = 'tms:auth:v1:' + scope
    keys = [prefix + ':s:' + identity(client_ip(request))]
    if not known:
        keys.append(prefix + ':a:' + identity(account))
    try:
        wait_ms = store().eval(BUDGET, len(keys), *keys, source_limit, account_limit, 1000 * seconds)
    except RedisError:
        raise AuthUnavailable() from None
    if wait_ms:
        raise Throttled(wait=(wait_ms + 999) // 1000)


def known_device(request, username):
    return request.get_signed_cookie(DEVICE_COOKIE, default='', salt='tms.login',
                                     max_age=DEVICE_AGE) == identity(username)


def remember_device(response, username):
    response.set_signed_cookie(DEVICE_COOKIE, identity(username), salt='tms.login',
                               max_age=DEVICE_AGE, secure=True, httponly=True,
                               samesite='Strict', path='/')
