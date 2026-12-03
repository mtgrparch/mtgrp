#!/usr/bin/env python3
"""
render.py: turns a story set (stories/sets/<name>.json) into Instagram Story
frames, 1080 x 1920, in the house style of the website (white ground, EB
Garamond and Karla, the MTGRP wordmark).

    python stories/render.py stories/sets/2026-12-a-stone-in-the-garden.json
    python stories/render.py --all            # every set in stories/sets/
    python stories/render.py SET.json --guides  # also mark the zones Instagram covers

Writes to stories/out/<set>/:
    01.png, 02.png, ...   frames to post, in order
    overview.jpg          all frames side by side, for approval on a phone
    brief.md              strategy, sticker instructions, facts to confirm
    guides/               (with --guides) the same frames with unsafe zones marked

Project facts (title, place, status, climate, team) are read from script.js,
so a story never says something the website does not.

Frame types (see .claude/skills/mtgrp-stories/SKILL.md for when to use each):
    title    project title card, built from script.js
    full     one image filling the frame, no text           src, box, focus
    fit      a drawing on white with a label under it         src, box, label
    pan      a long drawing read in steps, edge to edge       src, box, steps, band, label
    text     one or two sentences                              text, label, source
    climate  the project's climate as numbers                  label
    end      project page address + space for the link sticker
    cover    Highlight cover                                   text
"""
import argparse, json, re, subprocess, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
STORIES = ROOT / 'stories'
W, H = 1080, 1920
# Instagram draws the progress bar and account name over the top of a story,
# and the reply bar over the bottom. Nothing that must be read goes there.
SAFE_TOP, SAFE_BOTTOM = 250, H - 340
MARGIN = 96
INK, PAPER, GREY = (10, 10, 10), (255, 255, 255), (115, 115, 115)
COUNTRIES = {'LB': 'Lebanon', 'CZ': 'Czech Republic', 'CH': 'Switzerland', 'ES': 'Spain',
             'RU': 'Russia', 'IT': 'Italy', 'CL': 'Chile'}

# ── Fonts: the site's own woff2 files, split into latin / latin-ext like fonts.css ──
LATIN_EXTRA = {0x131, 0x152, 0x153, 0x2BB, 0x2BC, 0x2C6, 0x2DA, 0x2DC, 0x304, 0x308, 0x329,
               0x20AC, 0x2122, 0x2191, 0x2193, 0x2212, 0x2215, 0xFEFF, 0xFFFD} | set(range(0x2000, 0x2070))
def in_latin(ch): return ord(ch) <= 0xFF or ord(ch) in LATIN_EXTRA

_fonts = {}
def font(family, size, weight=400, italic=False):
    key = (family, size, weight, italic)
    if key not in _fonts:
        if family == 'serif':
            style = 'italic' if italic else 'normal'
            files = [f'eb-garamond-latin-400-{style}.woff2', f'eb-garamond-latin-ext-400-{style}.woff2']
        else:
            files = [f'karla-latin-{weight}-normal.woff2', f'karla-latin-ext-{weight}-normal.woff2']
        _fonts[key] = tuple(ImageFont.truetype(str(ROOT / 'fonts' / f), size) for f in files)
    return _fonts[key]

def runs(text):
    out = []
    for ch in text:
        lat = in_latin(ch)
        if out and out[-1][0] == lat: out[-1][1] += ch
        else: out.append([lat, ch])
    return out

def measure(text, f, tracking=0):
    if tracking: return sum(f[0 if in_latin(c) else 1].getlength(c) + tracking for c in text) - tracking
    return sum(f[0 if lat else 1].getlength(r) for lat, r in runs(text))

def draw_text(d, xy, text, f, fill=INK, tracking=0):
    x, y = xy
    if tracking:
        for c in text:
            ff = f[0 if in_latin(c) else 1]
            d.text((x, y), c, font=ff, fill=fill, anchor='ls'); x += ff.getlength(c) + tracking
        return
    for lat, r in runs(text):
        ff = f[0 if lat else 1]
        d.text((x, y), r, font=ff, fill=fill, anchor='ls'); x += ff.getlength(r)

def wrap(text, f, width):
    lines = []
    for para in text.split('\n'):
        line = ''
        for word in para.split(' '):
            test = (line + ' ' + word).strip()
            if measure(test, f) <= width or not line: line = test
            else: lines.append(line); line = word
        lines.append(line)
    return lines

def label_text(d, xy, text, size=30, fill=INK):
    """Small uppercase Karla label, letterspaced."""
    draw_text(d, xy, text.upper(), font('sans', size, 600), fill=fill, tracking=round(size * 0.12))

def wordmark(d):
    draw_text(d, (MARGIN, SAFE_BOTTOM - 8), 'MTGRP', font('sans', 66, 800), tracking=-1)

# ── Project facts from script.js ──
_projects = None
def project(pid):
    global _projects
    if _projects is None:
        _projects = {p['id']: p for p in json.loads(subprocess.check_output(['node', str(STORIES / 'projects.js')]))}
    if pid not in _projects: sys.exit(f'Unknown project id "{pid}" (see PROJECTS in script.js)')
    return _projects[pid]

def info(p, label):
    for row in p.get('info', []):
        if row['label'] == label: return row['value']

def place(p):
    loc = info(p, 'Location')
    return re.sub(r', ([A-Z]{2})$', lambda m: ', ' + COUNTRIES.get(m.group(1), m.group(1)), loc) if loc else None

def climate(p):
    coord, elev, cold, hot = (info(p, k) for k in ('Coordinates', 'Elevation', 'Avg Cold', 'Avg Hot'))
    parts = []
    if coord: parts.append(re.sub(r'(°[NS])(\d)', r'\1 \2', coord))
    if elev: parts.append(re.sub(r'(\d)m$', r'\1 m', elev))
    if cold and hot: parts.append(f"{cold.replace('°C', '')}–{hot.replace('°C', '')} °C")
    return ' · '.join(parts) or None

# ── Images ──
def load(src, box=None):
    path = ROOT / 'photos' / f'{src}.webp' if re.fullmatch(r'p\w+-\d+', src) else ROOT / src
    im = Image.open(path).convert('RGB')
    if box:  # fractions of the image: [left, top, right, bottom]
        w, h = im.size
        im = im.crop((round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)))
    return im

def warn_soft(src, scale):
    if scale > 1.35: print(f'  ! {src} is enlarged {scale:.1f}x and will look soft; ask for a larger export')

def blank(): return Image.new('RGB', (W, H), PAPER)

# ── Frame types ──
def f_full(fr, p):
    im = load(fr['src'], fr.get('box'))
    fx, fy = fr.get('focus', [0.5, 0.5])
    s = max(W / im.width, H / im.height); warn_soft(fr['src'], s)
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    x = min(max(round(fx * im.width - W / 2), 0), im.width - W)
    y = min(max(round(fy * im.height - H / 2), 0), im.height - H)
    return [im.crop((x, y, x + W, y + H))]

def f_fit(fr, p):
    c = blank(); d = ImageDraw.Draw(c)
    im = load(fr['src'], fr.get('box'))
    top, bottom = SAFE_TOP + 40, SAFE_BOTTOM - (150 if fr.get('label') else 40)
    m = fr.get('margin', MARGIN)
    s = min((W - 2 * m) / im.width, (bottom - top) / im.height); warn_soft(fr['src'], s)
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    x, y = (W - im.width) // 2, top + (bottom - top - im.height) // 2
    c.paste(im, (x, y))
    if fr.get('label'): label_text(d, (max(MARGIN, x), y + im.height + 70), fr['label'])
    return [c]

def f_pan(fr, p):
    im = load(fr['src'], fr.get('box'))
    band = fr.get('band', 1000)
    s = band / im.height; warn_soft(fr['src'], s)
    im = im.resize((round(im.width * s), band), Image.LANCZOS)
    steps = fr.get('steps', 3)
    if im.width < W * 1.3: print(f"  ! {fr['src']} is too short for a pan; use 'fit' instead")
    y = SAFE_TOP + (SAFE_BOTTOM - SAFE_TOP - band) // 2 - 40
    frames = []
    for i in range(steps):
        x = round(i * (im.width - W) / max(steps - 1, 1))
        c = blank(); d = ImageDraw.Draw(c)
        c.paste(im.crop((x, 0, x + W, band)), (0, y))
        if fr.get('label'): label_text(d, (MARGIN, y + band + 80), fr['label'])
        counter = f'{i + 1}/{steps}'
        draw_text(d, (W - MARGIN - measure(counter, font('sans', 30, 600)), y + band + 80), counter, font('sans', 30, 600), fill=GREY)
        frames.append(c)
    return frames

def f_title(fr, p):
    c = blank(); d = ImageDraw.Draw(c)
    if fr.get('series'): label_text(d, (MARGIN, SAFE_TOP + 60), fr['series'])
    title = fr.get('title') or p['title']
    ft = font('serif', fr.get('size', 104))
    lines = wrap(title, ft, W - 2 * MARGIN)
    y = fr.get('y', 760)
    for ln in lines:
        draw_text(d, (MARGIN, y), ln, ft); y += round(ft[0].size * 1.08)
    if fr.get('alt'):  # a second name: the German original, the Arabic-script name in transliteration…
        fa = font('serif', 52, italic=True); y += 10
        for ln in wrap(fr['alt'], fa, W - 2 * MARGIN):
            draw_text(d, (MARGIN, y), ln, fa); y += 66
    # Lines may use {kind} {place} {status} {climate}, filled from script.js.
    facts = dict(kind=p.get('subtitle', '').split(' — ')[0], place=place(p) or '',
                 status=info(p, 'Status') or '', climate=climate(p) or '') if p else {}
    lines = fr.get('lines', ['{kind} · {place}', '{status}', '{climate}'] if p else [])
    lines = [ln.format(**facts).strip(' ·') for ln in lines]
    fm = font('sans', 34, 400); y += 60
    for ln in filter(None, lines or []):
        for sub in wrap(ln, fm, W - 2 * MARGIN):
            draw_text(d, (MARGIN, y), sub, fm); y += 50
    wordmark(d)
    return [c]

def f_text(fr, p):
    c = blank(); d = ImageDraw.Draw(c)
    fb = font('serif', fr.get('size', 60), italic=fr.get('italic', False))
    lh = round(fb[0].size * 1.3)
    lines = wrap(fr['text'], fb, W - 2 * MARGIN)
    block = len(lines) * lh + (90 if fr.get('label') else 0) + (80 if fr.get('source') else 0)
    y = SAFE_TOP + (SAFE_BOTTOM - SAFE_TOP - block) // 2
    if fr.get('label'): label_text(d, (MARGIN, y), fr['label']); y += 90
    y += round(fb[0].size * 0.8)
    for ln in lines: draw_text(d, (MARGIN, y), ln, fb); y += lh
    if fr.get('source'): draw_text(d, (MARGIN, y + 40), fr['source'], font('sans', 28, 400), fill=GREY)
    return [c]

def f_climate(fr, p):
    c = blank(); d = ImageDraw.Draw(c)
    cold, hot = info(p, 'Avg Cold'), info(p, 'Avg Hot')
    if not (cold and hot): sys.exit(f"Project {p['id']} has no Avg Cold / Avg Hot in script.js")
    if fr.get('label'): label_text(d, (MARGIN, SAFE_TOP + 60), fr['label'])
    fbig = font('serif', 230)
    draw_text(d, (MARGIN, 860), f"{cold.replace('°C', '°')}", fbig)
    draw_text(d, (MARGIN, 1100), f"{hot.replace('°C', '°')}", fbig)
    fs = font('sans', 30, 400)
    draw_text(d, (MARGIN + 520, 860), 'average cold', fs, fill=GREY)
    draw_text(d, (MARGIN + 520, 1100), 'average hot', fs, fill=GREY)
    fm = font('sans', 34, 400); y = 1250
    rest = [x for x in climate(p).split(' · ') if '°C' not in x]
    for ln in filter(None, [place(p), ' · '.join(rest)]):
        draw_text(d, (MARGIN, y), ln, fm); y += 50
    wordmark(d)
    return [c]

def f_end(fr, p):
    c = blank(); d = ImageDraw.Draw(c)
    ft = font('serif', 72); y = 640
    for ln in wrap(fr.get('title') or p['title'], ft, W - 2 * MARGIN):
        draw_text(d, (MARGIN, y), ln, ft); y += 82
    url = fr.get('url') or f"mtgrp.xyz/projects/{p['slug']}/"
    draw_text(d, (MARGIN, y + 40), url, font('sans', 32, 400), fill=GREY)
    # The link sticker goes in the empty band below (added in the Instagram app).
    wordmark(d)
    return [c]

def f_cover(fr, p):
    c = blank(); d = ImageDraw.Draw(c)
    f = font('serif', fr.get('size', 120), italic=True)
    draw_text(d, ((W - measure(fr['text'], f)) / 2, H / 2 + f[0].size * 0.3), fr['text'], f)
    return [c]

TYPES = dict(full=f_full, fit=f_fit, pan=f_pan, title=f_title, text=f_text,
             climate=f_climate, end=f_end, cover=f_cover)
STICKER_ZONE = (MARGIN, 1180, W - MARGIN, 1400)  # where the end card leaves room for the link sticker

def guides(im, kind):
    g = im.copy().convert('RGBA'); o = Image.new('RGBA', g.size, (0, 0, 0, 0)); d = ImageDraw.Draw(o)
    d.rectangle((0, 0, W, SAFE_TOP), fill=(255, 0, 0, 70)); d.rectangle((0, SAFE_BOTTOM, W, H), fill=(255, 0, 0, 70))
    if kind == 'end': d.rectangle(STICKER_ZONE, outline=(255, 0, 0, 200), width=4)
    return Image.alpha_composite(g, o).convert('RGB')

def brief(spec, files, p):
    s = spec.get('strategy', {})
    out = [f"# {spec['set']}", '']
    for k, name in [('objective', 'Objective'), ('audience', 'Audience'), ('why_now', 'Why now'),
                    ('hook', 'Hook'), ('when', 'When to post'), ('highlight', 'Highlight'), ('measure', 'Measure')]:
        if s.get(k): out.append(f'**{name}:** {s[k]}  ')
    out += ['', '## Frames', '']
    for i, (fname, fr) in enumerate(files, 1):
        what = {'title': lambda: fr.get('title') or (p or {}).get('title', ''), 'end': lambda: 'link card',
                'climate': lambda: 'climate numbers'}.get(fr['type'], lambda: fr.get('src') or fr.get('text', '')[:60])()
        out.append(f"{i}. `{fname}`: {fr['type']}, {what}")
    if s.get('stickers'):
        out += ['', '## Add in the Instagram app', '']
        out += [f"- Frame {st['frame']}: {st['type']} sticker, {st['value']}" for st in s['stickers']]
    if spec.get('confirm'):
        out += ['', '## Confirm before posting', ''] + [f'- [ ] {c}' for c in spec['confirm']]
    if p: out += ['', f"Project page: https://www.mtgrp.xyz/projects/{p['slug']}/"]
    return '\n'.join(out) + '\n'

def render(path, with_guides=False):
    spec = json.loads(Path(path).read_text())
    p = project(spec['project']) if spec.get('project') else None
    out = STORIES / 'out' / spec['set']; out.mkdir(parents=True, exist_ok=True)
    for old in out.glob('*.png'): old.unlink()
    print(f"{spec['set']}")
    frames = []
    for fr in spec['frames']:
        for im in TYPES[fr['type']](fr, p): frames.append((im, fr))
    files = []
    for i, (im, fr) in enumerate(frames, 1):
        name = f'{i:02d}.png'; im.save(out / name, optimize=True); files.append((name, fr))
        if with_guides:
            (out / 'guides').mkdir(exist_ok=True); guides(im, fr['type']).save(out / 'guides' / name)
    tw = 270; sheet = Image.new('RGB', (len(frames) * (tw + 12) + 12, round(tw * H / W) + 24), (225, 225, 225))
    for i, (im, _) in enumerate(frames):
        sheet.paste(im.resize((tw, round(tw * H / W)), Image.LANCZOS), (12 + i * (tw + 12), 12))
    sheet.save(out / 'overview.jpg', quality=85)
    (out / 'brief.md').write_text(brief(spec, files, p))
    print(f'  {len(frames)} frames -> {out.relative_to(ROOT)}')

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Render Instagram Story sets for MTGRP.')
    ap.add_argument('sets', nargs='*', help='story set JSON files')
    ap.add_argument('--all', action='store_true', help='render every set in stories/sets/')
    ap.add_argument('--guides', action='store_true', help='also write frames with the unsafe zones marked')
    a = ap.parse_args()
    sets = sorted((STORIES / 'sets').glob('*.json')) if a.all else a.sets
    if not sets: ap.error('give a set file or --all')
    for s in sets: render(s, a.guides)
