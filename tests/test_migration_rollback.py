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

    def test_rehearsal_uses_distinct_approval_and_no_activation_identity(self):
        review = {"operation": "prepare-fresh-rollback-volumes", "rehearsal_only": True,
                  "activation_sha256": None, "legacy_start_authorized": False, "restore_authorized": False}
        review["plan_sha256"] = m.tx.digest_record(review)
        for phrase in ("RESTORE-ROLLBACK " + review["plan_sha256"], "REHEARSE-ROLLBACK bad"):
            with self.assertRaises(m.Error):
                m.restore_fresh(None, review, phrase, self.fail, self.fail, rehearsal=True)
        with self.assertRaises(m.Error):
            m.rehearse(None, None, review, "wrong", self.fail, self.fail, self.fail, self.fail, lock=self.fail)

    def test_rehearsal_command_allows_only_reviewed_volume_creation(self):
        token = "a"*64
        names = m.volume_names(token)
        calls = []
        commands = m.RehearsalCommands("/tmp", {"rollback_identity": token, "fresh_volumes": names},
                                       self.fail, run=lambda args, root, timeout: calls.append(args) or names["ui"])
        self.assertEqual(commands("volume", "create", "--label", m.LABEL + "=" + token, names["ui"]), names["ui"])
        for args in (("volume", "create", "--label", m.LABEL + "=" + token, "ai-contained-m2-ui"),
                     ("volume", "create", "--label", m.LABEL + "=" + "b"*64, names["ui"]),
                     ("volume", "rm", names["ui"]), ("run", "image"),
                     ("unshare", "bash", "-c", "anything")):
            with self.assertRaises(m.Error):
                commands(*args)
        self.assertEqual(len(calls), 1)

    def test_restore_adapter_rejects_wrong_archive_or_action(self):
        import json
        names = m.volume_names("a"*64)
        reviewed = {"rollback_identity": "a"*64, "fresh_volumes": names, "archive_receipts": {"ui": {"fixture": 1}}}
        cmd = m.RehearsalCommands("/tmp/backup", reviewed, self.fail, run=self.fail)
        prefix = ("unshare", "python3", "-B", "-c", m.vol.WORKER, str(m.vol.ROOT))
        for action, archive, receipt in (("create", "/tmp/backup/archives/ui.tar", {"fixture": 1}),
                                         ("restore", "/tmp/other/ui.tar", {"fixture": 1}),
                                         ("restore", "/tmp/backup/archives/ui.tar", {"fixture": 2})):
            with self.assertRaises(m.Error):
                cmd(*prefix, action, "/tmp/target", archive, json.dumps(receipt))

    def test_restore_adapter_rejects_original_volume_path(self):
        import json
        from unittest.mock import patch
        names = m.volume_names("a"*64)
        reviewed = {"rollback_identity": "a"*64, "fresh_volumes": names, "archive_receipts": {"ui": {"fixture": 1}}}
        cmd = m.RehearsalCommands("/tmp/backup", reviewed, lambda *a: "a"*64, run=self.fail)
        with patch.object(m.vol, "path_for", return_value=(m.Path("/tmp/fresh"), {})):
            with self.assertRaises(m.Error):
                cmd("unshare", "python3", "-B", "-c", m.vol.WORKER, str(m.vol.ROOT), "restore",
                    "/tmp/original", "/tmp/backup/archives/ui.tar", json.dumps({"fixture": 1}))

    def test_rollback_named_consumer_blocks_rehearsal(self):
        import json
        names = set(m.volume_names("a"*64).values())
        def query(*args):
            if args[:1] == ("info",):
                return "/tmp/store"
            if args[:1] == ("ps",):
                return "consumer"
            if args[:2] == ("container", "inspect"):
                return json.dumps([{"Type": "volume", "Name": sorted(names)[0]}])
            self.fail("unexpected query")
        with self.assertRaises(m.Error):
            m.no_target_consumers(query, names, [])
