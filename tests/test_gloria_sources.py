import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from prepare_gloria_sources import index_sources
from export_gloria_wlv import safe_output


class GloriaSourceIndexTests(unittest.TestCase):
    def setUp(self):
        self.root = safe_output(Path(os.environ["TMPDIR"]) / ("gloria-sources-test-" + uuid.uuid4().hex))
        self.root.mkdir()
        self.addCleanup(self.remove_fixture)

    def remove_fixture(self):
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                        str(Path(__file__).with_name("remove_gloria_fixture.ps1")),
                        "-LiteralPath", str(self.root), "-CampaignRoot", os.environ["WLV_CAMPAIGN_ROOT"]],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def archive(self, kinds, year=2010, name="annual.zip"):
        target = self.root / name
        with zipfile.ZipFile(target, "w") as archive:
            for kind in kinds:
                archive.writestr(f"year/20260121_120secMother_AllCountries_002_{kind}-Results_{year}_060_Markup001(full).csv", "1,2\n")
        return target

    def test_pins_exact_members_and_whole_archive(self):
        path = self.archive(["T", "Y", "V", "TQ"])
        result = index_sources([path], 2010)
        self.assertEqual(set(result), {"T", "Y", "V", "Q"})
        self.assertEqual(len({v["sha256"] for v in result.values()}), 1)
        self.assertIn("_TQ-Results_2010_", result["Q"]["member"])

    def test_rejects_missing_year_and_satellite(self):
        path = self.archive(["T", "Y", "V"])
        with self.assertRaisesRegex(ValueError, "exactly once"):
            index_sources([path], 2010)
        with self.assertRaisesRegex(ValueError, "exactly once"):
            index_sources([path], 2011)

    def test_does_not_choose_arbitrary_duplicate(self):
        first = self.archive(["T", "Y", "V", "TQ"])
        second = self.archive(["T"], name="other.zip")
        with self.assertRaisesRegex(ValueError, "'T': 2"):
            index_sources([first, second], 2010)


if __name__ == "__main__":
    unittest.main()
