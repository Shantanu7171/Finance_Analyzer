import math
import time

from django.conf import settings
from django.core.cache import cache


def get_client_ip(request):
    """
    Determine the client IP safely. Only trusts X-Forwarded-For when NUM_PROXIES > 0,
    matching DRF's anti-spoofing proxy model.
    """
    num_proxies = getattr(settings, 'NUM_PROXIES', 0)
    xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if num_proxies > 0 and xff:
        addrs = [addr.strip() for addr in xff.split(',') if addr.strip()]
        if addrs:
            return addrs[-min(num_proxies, len(addrs))]
    return request.META.get('REMOTE_ADDR', 'unknown')


def is_rate_limited(request, scope, limit, window_seconds, key_by_user=False):
    """
    Fixed-window cache-based rate limiter for Django UI views.
    Returns (is_blocked: bool, retry_after_seconds: int).
    """
    if key_by_user and getattr(request, 'user', None) and request.user.is_authenticated:
        identity = f'user:{request.user.pk}'
    else:
        identity = f'ip:{get_client_ip(request)}'

    now = time.time()
    bucket = int(now // window_seconds)
    cache_key = f'ratelimit:{scope}:{identity}:{bucket}'

    if cache.add(cache_key, 1, timeout=window_seconds):
        return False, 0

    try:
        count = cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, timeout=window_seconds)
        count = 1

    if count > limit:
        retry_after = max(1, math.ceil(window_seconds - (now % window_seconds)))
        return True, retry_after

    return False, 0
