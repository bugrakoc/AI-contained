# SPDX-License-Identifier: GPL-3.0-only
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("audit_fixture",
    Path(__file__).resolve().parents[1]/"scripts/release-ci-audit.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class AuditTests(unittest.TestCase):
    def test_checksum_requires_unique_exact_filename_and_digest(self):
        digest = "a"*64
        self.assertEqual(audit.checksum(digest+"  binary.tar.gz\n","binary.tar.gz"),digest)
        for bad in ("",digest+"  other.tar.gz", "x"*64+"  binary.tar.gz",
                    (digest+"  binary.tar.gz\n")*2):
            with self.subTest(bad=bad), self.assertRaises(audit.ERROR):
                audit.checksum(bad,"binary.tar.gz")

    def test_summary_preserves_matches_and_missing_license(self):
        sbom = {"artifacts":[{"type":"deb","licenses":[]},
                             {"type":"python","licenses":[{"value":"MIT"}]}]}
        scan = {"matches":[
            {"vulnerability":{"severity":"High","fix":{"state":"fixed"}},
             "artifact":{"name":"fixture","version":"1"}},
            {"vulnerability":{"severity":"Critical","fix":{"state":"not-fixed"}},
             "artifact":{"name":"fixture","version":"1"}}],"ignoredMatches":[]}
        result = audit.summarize(sbom,scan)
        self.assertEqual(result["packages_without_detected_license"],1)
        self.assertEqual(result["severity_matches"],{"high":1,"critical":1})
        self.assertEqual(result["matches_with_known_fix"],{"high":1})
        self.assertEqual(result["top_high_critical_packages"][0]["matches"],2)
        with self.assertRaises(audit.ERROR):
            audit.summarize({"artifacts":[]},scan)
        with self.assertRaises(audit.ERROR):
            audit.summarize(sbom,{})

    def test_oci_config_identity_platform_and_manifest_integrity(self):
        def blob(value):
            raw = json.dumps(value).encode()
            digest = hashlib.sha256(raw).hexdigest()
            return {"digest":"sha256:"+digest,"size":len(raw)},("blobs/sha256/"+digest,raw)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"image.tar"
            config,c = blob({"os":"linux","architecture":"amd64"})
            manifest,m = blob({"config":config,"layers":[]})
            entries = [c,m,("index.json",json.dumps({"manifests":[manifest]}).encode())]
            with tarfile.open(path,"w") as tar:
                for name,raw in entries:
                    info = tarfile.TarInfo(name)
                    info.size = len(raw)
                    tar.addfile(info,io.BytesIO(raw))
            identity = audit.verify_archive(path,config["digest"][7:])
            self.assertEqual(identity["archive_manifest_digest"],manifest["digest"])
            with self.assertRaises(audit.ERROR):
                audit.verify_archive(path,"b"*64)

    def test_workflow_only_uploads_json_metadata(self):
        workflow = (Path(__file__).resolve().parents[1]/
                    ".github/workflows/release-build-preview.yml").read_text()
        self.assertIn("scripts/release-ci-audit.py",workflow)
        self.assertIn("ai-contained-release-audit/*.json",workflow)
        self.assertIn("retention-days: 7",workflow)
        self.assertNotIn("packages: write",workflow)


    def test_lean_context_preserves_existing_runtime_policy(self):
        lean_spec = importlib.util.spec_from_file_location("lean_fixture",
            Path(__file__).resolve().parents[1]/"scripts/release-ci-lean.py")
        lean = importlib.util.module_from_spec(lean_spec)
        lean_spec.loader.exec_module(lean)
        files, context = lean.context()
        self.assertEqual(set(context), {"Containerfile","supervisor.py",
                         "inference_proxy.py","health.py","gpu_policy.py"})
        recipe = context["Containerfile"].decode()
        for line in ("FROM ${OLLAMA_IMAGE} AS ollama_source",
                     "COPY --from=ollama_source /usr/bin/ollama /usr/bin/ollama",
                     "COPY --from=ollama_source /usr/lib/ollama/ /usr/lib/ollama/",
                     "OLLAMA_HOST=127.0.0.1:11434", "OLLAMA_NO_CLOUD=1",
                     "AI_CONTAINED_INFERENCE_MODE=cpu",
                     'ENTRYPOINT ["python","/opt/ai-contained/supervisor.py"]'):
            self.assertIn(line,recipe)
        self.assertNotIn("apt-get",recipe)
        self.assertRegex(lean.OLLAMA, r"^docker.io/ollama/ollama@sha256:[a-f0-9]{64}$")
        self.assertRegex(lean.PYTHON, r"^docker.io/library/python@sha256:[a-f0-9]{64}$")
        for key in set(context)-{"Containerfile"}:
            self.assertEqual(context[key], files[key])
        self.assertNotEqual(lean.PYTHON, lean.artifacts.PINS["inference"])


    def test_oci_directory_verifies_all_layers(self):
        with tempfile.TemporaryDirectory() as tmp:
            layout = Path(tmp)
            blobs = layout/"blobs"/"sha256"
            blobs.mkdir(parents=True)
            def blob(raw):
                digest = hashlib.sha256(raw).hexdigest()
                (blobs/digest).write_bytes(raw)
                return {"digest":"sha256:"+digest,"size":len(raw)}
            config = blob(json.dumps({"os":"linux","architecture":"amd64"}).encode())
            layer = blob(b"synthetic compressed layer")
            manifest = blob(json.dumps({"config":config,"layers":[layer]}).encode())
            (layout/"index.json").write_text(json.dumps({"manifests":[manifest]}))
            image = config["digest"][7:]
            result = audit.verify_layout(layout,image)
            self.assertEqual(result["source_format"],"oci-dir")
            self.assertEqual(result["compressed_layer_bytes"],layer["size"])
            with self.assertRaises(audit.ERROR):
                audit.verify_layout(layout,"a"*64)
            path = blobs/layer["digest"][7:]
            path.write_bytes(b"x"*layer["size"])
            with self.assertRaisesRegex(audit.ERROR,"OCI blob content differs"):
                audit.verify_layout(layout,image)
            path.unlink()
            path.symlink_to("/dev/null")
            with self.assertRaises(audit.ERROR):
                audit.verify_layout(layout,image)

    def test_scoped_retry_and_node24_action_pins(self):
        root = Path(__file__).resolve().parents[1]/".github/workflows"
        preview = (root/"release-build-preview.yml").read_text()
        self.assertIn("component:",preview)
        self.assertIn("fromJSON(inputs.component",preview)
        self.assertIn("actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",preview)
        for name in ("release-build-preview.yml","lifecycle-regression.yml"):
            workflow = (root/name).read_text()
            self.assertIn("actions/checkout@de0fac2e4500dabe0009e67214ff5f5447ce83dd",workflow)
            self.assertNotIn("ea165f8d65b6e75b540449e92b4886f43607fa02",workflow)
            self.assertNotIn("11bd71901bbe5b1630ceea73d27597364c9af683",workflow)


    def test_oci_directory_export_uses_compatible_podman_flags(self):
        source = Path(audit.__file__).read_text()
        self.assertIn('run("podman","--remote=false","save","--format","oci-dir",', source)
        self.assertNotIn('"save","--compress","--format","oci-dir"', source)
