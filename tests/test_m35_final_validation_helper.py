# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in native helper UI and reviewed fixture retry regressions."""
import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/m3-final-cache-validation.py"
SPEC = importlib.util.spec_from_file_location("m35_final_validation",SCRIPT)
helper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(helper)


class FinalHelperTests(unittest.TestCase):
    def test_approval_prompt_on_stderr_is_echoed_after_full_plan(self):
        phrase = "ACQUIRE-APT " + "a"*64 + " " + "b"*32
        child = (
            "import json,sys\n"
            "assert sys.stdout.isatty() and sys.stderr.isatty()\n"
            "print(json.dumps({'approval_phrase':"+repr(phrase)+",'plan':{'package':'tree'}},indent=2),flush=True)\n"
            "sys.stderr.write('Type the exact approval phrase: ')\n"
            "sys.stderr.flush()\n"
        )
        output = io.BytesIO()
        wrapper = io.TextIOWrapper(output,encoding="utf-8",write_through=True)
        with patch.object(helper,"CLI",sys.executable), patch("sys.stdout",wrapper):
            helper.run_cli(dict(os.environ),"-c",child)
        wrapper.flush()
        text = output.getvalue().decode().replace("\r","")
        wrapper.detach()
        self.assertIn("Type the exact approval phrase: \nCopy this approval phrase:\n"+phrase+"\nApproval: ",text)
        # The echoed shell command itself contains the prompt literal.
        # Match the actual emitted prompt (the final occurrence).
        self.assertLess(text.index('"package": "tree"'),text.rindex("Type the exact approval phrase:"))
        self.assertEqual(text.count("Copy this approval phrase:"),1)

    def test_reviewed_fixture_reused_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp)
            path=Path(helper.request_file(directory,"tree","tree-reviewed.json"))
            before=path.stat()
            data=path.read_bytes()
            self.assertEqual(helper.request_file(directory,"tree","tree-reviewed.json",reuse=True),str(path))
            after=path.stat()
            self.assertEqual((before.st_ino,before.st_mtime_ns),(after.st_ino,after.st_mtime_ns))
            self.assertEqual(path.read_bytes(),data)
            path.write_text("{}")
            with self.assertRaises(helper.ops.Error):
                helper.request_file(directory,"tree","tree-reviewed.json",reuse=True)
            self.assertEqual(path.read_text(),"{}")


if __name__=="__main__":
    unittest.main()
