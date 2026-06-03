from slowapi import Limiter
from slowapi.util import get_remote_address

# Rate limiter keyed by real client IP
# When behind Nginx/Cloudflare, use X-Forwarded-For
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["100/hour"],   # Global fallback limit
)
