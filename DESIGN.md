# HK0-AK3 Design System

Single source of truth for the look of every picture hakoake-backend generates:
Instagram images (1080×1080), YouTube playlist videos (1920×1080), and Shorts and
Stories (1080×1920). Constants, fonts and layout helpers live in
`malcom/commons/design.py`. The two modules that draw slides
(`malcom/commons/instagram_images.py` and `malcom/houses/functions.py`) import from
there. **Never hardcode a color or font in them: add it to `commons/design.py` first.**

## Idea

A freshly printed flyer on the dark wall of a Tokyo live house. Every slide is a
**sheet of torn paper on a dark ground**:

- The opening and closing sheets are **vermilion**, with a crowd in black halftone
- An artist's sheet is **cream**, and the **name is the picture**: it is set as large as
  the sheet allows, line by line, like the headliner on a flyer. Most artists have no
  photo, so the type has to carry the slide
- With a photo, the photo becomes the sheet and the name goes below it
- Dates are large and vermilion. Venue, song and romaji are plain and readable

## Palette

| Constant | RGB | Use |
|----------|-----|-----|
| `PAPER_BLACK` | `(14, 11, 8)` | Ground, and ink on paper. Warm near-black |
| `AGED_CREAM` | `(242, 235, 216)` | Paper, and text on the dark ground |
| `FLYER_RED` | `(232, 68, 42)` | The one accent: whole sheets, numbers and dates |
| `ASH` | `(182, 173, 158)` | Small text on `PAPER_BLACK` |
| `INK_GRAY` | `(92, 84, 74)` | Small text on `AGED_CREAM`, rules between rows |
| `PAPER_CORE` | `(252, 248, 238)` | Raw fibre along a torn edge |

Small text has a contrast of at least 4.5:1, large text 3:1. `FLYER_RED` reaches only
the second on cream, so never use it for small text. Text on a vermilion sheet is
`PAPER_BLACK`.

## Type

| Loader | Face | Use |
|--------|------|-----|
| `display_font` | Shippori Mincho B1 Bold | Names, period titles, closing message, song titles |
| `label_font` | Barlow Condensed Bold | Numbers, dates, labels, romaji. Latin only |
| `label_font_for(text)` | Barlow Condensed or Noto Sans CJK Bold | Venues and other text that may be Japanese |
| `body_font` | Noto Sans CJK JP | Other small Japanese text |

Shippori Mincho and Barlow Condensed are under `malcom/commons/fonts/` with their SIL
Open Font Licenses. Noto Sans CJK is a system package. Never call
`ImageFont.truetype()` directly: a Latin-only font draws Japanese as empty boxes.

## Safe areas

Shorts and Stories put their controls over the picture. On 1080×1920 slides, names,
dates and venues stay between y = 230 and y = 1580. Only paper, the wordmark, the second
line of a long song title, the ends of very long lineups and, on slides with a photo, the
section label may go beyond. The QR card is at the center of the frame.

## Layout helpers

In `commons/design.py`:

- `fit_block` / `draw_block`: set a name as large as an area allows. Breaks at spaces and
  where the Japanese script changes (センチメンタル / 思春期), gives each line its own size
  and prints it with small ink specks. Another `seed` gives another print
- `fit_text` / `draw_text`: text that gets smaller, then wraps, then ends with `…`
- `paste_sheet`: paper or a picture with torn edges
- `crowd_halftone`: the photo `insta-background.png` as a halftone ink mask
- `paste_qr_card`: a QR code with its label
- `brand_wash_canvas`: the dark ground
- `draw_corner_wordmark`: the only place that draws the wordmark

## Slides

| Function | Slide |
|----------|-------|
| `render_shorts_intro_slide` | Vermilion sheet with the period, lineup below |
| `render_shorts_performer_slide` | Cream sheet with name, number and QR card; date, venue and song below |
| `render_shorts_closing_slide` | Vermilion sheet with message and QR card |
| `render_video_intro_slide` | Vermilion sheet left, lineup right (two columns from 8 artists) |
| `render_video_performer_slide` | Cream sheet left, one or two QR cards right |
| `render_video_closing_slide` | Vermilion sheet above, QR card at the bottom center |
| `generate_playlist_cover` | Vermilion sheet with the period, lineup below |
| `generate_performer_card` | Name or photo above, date and venue bottom left |
| `generate_combined_flyer_qr_slide` | Flyer or performer card, number top left, QR card bottom right |
| `generate_qr_slide` | Cream sheet left, QR card right |

`generate_performer_card` keeps the areas free that `generate_combined_flyer_qr_slide`
covers.

## Motion

`_slide_clip` in `houses/functions.py`:

- A slide is pasted over the one before it, from the top down with a torn edge (0.45 s)
- After that, only the ink specks in the big type change, 2.5 times a second. Each slide is
  drawn in `SLIDE_PRINTINGS` versions for this. QR codes and small text stand still

Motion happens inside the duration of a slide, so it never changes the timing of voices.

## Avoid

- Rounded cards, glass, gradients, emoji
- Small grey text, and any text over a photo
- A second accent color
- Noise over a whole video slide: it stands still between frames and looks like a fault
