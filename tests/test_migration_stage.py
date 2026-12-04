# SPDX-License-Identifier: GPL-3.0-only
import tempfile
from pathlib import Path
import unittest
from lifecycle import migration_stage as m


class StagingTests(unittest.TestCase):
    def files(self):
        return {rel: {"content": "fixture\n", "sha256": m.preview.digest(b"fixture\n"),
                      "mode": "0700" if rel.endswith(".sh") else "0600"}
                for rel in m.cfg.NEW}

    def test_exact_configuration_inventory(self):
        files = self.files()
        self.assertEqual(set(m.validate_files(files)), m.cfg.NEW)
        files["unrelated.service"] = files[next(iter(files))]
        with self.assertRaises(m.Error):
            m.validate_files(files)

    def test_modified_content_or_mode_refused(self):
        for key, value in (("content", "other"), ("mode", "0777")):
            files = self.files()
            files[next(iter(files))][key] = value
            with self.assertRaises(m.Error):
                m.validate_files(files)

    def test_exclusive_file_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "helper"
            m.atomic_install(path, b"fixture", 0o700)
            self.assertEqual(m.cfg.read_file(path), (b"fixture", 0o700))
            with self.assertRaises(FileExistsError):
                m.atomic_install(path, b"other", 0o600)
            self.assertEqual(m.cfg.read_file(path), (b"fixture", 0o700))
            self.assertEqual({p.name for p in path.parent.iterdir()}, {"helper"})

    def test_existing_symlink_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "link"
            path.symlink_to("missing")
            with self.assertRaises(FileExistsError):
                m.atomic_install(path, b"fixture", 0o600)
            self.assertEqual(str(path.readlink()), "missing")

    def test_approval_mismatch_never_locks(self):
        stage = {"operation": "stage-fenced-configuration", "activation_authorized": False}
        stage["plan_sha256"] = m.tx.digest_record(stage)
        with self.assertRaises(m.Error):
            m.execute(None, None, stage, "STAGE", self.fail, self.fail, self.fail,
                      self.fail, self.fail, lock=self.fail)

    def test_reversal_approval_mismatch_never_locks(self):
        plan = {"operation": "reverse-fenced-staging"}
        plan["plan_sha256"] = m.tx.digest_record(plan)
        with self.assertRaises(m.Error):
            m.reverse(None, None, plan, "REVERSE-STAGE", self.fail, self.fail,
                      self.fail, self.fail, lock=self.fail)

    def test_generated_normalization_preserves_directives_and_arguments(self):
        self.assertEqual(m.normalized("# comment\n\n[Service]\nExecStart=/usr/bin/podman run --pull=never\n"),
                         "[Service]\nExecStart=/usr/bin/podman run --pull=never")
        self.assertNotEqual(m.normalized("ExecStart=podman run --pull=never"),
                            m.normalized("ExecStart=podman run --pull=always"))

    def test_unexpected_reverse_dependency_refused(self):
        def query(*args):
            return "default.target" if args[3] == "WantedBy" else ""
        with self.assertRaises(m.Error):
            m.verify_dependencies("ai-contained.target", query)

    def test_cross_role_dependency_refused(self):
        def query(*args):
            return m.tx.OLD[0] if args[3] == "Wants" else ""
        with self.assertRaises(m.Error):
            m.verify_dependencies("ai-contained.target", query)

    def review_fixture(self):
        review = {"mode": "nvidia", "blockers": [],
                  "hardware": {"mode": "nvidia", "cdi_all": True,
                               "host_gpu_detected": True, "broad_devices_permission_off": True,
                               "temporary_xserver_permission_on": True, "host_checks_passed": True},
                  "configuration": {"fixture": "unchanged"}}
        review["plan_sha256"] = m.tx.digest_record(review)
        return review

    def expired_review(self):
        review = self.review_fixture()
        expected = review["plan_sha256"]
        review["hardware"].update(temporary_xserver_permission_on=False, host_checks_passed=False)
        review["blockers"] = ["NVIDIA host prerequisites not satisfied"]
        review["plan_sha256"] = m.tx.digest_record(review)
        return review, expected

    def test_original_review_accepted(self):
        review = self.review_fixture()
        self.assertEqual(m.review_for_staging(review, review["plan_sha256"]), [])

    def test_expired_permission_only_deferred(self):
        review, expected = self.expired_review()
        before = m.tx.digest_record(review)
        self.assertTrue(m.review_for_staging(review, expected))
        self.assertEqual(m.tx.digest_record(review), before)
        self.assertFalse(review["hardware"]["temporary_xserver_permission_on"])
        self.assertTrue(review["blockers"])

    def test_other_drift_not_deferred(self):
        for field in ("cdi_all", "host_gpu_detected", "broad_devices_permission_off"):
            review, expected = self.expired_review()
            review["hardware"][field] = False
            review["plan_sha256"] = m.tx.digest_record(review)
            with self.assertRaises(m.Error):
                m.review_for_staging(review, expected)
        review, expected = self.expired_review()
        review["configuration"]["fixture"] = "changed"
        review["plan_sha256"] = m.tx.digest_record(review)
        with self.assertRaises(m.Error):
            m.review_for_staging(review, expected)

    def test_additional_blocker_or_bad_digest_refused(self):
        review, expected = self.expired_review()
        review["blockers"].append("Other blocker")
        review["plan_sha256"] = m.tx.digest_record(review)
        with self.assertRaises(m.Error):
            m.review_for_staging(review, expected)
        review, expected = self.expired_review()
        review["plan_sha256"] = "a"*64
        with self.assertRaises(m.Error):
            m.review_for_staging(review, expected)

    def test_loaded_assertion_typed_property(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)
            calls = []
            unit = "ai-contained.target"
            target = m.guard.selector_path(config) / "active/new.permit"
            def bus(*args):
                calls.append(args)
                if args[0] == "call":
                    return 'o "/org/freedesktop/systemd1/unit/ai_2dcontained_2etarget"'
                return 'a(sbbsi) 1 "AssertPathExists" false false "' + str(target) + '" 0'
            self.assertTrue(m.assert_loaded(config, unit, "new", bus))
            self.assertEqual(calls[0][-3:], ("LoadUnit", "s", unit))
            self.assertEqual(calls[1][-1], "Asserts")

    def test_assertion_requires_exact_positive_non_triggering_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)
            target = str(m.guard.selector_path(config) / "active/new.permit")
            valid = 'a(sbbsi) 1 "AssertPathExists" false false "' + target + '" 0'
            for invalid in ("", "a(sbbsi) 0", valid.replace("false false", "true false"),
                            valid.replace("false false", "false true"),
                            valid.replace("AssertPathExists", "AssertPathExistsGlob"),
                            valid.replace(target, target + ".other"), valid + " extra",
                            valid.replace("a(sbbsi) 1", "a(sbbsi) 2")):
                def bus(*args):
                    if args[0] == "call":
                        return 'o "/org/freedesktop/systemd1/unit/test"'
                    return invalid
                with self.assertRaises(m.Error):
                    m.assert_loaded(config, "ai-contained.target", "new", bus)

    def test_assertion_rejects_other_role_or_existing_permit(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)
            with self.assertRaises(m.Error):
                m.assert_loaded(config, m.tx.OLD[0], "new", self.fail)
            target = m.guard.selector_path(config) / "active/new.permit"
            target.parent.mkdir(parents=True)
            target.touch()
            def bus(*args):
                if args[0] == "call":
                    return 'o "/org/freedesktop/systemd1/unit/test"'
                return 'a(sbbsi) 1 "AssertPathExists" false false "' + str(target) + '" 0'
            with self.assertRaises(m.Error):
                m.assert_loaded(config, "ai-contained.target", "new", bus)

    def test_pending_effective_verification_can_be_reconciled_only_after_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = m.tx.Journal(Path(tmp), "a"*64)
            j.initialize()
            for step in m.tx.STEPS[:7]:
                j.advance(step, lambda: None, lambda: True)
            with self.assertRaises(m.Error):
                j.advance("verify_effective_units", lambda: None, lambda: False)
            state = j.read()
            with self.assertRaises(m.Error):
                j.reconcile_pending("verify_effective_units", state, lambda: False)
            self.assertEqual(j.read(), state)
            j.reconcile_pending("verify_effective_units", state, lambda: True)
            self.assertEqual(j.read()["completed"], list(m.tx.STEPS[:8]))
            self.assertIsNone(j.read()["pending"])

    def test_finish_verification_wrong_approval_never_locks(self):
        plan = {"operation": "finish-effective-verification", "activation_authorized": False}
        plan["plan_sha256"] = m.tx.digest_record(plan)
        with self.assertRaises(m.Error):
            m.finish_verification(None, None, plan, "VERIFY-STAGE", self.fail, self.fail,
                                  self.fail, lock=self.fail)

    def test_quadlet_observed_initial_option_permutations(self):
        import itertools
        for component, options in (
                ("execution", ["--pids-limit 128", "--pull never"]),
                ("webui", ["--pids-limit 128", "--pull never", "--ip 10.203.71.3"]),
                ("inference", ["--pids-limit 384", "--pull never", "--ip 10.203.71.2"])):
            prefix = "ExecStart=/usr/bin/podman run --name ai-contained-" + component + " --replace --rm --cgroups=split "
            suffix = " --init --network none --read-only " + "a"*64
            expected = m.normalized(prefix + " ".join(options) + suffix)
            for permutation in itertools.permutations(options):
                self.assertEqual(m.normalized(prefix + " ".join(permutation) + suffix), expected)

    def test_quadlet_exact_inference_label_environment_swap(self):
        prefix = ("ExecStart=/usr/bin/podman run --name ai-contained-inference --replace --rm --cgroups=split "
                  "--pids-limit 384 --ip 10.203.71.2 --pull never --init --network ai-contained-m1-net "
                  "--sdnotify=conmon -d --security-opt=no-new-privileges --device nvidia.com/gpu=all "
                  "--cap-drop all --read-only -v ai-contained-m1-models:/models:ro "
                  "-v ai-contained-m1-ollama-state:/root/.ollama:rw ")
        label = "--label io.ai-contained.component=inference"
        env = "--env AI_CONTAINED_INFERENCE_MODE=nvidia"
        tail = r' --health-cmd "[\"python\",\"-c\",\"print(1)\"]" ' + "a"*64
        expected = m.normalized(prefix + label + " " + env + tail)
        actual = prefix + env + " " + label + tail
        self.assertEqual(m.normalized(actual), expected)
        for changed in (actual.replace("=nvidia", "=cpu"), actual.replace("/models:ro", "/models:rw"),
                        actual.replace("print(1)", "print(2)"),
                        actual.replace("--cap-drop all", "--cap-drop NET_ADMIN")):
            self.assertNotEqual(m.normalized(changed), expected)

    def test_quadlet_other_values_and_order_not_normalized(self):
        base = ("ExecStart=/usr/bin/podman run --name ai-contained-execution --replace --rm --cgroups=split "
                "--pull never --pids-limit 128 --init --network none --read-only "
                "-v volume:/workspace:rw -v %t/ipc:/ipc:ro,z "
                "--env X=1 --env Y=2 --secret secret,type=env,target=KEY "
                "--health-retries 3 --memory=2g " + "a"*64)
        expected = m.normalized(base)
        for old, new in (("--pull never", "--pull always"), ("--pids-limit 128", "--pids-limit 256"),
                         ("--network none", "--network host"), ("--read-only", "--read-only=false"),
                         (":/ipc:ro,z", ":/ipc:rw,z"), ("--env X=1 --env Y=2", "--env Y=2 --env X=1"),
                         ("-v volume:/workspace:rw -v %t/ipc:/ipc:ro,z",
                          "-v %t/ipc:/ipc:ro,z -v volume:/workspace:rw"),
                         ("target=KEY", "target=OTHER"), ("--health-retries 3", "--health-retries 4"),
                         ("--memory=2g", "--memory=4g"), ("a"*64, "b"*64)):
            self.assertNotEqual(m.normalized(base.replace(old, new)), expected)
        self.assertNotEqual(m.normalized(base + " /bin/sh"), expected)

    def test_quadlet_duplicate_missing_or_unknown_prefix_option_not_normalized(self):
        prefix = "ExecStart=/usr/bin/podman run --name ai-contained-execution --replace --rm --cgroups=split "
        for group in ("--pull never --pull never --pids-limit 128 ",
                      "--pids-limit 128 ", "--pull never --ip 10.203.71.2 ",
                      "--pull never --unknown value --pids-limit 128 "):
            line = prefix + group + "--init " + "a"*64
            self.assertEqual(m.normalized(line), line)

    def test_retained_network_all_flag_permutations(self):
        import itertools
        prefix = "ExecStart=/usr/bin/podman network create --ignore "
        tail = " --driver bridge --subnet 10.203.71.0/29 --gateway 10.203.71.1 ai-contained-m1-net"
        flags = ("--disable-dns", "--internal", "--ipv6=false")
        expected = m.normalized(prefix + " ".join(flags) + tail)
        for permutation in itertools.permutations(flags):
            self.assertEqual(m.normalized(prefix + " ".join(permutation) + tail), expected)

    def test_retained_network_policy_changes_rejected(self):
        line = ("ExecStart=/usr/bin/podman network create --ignore --disable-dns --internal --ipv6=false "
                "--driver bridge --subnet 10.203.71.0/29 --gateway 10.203.71.1 ai-contained-m1-net")
        expected = m.normalized(line)
        for old, new in (("--disable-dns ", ""), ("--internal ", ""), ("--ipv6=false", "--ipv6=true"),
                         ("--internal", "--disable-dns"), ("--ignore", "--ignore=false"),
                         ("--driver bridge", "--driver macvlan"), ("10.203.71.0/29", "10.203.71.0/24"),
                         ("10.203.71.1", "10.203.71.2"), ("ai-contained-m1-net", "other-net"),
                         ("--internal", "--internal --opt x=y"),
                         ("--subnet 10.203.71.0/29 --gateway 10.203.71.1",
                          "--gateway 10.203.71.1 --subnet 10.203.71.0/29")):
            self.assertNotEqual(m.normalized(line.replace(old, new)), expected)
