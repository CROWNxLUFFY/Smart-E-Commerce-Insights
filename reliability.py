"""Service-role-only dataset lifecycle, shared request quotas, bounded in-memory cache."""
import hashlib
import hmac
import ipaddress
import os
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone, timedelta

DATASET_TTL = timedelta(hours=24)
MANAGED = re.compile(r"managed/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.csv")
LEGACY = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.csv")


def storage_settings(environ):
    """Fail closed on production; never fall back to the historical public bucket."""
    if environ.get("VERCEL_ENV") == "production":
        url = environ.get("MI_SUPABASE_URL")
        key = environ.get("MI_SUPABASE_KEY")
        bucket = environ.get("DATASET_BUCKET")
        if not url or not key or not key.startswith("sb_secret_") or not bucket or bucket == "datasets":
            raise RuntimeError("Production requires a dedicated private bucket and server-only Supabase configuration.")
        return url, key, bucket
    return environ.get("SUPABASE_URL"), environ.get("SUPABASE_KEY"), environ.get("DATASET_BUCKET", "datasets")


def require_private_bucket(client, bucket):
    """Verify the actual Storage configuration before accepting new data."""
    if client.storage.get_bucket(bucket).public is not False:
        raise RuntimeError("Dataset bucket must be private.")


def valid_object(name):
    return isinstance(name, str) and bool(MANAGED.fullmatch(name) or LEGACY.fullmatch(name))


def now():
    return datetime.now(timezone.utc)


def client_hash(request, secret):
    # Vercel supplies the forwarded IP; never trust client headers locally.
    ip = request.headers.get("x-vercel-forwarded-for") if os.getenv("VERCEL") else None
    try:
        ip = str(ipaddress.ip_address((ip or request.remote_addr or "").strip()))
    except ValueError:
        ip = "unknown"
    return hmac.new(secret.encode(), ip.encode(), hashlib.sha256).hexdigest()


def quota(client, key, action):
    result = client.rpc("mi_consume_rate_limit", {"p_key": key, "p_action": action}).execute().data
    if not isinstance(result, dict) or type(result.get("allowed")) is not bool:
        raise RuntimeError("invalid rate limit response")
    return result["allowed"], max(1, int(result["retry_after"]))


def register(client, name):
    if not MANAGED.fullmatch(name):
        raise ValueError("invalid managed object")
    expiry = now() + DATASET_TTL
    client.table("mi_datasets").insert({"object_name": name, "expires_at": expiry.isoformat()}).execute()
    return expiry


def active(client, name):
    """Check the authoritative expiry before reading or using cached data."""
    if not valid_object(name):
        return False
    if not MANAGED.fullmatch(name):
        return True  # Old uploads are deliberately not automatically expired.
    rows = client.table("mi_datasets").select("expires_at").eq("object_name", name).limit(1).execute().data
    return bool(rows and datetime.fromisoformat(rows[0]["expires_at"]) > now())


def remove_dataset(client, name, bucket="datasets"):
    if not valid_object(name):
        raise ValueError("invalid dataset object")
    # Delete bytes through Storage API, never by deleting storage.objects rows.
    client.storage.from_(bucket).remove([name])
    if MANAGED.fullmatch(name):
        client.table("mi_datasets").delete().eq("object_name", name).execute()


def cleanup(client, bucket="datasets"):
    """Distributed 10-minute lease; clean a small bounded batch per active visit."""
    allowed, _ = quota(client, hashlib.sha256(b"market-insights-cleanup-v1").hexdigest(), "cleanup")
    if not allowed:
        return 0
    rows = (client.table("mi_datasets").select("object_name")
            .lte("expires_at", now().isoformat()).order("expires_at").limit(25).execute().data)
    names = [row["object_name"] for row in rows if MANAGED.fullmatch(row["object_name"])]
    if names:
        client.storage.from_(bucket).remove(names)
        client.table("mi_datasets").delete().in_("object_name", names).execute()
    client.table("mi_rate_limits").delete().lt("window_start", (now() - timedelta(days=2)).isoformat()).execute()
    return len(names)


class AnalyticsCache:
    """Warm-worker derived-result cache, bounded by entries and representation size."""
    def __init__(self, max_entries=8, ttl=300, max_bytes=4 * 1024 * 1024):
        self.entries = OrderedDict()
        self.lock = threading.Lock()
        self.max_entries, self.ttl, self.max_bytes = max_entries, ttl, max_bytes

    def get_or_compute(self, key, compute):
        with self.lock:
            hit = self.entries.get(key)
            if hit and time.monotonic() < hit[0]:
                self.entries.move_to_end(key)
                return hit[1]
            self.entries.pop(key, None)
        result = compute()
        # Only JSON-like derived results and HTML strings are cached. Estimate their size.
        size = len(repr(result).encode())
        if size <= self.max_bytes:
            with self.lock:
                self.entries[key] = (time.monotonic() + self.ttl, result, size)
                self.entries.move_to_end(key)
                while len(self.entries) > self.max_entries or sum(e[2] for e in self.entries.values()) > self.max_bytes:
                    self.entries.popitem(last=False)
        return result

    def invalidate(self, name):
        with self.lock:
            for key in list(self.entries):
                if key[0] == name:
                    self.entries.pop(key)


# Backward-compatible name used by the forecasting tests.
ForecastCache = AnalyticsCache
