import sys
import tempfile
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

    def test_fresh_sources(self):
        import json
        from unittest.mock import patch
        code = 'A' * 10
        url = 'https://claude.ai/referral/' + code
        stamp = '2026-12-31T10:00:00Z'
        samples = {
            'github': {'items': [{'created_at': stamp, 'body': url}]},
            'lemmy': {'posts': [{'post': {'published': stamp, 'url': url}}]},
            'mastodon': {'statuses': [{'created_at': stamp, 'card': {'url': url}}]},
            'threads': {'data': [{'timestamp': stamp, 'text': url}]},
            'x': {'data': [{'created_at': stamp, 'entities': {'urls': [{'expanded_url': url}]}}]},
        }
        rss = '<rss><channel><item><pubDate>Thu, 31 Dec 2026 10:00:00 GMT</pubDate><description>'+url+'</description></item></channel></rss>'
        now = hunter.datetime.fromisoformat(stamp).timestamp()
        for name, body in [('lobsters', rss), ('nodeloc', rss)] + [(n,json.dumps(d)) for n,d in samples.items()]:
            with self.subTest(name=name), patch.object(hunter.time, 'time', return_value=now+30):
                self.assertEqual(hunter.parse_source(name, body), [code])
                self.assertEqual(hunter.parse_source(name, body.replace('2026','2025')), [])
                self.assertEqual(hunter.parse_source(name, body.replace(url, 'already claimed '+url)), [])

    def test_sources_and_auth(self):
        from unittest.mock import patch
        with patch.dict(hunter.os.environ, {}, clear=True):
            names = dict(hunter.sources())
            self.assertTrue({'github','lobsters','mastodon','lemmy','nodeloc','linuxdo'} <= names.keys())
            self.assertTrue({'x','threads'}.isdisjoint(names))
            hunter.os.environ.update(X_BEARER_TOKEN='dummy-x', THREADS_ACCESS_TOKEN='dummy-t')
            enabled = dict(hunter.sources())
            for name, expected in [('x','Bearer dummy-x'), ('threads','Bearer dummy-t'), ('github',None)]:
                self.assertEqual(hunter.source_request(enabled[name]).get_header('Authorization'), expected)
                self.assertNotIn('dummy', enabled[name])
            self.assertIsNone(hunter.source_request(enabled['x']+'extra').get_header('Authorization'))

    def test_dry_run_private(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'state.json'
            code = 'A' * 10
            with patch.object(hunter, 'scan', return_value={code:'github'}), patch.object(hunter, 'alert') as notify, patch.object(hunter, 'verify') as check, patch.object(hunter,'log') as log:
                self.assertEqual(hunter.run_once(hunter.State(path), True), 1)
                notify.assert_not_called()
                check.assert_not_called()
                self.assertFalse(path.exists())
                self.assertNotIn(code,str(log.call_args_list))

    def test_link_boundary(self):
        link = 'https://claude.ai/referral/' + 'B'*10
        for text in [link+'…', link+'•••', 'not'+link, link+'suffix'*4, link+'/more']:
            self.assertFalse(hunter.extract(text))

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
