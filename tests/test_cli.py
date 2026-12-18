# SPDX-License-Identifier: GPL-3.0-only
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lifecycle import s1, operations, s2_data
from lifecycle.host import Host, HostError


class CLITests(unittest.TestCase):
    def test_public_surface_and_options(self):
        commands={"install","start","stop","repair","update","rollback","add",
                  "remove","customize","backup","restore","uninstall","status","doctor"}
        parser=s1.parser()
        sub=next(a for a in parser._actions if a.dest=="operation")
        self.assertEqual(set(sub.choices),commands)
        for argv in (["--json","update","--dry-run"],["update","--json","--dry-run"]):
            a=parser.parse_args(argv)
            self.assertTrue(a.json and a.dry_run)
        self.assertIsNone(parser.parse_args(["install"]).mode)
        self.assertIsNone(parser.parse_args(["restore"]).backup)
        for argv in (["provision"],["install","--apply"],["update","webui","--image","a"*64]):
            with self.subTest(argv=argv), patch("sys.stderr",new_callable=io.StringIO), self.assertRaises(SystemExit):
                parser.parse_args(argv)

    def test_confirmation_default_no_and_eof(self):
        with patch("sys.stdin.isatty",return_value=True), patch("sys.stderr.isatty",return_value=True):
            for reply,allowed in (("",False),("n",False),("y",True),("YES",True),("INSTALL",False)):
                with patch("builtins.input",return_value=reply):
                    self.assertEqual(s1.confirm("INSTALL"),allowed)
            with patch("builtins.input",side_effect=EOFError):
                self.assertFalse(s1.confirm("INSTALL"))
        with patch("sys.stdin.isatty",return_value=False), self.assertRaises(HostError):
            s1.confirm("INSTALL")

    def test_integrated_human_output_handles_component_list(self):
        out=io.StringIO()
        s1.show({"operation":"install","profile":"core","mode":"cpu","components":["inference","webui"],
                 "provisioning":{"reused_images":{"webui":"a"*64}},"backup_before_switch":False},stream=out)
        self.assertIn("webui: reuse local image",out.getvalue())

    def test_apt_scope_is_shown_before_approval(self):
        out=io.StringIO()
        s1.show({"operation":"customize","profile":"local","mode":"cpu",
                 "components":["execution"],"provisioning":{"reused_images":{}},
                 "apt_dependency_scope":"Approval includes necessary signed APT additions from reviewed repositories; no base upgrades or replacements",
                 "backup_before_switch":True},stream=out)
        self.assertIn("Approval includes necessary signed APT additions",out.getvalue())
        self.assertIn("no base upgrades or replacements",out.getvalue())

    def test_dry_run_and_json_one_result(self):
        host=Mock()
        with patch.object(operations,"run",return_value={"operation":"update"}) as run, \
             patch("sys.stdout",new_callable=io.StringIO) as out:
            self.assertEqual(s1.main(["update","--dry-run","--json"],host=host),0)
        self.assertFalse(run.call_args.kwargs["apply"])
        self.assertTrue(json.loads(out.getvalue())["dry_run"])

    def test_absent_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            host=Mock()
            host.manifest=Path(tmp)/"absent"
            with patch("sys.stdout",new_callable=io.StringIO) as out:
                self.assertEqual(s1.main(["status","--json"],host=host),0)
            self.assertEqual(json.loads(out.getvalue())["state"],"absent")
            host.clean.assert_not_called()

    def test_restore_dry_run_lists_without_prompt(self):
        with patch.object(s2_data,"backup_choices",return_value=[]) as choices, \
             patch("builtins.input",side_effect=AssertionError), \
             patch("sys.stdout",new_callable=io.StringIO) as out:
            self.assertEqual(s1.main(["restore","--json","--dry-run"],host=Mock()),0)
        self.assertEqual(json.loads(out.getvalue())["backups"],[])
        choices.assert_called_once()

    def test_generator_preview_never_writes_temporary_files(self):
        host=Host()
        host.preview_only=True
        with patch("lifecycle.install_checks.generator_check",side_effect=AssertionError):
            host.generator({})

    def test_auto_mode_refuses_failed_nvidia_prerequisites(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            device=root/"gpu"
            device.mkdir()
            (device/"vendor").write_text("0x10de")
            (device/"class").write_text("0x030000")
            host=Host()
            with patch("lifecycle.host.Path",return_value=root), \
                 patch.object(host,"hardware",side_effect=HostError("NVIDIA policy")):
                with self.assertRaisesRegex(HostError,"NVIDIA policy"):
                    host.detect_mode()
            (device/"vendor").write_text("0x1234")
            with patch("lifecycle.host.Path",return_value=root):
                self.assertEqual(host.detect_mode(),"cpu")
