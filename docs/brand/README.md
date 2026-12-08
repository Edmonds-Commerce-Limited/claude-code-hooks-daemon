# Brand

The Claude Code Hooks Daemon mark, its colours, and how to use them.

<p align="center"><img src="../../assets/brand/logo-256.png" width="160" alt="Claude Code Hooks Daemon logo"></p>

## The mark

- **The shield**: the daemon is a guard. It sits between the agent and the
  machine and checks every tool call before it runs.
- **The `>_` prompt**: it lives in the terminal. It hooks into a command-line
  agent, and it is configured and run from the command line.

## Palette

Sampled from the master file (`python scripts/brand/make_icons.py --palette`
prints it again).

| Role         | Hex       | RGB           |
| ------------ | --------- | ------------- |
| Shield red   | `#ED1A24` | 237, 26, 36   |
| Prompt white | `#FAFAF6` | 250, 250, 246 |

The master's background is fully transparent. Any grey you see behind the
shield is your image viewer's transparency backdrop, not part of the logo.
Neutral page colours are left to the page: the mark works on white, light grey
and dark backgrounds.

## Usage rules

- **Minimum size**: 32 px for the full mark. At 16 px the `>_` is barely
  legible, so the 16 px file is for browser tabs only.
- **Clear space**: keep at least a quarter of the logo's width empty on every
  side. Don't crowd it with text or other marks.
- **Don't alter it**: no recolouring, stretching, rotating, outlining, drop
  shadows or cropping. Scale it in proportion only.
- **Documentation**: use `logo-256.png`, displayed at 160 px or smaller.
- **Web**: use `favicon-32.png` and `favicon-16.png` for favicons.

## Assets

All files are in [`assets/brand/`](../../assets/brand/).

| File             | Size        | Use                                                   |
| ---------------- | ----------- | ----------------------------------------------------- |
| `logo.png`       | 1024 × 1024 | Lossless master. Generate every other size from this. |
| `logo-512.png`   | 512 × 512   | Large displays, social previews                       |
| `logo-256.png`   | 256 × 256   | Documentation and the README                          |
| `logo-128.png`   | 128 × 128   | Small in-page use                                     |
| `favicon-32.png` | 32 × 32     | Favicon                                               |
| `favicon-16.png` | 16 × 16     | Favicon (browser tabs)                                |

To rebuild the sizes after the master changes, run this from a Python that has
Pillow installed:

```bash
python scripts/brand/make_icons.py
```

The script resizes with LANCZOS resampling.

## Follow-ups

- **Small-size variant**: the mark is detailed for a 16 px canvas. A simplified
  version made for favicons (a thicker `>_` and no shield highlight) would
  render more crisply than one scaled down from the master.
- **Website**: a human-facing project site on GitHub Pages (github.io) is
  planned and will use these assets.
