"""Punches the career card in index.html: an IBM 80-column card drawn as inline SVG.

Columns 6-80 are the last 25 years, three columns (four months) each. Rows are roles and projects from the
page, newest at the top, and the bottom row is public GitHub contributions, read from the contribution
calendar on github.com. Columns 1-5 carry the printed row names, the way custom forms used them.

    python3 punchcard.py          # rewrites the card between the punchcard markers in index.html

The deploy workflow runs it on every build, so the GitHub row and the open-ended rows stay current. If
GitHub cannot be read it exits non-zero and leaves the page alone.
"""

import datetime
import re
import urllib.request

USER = 'derfritz'
SINCE = 2017  # the GitHub account was opened in 2017; nothing to read before that
PAGE = 'index.html'

# Mirrors the Work and Roles rows on the page: (row name, first month, last month or None for now).
ROWS = [
    ('Independent', '2010-01', None),
    ('Employed', '2002-01', '2010-12'),
    ('float', '2015-01', '2020-12'),
    ('MATS', '2019-01', None),
    ('Danube', '2016-01', '2020-12'),
    ('NORMAN', '2013-01', '2015-12'),
    ('Sabbatical', '2012-01', '2012-12'),
    ('ING-DiBa', '2011-01', '2013-12'),
    ('Legacy', '2002-01', '2011-12'),
    ('Hannah', '2018-03', None),
    ('Lilia', '2024-01', None),
]
PUNCH_ROWS = ['12', '11', '0', '1', '2', '3', '4', '5', '6', '7', '8', '9']  # top to bottom, as on the card

# IBM 5081 geometry in hundredths of an inch: 7 3/8 x 3 1/4 card, 0.087 column pitch, 0.25 row pitch.
W, H = 737.5, 325
col_x = lambda c: 25.1 + (c - 1) * 8.7
row_y = lambda r: 25 + r * 25
MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'


def periods(today):
    """75 four-month periods ending with the one today falls in, as (year, third) pairs."""
    end = today.year * 3 + (today.month - 1) // 4
    return [divmod(i, 3) for i in range(end - 74, end + 1)]


def third(month):  # 'YYYY-MM' -> (year, third)
    y, m = map(int, month.split('-'))
    return y, (m - 1) // 4


def github_days(today):
    """Every date with at least one public contribution."""
    days = set()
    for year in range(SINCE, today.year + 1):
        url = f'https://github.com/users/{USER}/contributions?from={year}-01-01&to={year}-12-31'
        req = urllib.request.Request(url, headers={'User-Agent': 'jfritz.dev punchcard'})
        html = urllib.request.urlopen(req, timeout=20).read().decode()
        cells = re.findall(r'data-date="(\d{4}-\d\d-\d\d)"[^>]*?data-level="(\d)"', html)
        if not cells:
            raise SystemExit(f'no contribution calendar in {url}')
        days.update(d for d, level in cells if level != '0')
    return days


def card(today, days):
    span = periods(today)
    now = (today.year, (today.month - 1) // 4)
    punched = [{p for p in span if third(a) <= p <= (third(b) if b else now)} for _, a, b in ROWS]
    punched.append({third(d[:7]) for d in days})
    names = [name for name, _, _ in ROWS] + ['GitHub']

    def hole(c, r):
        x, y = col_x(c) - 2.75, row_y(r) - 6.25
        return f'M{x:.2f} {y:.2f}h5.5v12.5h-5.5z'

    work, git = [], []
    digits = []
    for r, holes in enumerate(punched):
        cols = [6 + i for i, p in enumerate(span) if p in holes]
        (git if r == len(ROWS) else work).extend(hole(c, r) for c in cols)
        label = PUNCH_ROWS[r]
        if len(label) == 1:  # rows 0-9 have their digit printed in every unpunched column; 12 and 11 are blank
            free = [c for c in range(6, 81) if c not in cols]
            xs = ' '.join(f'{col_x(c):.1f}' for c in free)
            digits.append(f'<text x="{xs}" y="{row_y(r) + 2.5}">{label * len(free)}</text>')

    # the interpreter line along the top edge: the two-digit year over the first two columns of each year
    years, xs = '', []
    for i, (y, t) in enumerate(span):
        if t == 0 or (i == 0 and t == 1):  # a year that starts in its last third gets no room for a label
            for k, ch in enumerate(f'{y % 100:02d}'):
                if i + k < 75:
                    years += ch
                    xs.append(f'{col_x(6 + i + k):.1f}')

    def numbers(y):  # column numbers 1-80, printed tiny below rows 0 and 9
        chars, at = '', []
        for c in range(1, 81):
            n = str(c)
            for k, ch in enumerate(n):
                chars += ch
                at.append(f'{col_x(c) + (k - (len(n) - 1) / 2) * 2.1:.1f}')
        return f'<text class="pc-num" x="{" ".join(at)}" y="{y}">{chars}</text>'

    rows = ''.join(f'<text class="pc-name" x="21" y="{row_y(r) + 2.3}">{n.upper()}</text>' for r, n in enumerate(names))
    first, last = span[0][0], span[-1][0]
    # Colours are also set as attributes, so the card still draws as a card when the stylesheet is missing
    # or stale (a cached style.css next to a fresh index.html); the stylesheet overrides them.
    line = 'fill="none" stroke="currentColor" vector-effect="non-scaling-stroke"'
    return (
        f'<svg class="pc" viewBox="0 0 {W} {H}" fill="currentColor" role="img" aria-label="Punch card: roles and projects from {first} to {last}, '
        f'one column per four months, with public GitHub contributions on the bottom row">\n'
        f'<path class="pc-card" {line} d="M30 .5H731a6 6 0 0 1 6 6V318.5a6 6 0 0 1-6 6H6.5a6 6 0 0 1-6-6V44Z"/>\n'
        f'<path class="pc-rule" {line} d="M64.25 14V318"/>\n'
        f'<g font-family="{MONO}" text-anchor="middle" font-size="7">\n'
        f'<text class="pc-year" x="{" ".join(xs)}" y="11">{years}</text>\n'
        + '\n'.join(digits) + '\n'
        f'<g font-size="3.4">{numbers(87.5)}{numbers(313)}</g>\n'
        f'</g>\n'
        f'<g font-family="{MONO}" font-size="6.2">{rows}</g>\n'
        f'<path class="pc-hole" d="{"".join(work)}"/>\n'
        f'<path class="pc-git" fill="#e8400c" d="{"".join(git)}"/>\n'
        f'</svg>'
    )


def main():
    today = datetime.date.today()
    svg = card(today, github_days(today))
    page = open(PAGE, encoding='utf-8').read()
    start, end = '<!-- punchcard -->', '<!-- /punchcard -->'
    a, b = page.index(start) + len(start), page.index(end)
    open(PAGE, 'w', encoding='utf-8').write(page[:a] + '\n' + svg + '\n' + page[b:])


if __name__ == '__main__':
    main()
