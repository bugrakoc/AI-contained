# SPDX-License-Identifier: GPL-3.0-only
import json
import unittest
from lifecycle import migration_quiescence as m


class QuiescenceTests(unittest.TestCase):
    def observation(self, live=False):
        states = {u: {"load": "loaded" if u in m.tx.OLD + (m.tx.KEEP,) else "not-found",
                      "active": "active" if u == m.tx.KEEP or live and u in m.ACTIVE_LEGACY
                      else "inactive"} for u in m.UNITS}
        consumers = {v: set() for v in m.VOLUMES}
        if live:
            for component, mounts in m.adoption.MOUNTS.items():
                for key in mounts:
                    consumers[m.adoption.VOLUMES[key]] = {m.adoption.NAMES[component]}
        return (states, [], set(m.OLD_CONTAINERS) if live else set(), consumers,
                {"bind_mounts_checked": 0, "overlapping_bind_mounts": 0,
                 "unreviewed_mount_types": 0}, True)

    def test_live_is_not_quiescent(self):
        result = m.evaluate(self.observation(True))
        self.assertTrue(result["legacy_baseline_matches"])
        self.assertFalse(result["quiescent"])

    def test_stopped_is_quiescent(self):
        self.assertTrue(m.evaluate(self.observation())["quiescent"])

    def test_each_blocker_independently(self):
        for i, replacement in ((1, [m.tx.OLD[0]]), (2, {next(iter(m.OLD_CONTAINERS))}),
                               (4, {"bind_mounts_checked": 1, "overlapping_bind_mounts": 1,
                                    "unreviewed_mount_types": 0}), (5, False)):
            obs = list(self.observation())
            obs[i] = replacement
            self.assertFalse(m.evaluate(obs)["quiescent"])
        obs = self.observation()
        obs[3][m.VOLUMES[0]].add("other")
        self.assertFalse(m.evaluate(obs)["quiescent"])
        obs = self.observation()
        obs[0][m.tx.NEW[0]]["active"] = "failed"
        self.assertFalse(m.evaluate(obs)["quiescent"])

    def test_jobs_strict_and_scoped(self):
        self.assertEqual(m.jobs("1 other.service start running\n2 " + m.tx.OLD[0] +
                                " stop waiting"), [m.tx.OLD[0]])
        self.assertEqual(m.jobs(""), [])
        for text in ("bad", "1 a start waiting\n1 b stop running", "1 a start unknown"):
            with self.assertRaises(m.Error):
                m.jobs(text)

    def test_overlap_boundaries(self):
        self.assertTrue(m.overlaps("/store", "/store/vol/_data"))
        self.assertTrue(m.overlaps("/store/vol/_data/sub", "/store/vol"))
        self.assertFalse(m.overlaps("/store/volume-other", "/store/volume"))

    def test_bind_scan_canonical_alias(self):
        def podman(*args):
            if args[0] == "container":
                return json.dumps([{"Type": "bind", "Source": "/alias"},
                                   {"Type": "volume", "Source": "/irrelevant"}])
            paths = json.loads(args[-1])
            return json.dumps([("/store/" + m.VOLUMES[0] + "/_data") if p == "/alias" else p for p in paths])
        result = m.bind_scan(podman, {"other"}, "/store")
        self.assertEqual(result["overlapping_bind_mounts"], 1)

    def test_bad_inventory_rejected(self):
        for raw in ("name\nname", "bad name"):
            with self.assertRaises(m.Error):
                m.names(raw)

    def test_overlap_details_opt_in_and_no_exemption(self):
        source = "/store"
        def podman(*args):
            if args[0] == "container":
                return json.dumps([{"Type": "bind", "Source": source,
                                    "Destination": "/host-data", "RW": False},
                                   {"Type": "bind", "Source": "/unrelated",
                                    "Destination": "/private", "RW": True}])
            return args[-1]
        redacted = m.bind_scan(podman, {"other"}, "/store")
        self.assertNotIn("overlap_details", redacted)
        self.assertNotIn("other", json.dumps(redacted))
        detailed = m.bind_scan(podman, {"other"}, "/store", show_details=True)
        self.assertEqual(redacted["overlapping_bind_mounts"], 1)
        self.assertEqual(detailed["overlapping_bind_mounts"], 1)
        self.assertEqual(len(detailed["overlap_details"]), 1)
        row = detailed["overlap_details"][0]
        self.assertEqual(row["container"], "other")
        self.assertEqual(row["source"], source)
        self.assertFalse(row["writable"])
        self.assertEqual({v["volume"] for v in row["matches"]}, set(m.VOLUMES))
        self.assertNotIn("/unrelated", json.dumps(detailed))
        obs = list(self.observation())
        obs[4] = detailed
        self.assertFalse(m.evaluate(obs)["quiescent"])
