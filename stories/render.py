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
    single   one image, one sentence, the link: the everyday story
             src, text, label, width, y, bg, focus, text_at, link

Every frame of a project story carries a small readout bottom right, as on the
website: coordinates and average hot / cold temperature from script.js. Not on
title and climate cards (they show it already) or full-bleed images (kept
clean). "hud": true / false on a frame overrides; "hud_at": "top" moves it
top right, level with the project name, when the bottom of the image is busy.

One-line single story:
    python stories/render.py --single p15 --src stories/media/a-stone-in-the-garden-model.jpg \\
        --text "Every stone is numbered and set in lime." --width 1240 --y 700
"""
import argparse, json, re, subprocess, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageStat

ROOT = Path(__file__).resolve().parent.parent
STORIES = ROOT / 'stories'
# Three formats share the frame types. A story's top carries Instagram's progress
# bar and name, its bottom the reply bar; a reel's bottom carries the caption and
# its right edge the buttons. A feed post has nothing on top of it, but the profile
# grid shows only its middle 3:4, so nothing must sit within 34 px of the sides.
FORMATS = {
    'story': dict(W=1080, H=1920, SAFE_TOP=250, SAFE_BOTTOM=1920 - 340, MARGIN=96),
    'feed':  dict(W=1080, H=1350, SAFE_TOP=72, SAFE_BOTTOM=1350 - 72, MARGIN=72),
    'reel':  dict(W=1080, H=1920, SAFE_TOP=250, SAFE_BOTTOM=1920 - 440, MARGIN=96),
}
FORMAT = 'story'
W, H = 1080, 1920
SAFE_TOP, SAFE_BOTTOM = 250, H - 340
MARGIN = 96

def use_format(name):
    global FORMAT, W, H, SAFE_TOP, SAFE_BOTTOM, MARGIN
    if name not in FORMATS: sys.exit(f'Unknown format "{name}" (story, feed or reel)')
    FORMAT = name
    f = FORMATS[name]; W, H, SAFE_TOP, SAFE_BOTTOM, MARGIN = f['W'], f['H'], f['SAFE_TOP'], f['SAFE_BOTTOM'], f['MARGIN']

# Everything the renderer notices on the way (soft images, busy readouts, words
# left alone on a line) is collected here and reported by the check.
NOTES = []
def note(kind, msg):
    NOTES.append((kind, msg)); print(f'  ! {msg}')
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

_mono = {}
def mono(size):
    """The website's HUD uses the system monospace; use the closest one installed."""
    if size not in _mono:
        for path in ('/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf', '/System/Library/Fonts/SFNSMono.ttf',
                     '/Library/Fonts/Courier New.ttf', 'C:/Windows/Fonts/consola.ttf'):
            if Path(path).exists():
                f = ImageFont.truetype(path, size); _mono[size] = (f, f); break
        else:
            _mono[size] = font('sans', size, 400)
    return _mono[size]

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

ABBREVIATIONS = ('St.', 'Sta.', 'Sto.', 'Dr.', 'No.', 'Nr.', 'ca.', 'e.g.', 'i.e.', 'p.', 'l.')
def sentences(text):
    """Each sentence starts on its own line: firmer than letting them run on.
    "St. Gallen" and other abbreviations are not sentence ends."""
    parts = re.split(r'(?<=[.!?])\s+(?=[A-Z\u2018\u201C])', text)
    out = []
    for part in parts:
        if out and out[-1].endswith(ABBREVIATIONS): out[-1] += ' ' + part
        else: out.append(part)
    return '\n'.join(out)

def check_orphans(text, f, width):
    for para in sentences(text).split('\n'):
        ls = wrap(para, f, width)
        if len(ls) > 1 and len(ls[-1].split()) == 1:
            note('orphan', f'"{ls[-1]}" sits alone on a line; shorten or rephrase: {para}')

def wrap(text, f, width):
    lines = []
    for para in text.split('\n'):
        para = para[::-1].replace(' ', '\u00a0', 1)[::-1] if para.count(' ') > 2 else para  # no single word alone on the last line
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

def hud_lines(p):
    """Coordinates and average temperatures, written as the website's data readout."""
    if isinstance(p, list): return p  # a frame's own "readout": lines, for sets that belong to no single project
    coord, hot, cold = info(p, 'Coordinates'), info(p, 'Avg Hot'), info(p, 'Avg Cold')
    m = re.match(r'(\d+)°([NS])\s*(\d+)°([EW])', coord or '')
    return [x for x in (m and f'{int(m[1])}°{m[2]} — {int(m[3])}°{m[4]}', hot and cold and f'T {hot} / {cold}') if x]

def draw_hud(c, p, at='bottom', y=None):
    """Small readout like the website's HUD: bottom right, level with the printed link,
    (at='top') top right, level with the project name, or (at='left') left-aligned
    from baseline y, for reels, whose right edge carries Instagram's buttons."""
    lines = hud_lines(p)
    if not lines: return
    d = ImageDraw.Draw(c); f = mono(26); tr = round(26 * 0.16)
    if y is None: y = SAFE_TOP + 60 if at == 'top' else SAFE_BOTTOM - 30 - 46 * (len(lines) - 1)
    widest = max(measure(ln, f, tracking=tr) for ln in lines)
    x0 = MARGIN if at == 'left' else W - MARGIN - widest
    box = (x0, y - 30, x0 + widest, y + 46 * len(lines) - 30)
    if ImageStat.Stat(c.crop(box).convert('L')).stddev[0] > 45:
        note('busy', 'the readout sits on a busy part of the image; check it, or set "hud": false on this frame')
    for ln in lines:
        w = measure(ln, f, tracking=tr)
        x = MARGIN if at == 'left' else W - MARGIN - w
        draw_text(d, (x, y), ln, f, fill=contrast(c, (x, y - 30, x + w, y + 8)), tracking=tr); y += 46

# ── Images ──
def load(src, box=None):
    path = ROOT / 'photos' / f'{src}.webp' if re.fullmatch(r'p\w+-\d+', src) else ROOT / src
    raw = Image.open(path)
    icc = raw.info.get('icc_profile')
    im = raw.convert('RGB')
    if icc:  # Instagram expects sRGB; convert anything else (Display P3, Adobe RGB) rather than let it shift
        from PIL import ImageCms; import io
        prof = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        if 'srgb' not in ImageCms.getProfileDescription(prof).lower():
            im = ImageCms.profileToProfile(im, prof, ImageCms.createProfile('sRGB'), outputMode='RGB')
    if box:  # fractions of the image: [left, top, right, bottom]
        w, h = im.size
        im = im.crop((round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)))
    return im

MAX_SCALE = 1.35  # beyond this an enlarged image looks soft on a phone
def warn_soft(src, scale):
    if scale > MAX_SCALE: note('soft', f'{src} is enlarged {scale:.1f}x and will look soft; ask for a larger export')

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
    """A drawing on white. In the feed it is a plate: the label always sits on the
    same baseline as the readout's last line, so it stays put as the carousel is swiped."""
    c = blank(); d = ImageDraw.Draw(c)
    im = load(fr['src'], fr.get('box'))
    plate = FORMAT == 'feed'
    top = SAFE_TOP + (0 if plate else 40)
    bottom = SAFE_BOTTOM - (150 if plate or fr.get('label') else 40)
    m = fr.get('margin', MARGIN)
    s = min((W - 2 * m) / im.width, (bottom - top) / im.height)
    s = min(s, fr.get('max_scale', MAX_SCALE))  # smaller and sharp rather than large and soft
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    x, y = (W - im.width) // 2, top + (bottom - top - im.height) // 2
    c.paste(im, (x, y))
    if fr.get('label'):
        label_text(d, (MARGIN, SAFE_BOTTOM - 30) if plate else (max(MARGIN, x), y + im.height + 70), fr['label'])
    return [c]

def f_pan(fr, p):
    im = load(fr['src'], fr.get('box'))
    band = fr.get('band', 1000)
    s = band / im.height; warn_soft(fr['src'], s)
    im = im.resize((round(im.width * s), band), Image.LANCZOS)
    steps = fr.get('steps', 3)
    if im.width < W * 1.3: note('pan', f"{fr['src']} is too short for a pan; use 'fit' instead")
    y = SAFE_TOP + (SAFE_BOTTOM - SAFE_TOP - band) // 2 - 40
    frames = []
    for i in range(steps):
        x = round(i * (im.width - W) / max(steps - 1, 1))
        c = blank(); d = ImageDraw.Draw(c)
        c.paste(im.crop((x, 0, x + W, band)), (0, y))
        counter = f'{i + 1}/{steps}'
        label_text(d, (MARGIN, y + band + 80), f"{fr['label']}    {counter}" if fr.get('label') else counter)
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
    if fr.get('text'): check_orphans(fr['text'], fb, W - 2 * MARGIN)
    lines = wrap(sentences(fr['text']), fb, W - 2 * MARGIN)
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

def contrast(c, box):
    """White or ink, whichever reads on the part of the frame inside box."""
    x0, y0, x1, y1 = (max(0, round(v)) for v in box)
    region = c.crop((x0, y0, min(x1, W), min(y1, H))).convert('L').resize((32, 32))
    mean = sum(region.tobytes()) / 1024
    return PAPER if mean < 140 else INK

def link_url(fr, p):
    l = fr.get('link')
    return l if isinstance(l, str) else (f"mtgrp.xyz/projects/{p['slug']}/" if p else 'mtgrp.xyz')

def f_single(fr, p):
    """One image, one sentence, the link. The everyday story.
    The image keeps its proportions; the space around it is filled by stretching
    its own edge rows (bg 'extend', for studio photos on black or white) or with a colour."""
    im = load(fr['src'], fr.get('box'))
    width = fr.get('width', W)
    s = width / im.width; warn_soft(fr['src'], s)
    im = im.resize((width, round(im.height * s)), Image.LANCZOS)
    if im.width > W:  # crop the sides around the focus
        fx = fr.get('focus', [0.5, 0.5])[0]
        x = min(max(round(fx * im.width - W / 2), 0), im.width - W)
        im = im.crop((x, 0, x + W, im.height))
    y = fr.get('y', 620)
    bg = fr.get('bg', 'extend')
    if bg in ('extend', 'edge', 'smooth') and im.width == W:
        # extend: stretch the image's own first and last rows (studio photographs on black or white);
        # smooth: the same without streaks, for pale studio grounds that are not quite even;
        # edge: a flat colour taken from the image's top and bottom bands (textured skies, foliage).
        c = Image.new('RGB', (W, H))
        bottom = y + im.height
        if bg == 'edge':
            mean = lambda box: tuple(round(v) for v in ImageStat.Stat(im.crop(box)).mean)
            if y > 0: c.paste(mean((0, 0, W, 24)), (0, 0, W, y))
            if bottom < H: c.paste(mean((0, im.height - 24, W, im.height)), (0, bottom, W, H))
        elif bg == 'smooth':  # extend without streaks: the edge bands, averaged to a soft left-to-right gradient
            soft = lambda box, h: im.crop(box).resize((6, 1), Image.BOX).resize((W, 1), Image.BICUBIC).resize((W, h))
            if y > 0: c.paste(soft((0, 0, W, 16), y), (0, 0))
            if bottom < H: c.paste(soft((0, im.height - 16, W, im.height), H - bottom), (0, bottom))
        else:
            if y > 0: c.paste(im.crop((0, 0, W, 1)).resize((W, y)), (0, 0))
            if bottom < H: c.paste(im.crop((0, im.height - 1, W, im.height)).resize((W, H - bottom)), (0, bottom))
    else:
        colour = {'extend': PAPER, 'white': PAPER, 'black': (0, 0, 0)}.get(bg, tuple(bg) if isinstance(bg, list) else PAPER)
        c = Image.new('RGB', (W, H), colour)
    c.paste(im, ((W - im.width) // 2, y))
    d = ImageDraw.Draw(c)
    # Label + one sentence, top of the safe area (or bottom, with text_at: "bottom").
    fb = font('serif', fr.get('size', 54), italic=fr.get('italic', False))
    lh = round(fb[0].size * 1.3)
    if fr.get('text'): check_orphans(fr['text'], fb, W - 2 * MARGIN)
    lines = wrap(sentences(fr['text']), fb, W - 2 * MARGIN) if fr.get('text') else []
    label = fr.get('label', p['title'] if p and FORMAT == 'story' else None)
    block = (70 if label else 0) + len(lines) * lh
    ty = SAFE_TOP + 60 if fr.get('text_at', 'top') == 'top' else SAFE_BOTTOM - 120 - block
    ink = contrast(c, (MARGIN, ty - 40, W - MARGIN, ty + block))
    if label: label_text(d, (MARGIN, ty), label, fill=ink); ty += 70
    if fr.get('hud_at') == 'top': ty += 50  # room for the readout's second line
    ty += round(fb[0].size * 0.75)
    for ln in lines: draw_text(d, (MARGIN, ty), ln, fb, fill=ink); ty += lh
    # The link, printed so it can be read even before the sticker goes on top of it.
    # Two short lines, like a museum label, so it stays on one surface of the image.
    if fr.get('link', FORMAT == 'story') is not False:  # feed images carry no address; the caption does
        url = link_url(fr, p).rstrip('/'); fl = font('sans', 32, 600)
        parts = url.split('/projects/')
        rows = [parts[0] + '/projects/', parts[1]] if len(parts) == 2 else [url]
        uy = fr.get('link_y', SAFE_BOTTOM - 30) - 46 * (len(rows) - 1)
        ink = contrast(c, (MARGIN, uy - 40, MARGIN + max(measure(r, fl) for r in rows), uy + 46 * len(rows)))
        for r in rows: draw_text(d, (MARGIN, uy), r, fl, fill=ink); uy += 46
    return [c]

TYPES = dict(full=f_full, fit=f_fit, pan=f_pan, title=f_title, text=f_text,
             climate=f_climate, end=f_end, cover=f_cover, single=f_single)
STICKER_ZONE = (MARGIN, 1180, W - MARGIN, 1400)  # where the end card leaves room for the link sticker

def guides(im, kind):
    g = im.copy().convert('RGBA'); o = Image.new('RGBA', g.size, (0, 0, 0, 0)); d = ImageDraw.Draw(o)
    d.rectangle((0, 0, W, SAFE_TOP), fill=(255, 0, 0, 70)); d.rectangle((0, SAFE_BOTTOM, W, H), fill=(255, 0, 0, 70))
    if kind == 'end': d.rectangle(STICKER_ZONE, outline=(255, 0, 0, 200), width=4)
    return Image.alpha_composite(g, o).convert('RGB')

# ── Captions (feed posts and reels) ──
# A caption is a list of paragraphs. {placeholders} are filled from script.js; a
# paragraph whose placeholder is empty (no collaborators, say) is left out.
DEFAULT_CAPTION = ['{title}. {kind}, {place}.', '{status}.',
                   'Team: {team}\nWith {collaborators}', '{link}']

def handles():
    """Instagram handles of collaborators, filled in as the team sends them."""
    f = STORIES / 'handles.json'
    return json.loads(f.read_text()) if f.exists() else {}

def names(lst, at=False):
    h = handles() if at else {}
    lst = [h.get(n) or n for n in (lst or [])]
    return ' and '.join(lst) if len(lst) < 3 else ', '.join(lst[:-1]) + ' and ' + lst[-1]

def facts(p):
    if not p: return {}
    m = re.match(r'(\d+)°([NS])\s*(\d+)°([EW])', info(p, 'Coordinates') or '')
    cold, hot = info(p, 'Avg Cold'), info(p, 'Avg Hot')
    return dict(title=p['title'], kind=p.get('subtitle', '').split(' — ')[0], place=place(p) or '',
                status=info(p, 'Status') or '', size=(info(p, 'Size') or '').replace(' m²', ' m²'),
                team=names(info(p, 'Team')), collaborators=names(info(p, 'Collaborators'), at=True),
                coords=f'{int(m[1])}°{m[2]} {int(m[3])}°{m[4]}' if m else '',
                temps=f"{cold.replace('°C', '')}–{hot}" if cold and hot else '',
                link=f"mtgrp.xyz/projects/{p['slug']}")

def caption(spec, p):
    f = facts(p); paras = []
    for para in spec.get('caption', DEFAULT_CAPTION):
        lines = []
        for ln in para.split('\n'):
            keys = re.findall(r'\{(\w+)\}', ln)
            for k in keys:
                if k not in f: note('placeholder', f'{{{k}}} is not a fact the caption knows (one of: {", ".join(f)})')
            if any(not f.get(k) for k in keys): continue  # a fact this project lacks: leave the line out
            lines.append(ln.format(**f))
        if lines: paras.append('\n'.join(lines))
    tags = spec.get('hashtags', [])
    if tags: paras.append(' '.join('#' + t.lstrip('#') for t in tags))
    return '\n\n'.join(paras)

# ── Check: what blocks approval, what only needs a look ──
AVOID = ['stunning', 'iconic', 'seamless', 'seamlessly', 'nestled', 'harmonious', 'breathtaking', 'breathes new life',
         'poetic', 'timeless', 'innovative', 'cutting-edge', 'elevate', 'elevates', 'curated', 'journey', 'oasis',
         'sanctuary', 'in dialogue with', 'boasts', 'unique', 'vibrant']
FEED_TYPES = ('full', 'fit', 'single', 'text')
def norm(t): return re.sub(r'\s+', ' ', t.replace(' ', ' ').replace('’', "'")).strip().lower()

def check(spec, p, frames, cap):
    block, look = [], []
    for kind, msg in NOTES:
        (block if kind in ('pan', 'placeholder') or (kind == 'soft' and FORMAT != 'story') else look).append(msg)
    block += [f'Open question: {c}' for c in spec.get('confirm', [])]
    if FORMAT in ('feed', 'reel'):
        import datetime
        try:
            when = datetime.datetime.fromisoformat(spec['publish_at'])
            if when.tzinfo is None: raise ValueError
        except (KeyError, ValueError):
            block.append('publish_at is missing or has no time zone, e.g. "2026-12-08T18:30:00+01:00"')
        if not cap: block.append('No caption.')
        else:
            if len(cap) > 2200: block.append(f'Caption is {len(cap)} characters; Instagram allows 2,200.')
            tags = re.findall(r'(?<!\w)#\w+', cap)
            if len(tags) > 5: block.append(f'{len(tags)} hashtags; Instagram allows 5. House rule: 3 at most.')
            elif len(tags) > 3: look.append(f'{len(tags)} hashtags; house rule is 3 at most.')
            if len(re.findall(r'(?<!\w)@[\w.]+', cap)) > 20: block.append('More than 20 @mentions.')
            if re.search(r'[{}]|TODO|xxx|\?\?', cap, re.I): block.append('The caption has an unfilled placeholder.')
            first = cap.split('\n')[0]
            if len(first) > 125: look.append(f'First line is {len(first)} characters; about 125 show before "more".')
    if FORMAT == 'feed':
        if len(frames) > 10: look.append(f'{len(frames)} slides; keep a carousel to 10 or fewer.')
        if len(frames) > 20: block.append('More than 20 slides.')
        for i, (_, fr) in enumerate(frames, 1):
            if fr['type'] not in FEED_TYPES: block.append(f"Slide {i}: '{fr['type']}' frames are made for stories, not the feed.")
            if not fr.get('alt'): block.append(f'Slide {i}: no alt text.')
    if len(spec.get('collaborators', [])) > 3: block.append('Instagram allows at most 3 collaborators on a post.')
    if any(c.startswith('@') for c in spec.get('collaborators', [])): block.append('Collaborators are usernames without "@".')
    # Words: every sentence that is not the website's own is held to the house rules.
    site = norm((p or {}).get('desc', ''))
    texts = [fr.get('text', '') for _, fr in frames] + [cap or '']
    for t in texts:
        for sent in re.split(r'(?<=[.!?])\s+|\n+', t):
            sent = sent.strip()
            if not sent or sent.startswith('#') or (site and norm(sent).rstrip('.') in site): continue
            low = norm(sent)
            for w in AVOID:
                if re.search(r'(?<!\w)' + re.escape(w) + r'(?!\w)', low): block.append(f'"{w}" in: {sent}')
            if '!' in sent: block.append(f'Exclamation mark in: {sent}')
            if re.search('[\U0001F300-\U0001FAFF☀-➿]', sent): block.append(f'Emoji in: {sent}')
    return block, look

# ── Brief ──
def brief(spec, files, p, cap=None, block=(), look=()):
    s = spec.get('strategy', {})
    out = [f"# {spec['set']}", '']
    if spec.get('publish_at'): out.append(f"**Publishes:** {spec['publish_at']}  ")
    for k, name in [('objective', 'Objective'), ('audience', 'Audience'), ('why_now', 'Why now'),
                    ('hook', 'Hook'), ('when', 'When to post'), ('highlight', 'Highlight'), ('measure', 'Measure')]:
        if s.get(k): out.append(f'**{name}:** {s[k]}  ')
    out += ['', '## Check', '']
    out += ['Ready to approve.'] if not block else [f'- [ ] {b}' for b in block]
    if look: out += ['', 'Worth a look:', ''] + [f'- {x}' for x in look]
    out += ['', '## Frames' if FORMAT == 'story' else '## Slides', '']
    for i, (fname, fr) in enumerate(files, 1):
        what = {'title': lambda: fr.get('title') or (p or {}).get('title', ''), 'end': lambda: 'link card',
                'climate': lambda: 'climate numbers'}.get(fr['type'], lambda: fr.get('src') or fr.get('text', '')[:60])()
        out.append(f"{i}. `{fname}`: {fr['type']}, {what}")
        if fr.get('alt'): out.append(f"   Alt text: {fr['alt']}")
    if cap: out += ['', '## Caption', '', '```', cap, '```']
    if spec.get('wishes'):  # asked of the team, but not holding anything up
        out += ['', '## Asked of the team', ''] + [f'- {w}' for w in spec['wishes']]
    if FORMAT == 'story':
        stickers = list(s.get('stickers', []))
        if not any(st['type'] == 'link' for st in stickers):  # every set carries the link
            url = f"https://www.mtgrp.xyz/projects/{p['slug']}/" if p else 'https://www.mtgrp.xyz/'
            where = ', over the printed address' if files[-1][1]['type'] == 'single' else ''
            stickers.append({'frame': len(files), 'type': 'link', 'value': f'{url} (label: Project){where}'})
        out += ['', '## Add in the Instagram app', '']
        out += [f"- Frame {st['frame']}: {st['type']} sticker, {st['value']}" for st in stickers]
    else:
        out += ['', '## Publishing', '',
                'Approved posts publish themselves at the time above once the Instagram connection is set up '
                '(stories/README.md). Until then: in the Instagram app, new post, add the slides in order, paste the '
                'caption, add the alt text under Advanced settings, and schedule it for the time above.']
        if spec.get('collaborators'): out.append(f"Invite as collaborators: {', '.join(spec['collaborators'])}")
    if p: out += ['', f"Project page: https://www.mtgrp.xyz/projects/{p['slug']}/"]
    return '\n'.join(out) + '\n'

# ── Reels: a drawing read slowly, encoded with ffmpeg ──
def ease(t): return 0.5 - 0.5 * __import__('math').cos(__import__('math').pi * min(max(t, 0), 1))

def reel_pan(fr, p, n):
    """A long drawing moves through a band, right to left, with the label and readout still."""
    im = load(fr['src'], fr.get('box'))
    band = fr.get('band', 760)
    s = band / im.height; warn_soft(fr['src'], s)
    im = im.resize((round(im.width * s), band), Image.LANCZOS)
    if im.width < W * 1.3: note('pan', f"{fr['src']} is too short for a pan; use a still frame instead")
    y = fr.get('y', (H - band) // 2 - 80)
    base = blank(); d = ImageDraw.Draw(base)
    label_text(d, (MARGIN, SAFE_TOP + 60), fr.get('title', p['title'] if p else ''))
    if fr.get('label'): label_text(d, (MARGIN, y + band + 90), fr['label'], fill=GREY)
    if p and fr.get('hud', True): draw_hud(base, p, 'left', y + band + 150)
    hold = fr.get('hold', 0.12)  # share of the shot spent still at each end
    span = im.width - W
    for i in range(n):
        t = (i / max(n - 1, 1) - hold) / (1 - 2 * hold)
        x = ease(t) * span
        c = base.copy()
        c.paste(im.transform((W, band), Image.EXTENT, (x, 0, x + W, band), Image.BICUBIC), (0, y))
        yield c

def reel_drift(fr, p, n):
    """One image, full frame, moving very slowly towards its focus."""
    im = load(fr['src'], fr.get('box'))
    z0, z1 = fr.get('zoom', [1.0, 1.08])
    s = max(W / im.width, H / im.height); warn_soft(fr['src'], s * z1)
    fx, fy = fr.get('focus', [0.5, 0.5])
    for i in range(n):
        z = z0 + (z1 - z0) * ease(i / max(n - 1, 1))
        w, h = W / (s * z), H / (s * z)
        x = min(max(fx * im.width - w / 2, 0), im.width - w)
        y = min(max(fy * im.height - h / 2, 0), im.height - h)
        yield im.transform((W, H), Image.EXTENT, (x, y, x + w, y + h), Image.BICUBIC)

def render_reel(spec, p, out):
    fps = spec.get('fps', 30)
    cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(fps),
           '-i', '-', '-f', 'lavfi', '-i', 'anullsrc=channel_layout=stereo:sample_rate=48000', '-shortest',
           '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p',
           '-c:v', 'libx264', '-preset', 'slow', '-crf', '16', '-profile:v', 'high', '-level', '4.2', '-g', str(fps * 2),
           '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
           '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', str(out / 'reel.mp4')]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    frames, stills, total = [], [], 0
    for fr in spec['frames']:
        n = round(fr.get('seconds', 3) * fps)
        if fr['type'] == 'pan': gen = reel_pan(fr, p, n)
        elif fr['type'] == 'drift': gen = reel_drift(fr, p, n)
        else:
            still = TYPES[fr['type']](fr, p)[0]
            if p and fr.get('hud', fr['type'] not in ('title', 'climate', 'cover', 'full')): draw_hud(still, p, 'left', SAFE_BOTTOM - 76)
            gen = (still for _ in range(n))
        for i, im in enumerate(gen):
            enc.stdin.write(im.tobytes())
            if i in (0, n // 2): stills.append(im.copy())
            if total == round(spec.get('cover_at', 0) * fps): im.convert('RGB').save(out / 'cover.jpg', quality=95)
            total += 1
        frames.append((None, fr))
    enc.stdin.close()
    if enc.wait(): sys.exit('ffmpeg failed')
    tw = 216; sheet = Image.new('RGB', (len(stills) * (tw + 12) + 12, round(tw * H / W) + 24), (225, 225, 225))
    for i, im in enumerate(stills): sheet.paste(im.resize((tw, round(tw * H / W)), Image.LANCZOS), (12 + i * (tw + 12), 12))
    sheet.save(out / 'overview.jpg', quality=85)
    secs = total / fps
    if not 3 <= secs <= 90: note('pan', f'The reel runs {secs:.1f} s; keep it between 3 and 90.')
    print(f'  reel {secs:.1f} s')
    return frames, [('reel.mp4', {'type': 'reel', 'src': f'{secs:.1f} s'})]

# ── Render ──
SRGB = None
def save_jpeg(im, path):
    global SRGB
    if SRGB is None:
        from PIL import ImageCms
        SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
    im.convert('RGB').save(path, quality=95, subsampling=0, icc_profile=SRGB)  # 4:4:4 keeps thin drawn lines crisp

def render(path, with_guides=False):
    spec = json.loads(Path(path).read_text())
    use_format(spec.get('format', 'story')); NOTES.clear()
    p = project(spec['project']) if spec.get('project') else None
    out = STORIES / 'out' / spec['set']; out.mkdir(parents=True, exist_ok=True)
    for old in [*out.glob('*.png'), *out.glob('*.jpg'), *out.glob('*.mp4')]: old.unlink()
    print(f"{spec['set']} ({FORMAT})")
    if FORMAT == 'reel':
        frames, files = render_reel(spec, p, out)
    else:
        frames = []
        for fr in spec['frames']:
            for im in TYPES[fr['type']](fr, p):
                # Title and climate cards already show the data, and full-bleed images stay clean;
                # every other frame carries the readout ("hud": true/false overrides).
                if fr.get('readout'): draw_hud(im, fr['readout'], fr.get('hud_at', 'bottom'))
                elif p and fr.get('hud', fr['type'] not in ('title', 'climate', 'cover', 'full')): draw_hud(im, p, fr.get('hud_at', 'bottom'))
                frames.append((im, fr))
        files = []
        for i, (im, fr) in enumerate(frames, 1):
            if FORMAT == 'feed': name = f'{i:02d}.jpg'; save_jpeg(im, out / name)
            else: name = f'{i:02d}.png'; im.save(out / name, optimize=True)
            files.append((name, fr))
            if with_guides and FORMAT == 'story':
                (out / 'guides').mkdir(exist_ok=True); guides(im, fr['type']).save(out / 'guides' / name)
        tw = 270; sheet = Image.new('RGB', (len(frames) * (tw + 12) + 12, round(tw * H / W) + 24), (225, 225, 225))
        for i, (im, _) in enumerate(frames):
            sheet.paste(im.resize((tw, round(tw * H / W)), Image.LANCZOS), (12 + i * (tw + 12), 12))
        sheet.save(out / 'overview.jpg', quality=85)
    cap = caption(spec, p) if FORMAT != 'story' else None
    if cap: (out / 'caption.txt').write_text(cap + '\n')
    block, look = check(spec, p, frames, cap)
    (out / 'brief.md').write_text(brief(spec, files, p, cap, block, look))
    print(f'  {len(files)} file(s) -> {out.relative_to(ROOT)}')
    print('  ready to approve' if not block else f'  {len(block)} thing(s) to settle before approval (see brief.md)')
    return dict(spec=spec, p=p, out=out, files=files, frames=frames, caption=cap, block=block)

def approve(path, by=None):
    """Re-render, refuse if anything blocks, then mark the set approved. Feed posts and reels
    are copied with their caption and alt text to stories/publish/<set>/, where the
    publisher (stories/publish.py) picks them up at publish_at."""
    import datetime, shutil
    r = render(path)
    if r['block']:
        print('Not approved. Settle these first:'); [print(f'  - {b}') for b in r['block']]; sys.exit(1)
    spec = r['spec']; now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
    spec['approved'] = True; spec['approved_at'] = now
    if by: spec['approved_by'] = by
    Path(path).write_text(json.dumps(spec, indent=2, ensure_ascii=False) + '\n')
    if FORMAT == 'story':
        print(f"Approved {spec['set']}. Stories are posted by hand (link sticker)."); return
    dest = STORIES / 'publish' / spec['set']
    if dest.exists(): shutil.rmtree(dest)
    dest.mkdir(parents=True)
    media = []
    for name, fr in r['files']:
        shutil.copy(r['out'] / name, dest / name)
        media.append({'file': name, **({'alt': fr['alt']} if fr.get('alt') else {})})
    post = {'set': spec['set'], 'kind': {'feed': 'CAROUSEL' if len(media) > 1 else 'IMAGE', 'reel': 'REELS'}[FORMAT],
            'publish_at': spec['publish_at'], 'caption': r['caption'], 'media': media,
            'collaborators': spec.get('collaborators', []), 'approved_at': now}
    if FORMAT == 'reel':
        shutil.copy(r['out'] / 'cover.jpg', dest / 'cover.jpg'); post['cover'] = 'cover.jpg'
        post['trial'] = spec.get('trial', True); post['share_to_feed'] = spec.get('share_to_feed', not post['trial'])
    (dest / 'post.json').write_text(json.dumps(post, indent=2, ensure_ascii=False) + '\n')
    print(f"Approved {spec['set']}: {dest.relative_to(ROOT)} publishes at {spec['publish_at']}.")

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Render Instagram stories, feed posts and reels for MTGRP.')
    ap.add_argument('sets', nargs='*', help='set JSON files')
    ap.add_argument('--all', action='store_true', help='render every set in stories/sets/')
    ap.add_argument('--guides', action='store_true', help='also write story frames with the unsafe zones marked')
    ap.add_argument('--approve', action='store_true', help='check, then approve the given sets for publishing')
    ap.add_argument('--by', help='who approved (a name, for the record)')
    q = ap.add_argument_group('one-line single story (writes the set file, then renders it)')
    q.add_argument('--single', metavar='PROJECT_ID', help='project id from script.js, e.g. p15')
    q.add_argument('--src', help='photos/<id> name (p15-17) or a path, e.g. stories/media/model.jpg')
    q.add_argument('--text', help='the one sentence')
    q.add_argument('--name', default='single', help='short name for the set file')
    q.add_argument('--width', type=int, help='image width in px (default 1080; wider crops the sides)')
    q.add_argument('--y', type=int, help='top of the image in px (default 620)')
    q.add_argument('--bg', help="'extend' (default), 'white' or 'black'")
    a = ap.parse_args()
    if a.single:
        import datetime
        if not (a.src and a.text): ap.error('--single needs --src and --text')
        p = project(a.single)
        fr = {'type': 'single', 'src': a.src, 'text': a.text}
        for k in ('width', 'y', 'bg'):
            if getattr(a, k) is not None: fr[k] = getattr(a, k)
        name = f"{datetime.date.today():%Y-%m-%d}-{p['slug']}-{a.name}"
        spec = {'set': name, 'project': a.single, 'strategy': {
                    'objective': 'One image, one sentence, the link: keep the project in view between longer sets.',
                    'highlight': 'Projects', 'measure': 'Link taps, replies, shares.'},
                'frames': [fr]}
        path = STORIES / 'sets' / f'{name}.json'
        path.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + '\n')
        a.sets = [path]
    sets = sorted((STORIES / 'sets').glob('*.json')) if a.all else a.sets
    if not sets: ap.error('give a set file or --all')
    for s in sets: approve(s, a.by) if a.approve else render(s, a.guides)
