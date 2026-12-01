# SPDX-License-Identifier: GPL-3.0-only
import unittest
from lifecycle import migration_rollback as m


class RollbackTests(unittest.TestCase):
    def fixture(self):
        original = {}
        for component, name in m.adoption.NAMES.items():
            rel = "containers/systemd/" + name + ".container"
            data = "[Container]\nImage=immutable\n"
            for key, (dest, writable) in m.adoption.MOUNTS[component].items():
                data += "Volume=" + m.adoption.VOLUMES[key] + ":" + dest + (":rw\n" if writable else ":ro\n")
            original[rel] = (data.encode(), 0o600)
        return original

    def test_remap_only_writable_sources(self):
        original = self.fixture()
        names = m.volume_names("a"*64)
        result = m.remap_sources(original, names)
        self.assertEqual(len(result), 3)
        for rel, item in result.items():
            before, mode = original[rel]
            reconstructed = item["content"]
            for key, name in names.items():
                reconstructed = reconstructed.replace("Volume=" + name + ":", "Volume=" + m.adoption.VOLUMES[key] + ":")
            self.assertEqual(reconstructed.encode(), before)
            self.assertEqual(item["mode"], "0600")
        self.assertIn("Volume=ai-contained-m1-models:/models:ro",
                      result["containers/systemd/ai-contained-m1-inference.container"]["content"])

    def test_missing_duplicate_or_overlapping_mount_refused(self):
        names = m.volume_names("a"*64)
        original = self.fixture()
        rel = "containers/systemd/ai-contained-m1-inference.container"
        raw, mode = original[rel]
        for data in (raw.replace(b"Volume=ai-contained-m1-ollama-state:", b"Volume=unexpected:"),
                     raw + b"Volume=ai-contained-m1-ollama-state:/root/.ollama:rw\n"):
            original[rel] = (data, mode)
            with self.assertRaises(m.Error):
                m.remap_sources(original, names)
        names["cache"] = m.adoption.VOLUMES["cache"]
        with self.assertRaises(m.Error):
            m.remap_sources(self.fixture(), names)

    def test_containment_fences_before_exact_stop(self):
        events = []
        state = ["new"]
        def fence(_):
            events.append("fence")
            state[0] = None
        def command(*args):
            self.assertEqual(state[0], None)
            events.append(args)
        report = {"quiescent": True, "queued_units": [], "known_containers_present": [],
                  "named_volume_consumer_counts": {"ui": 0}}
        self.assertEqual(m.contain(None, command, lambda: report, role=lambda _: state[0], fence=fence), report)
        self.assertEqual(events, ["fence", ("stop", *m.tx.NEW)])

    def test_containment_refuses_legacy_and_nonquiescence(self):
        with self.assertRaises(m.Error):
            m.contain(None, self.fail, self.fail, role=lambda _: "legacy", fence=self.fail)
        with self.assertRaises(m.Error):
            m.contain(None, lambda *a: None, lambda: {"quiescent": False},
                      role=lambda _: None, fence=lambda _: None)

    def test_restore_wrong_approval_or_rehearsal_never_mutates(self):
        for rehearsal, answer in ((True, "correct"), (False, "wrong")):
            plan = {"operation": "prepare-fresh-rollback-volumes", "rehearsal_only": rehearsal,
                    "legacy_start_authorized": False, "restore_authorized": False}
            plan["plan_sha256"] = m.tx.digest_record(plan)
            phrase = "RESTORE-ROLLBACK " + plan["plan_sha256"] if answer == "correct" else answer
            with self.assertRaises(m.Error):
                m.restore_fresh(None, plan, phrase, self.fail, self.fail)
