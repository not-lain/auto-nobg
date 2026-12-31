# Blood theme

The color tokens of the site (`site/static/style.css`). The app GUI can reuse them.

| Token | Hex | Use |
|---|---|---|
| `--void` | `#0b0507` | Page background |
| `--clot` | `#140a0c` | Raised surfaces: code blocks, table headers, the current nav item |
| `--scab` | `#2a1215` | Hairline borders (decorative only) |
| `--blood` | `#8a0303` | Header, drip, footer rule. A fill, never text on a dark background |
| `--artery` | `#c1121f` | Accent: code block border, link underline, current item marker |
| `--flare` | `#ff3b3b` | Link hover and focus ring |
| `--bone` | `#f2e9e4` | Body text, and text on `--blood` |
| `--ash` | `#9a8c8f` | Muted text: nav items, footer |

`--bone`, `--ash` and `--flare` meet WCAG AA on `--void` and `--clot`. `--bone` meets it on `--blood`.
`--blood` and `--artery` are too dark for body text on `--void`.

Fonts: headings `"Iowan Old Style", Georgia, serif`. Code `ui-monospace, "Cascadia Code", Consolas, Menlo, monospace`.
No web fonts or CDNs.
