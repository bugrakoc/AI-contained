# SPDX-License-Identifier: GPL-3.0-only
import hashlib
from pathlib import Path
import tempfile
import unittest

from lifecycle import artifacts, core_build, execution_build as m


class ExecutionBuildTests(unittest.TestCase):
    def inspect(self, ref):
        assert ref in (m.PIN, "a"*64)
        return {"id": "a"*64, "os": "linux", "arch": "amd64", "repo_digests": [m.PIN]}

    def fixture(self, root):
        deb, wheel = b"synthetic deb", b"synthetic wheel"
        digest = lambda data: hashlib.sha256(data).hexdigest()
        files = {"apt.lock": b"example=1.0\n",
                 "requirements.lock": ("example==1.0 --hash=sha256:" + digest(wheel) + "\n").encode(),
                 "acquire.sh": b"synthetic"}
        for name, data in files.items():
            (root / name).write_bytes(data)
        (root / "debs").mkdir()
        (root / "wheels").mkdir()
        entries = {"debs/example_1.0_amd64.deb": deb, "wheels/example-1.0-py3-none-any.whl": wheel}
        for name, data in entries.items():
            (root / name).write_bytes(data)
        (root / "archives.sha256").write_text("".join(digest(data) + "  " + name + "\n" for name, data in entries.items()))
        return files, entries

    def test_pinned_plan(self):
        plan, files, context = m.prepare(self.inspect)
        self.assertEqual(plan, m.prepare(self.inspect)[0])
        self.assertEqual(plan["debian_packages"], 336)
        self.assertEqual(plan["python_wheels"], 12)
        self.assertEqual(plan["pull"], "never")
        self.assertEqual(plan["installation_network"], "none")
        self.assertFalse(plan["deploy"])
        self.assertIn(b"FROM " + b"\x24{BASE_IMAGE}", context["Containerfile"])
        self.assertEqual(set(context), {"Containerfile", "install.sh"})

    def test_standard_receipt_checks_locks_and_legacy_identity(self):
        acquisition, files, _ = m.prepare(self.inspect)
        apt, wheels = m.locks(files)
        archives = {"debs/example"+str(i)+".deb":"f"*64 for i in range(len(apt))}
        archives.update({"wheels/example"+str(i)+".whl":digest
                         for i,digest in enumerate(wheels)})
        evidence = {"archives":archives,"archive_bytes":1234}
        legacy = dict(acquisition, implementation={"ai-contained":"f"*64})
        legacy["plan_sha256"] = core_build.canonical({k:v for k,v in legacy.items()
                                                       if k != "plan_sha256"})
        plan = m.installation_plan(legacy,evidence)
        self.assertTrue(artifacts.standard_matches(plan,"execution"))
        wrong = dict(archives)
        wrong["wheels/example0.whl"] = "0"*64
        self.assertFalse(artifacts.standard_matches(m.installation_plan(
            legacy,dict(evidence,archives=wrong)),"execution"))
        legacy["inputs"] = dict(legacy["inputs"], **{"execution/install.sh":"0"*64})
        self.assertFalse(artifacts.standard_matches(m.installation_plan(legacy,evidence),"execution"))

    def test_reviewed_security_replacements(self):
        root = m.ROOT / "execution"
        upgrades = {
            "libssl3t64": ("3.5.9-1~deb13u1", "3.5.10-1~deb13u1"),
            "openssl": ("3.5.9-1~deb13u1", "3.5.10-1~deb13u1"),
            "openssl-provider-legacy": ("3.5.9-1~deb13u1", "3.5.10-1~deb13u1"),
            "libzstd1": ("1.5.7+dfsg-1", "1.5.7+dfsg-1+deb13u1"),
            "login.defs": ("1:4.17.4-2", "1:4.17.4-2+deb13u1"),
            "passwd": ("1:4.17.4-2", "1:4.17.4-2+deb13u1"),
        }
        lock = dict(line.split("=", 1) for line in (root/"apt.lock").read_text().splitlines())
        before = (root/"install.sh").read_text().split("cat > /tmp/security-before <<'EOF'\n")[1].split("\nEOF")[0]
        self.assertEqual(dict(line.split("=", 1) for line in before.splitlines()),
                         {k: v[0] for k,v in upgrades.items()})
        self.assertEqual({k:lock[k] for k in upgrades}, {k:v[1] for k,v in upgrades.items()})
        self.assertIn('diff -u /tmp/security-before /tmp/removals', (root/"install.sh").read_text())
        self.assertIn('"${security[@]}"', (root/"acquire.sh").read_text())
        self.assertIn('diff -u apt.lock /tmp/resolved', (root/"acquire.sh").read_text())

    def test_apt_simulation_addition_and_upgrade(self):
        import re
        import subprocess
        fixture = ("Inst example (1.0 Debian:stable [amd64])\n"
                   "Inst openssl [3.5.9-1~deb13u1] (3.5.10-1~deb13u1 Debian:stable-security [amd64])\n"
                   "Conf example (1.0 Debian:stable [amd64])\n")
        for name in ("acquire.sh", "install.sh"):
            script = (m.ROOT/"execution"/name).read_text()
            expression = re.search(r"sed -nE '([^']+)'", script)[1]
            result = subprocess.run(("sed", "-nE", expression), input=fixture,
                                    text=True, check=True, capture_output=True)
            self.assertEqual(result.stdout,
                             "example=1.0\nopenssl=3.5.10-1~deb13u1\n")

    def test_base_without_digest_fails(self):
        with self.assertRaises(core_build.BuildError):
            m.base(lambda ref: dict(self.inspect(ref), repo_digests=[]))

    def test_bundle_and_plan_binding(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files, entries = self.fixture(root)
            evidence = m.verify_bundle(root, files)
            self.assertEqual(evidence["archive_bytes"], sum(map(len, entries.values())))
            plan = m.installation_plan({"plan_sha256": "a"*64}, evidence)
            self.assertEqual(plan, m.installation_plan({"plan_sha256": "a"*64}, evidence))
            evidence = dict(evidence, archive_bytes=0)
            self.assertNotEqual(plan["plan_sha256"], m.installation_plan({"plan_sha256": "a"*64}, evidence)["plan_sha256"])

    def test_tampering(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files, entries = self.fixture(root)
            (root / next(iter(entries))).write_bytes(b"modified")
            with self.assertRaises(core_build.BuildError):
                m.verify_bundle(root, files)

    def test_extra_and_missing_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files, entries = self.fixture(root)
            p = root / "debs/extra.deb"
            p.write_bytes(b"x")
            with self.assertRaises(core_build.BuildError):
                m.verify_bundle(root, files)
            p.unlink()
            (root / next(iter(entries))).unlink()
            with self.assertRaises(core_build.BuildError):
                m.verify_bundle(root, files)

    def test_manifest_path_escape_and_duplicate(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files, _ = self.fixture(root)
            p = root / "archives.sha256"
            valid = p.read_text()
            for bad in ("a"*64 + "  debs/../escape.deb\n", valid.splitlines()[0] + "\n"):
                p.write_text(valid + bad)
                with self.assertRaises(core_build.BuildError):
                    m.verify_bundle(root, files)

    def test_symlink_and_lock_drift(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files, entries = self.fixture(root)
            (root / "apt.lock").write_bytes(b"changed")
            with self.assertRaises(core_build.BuildError):
                m.verify_bundle(root, files)
            (root / "apt.lock").write_bytes(files["apt.lock"])
            path = root / next(iter(entries))
            path.unlink()
            path.symlink_to("/dev/null")
            with self.assertRaises((OSError, core_build.BuildError)):
                m.verify_bundle(root, files)

    def test_wheel_manifest_cannot_override_lock(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files, entries = self.fixture(root)
            name = next(k for k in entries if k.startswith("wheels/"))
            (root / name).write_bytes(b"new wheel")
            p = root / "archives.sha256"
            p.write_text(p.read_text().replace(hashlib.sha256(entries[name]).hexdigest(),
                                               hashlib.sha256(b"new wheel").hexdigest()))
            with self.assertRaises(core_build.BuildError):
                m.verify_bundle(root, files)
