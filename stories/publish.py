#!/usr/bin/env python3
"""
publish.py: puts approved feed posts and reels on Instagram at their time, through
the Instagram API (content publishing). Standard library only, so it runs anywhere.

    python stories/publish.py due                  # what is approved and due; sends nothing
    python stories/publish.py run --dry-run        # every request it would make; sends nothing
    python stories/publish.py run                  # publish what is due
    python stories/publish.py check                # token, account, today's publishing quota
    python stories/publish.py insights             # numbers for recent posts -> stories/log-feed.csv
    python stories/publish.py insights --stories   # numbers for stories still live (24 h)

It reads stories/publish/<set>/post.json, written by `render.py --approve`. Nothing
unapproved can be published: approval is the only way into that folder. To hold a
post, add "hold": true to its post.json or delete the folder.

Stories are not published here. The API cannot add a link sticker, and every MTGRP
story carries the link, so stories are posted by hand from the phone.

Instagram fetches images from a public address. By default that is this repository's
own files at the commit that is checked out (the repository is public), so the
approved images and reels must be pushed before their time.

Environment:
    IG_USER_ID        id of the Instagram professional account
    IG_ACCESS_TOKEN   long-lived token with content publishing permission
    IG_GRAPH_HOST     graph.instagram.com (Instagram login, default)
                      or graph.facebook.com (Facebook login, e.g. a system user token)
    IG_API_VERSION    default v27.0 (the newest in Meta's reference, December 2026)
    REEL_UPLOAD       url (default: Instagram fetches the reel from the public address)
                      or resumable (upload straight to Instagram; Facebook-login apps only)
    MEDIA_BASE_URL    where the repository's files are served; default
                      https://raw.githubusercontent.com/<owner>/<repo>/<commit>/
    LATE_HOURS        skip a post more than this many hours late (default 12)
"""
import argparse, csv, datetime, json, os, re, subprocess, sys, time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
PUBLISH = ROOT / 'stories' / 'publish'
HOST = os.environ.get('IG_GRAPH_HOST') or 'graph.instagram.com'
VERSION = os.environ.get('IG_API_VERSION') or 'v27.0'
USER = os.environ.get('IG_USER_ID') or '<ig-user-id>'
TOKEN = os.environ.get('IG_ACCESS_TOKEN', '')
DRY = False

def now(): return datetime.datetime.now(datetime.timezone.utc)

# ── HTTP ──
def api(method, path, **params):
    """One Graph API call. The token never appears in anything printed."""
    shown = {k: (v if len(str(v)) < 90 else str(v)[:87] + '...') for k, v in params.items()}
    if DRY and method == 'POST':
        print(f'  would POST {path} {json.dumps(shown, ensure_ascii=False)}')
        return {'id': f'<{path.split("/")[-1]}-id>', 'uri': '<upload-uri>'}
    url = f'https://{HOST}/{VERSION}/{path}'
    body = urlencode({**params, 'access_token': TOKEN})
    req = Request(url + ('?' + body if method == 'GET' else ''), data=body.encode() if method == 'POST' else None, method=method)
    for attempt in range(4):
        try:
            with urlopen(req, timeout=60) as r: return json.load(r)
        except HTTPError as e:
            detail = e.read().decode(errors='replace')
            if e.code >= 500 and attempt < 3: time.sleep(5 * 2 ** attempt); continue
            sys.exit(f'{method} {path} failed ({e.code}): {detail}')
        except URLError as e:
            if attempt < 3: time.sleep(5 * 2 ** attempt); continue
            sys.exit(f'{method} {path} failed: {e.reason}')

def upload_video(container, uri, path):
    """Resumable upload of a reel straight to Instagram (Meta documents it for apps
    with Facebook login only; with Instagram login the reel is fetched by URL)."""
    size = path.stat().st_size
    if DRY: print(f'  would upload {path.name} ({size / 1e6:.1f} MB) to the reel container'); return
    req = Request(uri or f'https://rupload.facebook.com/ig-api-upload/{VERSION}/{container}', data=path.read_bytes(),
                  method='POST', headers={'Authorization': f'OAuth {TOKEN}', 'offset': '0', 'file_size': str(size)})
    try:
        with urlopen(req, timeout=600) as r: res = json.load(r)
    except HTTPError as e: sys.exit(f'Reel upload failed ({e.code}): {e.read().decode(errors="replace")}')
    if not res.get('success', True): sys.exit(f'Reel upload failed: {res}')

def wait_ready(container, video=False):
    """Containers must be FINISHED before publishing. Meta asks for at most one status
    check a minute, for no more than five minutes; images are usually ready at once."""
    if DRY: return
    for wait in ([0, 5, 20] if not video else [0]) + [60] * 5:
        time.sleep(wait)
        st = api('GET', container, fields='status_code,status')
        if st.get('status_code') == 'FINISHED': return
        if st.get('status_code') in ('ERROR', 'EXPIRED'): sys.exit(f'Container {container} failed: {st}')
    sys.exit(f'Container {container} was not ready after five minutes: {st}')

# ── What to publish ──
def media_base():
    if os.environ.get('MEDIA_BASE_URL'): return os.environ['MEDIA_BASE_URL'].rstrip('/') + '/'
    repo = os.environ.get('GITHUB_REPOSITORY')
    if not repo:
        origin = subprocess.run(['git', 'remote', 'get-url', 'origin'], capture_output=True, text=True, cwd=ROOT).stdout
        m = re.search(r'github\.com[/:]([^/]+/[^/.\s]+)', origin) or re.search(r'/git/([^/]+/[^/.\s]+)', origin)
        repo = m and m.group(1)
    sha = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    if not (repo and sha): sys.exit('Cannot tell the public address of the images; set MEDIA_BASE_URL.')
    return f'https://raw.githubusercontent.com/{repo}/{sha}/'

def posts():
    for f in sorted(PUBLISH.glob('*/post.json')):
        post = json.loads(f.read_text()); post['_dir'] = f.parent
        yield post

def status(post, at):
    when = datetime.datetime.fromisoformat(post['publish_at'])
    if (post['_dir'] / 'published.json').exists(): return 'published'
    if post.get('hold'): return 'held'
    if when > at: return 'scheduled'
    late = (at - when).total_seconds() / 3600
    if late > float(os.environ.get('LATE_HOURS', 12)): return f'missed ({late:.0f} h late; publish by hand or set a new time)'
    return 'due'

def already_on_instagram(post):
    """Second guard against posting twice (a lost state file, a re-run): compare
    the caption's opening with the account's recent posts."""
    if DRY: return None
    key = re.sub(r'\s+', ' ', post['caption'])[:100]
    for m in api('GET', f'{USER}/media', fields='id,caption,permalink,timestamp', limit=25).get('data', []):
        if re.sub(r'\s+', ' ', m.get('caption') or '')[:100] == key: return m

def quota_left():
    if DRY: return 50
    d = api('GET', f'{USER}/content_publishing_limit', fields='quota_usage,config').get('data', [{}])[0]
    return d.get('config', {}).get('quota_total', 50) - d.get('quota_usage', 0)

def publish(post, base):
    d, rel = post['_dir'], post['_dir'].relative_to(ROOT).as_posix()
    url = lambda name: f'{base}{rel}/{name}'
    extra = {'collaborators': json.dumps(post['collaborators'])} if post.get('collaborators') else {}
    if post['kind'] == 'IMAGE':
        m = post['media'][0]
        c = api('POST', f'{USER}/media', image_url=url(m['file']), caption=post['caption'], alt_text=m.get('alt', ''), **extra)['id']
    elif post['kind'] == 'CAROUSEL':
        children = []
        for m in post['media']:
            children.append(api('POST', f'{USER}/media', image_url=url(m['file']), is_carousel_item='true', alt_text=m.get('alt', ''))['id'])
        for ch in children: wait_ready(ch)
        c = api('POST', f'{USER}/media', media_type='CAROUSEL', children=','.join(children), caption=post['caption'], **extra)['id']
    elif post['kind'] == 'REELS':
        resumable = os.environ.get('REEL_UPLOAD') == 'resumable'
        params = dict(media_type='REELS', caption=post['caption'],
                      share_to_feed='true' if post.get('share_to_feed') else 'false', **extra)
        if resumable: params['upload_type'] = 'resumable'
        else: params['video_url'] = url(post['media'][0]['file'])
        if post.get('cover'): params['cover_url'] = url(post['cover'])
        # A trial reel is shown to people who do not follow the account first; MANUAL
        # means we decide later in the app whether it goes to followers too.
        if post.get('trial'): params['trial_params'] = json.dumps({'graduation_strategy': 'MANUAL'})
        res = api('POST', f'{USER}/media', **params)
        c = res['id']
        if resumable: upload_video(c, res.get('uri'), d / post['media'][0]['file'])
    else: sys.exit(f"Unknown kind {post['kind']}")
    wait_ready(c, video=post['kind'] == 'REELS')
    media_id = api('POST', f'{USER}/media_publish', creation_id=c)['id']
    if DRY: print(f"  would publish {post['set']}"); return
    info = api('GET', media_id, fields='permalink,timestamp')
    (d / 'published.json').write_text(json.dumps({'id': media_id, **info}, indent=2) + '\n')
    print(f"  published {post['set']}: {info.get('permalink')}")

def check_urls(post, base):
    """Instagram must be able to fetch every image; check before it tries."""
    rel = post['_dir'].relative_to(ROOT).as_posix()
    names = [m['file'] for m in post['media']] + ([post['cover']] if post.get('cover') else [])
    ok = True
    for n in names:
        try:
            with urlopen(Request(f'{base}{rel}/{n}', method='HEAD'), timeout=30) as r:
                kind = r.headers.get('Content-Type', '')
                if n.endswith('.jpg') and 'jpeg' not in kind: print(f'  ! {n} is served as {kind}, not image/jpeg'); ok = False
        except (HTTPError, URLError) as e:
            print(f'  ! {n} cannot be fetched from {base}{rel}/ ({e}); is it pushed?'); ok = False
    return ok

# ── Insights ──
FEED_METRICS = ['reach', 'views', 'saved', 'shares', 'likes', 'comments', 'total_interactions', 'follows', 'profile_visits']
REEL_METRICS = ['reach', 'views', 'saved', 'shares', 'likes', 'comments', 'ig_reels_avg_watch_time']
STORY_METRICS = ['reach', 'views', 'replies', 'shares', 'follows', 'profile_visits', 'navigation']

def metrics(media_id, names):
    """Ask for all at once; if Instagram refuses one for this kind of post, ask one by one."""
    url = f'https://{HOST}/{VERSION}/{media_id}/insights?' + urlencode({'metric': ','.join(names), 'access_token': TOKEN})
    def get(u):
        with urlopen(u, timeout=60) as r: return {x['name']: x['values'][0]['value'] if 'values' in x else x.get('total_value', {}).get('value') for x in json.load(r)['data']}
    try: return get(url)
    except HTTPError:
        out = {}
        for n in names:
            try: out.update(get(url.replace(urlencode({'metric': ','.join(names)}), urlencode({'metric': n}))))
            except HTTPError: pass
        return out

def insights(stories=False):
    log = ROOT / 'stories' / ('log-stories-api.csv' if stories else 'log-feed.csv')
    edge = f'{USER}/stories' if stories else f'{USER}/media'
    items = api('GET', edge, fields='id,caption,media_type,media_product_type,permalink,timestamp', limit=25).get('data', [])
    rows = []
    for m in items:
        names = STORY_METRICS if stories else (REEL_METRICS if m.get('media_product_type') == 'REELS' else FEED_METRICS)
        v = metrics(m['id'], names)
        reach = v.get('reach') or 0
        rows.append({'pulled': now().date().isoformat(), 'id': m['id'], 'posted': m.get('timestamp', ''),
                     'type': m.get('media_product_type') or m.get('media_type'), 'permalink': m.get('permalink', ''),
                     'first_line': (m.get('caption') or '').split('\n')[0][:80], **{n: v.get(n, '') for n in names},
                     'saves_per_reach': f"{(v.get('saved') or 0) / reach:.4f}" if reach and not stories else '',
                     'shares_per_reach': f"{(v.get('shares') or 0) / reach:.4f}" if reach else ''})
    if not rows: print('Nothing to log.'); return
    fields = list(dict.fromkeys(k for r in rows for k in r))
    new = not log.exists()
    with log.open('a', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        if new: w.writeheader()
        w.writerows(rows)
    print(f'{len(rows)} rows -> {log.relative_to(ROOT)}')

# ── Main ──
def need_credentials():
    if not (os.environ.get('IG_USER_ID') and TOKEN): sys.exit('Set IG_USER_ID and IG_ACCESS_TOKEN (see stories/README.md, "Publishing by itself").')

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Publish approved MTGRP feed posts and reels to Instagram.')
    ap.add_argument('command', choices=['due', 'run', 'check', 'insights'])
    ap.add_argument('--dry-run', action='store_true', help='print the requests instead of sending them')
    ap.add_argument('--set', help='only this set')
    ap.add_argument('--at', help='pretend it is this time (ISO, with zone), to test the schedule')
    ap.add_argument('--check-urls', action='store_true', help='check that Instagram can fetch the images')
    ap.add_argument('--stories', action='store_true', help='insights for live stories instead of posts')
    a = ap.parse_args()
    DRY = a.dry_run
    at = datetime.datetime.fromisoformat(a.at) if a.at else now()
    if a.command == 'check':
        need_credentials()
        me = api('GET', USER, fields='username,account_type,media_count' if HOST == 'graph.instagram.com' else 'username,media_count')
        print(f"@{me.get('username')} ({me.get('account_type', 'professional')}), {me.get('media_count')} posts; "
              f'{quota_left()} API posts left in the last 24 h.')
    elif a.command == 'insights':
        need_credentials(); insights(a.stories)
    else:
        todo = [p for p in posts() if not a.set or p['set'] == a.set]
        if not todo: print('Nothing approved in stories/publish/.')
        due = []
        for post in todo:
            s = status(post, at); print(f"{post['set']}: {s} ({post['kind']}, {post['publish_at']})")
            if s == 'due': due.append(post)
        if a.command == 'run' and due:
            if not DRY: need_credentials()
            base = media_base(); print(f'Images from {base}')
            if a.check_urls or not DRY:
                if not all(check_urls(p, base) for p in due): sys.exit('Some images cannot be fetched; nothing published.')
            if quota_left() < len(due): sys.exit('Not enough of the 24-hour publishing quota left.')
            for post in due:
                hit = already_on_instagram(post)
                if hit:
                    print(f"  {post['set']} is already on Instagram: {hit.get('permalink')}")
                    (post['_dir'] / 'published.json').write_text(json.dumps(hit, indent=2) + '\n'); continue
                publish(post, base)
