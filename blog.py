"""Builds the blog for jfritz.dev from Markdown files in posts/.

Reads posts/<slug>/index.md (with co-located images/assets) or posts/<slug>.md, renders:
  - blog/<slug>/index.html  (individual post pages, plus any co-located assets)
  - blog/index.html         (the /blog overview page)
  - blog/feed.xml           (RSS 2.0 feed)
and updates the recent-posts list between <!-- blog --> markers in index.html.

    python3 blog.py                       # build published posts
    python3 blog.py --drafts              # build including draft: true posts
    python3 blog.py new "Post title"      # scaffold posts/<slug>/index.md (draft: true)
    python3 blog.py edit                  # open local WYSIWYG + Markdown studio at /_edit
    python3 blog.py serve                 # local preview + studio at http://127.0.0.1:4175/
    python3 blog.py publish <slug>        # flip draft: true -> false and rebuild

Frontmatter (optional, between --- lines at top of file):
    title: Post title            # defaults to first "# Heading" in the file
    date: 2026-12-22             # defaults to YYYY-MM-DD- filename prefix or file mtime
    preamble: Short lead shown below the title, in link previews, and on /blog.
    tag: Engineering             # optional
    draft: false                 # optional

Image placement in Markdown:
    ![alt](img.png)                        # standard prose width
    ![alt](img.png "Caption text")         # with caption
    ![alt](img.png#wide "Caption")         # wide breakout
    ![alt](img.png#full "Caption")         # full container width
    ![alt](img.png#left "Caption")         # float left beside text
    ![alt](img.png#right "Caption")        # float right beside text
    ![alt](img.png#right,w=280 "Caption")  # float right with explicit max width (px)
    Two or more consecutive image lines in one paragraph render side by side in a grid.
    Raw HTML blocks (<figure>, <div>, <svg>, <aside>, <details>) pass through untouched.

Explicit link preview cards (standalone line, cached in posts/_cards.json):
    [card](https://x.com/user/status/123)                          # static X/Twitter card (zero trackers)
    [card](https://x.com/user/status/123 "ouch, stings a little")  # with your aside/comment below the card
    [card](https://example.com/article "Optional note")            # static OpenGraph link card
"""

import argparse
import datetime
import email.utils
import html
import http.server
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

SITE = 'https://jfritz.dev'
AUTHOR = 'Jürgen Fritz'
POSTS_DIR = Path('posts')
CARDS_CACHE = POSTS_DIR / '_cards.json'
OUT_DIR = Path('blog')
HOME_PAGE = Path('index.html')
HOME_LIMIT = 5

GISCUS = {
    'repo': 'derfritz/jfritz.dev',
    'repo_id': 'R_kgDOVIJ3Ng',
    'category': 'Announcements',
    'category_id': 'DIC_kwDOVIJ3Ns4DOIXm',
}

RAW_HTML_RE = re.compile(
    r'^<(figure|div|svg|aside|details|table|iframe|video|audio|picture|blockquote|pre|hr|section|article|img)\b',
    re.I,
)
IMG_LINE_RE = re.compile(r'^!\[([^\]]*)\]\(([^\s")]+)(?:\s+"([^"]*)")?\)$')
CARD_LINE_RE = re.compile(r'^\[card\]\((https?://[^\s")]+)(?:\s+"([^"]*)")?\)$', re.I)
X_STATUS_RE = re.compile(r'^https?://(?:www\.|mobile\.)?(?:x\.com|twitter\.com)/([^/]+)/status/(\d+)', re.I)
HEADING_RE = re.compile(r'^(#{1,6})\s+(.*?)\s*#*$')
UL_RE = re.compile(r'^[-*+]\s+(.*)$')
OL_RE = re.compile(r'^\d+\.\s+(.*)$')
HR_RE = re.compile(r'^(?:[-*_]\s*){3,}$')
TABLE_SEP_RE = re.compile(r'^\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?$')

THEME_BOOT = (
    "<script>try { const t = localStorage.getItem('theme'); "
    "if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t; } catch {}</script>"
)


def slugify(text):
    s = text.lower().strip()
    s = re.sub(r'[^a-z0-9]+', '-', s).strip('-')
    return s or 'section'


def parse_frontmatter(raw):
    meta = {}
    body = raw
    if raw.startswith('---\n') or raw.startswith('---\r\n'):
        parts = re.split(r'\r?\n---\r?\n', raw[4:], maxsplit=1)
        if len(parts) == 2:
            fm, body = parts
            cur_key = None
            for line in fm.splitlines():
                if not line.strip() or line.lstrip().startswith('#'):
                    continue
                if line[0].isspace() and cur_key:
                    meta[cur_key] = (meta[cur_key] + ' ' + line.strip()).strip()
                    continue
                if ':' in line:
                    k, v = line.split(':', 1)
                    k = k.strip().lower()
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                        v = v[1:-1]
                    meta[k] = v
                    cur_key = k
    return meta, body


def image_dimensions(src, asset_dir=None):
    """Read natural (width, height) from local PNG, GIF, JPEG, WebP, or SVG files (stdlib only)."""
    if not src or src.startswith(('http://', 'https://', 'data:')):
        return None
    clean = src.split('#', 1)[0].split('?', 1)[0]
    if clean.startswith('/'):
        path = Path(clean.lstrip('/'))
    elif asset_dir:
        path = asset_dir / clean
    else:
        return None
    if not path.is_file():
        return None
    try:
        head = path.read_bytes()[:65536]
    except OSError:
        return None
    # PNG
    if len(head) >= 24 and head[:8] == b'\x89PNG\r\n\x1a\n':
        w, h = struct.unpack('>II', head[16:24])
        return (w, h) if w and h else None
    # GIF
    if len(head) >= 10 and head[:6] in (b'GIF87a', b'GIF89a'):
        w, h = struct.unpack('<HH', head[6:10])
        return (w, h) if w and h else None
    # JPEG
    if len(head) >= 4 and head[:2] == b'\xff\xd8':
        i = 2
        while i + 9 < len(head):
            while i < len(head) and head[i] != 0xFF:
                i += 1
            while i < len(head) and head[i] == 0xFF:
                i += 1
            if i >= len(head):
                break
            m = head[i]
            i += 1
            if m in (0xD8, 0xD9, 0x01) or 0xD0 <= m <= 0xD7:
                continue
            if i + 2 > len(head):
                break
            seg_len = struct.unpack('>H', head[i:i + 2])[0]
            if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and i + 7 <= len(head):
                h, w = struct.unpack('>HH', head[i + 3:i + 7])
                return (w, h) if w and h else None
            i += seg_len
        return None
    # WebP
    if len(head) >= 30 and head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        chunk = head[12:16]
        if chunk == b'VP8X':
            w = 1 + int.from_bytes(head[24:27], 'little')
            h = 1 + int.from_bytes(head[27:30], 'little')
            return (w, h) if w and h else None
        if chunk == b'VP8 ' and len(head) >= 30:
            w, h = struct.unpack('<HH', head[26:30])
            return (w & 0x3FFF, h & 0x3FFF)
        if chunk == b'VP8L' and len(head) >= 25:
            bits = struct.unpack('<I', head[21:25])[0]
            return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    # SVG
    if path.suffix.lower() == '.svg':
        text = head.decode('utf-8', errors='ignore')
        vm = re.search(r'viewBox=["\']\s*[\d.-]+\s+[\d.-]+\s+([\d.]+)\s+([\d.]+)', text)
        if vm:
            w, h = float(vm.group(1)), float(vm.group(2))
            return (int(round(w)), int(round(h))) if w > 0 and h > 0 else None
    return None


def _gif_header_end(data):
    """Return byte offset after GIF header, Logical Screen Descriptor, and optional Global Color Table, or -1."""
    if len(data) < 13 or data[:6] not in (b'GIF87a', b'GIF89a'):
        return -1
    packed = data[10]
    gct_size = 3 * (1 << ((packed & 0x07) + 1)) if (packed & 0x80) else 0
    end = 13 + gct_size
    return end if end <= len(data) else -1


def _iter_gif_blocks(data, start):
    """Yield (kind, label, block_start, block_end) for top-level GIF blocks after the header."""
    i = start
    n = len(data)
    while i < n:
        b = data[i]
        if b == 0x3B:
            yield ('trailer', 0, i, i + 1)
            return
        if b == 0x21:
            if i + 2 > n:
                return
            label = data[i + 1]
            j = i + 2
            while j < n:
                sz = data[j]
                j += 1 + sz
                if sz == 0:
                    break
            yield ('ext', label, i, min(j, n))
            i = j
        elif b == 0x2C:
            if i + 10 > n:
                return
            packed = data[i + 9]
            lct_size = 3 * (1 << ((packed & 0x07) + 1)) if (packed & 0x80) else 0
            j = i + 10 + lct_size + 1  # +1 for LZW minimum code size
            while j < n:
                sz = data[j]
                j += 1 + sz
                if sz == 0:
                    break
            yield ('image', 0, i, min(j, n))
            i = j
        else:
            return


def is_animated_gif(data):
    """Return True if data is a GIF containing two or more frames."""
    start = _gif_header_end(data)
    if start < 0:
        return False
    frames = 0
    for kind, _, _, _ in _iter_gif_blocks(data, start):
        if kind == 'image':
            frames += 1
            if frames >= 2:
                return True
    return False


def strip_gif_loop(data):
    """Remove NETSCAPE2.0/ANIMEXTS1.0 loop extensions so a GIF plays once and stops on its last frame."""
    start = _gif_header_end(data)
    if start < 0:
        return data
    out = bytearray(data[:start])
    for kind, label, s, e in _iter_gif_blocks(data, start):
        if kind == 'ext' and label == 0xFF and data[s:s + 14] in (
            b'\x21\xff\x0bNETSCAPE2.0',
            b'\x21\xff\x0bANIMEXTS1.0',
        ):
            continue
        out.extend(data[s:e])
    return bytes(out)


def extract_gif_first_frame(data):
    """Extract frame 0 of a GIF as a standalone single-frame static GIF."""
    start = _gif_header_end(data)
    if start < 0:
        return data
    out = bytearray(data[:start])
    pending_gce = None
    for kind, label, s, e in _iter_gif_blocks(data, start):
        if kind == 'ext' and label == 0xF9:
            pending_gce = data[s:e]
        elif kind == 'image':
            if pending_gce:
                out.extend(pending_gce)
            out.extend(data[s:e])
            out.append(0x3B)
            return bytes(out)
    return data


def render_image(alt, raw_src, title, asset_dir=None, in_gallery=False):
    src = raw_src
    classes = ['pic']
    styles = []
    if '#' in raw_src:
        base, frag = raw_src.split('#', 1)
        tokens = [t.strip() for t in re.split(r'[,&]', frag) if t.strip()]
        kept = []
        for tok in tokens:
            if tok in ('wide', 'full', 'left', 'right', 'center'):
                classes.append(tok)
            elif tok.startswith('w=') and tok[2:].isdigit():
                if not in_gallery:
                    styles.append(f'max-width:{tok[2:]}px')
            else:
                kept.append(tok)
        src = base + ('#' + '&'.join(kept) if kept else '')
    dims = image_dimensions(src, asset_dir=asset_dir)
    dim_attrs = ''
    if dims:
        w, h = dims
        dim_attrs = f' width="{w}" height="{h}"'
        if in_gallery and h:
            styles.append(f'--ar:{w / h:.4f}')
    zoom_attr = ''
    gif_once_attr = ''
    clean = src.split('#', 1)[0].split('?', 1)[0]
    if (
        asset_dir
        and not clean.startswith(('http://', 'https://', '/', 'data:'))
        and clean.lower().endswith('.gif')
        and (asset_dir / clean).is_file()
        and is_animated_gif((asset_dir / clean).read_bytes())
    ):
        p = Path(clean)
        still = str(p.with_name(p.stem + '.still.gif'))
        once = str(p.with_name(p.stem + '.once.gif'))
        gif_once_attr = f' data-gif-once="{html.escape(once, quote=True)}"'
        zoom_attr = f' data-zoom="{html.escape(src, quote=True)}"'
        src = still
    style = f' style="{";".join(styles)}"' if styles else ''
    cap = f'<figcaption>{render_inline(title)}</figcaption>' if title else ''
    return (
        f'<figure class="{" ".join(classes)}"{style}>'
        f'<img src="{html.escape(src, quote=True)}"{gif_once_attr}{zoom_attr} alt="{html.escape(alt, quote=True)}"{dim_attrs} loading="lazy">'
        f'{cap}</figure>'
    )


def render_inline(text):
    tokens = []

    def stash(fragment):
        tokens.append(fragment)
        return f'\x00{len(tokens) - 1}\x00'

    # Escaped characters
    text = re.sub(r'\\([\\`*_{}\[\]()#+\-.!~])', lambda m: stash(html.escape(m.group(1))), text)
    # Inline code
    text = re.sub(r'`([^`]+)`', lambda m: stash(f'<code>{html.escape(m.group(1))}</code>'), text)
    # Inline images
    text = re.sub(
        r'!\[([^\]]*)\]\(([^\s")]+)(?:\s+"([^"]*)")?\)',
        lambda m: stash(
            f'<img src="{html.escape(m.group(2), quote=True)}" alt="{html.escape(m.group(1), quote=True)}"'
            + (f' title="{html.escape(m.group(3), quote=True)}"' if m.group(3) else '')
            + ' loading="lazy">'
        ),
        text,
    )

    def make_link(label, url, title=None):
        ext = url.startswith(('http://', 'https://'))
        extra = ' target="_blank" rel="noopener"' if ext else ''
        tattr = f' title="{html.escape(title, quote=True)}"' if title else ''
        return stash(f'<a href="{html.escape(url, quote=True)}"{tattr}{extra}>{render_inline(label)}</a>')

    # Markdown links [text](url "optional title")
    text = re.sub(
        r'\[([^\]]+)\]\(([^\s")]+)(?:\s+"([^"]*)")?\)',
        lambda m: make_link(m.group(1), m.group(2), m.group(3)),
        text,
    )
    # Autolinks <https://...>
    text = re.sub(
        r'<(https?://[^>]+)>',
        lambda m: make_link(m.group(1), m.group(1)),
        text,
    )

    text = html.escape(text)
    text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'__(.+?)__', r'<strong>\1</strong>', text)
    text = re.sub(r'~~(.+?)~~', r'<del>\1</del>', text)
    text = re.sub(r'(?<!\w)\*([^*]+?)\*(?!\w)', r'<em>\1</em>', text)
    text = re.sub(r'(?<!\w)_([^_]+?)_(?!\w)', r'<em>\1</em>', text)

    return re.sub(r'\x00(\d+)\x00', lambda m: tokens[int(m.group(1))], text)


def highlight_code(code, lang):
    """Build-time syntax highlighter (stdlib only). Emits <span class="tok-*"> with HTML-escaped text."""
    lang = (lang or '').strip().lower()
    aliases = {
        'py': 'python', 'js': 'ts', 'javascript': 'ts', 'jsx': 'ts', 'tsx': 'ts', 'typescript': 'ts',
        'kt': 'java', 'kotlin': 'java', 'cs': 'java', 'go': 'java', 'rust': 'java', 'rs': 'java', 'c': 'java', 'cpp': 'java',
        'sh': 'bash', 'shell': 'bash', 'zsh': 'bash',
        'yml': 'yaml', 'xml': 'html', 'svg': 'html',
    }
    fam = aliases.get(lang, lang)

    kw_sets = {
        'python': {
            'and', 'as', 'assert', 'async', 'await', 'break', 'class', 'continue', 'def', 'del', 'elif', 'else',
            'except', 'finally', 'for', 'from', 'global', 'if', 'import', 'in', 'is', 'lambda', 'match', 'case',
            'nonlocal', 'not', 'or', 'pass', 'raise', 'return', 'try', 'while', 'with', 'yield',
            'True', 'False', 'None',
        },
        'ts': {
            'as', 'async', 'await', 'break', 'case', 'catch', 'class', 'const', 'continue', 'debugger', 'default',
            'delete', 'do', 'else', 'enum', 'export', 'extends', 'false', 'finally', 'for', 'from', 'function',
            'if', 'implements', 'import', 'in', 'instanceof', 'interface', 'let', 'new', 'null', 'of', 'private',
            'protected', 'public', 'readonly', 'return', 'static', 'super', 'switch', 'this', 'throw', 'true',
            'try', 'type', 'typeof', 'undefined', 'var', 'void', 'while', 'yield',
        },
        'java': {
            'abstract', 'assert', 'boolean', 'break', 'byte', 'case', 'catch', 'char', 'class', 'const', 'continue',
            'data', 'default', 'defer', 'do', 'double', 'else', 'enum', 'extends', 'false', 'final', 'finally',
            'float', 'fn', 'for', 'fun', 'func', 'if', 'impl', 'implements', 'import', 'in', 'instanceof', 'int',
            'interface', 'let', 'long', 'match', 'mut', 'new', 'null', 'object', 'override', 'package', 'private',
            'protected', 'pub', 'public', 'record', 'return', 'sealed', 'short', 'static', 'struct', 'super',
            'switch', 'synchronized', 'this', 'throw', 'throws', 'trait', 'true', 'try', 'type', 'val', 'var',
            'void', 'volatile', 'when', 'while',
        },
        'bash': {
            'case', 'do', 'done', 'elif', 'else', 'esac', 'export', 'fi', 'for', 'function', 'if', 'in', 'local',
            'return', 'set', 'then', 'until', 'while', 'true', 'false',
        },
        'sql': {
            'select', 'from', 'where', 'join', 'inner', 'left', 'right', 'outer', 'on', 'group', 'by', 'order',
            'having', 'limit', 'offset', 'insert', 'into', 'values', 'update', 'set', 'delete', 'create', 'table',
            'index', 'alter', 'drop', 'as', 'and', 'or', 'not', 'in', 'is', 'null', 'distinct', 'case', 'when',
            'then', 'else', 'end', 'with', 'union', 'all', 'exists', 'asc', 'desc', 'true', 'false',
        },
        'json': {'true', 'false', 'null'},
        'yaml': {'true', 'false', 'null', 'yes', 'no'},
    }

    if fam == 'html':
        pat = re.compile(
            r'(?P<c><!--[\s\S]*?-->)'
            r'|(?P<t></?[a-zA-Z][\w:-]*|/?>)'
            r'|(?P<s>"[^"]*"|\'[^\']*\')'
            r'|(?P<k>\b[a-zA-Z_:][\w:.-]*(?=\s*=))'
        )
    elif fam == 'css':
        pat = re.compile(
            r'(?P<c>/\*[\s\S]*?\*/)'
            r'|(?P<s>"[^"]*"|\'[^\']*\')'
            r'|(?P<k>@[a-zA-Z-]+)'
            r'|(?P<t>--[a-zA-Z0-9-]+|[a-zA-Z-]+(?=\s*:))'
            r'|(?P<n>#[0-9a-fA-F]{3,8}\b|\b\d+(?:\.\d+)?(?:px|rem|em|pt|mm|vw|vh|%|s|ms|deg|ch|fr)?\b)'
        )
    elif fam == 'json':
        pat = re.compile(
            r'(?P<t>"(?:\\.|[^"\\])*"(?=\s*:))'
            r'|(?P<s>"(?:\\.|[^"\\])*")'
            r'|(?P<n>-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)'
            r'|(?P<w>\b(?:true|false|null)\b)'
        )
    elif fam == 'yaml':
        pat = re.compile(
            r'(?P<c>#[^\n]*)'
            r'|(?P<s>"(?:\\.|[^"\\])*"|\'[^\']*\')'
            r'|(?P<t>^[ \t]*[A-Za-z0-9_.-]+(?=\s*:))'
            r'|(?P<n>\b\d+(?:\.\d+)?\b)'
            r'|(?P<w>\b(?:true|false|null|yes|no)\b)',
            re.M,
        )
    elif fam == 'python':
        pat = re.compile(
            r'(?P<c>#[^\n]*)'
            r'|(?P<s>[fFrRbBuU]{0,2}(?:"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'))'
            r'|(?P<t>@[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)'
            r'|(?P<n>\b(?:0x[0-9a-fA-F_]+|\d[\d_]*(?:\.[\d_]+)?)\b)'
            r'|(?P<w>\b[A-Za-z_]\w*\b)'
        )
    elif fam == 'bash':
        pat = re.compile(
            r'(?P<c>#[^\n]*)'
            r'|(?P<s>"(?:\\.|[^"\\])*"|\'[^\']*\')'
            r'|(?P<t>\$\{[^}]+\}|\$[A-Za-z_]\w*)'
            r'|(?P<n>(?<!\w)--?[A-Za-z0-9-]+|\b\d+\b)'
            r'|(?P<w>\b[A-Za-z_]\w*\b)'
        )
    elif fam == 'sql':
        pat = re.compile(
            r'(?P<c>--[^\n]*|/\*[\s\S]*?\*/)'
            r'|(?P<s>\'(?:\'\'|[^\'\\])*\'|"(?:""|[^"\\])*")'
            r'|(?P<n>\b\d+(?:\.\d+)?\b)'
            r'|(?P<w>\b[A-Za-z_]\w*\b)'
        )
    elif fam in ('ts', 'java'):
        pat = re.compile(
            r'(?P<c>//[^\n]*|/\*[\s\S]*?\*/)'
            r'|(?P<s>`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\')'
            r'|(?P<t>@[A-Za-z_]\w*)'
            r'|(?P<n>\b(?:0x[0-9a-fA-F_]+|\d[\d_]*(?:\.[\d_]+)?[lLfFdD]?)\b)'
            r'|(?P<w>\b[A-Za-z_]\w*\b)'
        )
    else:
        return html.escape(code)

    kws = kw_sets.get(fam, set())
    parts = []
    pos = 0
    for m in pat.finditer(code):
        if m.start() > pos:
            parts.append(html.escape(code[pos:m.start()]))
        kind = m.lastgroup
        val = m.group()
        esc = html.escape(val)
        if kind == 'w':
            check = val.lower() if fam == 'sql' else val
            if check in kws:
                parts.append(f'<span class="tok-k">{esc}</span>')
            elif fam in ('python', 'ts', 'java') and val[0].isupper() and any(ch.islower() for ch in val):
                parts.append(f'<span class="tok-t">{esc}</span>')
            elif fam in ('python', 'ts', 'java') and m.end() < len(code) and code[m.end()] == '(':
                parts.append(f'<span class="tok-f">{esc}</span>')
            else:
                parts.append(esc)
        else:
            parts.append(f'<span class="tok-{kind}">{esc}</span>')
        pos = m.end()
    if pos < len(code):
        parts.append(html.escape(code[pos:]))
    return ''.join(parts)


_CARDS = None


def normalize_card_url(raw_url):
    p = urllib.parse.urlsplit(raw_url.strip())
    drop = {'s', 't', 'ref_src', 'ref_url', 'fbclid', 'gclid'}
    qs = [
        (k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=False)
        if k.lower() not in drop and not k.lower().startswith('utm_')
    ]
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(qs), p.fragment))


def load_cards_cache():
    global _CARDS
    if _CARDS is None:
        if CARDS_CACHE.exists():
            try:
                _CARDS = json.loads(CARDS_CACHE.read_text(encoding='utf-8'))
            except Exception:
                _CARDS = {}
        else:
            _CARDS = {}
    return _CARDS


def save_cards_cache():
    if _CARDS is None:
        return
    POSTS_DIR.mkdir(parents=True, exist_ok=True)
    CARDS_CACHE.write_text(json.dumps(_CARDS, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def fetch_x_card(url, handle):
    endpoint = 'https://publish.twitter.com/oembed?omit_script=true&url=' + urllib.parse.quote(url, safe='')
    req = urllib.request.Request(endpoint, headers={'User-Agent': 'jfritz.dev blog'})
    data = json.loads(urllib.request.urlopen(req, timeout=8).read().decode('utf-8'))
    raw_html = data.get('html', '')
    pm = re.search(r'<p[^>]*>(.*?)</p>', raw_html, re.S)
    text = ''
    if pm:
        inner = re.sub(r'<br\s*/?>', '\n', pm.group(1), flags=re.I)
        inner = re.sub(r'<[^>]+>', '', inner)
        text = html.unescape(inner).strip()
    date = ''
    links = re.findall(r'<a[^>]*>([^<]+)</a>', raw_html)
    if links:
        date = html.unescape(links[-1]).strip()
    return {
        'kind': 'x',
        'url': url,
        'author': data.get('author_name', handle),
        'handle': '@' + handle,
        'text': text,
        'date': date,
    }


def fetch_og_card(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; jfritz.dev blog)'})
    raw = urllib.request.urlopen(req, timeout=8).read(131072).decode('utf-8', errors='replace')
    metas = {}
    for tag in re.findall(r'<meta\b[^>]+>', raw, re.I):
        km = re.search(r'(?:property|name)=["\']([^"\']+)["\']', tag, re.I)
        vm = re.search(r'content=["\']([^"\']*)["\']', tag, re.I)
        if km and vm:
            metas.setdefault(km.group(1).lower(), html.unescape(vm.group(1)).strip())
    tm = re.search(r'<title[^>]*>(.*?)</title>', raw, re.I | re.S)
    title = metas.get('og:title') or metas.get('twitter:title') or (html.unescape(re.sub(r'\s+', ' ', tm.group(1))).strip() if tm else '')
    desc = metas.get('og:description') or metas.get('twitter:description') or metas.get('description') or ''
    domain = urllib.parse.urlsplit(url).netloc.removeprefix('www.')
    site = metas.get('og:site_name') or domain
    if not title:
        title = url
    return {
        'kind': 'link',
        'url': url,
        'site': site,
        'domain': domain,
        'title': title,
        'description': desc,
    }


def get_card_meta(raw_url):
    url = normalize_card_url(raw_url)
    cache = load_cards_cache()
    if url in cache:
        return cache[url]
    xm = X_STATUS_RE.match(url)
    try:
        card = fetch_x_card(url, xm.group(1)) if xm else fetch_og_card(url)
        cache[url] = card
        save_cards_cache()
        return card
    except Exception:
        domain = urllib.parse.urlsplit(url).netloc.removeprefix('www.')
        return {
            'kind': 'x' if xm else 'link',
            'url': url,
            'site': 'X' if xm else domain,
            'domain': domain,
            'author': '@' + xm.group(1) if xm else '',
            'handle': '@' + xm.group(1) if xm else '',
            'title': url,
            'text': '',
            'description': '',
            'date': '',
        }


def render_card(raw_url, note=''):
    url = raw_url.strip()
    c = get_card_meta(url)
    href = html.escape(c['url'], quote=True)
    if c.get('kind') == 'x' and c.get('text'):
        who = html.escape(c.get('author', ''))
        handle = html.escape(c.get('handle', ''))
        header_left = f'{who} · {handle}' if who and handle and who != handle else (who or handle or 'X')
        date = html.escape(c.get('date', ''))
        header_right = f'X · {date} ↗' if date else 'X ↗'
        body = '<br>'.join(html.escape(line) for line in c['text'].split('\n'))
        card_html = (
            f'<a class="card card-x" href="{href}" target="_blank" rel="noopener">'
            f'<span class="card-meta"><span>{header_left}</span><span>{header_right}</span></span>'
            f'<span class="card-body">{body}</span>'
            f'</a>'
        )
    else:
        site = html.escape(c.get('site') or c.get('domain') or 'Link')
        title = html.escape(c.get('title') or c['url'])
        desc = html.escape(c.get('description') or '')
        desc_html = f'<span class="card-desc">{desc}</span>' if desc else ''
        card_html = (
            f'<a class="card" href="{href}" target="_blank" rel="noopener">'
            f'<span class="card-meta"><span>{site}</span><span>↗</span></span>'
            f'<span class="card-title">{title}</span>'
            f'{desc_html}'
            f'</a>'
        )
    if note and note.strip():
        return f'<figure class="card-wrap">{card_html}<figcaption class="card-note">{render_inline(note.strip())}</figcaption></figure>'
    return card_html


def split_table_row(line):
    row = line.strip()
    if row.startswith('|'):
        row = row[1:]
    if row.endswith('|'):
        row = row[:-1]
    return [c.strip() for c in row.split('|')]


def render_markdown(md, asset_dir=None):
    lines = md.replace('\r\n', '\n').split('\n')
    out = []
    seen_ids = {}
    i, n = 0, len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Fenced code blocks
        if stripped.startswith('```'):
            lang = stripped[3:].strip()
            code_lines = []
            i += 1
            while i < n and not lines[i].strip().startswith('```'):
                code_lines.append(lines[i])
                i += 1
            i += 1
            lattr = f' data-lang="{html.escape(lang, quote=True)}"' if lang else ''
            cls = f' class="language-{html.escape(lang, quote=True)}"' if lang else ''
            highlighted = highlight_code('\n'.join(code_lines), lang)
            out.append(f'<pre{lattr}><code{cls}>{highlighted}</code></pre>')
            continue

        # Raw HTML block passthrough (until blank line)
        if RAW_HTML_RE.match(stripped):
            block = []
            while i < n and lines[i].strip():
                block.append(lines[i])
                i += 1
            out.append('\n'.join(block))
            continue

        # Horizontal rule
        if HR_RE.match(stripped):
            out.append('<hr>')
            i += 1
            continue

        # Heading
        hm = HEADING_RE.match(stripped)
        if hm:
            level = len(hm.group(1))
            text = hm.group(2)
            base_id = slugify(re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text))
            count = seen_ids.get(base_id, 0)
            seen_ids[base_id] = count + 1
            hid = base_id if count == 0 else f'{base_id}-{count + 1}'
            out.append(f'<h{level} id="{hid}">{render_inline(text)}</h{level}>')
            i += 1
            continue

        # Blockquote (with optional trailing attribution line starting with — or --)
        if stripped.startswith('>'):
            q_lines = []
            while i < n and lines[i].strip().startswith('>'):
                q_lines.append(re.sub(r'^\s*>\s?', '', lines[i]))
                i += 1
            attribution = ''
            while q_lines and not q_lines[-1].strip():
                q_lines.pop()
            if q_lines and re.match(r'^(?:—|--)\s+\S', q_lines[-1].strip()):
                attr_text = re.sub(r'^(?:—|--)\s+', '— ', q_lines.pop().strip())
                attribution = f'<footer>{render_inline(attr_text)}</footer>'
            inner = render_markdown('\n'.join(q_lines), asset_dir=asset_dir)
            out.append(f'<blockquote>{inner}{attribution}</blockquote>')
            continue

        # Table
        if '|' in stripped and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1].strip()):
            headers = split_table_row(lines[i])
            i += 2
            rows = []
            while i < n and '|' in lines[i] and lines[i].strip():
                rows.append(split_table_row(lines[i]))
                i += 1
            thead = ''.join(f'<th>{render_inline(c)}</th>' for c in headers)
            tbody = ''.join(
                '<tr>' + ''.join(f'<td>{render_inline(c)}</td>' for c in r) + '</tr>'
                for r in rows
            )
            out.append(f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead><tbody>{tbody}</tbody></table></div>')
            continue

        # Unordered list
        if UL_RE.match(stripped):
            items = []
            while i < n and UL_RE.match(lines[i].strip()):
                items.append(UL_RE.match(lines[i].strip()).group(1))
                i += 1
            out.append('<ul>' + ''.join(f'<li>{render_inline(it)}</li>' for it in items) + '</ul>')
            continue

        # Ordered list
        if OL_RE.match(stripped):
            items = []
            while i < n and OL_RE.match(lines[i].strip()):
                items.append(OL_RE.match(lines[i].strip()).group(1))
                i += 1
            out.append('<ol>' + ''.join(f'<li>{render_inline(it)}</li>' for it in items) + '</ol>')
            continue

        # Paragraph or standalone image / image gallery
        para = []
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith(('```', '>'))
            and not HEADING_RE.match(lines[i].strip())
            and not HR_RE.match(lines[i].strip())
            and not UL_RE.match(lines[i].strip())
            and not OL_RE.match(lines[i].strip())
            and not RAW_HTML_RE.match(lines[i].strip())
        ):
            para.append(lines[i].strip())
            i += 1

        img_matches = [IMG_LINE_RE.match(p) for p in para]
        if all(img_matches):
            in_gallery = len(img_matches) > 1
            figs = [render_image(m.group(1), m.group(2), m.group(3), asset_dir=asset_dir, in_gallery=in_gallery) for m in img_matches]
            if len(figs) == 1:
                out.append(figs[0])
            else:
                out.append('<div class="gallery">' + ''.join(figs) + '</div>')
        elif len(para) == 1 and CARD_LINE_RE.match(para[0]):
            cm = CARD_LINE_RE.match(para[0])
            out.append(render_card(cm.group(1), cm.group(2) or ''))
        else:
            out.append(f'<p>{render_inline(" ".join(para))}</p>')

    return '\n'.join(out)


def load_posts(include_drafts=False):
    posts = []
    if not POSTS_DIR.exists():
        return posts

    entries = []
    for item in sorted(POSTS_DIR.iterdir()):
        if item.name.startswith('.') or item.name.startswith('_'):
            continue
        if item.is_dir() and (item / 'index.md').exists():
            entries.append((item.name, item / 'index.md', item))
        elif item.is_file() and item.suffix == '.md':
            entries.append((item.stem, item, None))

    for raw_slug, md_path, asset_dir in entries:
        raw = md_path.read_text(encoding='utf-8')
        meta, body = parse_frontmatter(raw)
        is_draft = meta.get('draft', 'false').lower() in ('true', 'yes', '1')
        if is_draft and not include_drafts:
            continue

        # Optional YYYY-MM-DD- prefix in directory or filename
        slug = raw_slug
        file_date = ''
        dm = re.match(r'^(\d{4}-\d{2}-\d{2})-(.+)$', raw_slug)
        if dm:
            file_date, slug = dm.group(1), dm.group(2)

        date_str = meta.get('date') or file_date
        if date_str:
            try:
                date_obj = datetime.date.fromisoformat(date_str)
            except ValueError:
                raise SystemExit(f'{md_path}: invalid date "{date_str}" (expected YYYY-MM-DD)')
        else:
            date_obj = datetime.date.fromtimestamp(md_path.stat().st_mtime)
            date_str = date_obj.isoformat()

        title = meta.get('title', '').strip()
        if not title:
            lines = body.replace('\r\n', '\n').split('\n')
            for idx, ln in enumerate(lines):
                if not ln.strip():
                    continue
                if ln.startswith('# '):
                    title = ln[2:].strip()
                    body = '\n'.join(lines[:idx] + lines[idx + 1:])
                break
        if not title:
            title = slug.replace('-', ' ').capitalize()

        preamble = meta.get('preamble') or meta.get('summary') or ''
        excerpt = preamble
        if not excerpt:
            for block in re.split(r'\n\s*\n', body.strip()):
                s = block.strip()
                if s and not s.startswith(('#', '```', '>', '!', '-', '*', '|', '<')) and not OL_RE.match(s):
                    excerpt = ' '.join(s.splitlines())
                    break

        tag = meta.get('tag', '')
        words = len(re.findall(r'\b\w+\b', re.sub(r'```.*?```', '', body, flags=re.S)))
        minutes = max(1, math.ceil(words / 220))

        posts.append({
            'slug': slug,
            'title': title,
            'date': date_str,
            'date_obj': date_obj,
            'preamble': preamble,
            'excerpt': excerpt,
            'tag': tag,
            'draft': is_draft,
            'minutes': minutes,
            'body_html': render_markdown(body, asset_dir=asset_dir),
            'asset_dir': asset_dir,
            'url': f'/blog/{slug}/',
            'canonical': f'{SITE}/blog/{slug}/',
        })

    posts.sort(key=lambda p: (p['date'], p['slug']), reverse=True)
    return posts


def nav_html(on_index=False):
    blog_link = '<a href="/blog/" data-key="b" aria-current="page">[B] Blog</a>' if on_index else '<a href="/blog/" data-key="b">[B] Blog</a>'
    return f"""<nav aria-label="Navigation and profiles">
  <ul>
    <li><a href="/" data-key="h">[H] Home</a></li>
    <li>{blog_link}</li>
  </ul>
  <ul>
    <li><a href="https://github.com/derfritz" data-key="g" target="_blank" rel="noopener">[G] GitHub</a></li>
    <li><a href="https://www.linkedin.com/in/juergenfritz" data-key="l" target="_blank" rel="noopener">[L] LinkedIn</a></li>
    <li hidden><button type="button" class="theme" data-key="t">[T] Theme: <span>Auto</span></button></li>
  </ul>
</nav>"""


def page_scripts(with_post_features=False):
    base = """// Bracketed nav keys: H goes home, B opens /blog, G and L open profiles, T cycles the theme.
addEventListener('keydown', (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey || e.repeat || !/^[a-z]$/i.test(e.key)) return;
  if (e.target.closest('input, textarea, [contenteditable]') || document.querySelector('dialog[open]')) return;
  const link = document.querySelector('nav [data-key="' + e.key.toLowerCase() + '"]');
  if (link) link.click();
});

(() => {
  const root = document.documentElement, key = document.querySelector('.theme'), dark = matchMedia('(prefers-color-scheme: dark)');
  const show = () => { key.lastChild.textContent = { light: 'Light', dark: 'Dark' }[root.dataset.theme] || 'Auto'; };
  const syncGiscus = () => {
    const frame = document.querySelector('iframe.giscus-frame');
    if (!frame) return;
    const theme = root.dataset.theme || (dark.matches ? 'dark' : 'light');
    frame.contentWindow.postMessage({ giscus: { setConfig: { theme } } }, 'https://giscus.app');
  };
  key.parentElement.hidden = false;
  show();
  key.addEventListener('click', () => {
    const now = dark.matches ? 'dark' : 'light', other = dark.matches ? 'light' : 'dark';
    const next = { auto: other, [other]: now, [now]: 'auto' }[root.dataset.theme || 'auto'];
    if (next === 'auto') delete root.dataset.theme;
    else root.dataset.theme = next;
    try { if (next === 'auto') localStorage.removeItem('theme'); else localStorage.setItem('theme', next); } catch {}
    show();
    syncGiscus();
  });
})();"""

    if not with_post_features:
        return f'<script>\n{base}\n</script>'

    post_js = """
// Copy link button for zero-tracker sharing.
(() => {
  const btn = document.querySelector('.copy-link');
  if (!btn) return;
  const orig = btn.textContent;
  btn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(btn.dataset.url);
      btn.textContent = 'Copied';
      setTimeout(() => { btn.textContent = orig; }, 1800);
    } catch {
      window.prompt('Copy link:', btn.dataset.url);
    }
  });
})();

// Click-to-load giscus (GitHub Discussions): zero third-party requests until the reader asks for comments.
(() => {
  const btn = document.querySelector('.load-comments');
  if (!btn) return;
  btn.addEventListener('click', () => {
    const host = btn.parentElement;
    const theme = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    const s = document.createElement('script');
    s.src = 'https://giscus.app/client.js';
    s.async = true;
    s.crossOrigin = 'anonymous';
    for (const [k, v] of Object.entries(btn.dataset)) s.dataset[k] = v;
    s.dataset.theme = theme;
    btn.remove();
    host.appendChild(s);
  });
})();

// Click-to-zoom lightbox for post images using native <dialog> (click anywhere or press Esc to close).
(() => {
  const prose = document.querySelector('.prose');
  if (!prose) return;
  const dlg = document.createElement('dialog');
  dlg.className = 'lightbox';
  dlg.innerHTML = '<figure><img alt=""><figcaption></figcaption></figure>';
  const img = dlg.querySelector('img'), cap = dlg.querySelector('figcaption');
  document.body.appendChild(dlg);
  prose.addEventListener('click', (e) => {
    const target = e.target.closest('img');
    if (!target || target.closest('a')) return;
    img.src = target.dataset.zoom || target.currentSrc || target.src;
    img.alt = target.alt || '';
    const figcap = target.closest('figure')?.querySelector('figcaption');
    cap.textContent = figcap ? figcap.textContent : (target.title || target.alt || '');
    cap.hidden = !cap.textContent;
    dlg.showModal();
    document.dispatchEvent(new Event('lightboxchange'));
  });
  dlg.addEventListener('click', () => dlg.close());
  dlg.addEventListener('close', () => {
    img.removeAttribute('src');
    document.dispatchEvent(new Event('lightboxchange'));
  });
})();

// Play-once GIFs: hold on the static first frame until fully visible in the viewport for >= 1s, then play once.
(() => {
  const imgs = [...document.querySelectorAll('.prose img[data-gif-once]')];
  if (!imgs.length) return;

  const DWELL_MS = 1000;
  const TOL = 2; // tolerate subpixel rounding on Retina / fractional widths (notably Safari)

  const isFullyVisible = (el) => {
    if (document.hidden || document.querySelector('dialog[open]')) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const vv = window.visualViewport;
    const left = vv ? vv.offsetLeft : 0;
    const top = vv ? vv.offsetTop : 0;
    const vw = vv ? vv.width : (window.innerWidth || document.documentElement.clientWidth);
    const vh = vv ? vv.height : (window.innerHeight || document.documentElement.clientHeight);
    const right = left + vw;
    const bottom = top + vh;
    const visY = r.height <= vh ? (r.top >= top - TOL && r.bottom <= bottom + TOL) : (r.top <= top + TOL && r.bottom >= bottom - TOL);
    const visX = r.width <= vw ? (r.left >= left - TOL && r.right <= right + TOL) : (r.left <= left + TOL && r.right >= right - TOL);
    return visX && visY;
  };

  const items = imgs.map((img) => ({
    img,
    url: img.dataset.gifOnce,
    played: false,
    timer: null,
  }));

  const cancel = (st) => {
    if (st.timer) {
      clearTimeout(st.timer);
      st.timer = null;
    }
  };

  const cleanupIfDone = () => {
    if (items.some((st) => !st.played)) return;
    io.disconnect();
    removeEventListener('scroll', checkAll);
    removeEventListener('resize', checkAll);
    document.removeEventListener('visibilitychange', checkAll);
    document.removeEventListener('lightboxchange', checkAll);
    window.visualViewport?.removeEventListener('resize', checkAll);
    window.visualViewport?.removeEventListener('scroll', checkAll);
  };

  const play = (st) => {
    st.timer = null;
    if (st.played || !isFullyVisible(st.img)) return;
    st.played = true;
    st.img.dataset.gifPlayed = '1';
    io.unobserve(st.img);
    st.img.loading = 'eager';
    // Cache-busting query ensures Safari decodes a fresh animation from frame 0 rather than reusing a finished cached state.
    const sep = st.url.includes('?') ? '&' : '?';
    st.img.src = st.url + sep + 'play=' + Date.now();
    cleanupIfDone();
  };

  const check = (st) => {
    if (st.played) return;
    if (isFullyVisible(st.img)) {
      if (!st.timer) st.timer = setTimeout(() => play(st), DWELL_MS);
    } else {
      cancel(st);
    }
  };

  const checkAll = () => {
    for (const st of items) check(st);
  };

  const io = new IntersectionObserver(checkAll, { threshold: [0, 0.5, 0.95, 1] });
  for (const st of items) io.observe(st.img);

  addEventListener('scroll', checkAll, { passive: true });
  addEventListener('resize', checkAll, { passive: true });
  document.addEventListener('visibilitychange', checkAll);
  document.addEventListener('lightboxchange', checkAll);
  window.visualViewport?.addEventListener('resize', checkAll, { passive: true });
  window.visualViewport?.addEventListener('scroll', checkAll, { passive: true });
  checkAll();
})();"""
    return f'<script>\n{base}\n{post_js}\n</script>'


def render_post_page(post, newer, older):
    desc = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', post['excerpt'] or post['title'])
    desc = re.sub(r'[*_`~]', '', desc)
    tag_html = f'<span class="tag">{html.escape(post["tag"])}</span>' if post['tag'] else ''
    draft_badge = '<span class="tag">Draft</span>' if post['draft'] else ''
    preamble_html = f'<p class="lede">{render_inline(post["preamble"])}</p>' if post['preamble'] else ''

    encoded_url = urllib.parse.quote(post['canonical'], safe='')
    encoded_title = urllib.parse.quote(post['title'], safe='')
    encoded_body = urllib.parse.quote(f"{post['title']}\n{post['canonical']}", safe='')

    pager = []
    if older:
        pager.append(f'<a class="pager-prev" href="{older["url"]}">← {html.escape(older["title"])}</a>')
    if newer:
        pager.append(f'<a class="pager-next" href="{newer["url"]}">{html.escape(newer["title"])} →</a>')
    pager_html = f'<nav class="pager" aria-label="Adjacent posts">{"".join(pager)}</nav>' if pager else ''

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(post['title'])} — {AUTHOR}</title>
<meta name="description" content="{html.escape(desc, quote=True)}">
<meta name="author" content="{AUTHOR}">
<meta name="color-scheme" content="light dark">
<link rel="canonical" href="{post['canonical']}">
<meta property="og:type" content="article">
<meta property="og:title" content="{html.escape(post['title'], quote=True)}">
<meta property="og:description" content="{html.escape(desc, quote=True)}">
<meta property="og:url" content="{post['canonical']}">
<meta property="article:published_time" content="{post['date']}">
<link rel="alternate" type="application/rss+xml" title="{AUTHOR} — Blog" href="/blog/feed.xml">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
{THEME_BOOT}
<link rel="stylesheet" href="/style.css">
</head>
<body>
<main>

{nav_html(on_index=False)}

<article class="post">
  <header class="post-head">
    <p class="post-meta">
      <time datetime="{post['date']}">■ {post['date']}</time>
      <span>{post['minutes']} min read</span>
      {tag_html}
      {draft_badge}
    </p>
    <h1>{html.escape(post['title'])}</h1>
    {preamble_html}
  </header>

  <div class="prose">
{post['body_html']}
  </div>

  <aside class="share" aria-label="Share this post">
    <h2 class="label">/ Share</h2>
    <div class="share-actions">
      <button type="button" class="pill copy-link" data-url="{post['canonical']}">Copy link</button>
      <a class="pill" href="https://www.linkedin.com/sharing/share-offsite/?url={encoded_url}" target="_blank" rel="noopener">LinkedIn</a>
      <a class="pill" href="mailto:?subject={encoded_title}&amp;body={encoded_body}">Email</a>
    </div>
  </aside>

  <section class="comments" aria-label="Comments">
    <h2 class="label">/ Comments</h2>
    <div class="comments-host">
      <button
        type="button"
        class="pill load-comments"
        data-repo="{GISCUS['repo']}"
        data-repo-id="{GISCUS['repo_id']}"
        data-category="{GISCUS['category']}"
        data-category-id="{GISCUS['category_id']}"
        data-mapping="pathname"
        data-strict="1"
        data-reactions-enabled="1"
        data-emit-metadata="0"
        data-input-position="top"
        data-lang="en"
      >Load comments (GitHub Discussions)</button>
      <p class="comments-note">Comments are powered by GitHub Discussions. Nothing loads until you click.</p>
    </div>
  </section>

  {pager_html}
</article>

<footer class="blog-footer">
  <div class="colophon">
    <p><a href="/">← {AUTHOR}</a></p>
    <p><a href="/blog/">All posts</a> · <a href="/blog/feed.xml">RSS</a> · <a href="/impressum.html" rel="nofollow">Impressum</a></p>
    <p>Just HTML. No cookies, no trackers, no framework.</p>
  </div>
</footer>

</main>
{page_scripts(with_post_features=True)}
</body>
</html>
"""


def render_blog_index(posts):
    if posts:
        items = []
        for p in posts:
            tag = f'<span class="tag">{html.escape(p["tag"])}</span>' if p['tag'] else '<span></span>'
            pre = f'<p class="post-preamble">{render_inline(p["excerpt"])}</p>' if p['excerpt'] else ''
            items.append(
                f'  <article class="post-item">\n'
                f'    <a class="post-row" href="{p["url"]}">'
                f'<span class="when">■ {p["date"]}</span>'
                f'<span class="what">{html.escape(p["title"])}</span>'
                f'{tag}'
                f'<span class="toggle" aria-hidden="true">→</span></a>\n'
                f'    {pre}\n'
                f'  </article>'
            )
        list_html = '\n'.join(items)
    else:
        list_html = '  <p class="big">Nothing published yet.</p>'

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Blog — {AUTHOR}</title>
<meta name="description" content="Notes on architecture, systems engineering, and software craft by {AUTHOR}.">
<meta name="author" content="{AUTHOR}">
<meta name="color-scheme" content="light dark">
<link rel="canonical" href="{SITE}/blog/">
<link rel="alternate" type="application/rss+xml" title="{AUTHOR} — Blog" href="/blog/feed.xml">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
{THEME_BOOT}
<link rel="stylesheet" href="/style.css">
</head>
<body>
<main>

{nav_html(on_index=True)}

<header class="blog-head">
  <h1 class="huge">Blog<sup>({len(posts)})</sup></h1>
  <p class="lede">Notes on architecture, systems that cannot go down, and practical engineering.</p>
</header>

<section class="blog-list" aria-label="All posts">
  <div class="rowhead" aria-hidden="true"><span>/ Date</span><span>/ Post</span><span>/ Topic</span><span></span></div>
{list_html}
</section>

<footer class="blog-footer">
  <div class="colophon">
    <p><a href="/">← {AUTHOR}</a></p>
    <p><a href="/blog/feed.xml">RSS</a> · <a href="/impressum.html" rel="nofollow">Impressum</a></p>
    <p>Just HTML. No cookies, no trackers, no framework.</p>
  </div>
</footer>

</main>
{page_scripts(with_post_features=False)}
</body>
</html>
"""


def render_rss(posts):
    items = []
    for p in posts:
        dt = datetime.datetime(p['date_obj'].year, p['date_obj'].month, p['date_obj'].day, tzinfo=datetime.timezone.utc)
        pub = email.utils.format_datetime(dt)
        desc = html.escape(p['preamble'] or p['title'])
        items.append(
            f'  <item>\n'
            f'    <title>{html.escape(p["title"])}</title>\n'
            f'    <link>{p["canonical"]}</link>\n'
            f'    <guid isPermaLink="true">{p["canonical"]}</guid>\n'
            f'    <pubDate>{pub}</pubDate>\n'
            f'    <description>{desc}</description>\n'
            f'  </item>'
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<rss version="2.0">\n'
        '<channel>\n'
        f'  <title>{AUTHOR} — Blog</title>\n'
        f'  <link>{SITE}/blog/</link>\n'
        f'  <description>Notes on architecture, systems engineering, and software craft by {AUTHOR}.</description>\n'
        + '\n'.join(items)
        + '\n</channel>\n</rss>\n'
    )


def update_homepage(posts):
    page = HOME_PAGE.read_text(encoding='utf-8')
    start, end = '<!-- blog -->', '<!-- /blog -->'

    has_posts = bool(posts)
    page = re.sub(
        r'<li(?: hidden)?>(<a href="#blog" data-key="b">\[B\] Blog</a></li>)',
        r'<li>\1' if has_posts else r'<li hidden>\1',
        page,
    )
    page = re.sub(
        r'<section class="block" id="blog"(?: hidden)?>',
        '<section class="block" id="blog">' if has_posts else '<section class="block" id="blog" hidden>',
        page,
    )

    count_sup = f'<sup>({len(posts)})</sup>'
    page = re.sub(
        r'(<section class="block" id="blog"(?: hidden)?>\s*<div class="blockhead">\s*<h2 class="huge">Blog)(?:<sup>\(\d+\)</sup>)?(</h2>)',
        rf'\g<1>{count_sup}\g<2>',
        page,
    )
    a = page.index(start) + len(start)
    b = page.index(end)

    recent = posts[:HOME_LIMIT]
    if recent:
        rows = []
        for p in recent:
            tag = f'<span class="tag">{html.escape(p["tag"])}</span>' if p['tag'] else '<span></span>'
            rows.append(
                f'  <a class="post-row" href="{p["url"]}">'
                f'<span class="when">■ {p["date"]}</span>'
                f'<span class="what">{html.escape(p["title"])}</span>'
                f'{tag}'
                f'<span class="toggle" aria-hidden="true">→</span></a>'
            )
        snippet = '\n'.join(rows)
    else:
        snippet = ''

    HOME_PAGE.write_text(page[:a] + ('\n' + snippet + '\n' if snippet else '\n') + page[b:], encoding='utf-8')


def write_if_changed(path, text):
    if path.exists() and path.read_text(encoding='utf-8') == text:
        return
    path.write_text(text, encoding='utf-8')


def sync_asset(src, dst):
    if src.is_dir():
        dst.mkdir(parents=True, exist_ok=True)
        keep = set()
        for child in src.iterdir():
            if child.name.startswith('.'):
                continue
            keep.add(child.name)
            sync_asset(child, dst / child.name)
        for old in list(dst.iterdir()):
            if old.name not in keep:
                shutil.rmtree(old) if old.is_dir() else old.unlink()
        return
    st = src.stat()
    if dst.exists():
        dt = dst.stat()
        if dt.st_size == st.st_size and int(dt.st_mtime) == int(st.st_mtime):
            return
    shutil.copy2(src, dst)


def sync_gif_variants(src, dest):
    """For animated GIFs, emit <stem>.once.gif (play once) and <stem>.still.gif (static first frame)."""
    once_dst = dest / f'{src.stem}.once.gif'
    still_dst = dest / f'{src.stem}.still.gif'
    st = src.stat()
    mtime = int(st.st_mtime)
    if (
        once_dst.exists() and int(once_dst.stat().st_mtime) == mtime
        and still_dst.exists() and int(still_dst.stat().st_mtime) == mtime
    ):
        return [once_dst.name, still_dst.name]
    data = src.read_bytes()
    if not is_animated_gif(data):
        return []
    if not (once_dst.exists() and int(once_dst.stat().st_mtime) == mtime):
        once_dst.write_bytes(strip_gif_loop(data))
        os.utime(once_dst, (st.st_atime, st.st_mtime))
    if not (still_dst.exists() and int(still_dst.stat().st_mtime) == mtime):
        still_dst.write_bytes(extract_gif_first_frame(data))
        os.utime(still_dst, (st.st_atime, st.st_mtime))
    return [once_dst.name, still_dst.name]


def build(include_drafts=False, quiet=False):
    posts = load_posts(include_drafts=include_drafts)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    keep_top = {'index.html', 'feed.xml'}

    for idx, post in enumerate(posts):
        keep_top.add(post['slug'])
        dest = OUT_DIR / post['slug']
        dest.mkdir(parents=True, exist_ok=True)
        newer = posts[idx - 1] if idx > 0 else None
        older = posts[idx + 1] if idx + 1 < len(posts) else None
        write_if_changed(dest / 'index.html', render_post_page(post, newer, older))
        keep_files = {'index.html'}
        if post['asset_dir']:
            for asset in post['asset_dir'].iterdir():
                if asset.name == 'index.md' or asset.name.startswith('.'):
                    continue
                keep_files.add(asset.name)
                sync_asset(asset, dest / asset.name)
                if asset.is_file() and asset.suffix.lower() == '.gif':
                    keep_files.update(sync_gif_variants(asset, dest))
        for old in list(dest.iterdir()):
            if old.name not in keep_files:
                shutil.rmtree(old) if old.is_dir() else old.unlink()

    for old in list(OUT_DIR.iterdir()):
        if old.name not in keep_top:
            shutil.rmtree(old) if old.is_dir() else old.unlink()

    write_if_changed(OUT_DIR / 'index.html', render_blog_index(posts))
    write_if_changed(OUT_DIR / 'feed.xml', render_rss(posts))
    update_homepage(posts)
    if not quiet:
        print(f'Built {len(posts)} post(s) into {OUT_DIR}/ and updated {HOME_PAGE}')
    return posts


def cmd_new(title, tag='', custom_slug='', open_editor=False):
    slug = slugify(custom_slug or title)
    post_dir = POSTS_DIR / slug
    md_path = post_dir / 'index.md'
    if md_path.exists():
        raise SystemExit(f'{md_path} already exists')
    post_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.date.today().isoformat()
    md_path.write_text(
        f'---\n'
        f'title: {title}\n'
        f'date: {today}\n'
        f'preamble:\n'
        f'tag: {tag}\n'
        f'draft: true\n'
        f'---\n\n',
        encoding='utf-8',
    )
    print(f'Created {md_path}')
    print(f'Preview: python3 blog.py serve  ->  http://127.0.0.1:4175/blog/{slug}/')
    if open_editor:
        editor = os.environ.get('VISUAL') or os.environ.get('EDITOR')
        if editor:
            subprocess.run([editor, str(md_path)])


def cmd_publish(target, update_date=False):
    p = Path(target)
    if p.is_file():
        md_path = p
    elif (POSTS_DIR / target / 'index.md').exists():
        md_path = POSTS_DIR / target / 'index.md'
    elif (POSTS_DIR / f'{target}.md').exists():
        md_path = POSTS_DIR / f'{target}.md'
    else:
        raise SystemExit(f'Post not found: {target}')

    raw = md_path.read_text(encoding='utf-8')
    if re.search(r'(?m)^draft:\s*true\s*$', raw, re.I):
        raw = re.sub(r'(?m)^draft:\s*true\s*$', 'draft: false', raw, count=1, flags=re.I)
    if update_date:
        today = datetime.date.today().isoformat()
        raw = re.sub(r'(?m)^date:\s*\S+.*$', f'date: {today}', raw, count=1)
    md_path.write_text(raw, encoding='utf-8')
    build(include_drafts=False)
    print(f'Published {md_path}. Ready to git commit & push.')


def latest_source_mtime():
    stamp = Path(__file__).stat().st_mtime
    if POSTS_DIR.exists():
        for root, _, files in os.walk(POSTS_DIR):
            for f in files:
                if not f.startswith('.') and f != '_cards.json':
                    stamp = max(stamp, (Path(root) / f).stat().st_mtime)
    return stamp


def strip_jpeg_metadata(data):
    if not data.startswith(b'\xff\xd8'):
        return data
    out = bytearray(b'\xff\xd8')
    i = 2
    while i + 4 <= len(data) and data[i] == 0xFF:
        m = data[i + 1]
        if m == 0xDA:
            out.extend(data[i:])
            return bytes(out)
        length = int.from_bytes(data[i + 2:i + 4], 'big')
        if not (0xE1 <= m <= 0xEF or m == 0xFE):
            out.extend(data[i:i + 2 + length])
        i += 2 + length
    return bytes(out)


def find_post_source(slug):
    """Resolve a slug safely inside POSTS_DIR, returning (md_path, asset_dir)."""
    if not re.match(r'^[a-z0-9][a-z0-9-]*$', slug):
        return None, None
    posts_root = POSTS_DIR.resolve()
    for md_path, asset_dir in (
        (POSTS_DIR / slug / 'index.md', POSTS_DIR / slug),
        (POSTS_DIR / f'{slug}.md', None),
    ):
        if md_path.exists() and posts_root in md_path.resolve().parents:
            return md_path, asset_dir
    # Also check YYYY-MM-DD-<slug> prefixed entries
    if POSTS_DIR.exists():
        for item in POSTS_DIR.iterdir():
            m = re.match(r'^\d{4}-\d{2}-\d{2}-(.+)$', item.stem if item.is_file() else item.name)
            if m and m.group(1) == slug:
                if item.is_dir() and (item / 'index.md').exists():
                    return item / 'index.md', item
                if item.is_file() and item.suffix == '.md':
                    return item, None
    return None, None


def serialize_post(meta, body):
    def fmt(v):
        v = str(v or '').strip()
        if any(ch in v for ch in (':', '#', '\n')) or v.startswith(("'", '"')):
            return '"' + v.replace('\\', '\\\\').replace('"', '\\"') + '"'
        return v

    lines = [
        '---',
        f"title: {fmt(meta.get('title', ''))}",
        f"date: {fmt(meta.get('date') or datetime.date.today().isoformat())}",
        f"preamble: {fmt(meta.get('preamble', ''))}",
        f"tag: {fmt(meta.get('tag', ''))}",
        f"draft: {'true' if meta.get('draft') else 'false'}",
        '---',
        '',
    ]
    return '\n'.join(lines) + body.lstrip('\n')


def list_editor_assets(asset_dir):
    exts = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg', '.avif'}
    local = []
    if asset_dir and asset_dir.exists():
        for f in sorted(asset_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in exts and not f.name.startswith('.'):
                local.append(f.name)
    shared = []
    assets_root = Path('assets')
    if assets_root.exists():
        for f in sorted(assets_root.iterdir()):
            if f.is_file() and f.suffix.lower() in exts and not f.name.startswith('.'):
                shared.append(f'/assets/{f.name}')
    return local, shared


def cmd_serve(port=4175, open_editor=False):
    state = {'mtime': latest_source_mtime()}
    build(include_drafts=True)
    editor_file = Path(__file__).with_name('editor.html')

    class Handler(http.server.SimpleHTTPRequestHandler):
        def send_json(self, obj, status=200):
            raw = json.dumps(obj).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def read_body(self, limit=25 * 1024 * 1024):
            n = int(self.headers.get('Content-Length', '0'))
            if n > limit:
                raise ValueError('Payload too large')
            return self.rfile.read(n) if n > 0 else b''

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ('/_edit', '/_edit/'):
                if not editor_file.exists():
                    self.send_error(404, 'editor.html not found')
                    return
                raw = editor_file.read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == '/_api/posts':
                posts = load_posts(include_drafts=True)
                self.send_json([
                    {
                        'slug': p['slug'],
                        'title': p['title'],
                        'date': p['date'],
                        'tag': p['tag'],
                        'draft': p['draft'],
                        'minutes': p['minutes'],
                        'url': p['url'],
                    }
                    for p in posts
                ])
                return

            if path == '/_api/post':
                slug = (qs.get('slug') or [''])[0]
                md_path, asset_dir = find_post_source(slug)
                if not md_path:
                    self.send_json({'error': 'Post not found'}, 404)
                    return
                raw = md_path.read_text(encoding='utf-8')
                meta, body = parse_frontmatter(raw)
                local_assets, shared_assets = list_editor_assets(asset_dir)
                self.send_json({
                    'slug': slug,
                    'path': str(md_path),
                    'meta': {
                        'title': meta.get('title', ''),
                        'date': meta.get('date') or datetime.date.fromtimestamp(md_path.stat().st_mtime).isoformat(),
                        'preamble': meta.get('preamble') or meta.get('summary') or '',
                        'tag': meta.get('tag', ''),
                        'draft': meta.get('draft', 'false').lower() in ('true', 'yes', '1'),
                    },
                    'body': body.lstrip('\n'),
                    'assets': local_assets,
                    'sharedAssets': shared_assets,
                })
                return

            cur = latest_source_mtime()
            if cur > state['mtime']:
                state['mtime'] = cur
                try:
                    build(include_drafts=True, quiet=True)
                    print('Rebuilt blog/')
                except SystemExit as exc:
                    print(f'Build error: {exc}', file=sys.stderr)
            super().do_GET()

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            try:
                if path == '/_api/preview':
                    data = json.loads(self.read_body().decode('utf-8'))
                    slug = data.get('slug', '')
                    meta = data.get('meta') or {}
                    body = data.get('body', '')
                    _, asset_dir = find_post_source(slug) if slug else (None, None)
                    rendered = render_markdown(body, asset_dir=asset_dir)
                    if slug:
                        # Rewrite relative image src, data-gif-once, and data-zoom paths to /blog/<slug>/... for live preview
                        def _rewrite_img_attrs(m):
                            return re.sub(
                                r'(\b(?:src|data-gif-once|data-zoom)=")(?!https?://|/|data:)([^"]+)(")',
                                rf'\1/blog/{slug}/\2\3',
                                m.group(0),
                            )
                        rendered = re.sub(r'<img\b[^>]*>', _rewrite_img_attrs, rendered)
                    words = len(re.findall(r'\b\w+\b', re.sub(r'```.*?```', '', body, flags=re.S)))
                    minutes = max(1, math.ceil(words / 220))
                    preamble_html = render_inline(meta.get('preamble', '')) if meta.get('preamble') else ''
                    self.send_json({
                        'title': meta.get('title', ''),
                        'date': meta.get('date', ''),
                        'tag': meta.get('tag', ''),
                        'draft': bool(meta.get('draft')),
                        'minutes': minutes,
                        'preambleHtml': preamble_html,
                        'bodyHtml': rendered,
                    })
                    return

                if path == '/_api/save':
                    data = json.loads(self.read_body().decode('utf-8'))
                    slug = data.get('slug', '')
                    md_path, _ = find_post_source(slug)
                    if not md_path:
                        if not re.match(r'^[a-z0-9][a-z0-9-]*$', slug):
                            self.send_json({'error': 'Invalid slug'}, 400)
                            return
                        md_path = POSTS_DIR / slug / 'index.md'
                        md_path.parent.mkdir(parents=True, exist_ok=True)
                    content = serialize_post(data.get('meta') or {}, data.get('body', ''))
                    md_path.write_text(content, encoding='utf-8')
                    build(include_drafts=True, quiet=True)
                    state['mtime'] = latest_source_mtime()
                    self.send_json({'ok': True, 'slug': slug, 'path': str(md_path), 'url': f'/blog/{slug}/'})
                    return

                if path == '/_api/new':
                    data = json.loads(self.read_body().decode('utf-8'))
                    title = (data.get('title') or 'Untitled post').strip()
                    slug = slugify(data.get('slug') or title)
                    md_path = POSTS_DIR / slug / 'index.md'
                    if md_path.exists():
                        self.send_json({'error': f'Post "{slug}" already exists'}, 409)
                        return
                    md_path.parent.mkdir(parents=True, exist_ok=True)
                    content = serialize_post({
                        'title': title,
                        'date': datetime.date.today().isoformat(),
                        'preamble': '',
                        'tag': (data.get('tag') or '').strip(),
                        'draft': True,
                    }, '')
                    md_path.write_text(content, encoding='utf-8')
                    build(include_drafts=True, quiet=True)
                    state['mtime'] = latest_source_mtime()
                    self.send_json({'ok': True, 'slug': slug, 'path': str(md_path)})
                    return

                if path == '/_api/upload':
                    slug = (qs.get('slug') or [''])[0]
                    raw_name = (qs.get('name') or ['image.png'])[0]
                    md_path, asset_dir = find_post_source(slug)
                    if not md_path:
                        self.send_json({'error': 'Save or select a post first'}, 400)
                        return
                    if asset_dir is None:
                        # Promote posts/<slug>.md to posts/<slug>/index.md so assets live next to it
                        asset_dir = POSTS_DIR / slug
                        asset_dir.mkdir(parents=True, exist_ok=True)
                        new_md = asset_dir / 'index.md'
                        shutil.move(str(md_path), str(new_md))
                    stem = slugify(Path(raw_name).stem)
                    ext = Path(raw_name).suffix.lower()
                    if ext not in ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg', '.avif'):
                        ext = '.png'
                    fname = f'{stem}{ext}'
                    i = 2
                    while (asset_dir / fname).exists():
                        fname = f'{stem}-{i}{ext}'
                        i += 1
                    payload = self.read_body()
                    if ext in ('.jpg', '.jpeg'):
                        payload = strip_jpeg_metadata(payload)
                    (asset_dir / fname).write_bytes(payload)
                    build(include_drafts=True, quiet=True)
                    state['mtime'] = latest_source_mtime()
                    self.send_json({'ok': True, 'filename': fname, 'url': f'/blog/{slug}/{fname}'})
                    return

                self.send_json({'error': 'Not found'}, 404)
            except Exception as exc:
                self.send_json({'error': str(exc)}, 500)

        def end_headers(self):
            p = urllib.parse.urlsplit(self.path).path.lower()
            if p.endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.avif', '.mp4', '.webm')):
                self.send_header('Cache-Control', 'private, max-age=3600')
            else:
                self.send_header('Cache-Control', 'no-store')
            super().end_headers()

        def log_message(self, fmt, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print(f'Site preview:  http://127.0.0.1:{port}/')
    print(f'Blog studio:   http://127.0.0.1:{port}/_edit')
    print('(drafts included, auto-rebuild on save; Ctrl+C to stop)')
    if open_editor:
        webbrowser.open(f'http://127.0.0.1:{port}/_edit')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopping preview server and restoring published build...')
    finally:
        server.server_close()
        build(include_drafts=False)


def main():
    # Keep `python3 blog.py` and `python3 blog.py --drafts` working cleanly for CI and muscle memory.
    argv = sys.argv[1:]
    if not argv or (argv[0].startswith('-') and argv[0] not in ('-h', '--help')):
        argv = ['build', *argv]

    parser = argparse.ArgumentParser(description='Blog CLI for jfritz.dev')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_build = sub.add_parser('build', help='build blog pages into blog/ and update index.html')
    p_build.add_argument('--drafts', action='store_true', help='include draft posts')

    p_new = sub.add_parser('new', help='scaffold a new draft post in posts/<slug>/index.md')
    p_new.add_argument('title', help='post title')
    p_new.add_argument('--tag', default='', help='optional topic tag (e.g. Engineering)')
    p_new.add_argument('--slug', default='', help='optional custom URL slug')
    p_new.add_argument('--edit', action='store_true', help='open in $EDITOR after creating')

    p_pub = sub.add_parser('publish', help='set draft: false on a post and rebuild')
    p_pub.add_argument('slug', help='post slug or path to markdown file')
    p_pub.add_argument('--today', action='store_true', help='set date to today')

    p_serve = sub.add_parser('serve', help='local preview server + /_edit studio with auto-rebuild')
    p_serve.add_argument('--port', type=int, default=4175, help='port (default: 4175)')

    p_edit = sub.add_parser('edit', help='start local preview server and open /_edit studio in browser')
    p_edit.add_argument('--port', type=int, default=4175, help='port (default: 4175)')
    p_edit.add_argument('--no-open', action='store_true', help='do not launch browser automatically')

    args = parser.parse_args(argv)
    if args.cmd == 'build':
        build(include_drafts=args.drafts)
    elif args.cmd == 'new':
        cmd_new(args.title, tag=args.tag, custom_slug=args.slug, open_editor=args.edit)
    elif args.cmd == 'publish':
        cmd_publish(args.slug, update_date=args.today)
    elif args.cmd == 'serve':
        cmd_serve(port=args.port)
    elif args.cmd == 'edit':
        cmd_serve(port=args.port, open_editor=not args.no_open)


if __name__ == '__main__':
    main()
