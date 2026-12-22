---
title: Notes on keeping a site simple
date: 2026-12-22
preamble: A sample post showing how preambles, exact image placement, quotes, links, code, sharing, and click-to-load comments render on jfritz.dev.
tag: Engineering
draft: true
---

Most personal blogs start with a simple Markdown file and end up with a 400 MB `node_modules` folder. This one compiles with a single Python file using only the standard library, running right alongside [punchcard.py](https://github.com/derfritz/jfritz.dev/blob/main/punchcard.py) in GitHub Actions.

![How posts build into static HTML and RSS](diagram.svg#wide "Fig. 01 — Wide image placement using #wide. Co-located assets live right next to index.md.")

## Exact image placement

You can drop images right where you want them in the prose. Append `#left`, `#right`, `#wide`, `#full`, or `#w=240` to the filename to control placement and size without writing raw HTML.

![Jürgen Fritz portrait](/assets/juergen-fritz.jpg#right,w=200 "Floated right at 200px (#right,w=200), collapsing cleanly on narrow screens.")

Text flows naturally beside floated images on desktop while collapsing cleanly into a single column on phones. Because relative paths inside `posts/<slug>/` are copied directly into `blog/<slug>/`, images work both in your local Markdown editor and on the live site.

> Simplicity is a prerequisite for reliability.
> — Edsger W. Dijkstra

## Links, cards, code, and tables

External links like [GitHub](https://github.com/derfritz) open in a new tab automatically; internal links like [the homepage](/) stay in the same tab. Use `[card](url)` on its own line to opt in to a static build-time preview card (zero tracking scripts):

[card](https://x.com/mitsuhiko/status/2126295596277596307?s=20 "ouch, stings a little")

```typescript
// Build-time syntax highlighting: zero JS shipped to the reader
interface Order {
  readonly id: string;
  price: number;
  side: 'BUY' | 'SELL';
}

export function notional(order: Order, qty = 100): number {
  return order.price * qty;
}
```

| Modifier | Result |
| --- | --- |
| `img.png` | Standard prose width |
| `img.png#wide` | Wider editorial breakout |
| `img.png#left` / `#right` | Floated beside text |
| `img.png#right,w=240` | Floated with explicit max width |

Replace or delete `posts/hello-world/` whenever you are ready to publish your first real post.
