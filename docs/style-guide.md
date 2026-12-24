# Llarrator — UI/UX & Brand Style Guide

Follows Llibro's guide. Anything not covered here works the way it does there. A live version, drawn with the app's real styles, is at `/style-guide` while Llarrator is running.

## 1. Brand
- **App Name:** `Llarrator` in all text. The wordmark is the one exception: Bebas Neue only has capitals, so it reads `LLARRATOR`, with `LL` in the accent color. A play on *llama* + *narrator*.
- **Family:** sibling of **Llibro** (finds audiobooks), **LlamaAmp** (plays them) and **DJ Llama** (finds music). Llarrator turns ebooks into audio.
- **Visual Direction:** flat vector, dark first. 1px borders and small surface shifts, no drop shadows, no gradients.
- **Voice:** plain and friendly, with a light llama joke at most once per screen ("Clearing its throat..."). Never joke in an error message.

## 2. Color

| Token | Dark | Light | Use |
|---|---|---|---|
| `--bg-canvas` | `#16191E` | `#F4F7F9` | Page background |
| `--bg-surface` | `#1E2229` | `#FFFFFF` | Cards, sidebar, player |
| `--bg-elevated` | `#262B34` | `#E8EEF2` | Inputs, hover, messages |
| `--border-subtle` | `#2E3440` | `#D3DCE3` | 1px borders and dividers |
| `--accent-primary` | `#38BDF8` | `#0369A1` | Main actions, progress, active items |
| `--accent-hover` | `#0EA5E9` | `#075985` | Hover on main actions |
| `--accent-soft` | 14% accent | 11% accent | Active rows, the sentence being read |
| `--accent-ink` | `#0B1720` | `#FFFFFF` | Text and icons on the accent |
| `--text-primary` | `#F3F4F6` | `#11181F` | Titles and body |
| `--text-secondary` | `#9CA3AF` | `#475569` | Authors, labels |
| `--text-muted` | `#8B93A1` | `#5B6878` | Hints, chart labels |
| `--status-success` | `#10B981` | `#047857` | Finished |
| `--status-warning` | `#FBBF24` | `#92600A` | Needs attention |
| `--status-error` | `#F87171` | `#B91C1C` | Errors, Remove on hover |

- **Why sky blue:** Llibro's guide reserves `#38BDF8` for ebooks, and Llarrator is the ebook app. Green belongs to DJ Llama and LlamaAmp, amber to Llibro.
- **Differences from Llibro:** muted text and error red are lighter in dark mode so small text stays readable.

## 3. Type
Fonts are bundled in `web/fonts`, so nothing loads from the internet.

| Role | Font | Size |
|---|---|---|
| Wordmark | Bebas Neue, `0.05em` | 28px |
| Page title | Bebas Neue, `0.05em`, uppercase | 32px |
| Section title | Bebas Neue, `0.05em`, uppercase | 22px |
| Body | Plus Jakarta Sans 400 | 15px |
| Book title | Plus Jakarta Sans 600, 2 lines at most | 15px |
| Author, labels | Plus Jakarta Sans 400 / 600 | 13px |
| Pill | Plus Jakarta Sans 600, uppercase, `0.04em` | 11px |
| Times | JetBrains Mono, tabular numbers | 12px |
| Book text | Georgia or Noto Serif | 20px, adjustable 14 to 34px |

## 4. Icon and Mascot
- A flat, cream llama with round sky blue reading glasses, reading aloud from an open book. Sound bars on both sides show the voice.
- **No headphones:** the siblings listen, this one talks. An open mouth and sound bars are what set it apart.
- Source: `web/icon.svg`. Run `.venv/bin/python make_icons.py` to remake every size.
- Always on `#16191E`, never recolored, stretched or outlined. Smallest size 24px.
- Small icons are 24×24 outlines with a 2px round stroke, drawn in the text color.

## 5. Components
- **Covers:** strict `2:3`, 8px corners, 1px border. A missing cover shows the llama and the title. Books in progress get a 3px progress bar along the bottom.
- **Book card:** surface color with a border that turns accent on hover. One pill at most: New or Finished.
- **Player bar:** 72px (64px on phones), a 3px progress line on top, and an accent circle for Play.
- **Player buttons:** skip back and ahead sit beside Play at every size. Below 1180px, chapter and sentence buttons move into Playback Options.
- **Current sentence:** `--accent-soft` highlight, kept in the middle of the screen unless the reader is scrolling.
- **Buttons:** one `.btn-primary` per area, outlined `.btn` for the rest, quiet `.btn-text` for Cancel and Remove.
- **Active items:** soft accent fill, plus a 3px bar on the left in lists and the sidebar.
- **Radius:** 8px controls and covers, 10 to 12px cards, 14px dialogs.

## 6. Conventions
- **Casing:** Title Case for headings, buttons, tabs and labels. Full sentences use sentence case and end with a period.
- **Touch:** controls are at least 40px. On phones the sidebar becomes a bottom bar.
- **Keyboard:** Space plays and pauses, Left and Right move a sentence, J and L skip 15 seconds back and 30 ahead, `[` and `]` move a chapter, B adds a bookmark. Focus always shows a 2px accent outline.
- **Themes:** Dark by default, then Light and System. Every text color keeps at least 4.5:1 contrast on its background.
- **Motion:** 150ms color changes only, and none when the system asks for reduced motion.
