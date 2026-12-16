import unittest
from unittest.mock import MagicMock, patch
from datetime import timedelta
from types import SimpleNamespace
from reliability import ForecastCache, active, client_hash, cleanup, now, quota, remove_dataset, require_private_bucket, storage_settings, valid_object

NAME = "managed/00000000-0000-0000-0000-000000000001.csv"
LEGACY = "00000000-0000-0000-0000-000000000002.csv"


class ReliabilityTests(unittest.TestCase):
    def test_production_refuses_legacy_or_missing_configuration(self):
        base = {"VERCEL_ENV":"production", "SUPABASE_URL":"legacy", "SUPABASE_KEY":"legacy"}
        for config in [base, {**base,"MI_SUPABASE_URL":"server","MI_SUPABASE_KEY":"sb_secret_mock","DATASET_BUCKET":"datasets"},
                       {**base,"MI_SUPABASE_URL":"server","MI_SUPABASE_KEY":"sb_publishable_mock","DATASET_BUCKET":"private"}]:
            with self.subTest(config=config), self.assertRaises(RuntimeError):
                storage_settings(config)
        ready = {**base, "MI_SUPABASE_URL":"server","MI_SUPABASE_KEY":"sb_secret_mock","DATASET_BUCKET":"private"}
        self.assertEqual(storage_settings(ready), ("server","sb_secret_mock","private"))
        self.assertEqual(storage_settings({"VERCEL_ENV":"preview","SUPABASE_URL":"preview","SUPABASE_KEY":"preview"}), ("preview","preview","datasets"))

    def test_private_bucket_guard(self):
        client = MagicMock()
        client.storage.get_bucket.return_value.public = True
        with self.assertRaises(RuntimeError):
            require_private_bucket(client, "private")
        client.storage.get_bucket.return_value.public = False
        require_private_bucket(client, "private")
        client.storage.get_bucket.assert_called_with("private")

    def test_custom_bucket_used_in_cleanup_and_removal(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value.data = {"allowed":True,"retry_after":600}
        client.table.return_value.select.return_value.lte.return_value.order.return_value.limit.return_value.execute.return_value.data = [{"object_name":NAME}]
        self.assertEqual(cleanup(client,"private"),1)
        client.storage.from_.assert_called_with("private")
        remove_dataset(client, NAME, "private")
        client.storage.from_.assert_called_with("private")

    def test_cache_hits_and_eviction(self):
        cache = ForecastCache(max_entries=1)
        compute = MagicMock(return_value={"chart":"chart"})
        cache.get_or_compute((NAME, "auto", 6), compute)
        cache.get_or_compute((NAME, "auto", 6), compute)
        compute.assert_called_once()
        cache.get_or_compute((NAME, "auto", 12), compute)
        cache.get_or_compute((NAME, "auto", 6), compute)
        self.assertEqual(compute.call_count, 3)
        cache.invalidate(NAME)
        self.assertFalse(cache.entries)

    def test_cache_expiry_and_size(self):
        cache = ForecastCache(ttl=0, max_bytes=100)
        compute = MagicMock(return_value="chart")
        cache.get_or_compute((NAME,), compute)
        cache.get_or_compute((NAME,), compute)
        self.assertEqual(compute.call_count, 2)
        cache.get_or_compute(("other",), lambda: "x"*200)
        self.assertNotIn(("other",), cache.entries)

    def test_quota_rpc(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value.data = {"allowed":False,"retry_after":8}
        self.assertEqual(quota(client, "a"*64, "upload"), (False, 8))
        client.rpc.assert_called_once_with("mi_consume_rate_limit",{"p_key":"a"*64,"p_action":"upload"})

    def test_untrusted_local_proxy_header(self):
        req = SimpleNamespace(headers={"x-vercel-forwarded-for":"1.2.3.4"}, remote_addr="127.0.0.1")
        with patch.dict("os.environ", {"VERCEL":""}):
            one = client_hash(req, "secret")
            req.headers["x-vercel-forwarded-for"] = "4.3.2.1"
            self.assertEqual(one, client_hash(req, "secret"))
        self.assertEqual(len(one),64)

    def test_expired_and_legacy(self):
        client = MagicMock()
        q = client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute
        q.return_value.data = [{"expires_at": (now()-timedelta(seconds=1)).isoformat()}]
        self.assertFalse(active(client, NAME))
        q.return_value.data = [{"expires_at": (now()+timedelta(seconds=1)).isoformat()}]
        self.assertTrue(active(client, NAME))
        self.assertTrue(active(client, LEGACY))
        self.assertFalse(valid_object("../other.csv"))

    def test_cleanup_only_managed_expired(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value.data = {"allowed":True,"retry_after":600}
        query = client.table.return_value.select.return_value.lte.return_value.order.return_value.limit.return_value.execute
        query.return_value.data = [{"object_name":NAME},{"object_name":LEGACY}]
        self.assertEqual(cleanup(client),1)
        client.storage.from_.return_value.remove.assert_called_once_with([NAME])
        client.table.return_value.delete.return_value.in_.assert_called_once_with("object_name",[NAME])

    def test_storage_failure_retains_registry(self):
        client = MagicMock()
        client.storage.from_.return_value.remove.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            remove_dataset(client, NAME)
        client.table.assert_not_called()
