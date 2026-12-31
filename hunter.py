#!/usr/bin/env python3
"""
Claude Guest Pass Hunter Pro.

Combines the best ideas from the public guest-pass monitor repos into one
stdlib-only tool:
  - parallel public sources (directory, Reddit RSS, grep.app, Hacker News,
    public Telegram channel previews, extra RSS feeds you configure)
  - persistent dedupe state, freshness-aware first-seen tracking
  - alert-first flow: new codes go to Telegram/Discord immediately,
    verification happens after (codes die in minutes; speed wins)
  - verification via the referral API endpoint with page-marker fallback
  - local loop mode (default 60s) or one-shot mode for GitHub Actions

No session cookies. Optional X and Threads searches use official APIs only.

Env:
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID   Telegram alerts
  DISCORD_WEBHOOK_URL                    Discord alerts
  TELEGRAM_CHANNELS                      comma list, default claudereferrallinks,aiatmax
  EXTRA_FEEDS                            comma list of extra RSS/text URLs
  ALERT_BEFORE_VERIFY                    1 (default) or 0 (valid-only alerts)

Usage:
  python3 hunter.py --once --dry-run
  python3 hunter.py --interval 60
"""
import argparse
import concurrent.futures
import json
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CODE_RE = re.compile(r'''(?<![\w@./:=+-])(?:https://)?(?i:claude\.ai)/referral/([A-Za-z0-9_-]{8,24})/?(?=$|[\s<>"'?#),;\]])''')
OPTIONAL = {
    'x': ('X_BEARER_TOKEN', 'https://api.x.com/2/tweets/search/recent?' + urllib.parse.urlencode({
        'query': '("claude guest pass" OR url:"claude.ai/referral") -is:retweet',
        'tweet.fields': 'created_at,entities', 'max_results': 20})),
    'threads': ('THREADS_ACCESS_TOKEN', 'https://graph.threads.com/v1.0/keyword_search?' + urllib.parse.urlencode({
        'q': 'claude guest pass', 'search_type': 'RECENT', 'fields': 'id,text,timestamp'})),
}
UA = "Mozilla/5.0 (compatible; claude-guest-pass-hunter-pro/1.0)"
DEAD_MARKERS = ("no longer valid", "tidak lagi valid", "link is invalid")
LIVE_MARKERS = ("7 days", "7-day", "free week", "seminggu", "guest pass")


def log(msg):
    ts = datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S %Z")
    print(f"[{ts}] {msg}", flush=True)


def sources():
    q = urllib.parse.quote("claude.ai/referral")
    src = [
        ('github', 'https://api.github.com/search/issues?q=%22claude.ai%2Freferral%22&sort=created&order=desc&per_page=20'),
        ('lobsters', 'https://lobste.rs/newest.rss'),
        ('nodeloc', 'https://www.nodeloc.com/latest.rss'),
        ('linuxdo', 'https://linux.do/latest.rss'),
        ('mastodon', 'https://mastodon.social/api/v2/search?q=claude%20referral&resolve=false&limit=20&type=statuses'),
        ('lemmy', 'https://lemmy.world/api/v3/search?q=claude%20referral&type_=Posts&sort=New&limit=20'),
        ("directory", "https://claudecoworkcourse.com/claude-guest-passes"),
        ("reddit-rss", f"https://www.reddit.com/search.rss?q={q}&sort=new"),
        ("grep-app", f"https://grep.app/api/search?q={q}"),
        ("hacker-news",
         f"https://hn.algolia.com/api/v1/search_by_date?query={q}&hitsPerPage=30"),
    ]
    channels = os.environ.get(
        "TELEGRAM_CHANNELS", "claudereferrallinks,aiatmax")
    for ch in [c.strip() for c in channels.split(",") if c.strip()]:
        src.append((f"telegram:{ch}", f"https://t.me/s/{ch}"))
    for url in [u.strip() for u in os.environ.get("EXTRA_FEEDS", "").split(",")
                if u.strip()]:
        src.append((f"feed:{urllib.parse.urlparse(url).netloc}", url))
    src.extend((name, url) for name, (key, url) in OPTIONAL.items() if os.getenv(key, '').strip())
    return src


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def source_request(url):
    if not url.startswith('https://'):
        raise ValueError('HTTPS required')
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for key, endpoint in OPTIONAL.values():
        if url == endpoint:
            req.add_unredirected_header('Authorization', 'Bearer ' + os.environ[key].strip())
    return req


def fetch(url, timeout=20):
    req = source_request(url)
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as resp:
        limit = 2_000_000
        if resp.status != 200 or int(resp.headers.get('Content-Length', 0)) > limit:
            raise ValueError('unexpected response')
        body = resp.read(limit + 1)
        if len(body) > limit:
            raise ValueError('response too large')
        return body.decode('utf-8')


def extract(text):
    codes = []
    for code in CODE_RE.findall(text):
        if "•" in code or code.endswith(("-", "_")):
            continue
        if code.lower() in ("example", "placeholder", "yourcode"):
            continue
        codes.append(code)
    return codes


def parse_source(name, body):
    """Adapted from Festouille/claude-referral-hunter (see LICENSE-Festouille)."""
    if name in ('lobsters', 'nodeloc', 'linuxdo'):
        if '<!DOCTYPE' in body.upper():
            raise ValueError('unexpected doctype')
        channel = ET.fromstring(body).find('channel')
        if channel is None:
            raise ValueError('missing RSS channel')
        rows = [dict(title=x.findtext('title'), body=x.findtext('description'),
                     created_at=x.findtext('pubDate')) for x in channel.findall('item')]
    elif name in ('github', 'lemmy', 'mastodon', 'x', 'threads', 'hacker-news'):
        data = json.loads(body)
        key = {'github': 'items', 'lemmy': 'posts', 'mastodon': 'statuses',
               'hacker-news': 'hits'}.get(name, 'data')
        if name == 'x' and data.get('meta', {}).get('result_count') == 0:
            return []
        rows = data[key]
    else:
        return extract(body)
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError('unexpected result size')
    now = time.time()
    found = {}
    for item in rows:
        row = item['post'] if name == 'lemmy' else item
        stamp = row.get('created_at') or row.get('timestamp') or row.get('published')
        if not isinstance(stamp, str):
            continue
        try:
            dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
        except ValueError:
            dt = parsedate_to_datetime(stamp)
        if not dt.tzinfo or not 0 <= now - dt.timestamp() <= 1200:
            continue
        parts = [row.get(k) or '' for k in ('title', 'name', 'text', 'body', 'url',
                                           'content', 'story_text', 'comment_text')]
        if name == 'mastodon':
            parts.append((row.get('card') or {}).get('url') or '')
        if name == 'x':
            parts.extend(u.get('expanded_url') or '' for u in row.get('entities', {}).get('urls', []))
        text = '\n'.join(parts)
        if re.search(r'\b(?:already claimed|expired|all taken|sudah habis|sudah dipakai)\b', text, re.I):
            continue
        for code in extract(text):
            found[code] = None
    return list(found)


def scan():
    """Fetch all sources in parallel. Return {code: source}."""
    found = {}

    def one(item):
        name, url = item
        try:
            return name, parse_source(name, fetch(url)), None
        except Exception as e:  # blocked/dead source: log, keep going
            return name, [], getattr(e, 'code', type(e).__name__)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for name, codes, err in pool.map(one, sources()):
            if err:
                log(f"source {name} blocked/failed: {err}")
            else:
                log(f"source {name}: {len(set(codes))} candidates")
            for code in codes:
                found.setdefault(code, name)
    return found


def verify(code):
    """valid / invalid / unverified. API endpoint first, page fallback."""
    try:
        data = json.loads(fetch(f"https://claude.ai/api/referral/code/{code}"))
        blob = json.dumps(data).lower()
        if any(k in blob for k in ("invalid", "expired", "used", "not_found")):
            return "invalid"
        if any(k in blob for k in ("valid", "active", "available")):
            return "valid"
    except Exception:
        pass
    try:
        text = fetch(f"https://claude.ai/referral/{code}").lower()
    except Exception:
        return "unverified"
    if any(m in text for m in DEAD_MARKERS):
        return "invalid"
    if any(m in text for m in LIVE_MARKERS):
        return "valid"
    return "unverified"


def post_json(url, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.status, resp.read().decode("utf-8", errors="ignore")


def alert(text):
    sent = False
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat_id:
        try:
            status, body = post_json(
                f"https://api.telegram.org/bot{token}/sendMessage",
                {"chat_id": chat_id, "text": text})
            sent = json.loads(body).get("ok", False)
            if not sent:
                log('telegram alert rejected')
        except Exception as e:
            log(f"telegram alert failed: {type(e).__name__}")
    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if webhook:
        try:
            post_json(webhook, {"content": text})
            sent = True
        except Exception as e:
            log(f"discord alert failed: {type(e).__name__}")
    if not sent:
        log('No notifier acknowledged the alert')
    return sent


class State:
    def __init__(self, path):
        self.path = Path(path)
        self.data = {}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text())
            except Exception:
                self.data = {}

    def seen(self, code):
        return code in self.data

    def record(self, code, source, status="unverified"):
        self.data[code] = {
            "source": source, "status": status,
            "first_seen": datetime.now(timezone.utc).isoformat()}

    def set_status(self, code, status):
        if code in self.data:
            self.data[code]["status"] = status

    def save(self):
        self.path.write_text(json.dumps(self.data, indent=1, sort_keys=True))


def run_once(state, dry_run=False):
    found = scan()
    new = {c: s for c, s in found.items() if not state.seen(c)}
    log(f"scan: {len(found)} visible, {len(new)} new")
    alert_first = os.environ.get("ALERT_BEFORE_VERIFY", "1") != "0"
    for code, source in new.items():
        url = f"https://claude.ai/referral/{code}"
        state.record(code, source)  # record first: never alert twice
        if dry_run:
            log(f"[dry-run] new candidate from {source}")
            continue
        if alert_first:
            alert(f"Claude Guest Pass (belum terverifikasi), klaim sekarang: "
                  f"{url}\nSiapa cepat dia dapat. Akun belum pernah "
                  f"langganan/trial, wajib kartu, batalkan sebelum hari "
                  f"ke-7. Sumber: {source}.")
        status = verify(code)
        state.set_status(code, status)
        log(f"new candidate from {source}: {status}")
        if not alert_first and status == "valid":
            alert(f"Claude Guest Pass VALID, klaim sekarang: {url}\n"
                  f"Siapa cepat dia dapat. Sumber: {source}.")
    if not dry_run:
        state.save()
    return len(new)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--interval", type=int, default=60,
                    help="loop seconds (default 60, min 20)")
    ap.add_argument("--state-file", default="state.json")
    ap.add_argument("--sources", action="store_true", help="list sources")
    args = ap.parse_args()
    if args.sources:
        for name, url in sources():
            print(f"{name}\t{url}")
        return 0
    state = State(args.state_file)
    if args.once:
        run_once(state, dry_run=args.dry_run)
        return 0
    interval = max(20, args.interval)
    log(f"hunter pro started, every {interval}s, state: {args.state_file}")
    while True:
        try:
            run_once(state, dry_run=args.dry_run)
        except Exception as e:
            log(f"scan error: {e}")
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
