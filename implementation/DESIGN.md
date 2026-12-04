# SIFT Shop design guide

Applies to the demo web app (`nlip_baseline/web/`). The layout follows ChatGPT's web app (demo-app-ux-plan.md, D29); the decisions behind it live in that plan. This file holds the rules for building new UI so it stays consistent.

## Icons

Every icon in the app is drawn in one style. the author asked for this on 2026-11-20 after a text glyph (✎), a color emoji (🛒) and a plain-text arrow (↑) sat side by side and looked mismatched.

### Rules

| Rule | Requirement |
| --- | --- |
| Kind | Line icons as inline SVG. No emoji, icon fonts, Unicode symbols (✎ ✓ ✕ ↑ ↻ › ■ ▶) or images used as icons. |
| Grid | `viewBox="0 0 24 24"`; keep the drawing inside about 3–21 so icons have equal visual padding. |
| Stroke | `stroke-width: 2`, `stroke-linecap: round`, `stroke-linejoin: round`, `fill: none`. Rounded corners use radius 2. |
| Solid shapes | Only where a shape must read as solid (the Stop square, the running dot): add `class="fill"` to that element (`fill: currentColor; stroke: none`). |
| Color | `stroke: currentColor`, so an icon takes its text color. Secondary icons get `color: var(--muted)`; status icons get `var(--ok)` or `var(--bad)`. One color per icon, never multicolor. |
| Size | 18 px (`.icon`) in text rows and buttons with labels; 16 px (`.icon.small`) inside step rows; 20 px inside the 36 px round Send/Stop button. |
| Meaning | An icon never carries meaning alone. Status icons sit next to a word (D22: `✓ Done` is drawn as a check icon plus the word "Done"); icon-only buttons carry an `aria-label`. |
| Accessibility | The `<svg>` gets `aria-hidden="true"`; the control or the adjacent text carries the name. |
| Source | Drawn in this repository from simple geometry. No CDN or icon library (D27). If a library is ever adopted, use one line set for every icon and record the choice here. |

### Where icons are defined

- Page markup (New chat, Send, Stop): inline in `SHELL` in `nlip_baseline/web/app.py`.
- Icons built by the page script: the `ICONS` map in `nlip_baseline/web/static/app.js`, created with `icon(name)` (fixed markup only, never page or model data).
- Shared styles: `.icon` in `nlip_baseline/web/static/app.css`.

### Current set

| Name | Drawing | Used for |
| --- | --- | --- |
| new chat | square with a pen | sidebar "New chat" |
| send | arrow up | composer Send |
| stop | solid rounded square | composer Stop (Cancel, D6) |
| cart | shopping cart | suggested requests |
| check | check mark | done step, done outcome |
| cross | x | failed or blocked step, stopped outcome |
| running | solid dot | step in progress |
| retry | circular arrow | Run again |
| chevron | right-pointing angle, rotates 90° when open | "What happened" and "Details" disclosures |

### Adding an icon

1. Draw it on the 24-unit grid with the stroke rules above (or reuse a shape from the set).
2. Add it to `ICONS` (or `SHELL` for static markup) and give its element `class="icon"`.
3. Check it at its real size next to an existing icon: same stroke weight, same visual size, same color.
4. Add it to the table above.

## Colors, type and spacing

CSS variables at the top of `nlip_baseline/web/static/app.css` (T1c), with contrast ratios noted there; approved by the author on 2026-11-20. Change a color or size there, not in individual rules.
