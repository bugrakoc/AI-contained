# SPDX-License-Identifier: GPL-3.0-only
import json
import unittest

from lifecycle import artifacts, core_build, preview, release_manifest as release


def fixture():
    components = {}
    for i, component in enumerate(preview.COMPONENTS, 1):
        base = {"reference": artifacts.PINS[component], "id": "a"*64,
                "platform": "linux/amd64"}
        plan = {"schema": 1, "component": component, "operation":
                "offline-execution-build" if component == "execution" else "offline-core-build",
                "network": "none", "pull": "never", "deploy": False,
                "candidate": "localhost/ai-contained-"+component+":m3-fixture"}
        if component == "execution":
            plan["acquisition"] = {"base": base}
        else:
            plan["base"] = base
            if component == "inference":
                plan["ollama_source"] = {"reference": artifacts.base_references(component)[1],
                    "id": "f"*64, "platform": "linux/amd64"}
                from lifecycle import lean_core_build
                plan["security"] = lean_core_build.security_plan(lean_core_build.security_inputs())
        plan["plan_sha256"] = core_build.canonical(plan)
        components[component] = {
            "reference": release.REGISTRY+component+"@sha256:"+str(i)*64,
            "build_record": {"schema": 1, "kind": "local-controlled-build-record",
                             "plan": plan, "output_image_id": str(i+3)*64,
                             "platform": "linux/amd64", "runtime_validated": False,
                             "independent_attestation": False, "deployment_authorized": False}}
    return release.assemble("v0.1.0-rc.1", "b"*40, components)


def encode(value):
    raw = json.dumps(value, sort_keys=True).encode()
    return raw, preview.digest(raw)


class ReleaseManifestTests(unittest.TestCase):
    def test_review_preserves_digests_but_confers_no_authority(self):
        value = fixture()
        report = release.review(*encode(value))
        self.assertEqual(report["version"], value["version"])
        for key in ("publisher_identity_verified", "independent_attestation_verified",
                    "downloads_authorized", "deployment_authorized"):
            self.assertIs(report[key], False)
        for component in preview.COMPONENTS:
            self.assertEqual(report["images"][component]["reference"],
                             value["components"][component]["reference"])

    def test_checksum_and_duplicate_fields(self):
        raw, digest = encode(fixture())
        with self.assertRaises(release.Error):
            release.review(raw+b" ", digest)
        duplicate = raw.replace(b'"schema": 1', b'"schema": 1, "schema": 1', 1)
        with self.assertRaises(release.Error):
            release.review(duplicate, preview.digest(duplicate))

    def test_wrong_registry_tag_component_platform_or_plan(self):
        for field, val in (("repository", "other/project"), ("version", "latest"),
                           ("platform", "linux/arm64"), ("source_commit", "main")):
            with self.subTest(field=field), self.assertRaises(release.Error):
                release.review(*encode(dict(fixture(), **{field:val})))
        for ref in ("ghcr.io/other/ai-contained-inference@sha256:"+"1"*64,
                    release.REGISTRY+"webui@sha256:"+"1"*64,
                    release.REGISTRY+"inference:latest"):
            value = fixture()
            value["components"]["inference"]["reference"] = ref
            with self.assertRaises(release.Error):
                release.review(*encode(value))
        value = fixture()
        value["components"]["inference"]["build_record"]["plan"]["network"] = "host"
        with self.assertRaises(release.Error):
            release.review(*encode(value))

    def test_missing_and_duplicate_images_and_malformed_receipts(self):
        value = fixture()
        del value["components"]["webui"]
        with self.assertRaises(release.Error):
            release.review(*encode(value))
        value = fixture()
        value["components"]["webui"]["build_record"]["output_image_id"] = "4"*64
        with self.assertRaises(release.Error):
            release.review(*encode(value))
        for bad in (None, [], {"schema":1}):
            value = fixture()
            value["components"]["execution"]["build_record"] = bad
            with self.assertRaises(release.Error):
                release.review(*encode(value))

    def test_experimental_build_cannot_be_release_manifest(self):
        value = fixture()
        plan = value["components"]["inference"]["build_record"]["plan"]
        plan["experimental"] = True
        plan["plan_sha256"] = core_build.canonical(
            {k:v for k,v in plan.items() if k!="plan_sha256"})
        with self.assertRaisesRegex(release.Error, "Experimental"):
            release.review(*encode(value))

    def test_size_bound(self):
        raw = b" "* (release.LIMIT + 1)
        with self.assertRaises(release.Error):
            release.review(raw, preview.digest(raw))


class ReleaseRunnerTests(unittest.TestCase):
    def test_local_and_untrusted_event_refused_before_podman(self):
        import importlib.util
        import os
        from pathlib import Path
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("release_ci_fixture",
            Path(__file__).resolve().parents[1]/"scripts/release-ci-build.py")
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        for event in ("push", "pull_request", ""):
            with self.subTest(event=event), patch.dict(os.environ, {
                "GITHUB_ACTIONS":"true", "RUNNER_ENVIRONMENT":"github-hosted",
                "GITHUB_REPOSITORY": release.REPOSITORY, "GITHUB_EVENT_NAME":event,
                "GITHUB_SHA":"b"*40,
                "GITHUB_WORKFLOW_REF":release.REPOSITORY+"/.github/workflows/release-build-preview.yml@refs/heads/main"
            }, clear=True), patch.object(runner,"podman") as local, patch.object(runner,"command") as cmd:
                with self.assertRaises(release.Error):
                    runner.require_runner()
                local.assert_not_called()
                cmd.assert_not_called()

    def test_rehearsal_has_no_publish_permission(self):
        from pathlib import Path
        workflow = (Path(__file__).resolve().parents[1] /
                    ".github/workflows/release-build-preview.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("inputs.confirmation == 'REHEARSE'", workflow)
        self.assertIn("contents: read", workflow)
        self.assertNotIn("packages: write", workflow)
        self.assertNotIn("id-token: write", workflow)
        self.assertNotIn("pull_request:", workflow)
        self.assertNotIn("push:", workflow)
