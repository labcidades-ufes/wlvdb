import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_gloria_series import load_plan, run_stage, runtime_provenance
from export_gloria_wlv import safe_output


class GloriaSeriesTests(unittest.TestCase):
    def setUp(self):
        self.root = safe_output(Path(os.environ["TMPDIR"]) / ("gloria-series-test-" + uuid.uuid4().hex))
        self.root.mkdir()
        self.addCleanup(self.remove_fixture)
        self.input = self.root / "input.txt"
        self.input.write_text("source", encoding="utf-8")

    def remove_fixture(self):
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                        str(Path(__file__).with_name("remove_gloria_fixture.ps1")),
                        "-LiteralPath", str(self.root), "-CampaignRoot", os.environ["WLV_CAMPAIGN_ROOT"]],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def execute(self, name="example"):
        command = [sys.executable, "-c",
            "import pathlib,sys; p=pathlib.Path(sys.argv[1]); p.mkdir(); (p/'done.txt').write_text('result')",
            "{output}"]
        return run_stage(name, self.root, command, [self.input], [], ["done.txt"])

    def test_resume_authenticates_and_skips_execution(self):
        directory = self.execute()
        with patch("run_gloria_series.subprocess.run", side_effect=AssertionError("Must resume")):
            self.assertEqual(self.execute(), directory)

    def test_output_tampering_and_input_changes_block_resume(self):
        directory = self.execute()
        (directory / "done.txt").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Stage changed"):
            self.execute()
        self.execute("second")
        self.input.write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Stage changed"):
            self.execute("second")

    def test_partial_attempt_is_preserved_and_not_overwritten(self):
        partial = self.root / "example-001"
        partial.mkdir()
        (partial / "evidence.txt").write_text("failure", encoding="utf-8")
        directory = self.execute()
        self.assertEqual(directory.name, "example-002")
        self.assertEqual((partial / "evidence.txt").read_text(encoding="utf-8"), "failure")

    def test_duplicate_years_are_rejected_before_source_reads(self):
        plan = self.root / "plan.json"
        plan.write_text(json.dumps({"annual": [{"year": 2010}, {"year": 2010}]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unique integers"):
            load_plan(plan)

    def test_cross_scenario_reuse_references_files_and_rejects_tampering(self):
        original = self.execute("prepared")
        target = self.root / "zero"; target.mkdir()
        with patch("run_gloria_series.subprocess.run", side_effect=AssertionError("Must reuse")):
            reused = run_stage("prepared", target, [], [self.input], [], ["done.txt"], reuse_root=self.root)
        self.assertEqual(reused, original)
        self.assertFalse((target / "prepared-001").exists())
        receipt = json.loads((target / "prepared.stage.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["reused_checkpoint"]["path"], str(self.root / "prepared.stage.json"))
        (original / "done.txt").write_text("changed", encoding="utf-8")
        second = self.root / "other"; second.mkdir()
        with self.assertRaisesRegex(ValueError, "Cannot reuse changed"):
            run_stage("prepared", second, [], [self.input], [], ["done.txt"], reuse_root=self.root)

    def test_native_stage_cannot_be_reused_across_scenarios(self):
        target = self.root / "zero"; target.mkdir()
        with self.assertRaisesRegex(ValueError, "Only source and labour"):
            run_stage("native", target, [], [self.input], [], [], reuse_root=self.root)

    def test_runtime_requires_four_pinned_files_and_declares_two_threads(self):
        runtime_dir = self.root / "runtime"; runtime_dir.mkdir()
        for name in ("Rscript.exe", "R.dll", "Rblas.dll", "Rlapack.dll"):
            (runtime_dir / name).write_text(name, encoding="utf-8")
        runtime = runtime_provenance(runtime_dir / "Rscript.exe")
        self.assertEqual(runtime["threads"], 2)
        self.assertEqual(len(runtime["files"]), 4)
        self.assertEqual(runtime["environment"]["OPENBLAS_NUM_THREADS"], "2")
        (runtime_dir / "Rlapack.dll").unlink()
        with self.assertRaisesRegex(ValueError, "complete Windows R runtime"):
            runtime_provenance(runtime_dir / "Rscript.exe")

    def test_runtime_pin_is_saved_and_tampering_blocks_native_stage_reuse(self):
        runtime_dir = self.root / "runtime"; runtime_dir.mkdir()
        for name in ("Rscript.exe", "R.dll", "Rblas.dll", "Rlapack.dll"):
            (runtime_dir / name).write_text(name, encoding="utf-8")
        runtime = runtime_provenance(runtime_dir / "Rscript.exe")
        command = [sys.executable, "-c",
            "import pathlib,sys,os; p=pathlib.Path(sys.argv[1]); p.mkdir(); (p/'done.txt').write_text(os.environ['OPENBLAS_NUM_THREADS'])",
            "{output}"]
        directory = run_stage("runtime-test", self.root, command, [self.input], [], ["done.txt"], runtime=runtime)
        receipt = json.loads((self.root / "runtime-test.stage.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["runtime_provenance"], runtime)
        self.assertEqual((directory / "done.txt").read_text(), "2")
        with patch("run_gloria_series.subprocess.run", side_effect=AssertionError("Must resume")):
            self.assertEqual(run_stage("runtime-test", self.root, command, [self.input], [], ["done.txt"], runtime=runtime), directory)
        (runtime_dir / "Rblas.dll").write_text("tampered", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Runtime changed"):
            run_stage("runtime-test", self.root, command, [self.input], [], ["done.txt"], runtime=runtime)


if __name__ == "__main__":
    unittest.main()
