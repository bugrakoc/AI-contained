# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from lifecycle import migration_staged_activation as m


class StagedActivationTests(unittest.TestCase):
    def test_incomplete_or_unreviewed_stage_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {"completed": list(m.tx.STEPS[:7]), "pending": "verify_effective_units"}
            staged = {"plan_sha256": m.stage.REVIEWED_STAGE}
            with self.assertRaises(m.Error):
                m.completion(Path(tmp), {}, staged, state)
            state = {"completed": list(m.tx.STEPS[:8]), "pending": None}
            with self.assertRaises(m.Error):
                m.completion(Path(tmp), {}, {"plan_sha256": "a"*64}, state)

    def test_prior_activation_or_reversal_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staged = {"plan_sha256": m.stage.REVIEWED_STAGE}
            state = {"completed": list(m.tx.STEPS[:8]), "pending": None}
            for name in ("activation-intent.json", m.stage.REVERSE_INTENT, "recovery-intent.json"):
                path = root / name
                path.touch()
                with self.assertRaises(m.Error):
                    m.completion(root, {}, staged, state)
                path.unlink()

    def fragment_fixture(self, runtime):
        units = {}
        paths = {}
        directory = runtime / "systemd/generator"
        directory.mkdir(parents=True)
        for unit in m.tx.NEW + (m.tx.KEEP,):
            generated = unit in m.stage.GENERATED | {m.tx.KEEP}
            units[unit] = {"regeneration_matches": generated, "source_matches": True,
                           "fragment_sha256": m.preview.digest(unit.encode())}
            if generated:
                path = directory / unit
                path.write_bytes(unit.encode())
                paths[unit] = path
        def query(*args):
            return str(paths[args[1]])
        return {"units": units, "native_systemd_verify_passed": True}, query, paths

    def test_exact_previously_verified_fragments_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            expected, query, paths = self.fragment_fixture(runtime)
            self.assertEqual(m.verified_fragments(query, expected, runtime),
                             {unit: unit for unit in paths})

    def test_changed_raw_fragment_even_comment_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            expected, query, paths = self.fragment_fixture(runtime)
            unit = sorted(paths)[0]
            paths[unit].write_bytes(paths[unit].read_bytes() + b"\n# harmless text\n")
            with self.assertRaises(m.Error):
                m.verified_fragments(query, expected, runtime)

    def test_wrong_fragment_path_refused_even_with_matching_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            expected, query, paths = self.fragment_fixture(runtime)
            unit = sorted(paths)[0]
            paths[unit] = runtime / unit
            paths[unit].write_bytes(unit.encode())
            with self.assertRaises(m.Error):
                m.verified_fragments(query, expected, runtime)

    def test_missing_prior_verification_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            expected, query, paths = self.fragment_fixture(runtime)
            unit = sorted(paths)[0]
            expected["units"][unit]["regeneration_matches"] = False
            with self.assertRaises(m.Error):
                m.verified_fragments(query, expected, runtime)
            del expected["units"][unit]
            with self.assertRaises(m.Error):
                m.verified_fragments(query, expected, runtime)

    def test_live_effective_policy_must_still_match_receipt(self):
        expected = {"native_systemd_verify_passed": True, "units": {"test": {}}}
        def verify(*args, **kwargs):
            self.assertTrue(callable(kwargs["generate"]))
            return dict(expected, changed=True)
        with self.assertRaises(m.Error):
            m.reverify_effective(None, None, None, expected, verify=verify)

    def test_independent_matches_may_be_in_different_regenerations(self):
        units = m.stage.GENERATED | {m.tx.KEEP}
        loaded = {unit: "approved " + unit for unit in units}
        passes = iter([{unit: loaded[unit] if unit == target else "different"
                        for unit in units} for target in sorted(units)])
        self.assertEqual(m.independent_match(None, loaded, lambda _: next(passes), attempts=len(units)), loaded)

    def test_independent_match_refuses_unmatched_or_missing_unit(self):
        units = m.stage.GENERATED | {m.tx.KEEP}
        loaded = {unit: unit for unit in units}
        for generated in ({unit: "different" for unit in units}, {}):
            with self.assertRaises(m.Error):
                m.independent_match(None, loaded, lambda _: generated, attempts=2)

    def test_only_generated_hash_changes_permitted(self):
        import copy
        original = {"native_systemd_verify_passed": True, "units": {
            unit: {"fragment_sha256": "a"*64, "regeneration_matches": unit in m.stage.GENERATED | {m.tx.KEEP},
                   "source_matches": True} for unit in (*m.tx.NEW, m.tx.KEEP)}}
        current = copy.deepcopy(original)
        for unit in m.stage.GENERATED:
            current["units"][unit]["fragment_sha256"] = "b"*64
        self.assertTrue(m.same_policy(original,current))
        for unit, field, value in (("ai-contained.target","fragment_sha256","b"*64),
                                    ("ai-contained-execution.service","source_matches",False),
                                    ("ai-contained-execution.service","regeneration_matches",False)):
            bad = copy.deepcopy(current)
            bad["units"][unit][field] = value
            with self.assertRaises(m.Error):
                m.same_policy(original,bad)

    def test_refresh_requires_exact_approval_before_lock(self):
        reviewed = {"operation":"revalidate-fenced-checkpoint","activation_authorized":False}
        reviewed["plan_sha256"] = m.tx.digest_record(reviewed)
        with self.assertRaises(m.Error):
            m.finish_refresh(None,None,reviewed,"wrong",self.fail,self.fail,self.fail,lock=self.fail)
