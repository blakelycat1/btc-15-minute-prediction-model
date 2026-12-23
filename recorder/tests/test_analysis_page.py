"""The /analysis page only reads saved files and reports, and survives an empty folder."""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1])); import recorder
class T(unittest.TestCase):
    def test_empty_folder_reports_failure_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            recorder.DATA = Path(d); recorder._AN.update(t=0., text="")
            self.assertIn("analysis failed", recorder.analysis()); self.assertEqual(list(Path(d).iterdir()), [])
if __name__ == "__main__": unittest.main()
