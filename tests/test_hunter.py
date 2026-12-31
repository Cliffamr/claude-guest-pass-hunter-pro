import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hunter


class ExtractTest(unittest.TestCase):
    def test_extracts_codes(self):
        text = "grab https://claude.ai/referral/AbC123xYz9 now"
        self.assertEqual(hunter.extract(text), ["AbC123xYz9"])

    def test_skips_masked_and_placeholder(self):
        text = ("claude.ai/referral/Ote•••••• "
                "claude.ai/referral/example "
                "claude.ai/referral/RealCode123")
        self.assertEqual(hunter.extract(text), ["RealCode123"])

    def test_state_dedupe(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            s = hunter.State(p)
            self.assertFalse(s.seen("AbC123xYz9"))
            s.record("AbC123xYz9", "test")
            s.save()
            s2 = hunter.State(p)
            self.assertTrue(s2.seen("AbC123xYz9"))


if __name__ == "__main__":
    unittest.main()
