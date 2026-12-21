# RackAlert design system

**Choice:** [shadcn/ui](https://ui.shadcn.com/docs) components (Radix primitives, `cva`, `cn`)
styled with **IBM Carbon** tokens and **ISA-101** high-performance-HMI restraint.

- shadcn/ui gives accessible, unstyled-by-default behaviour (focus management, keyboard, ARIA)
  and the standard CSS-variable contract (`--background`, `--card`, `--border`, `--ring` …).
- Carbon supplies the *values*: its Gray 10 (light) and Gray 100 (dark) themes, 2 px corners,
  1 px borders, line tabs, compact type scale and IBM Plex. Carbon is designed for dense
  enterprise data, which is what an alarm console is.
- ISA-101 supplies the *rule*: equipment is grey when normal; **colour is reserved for abnormal
  states**, so an alarm is the most salient thing on screen.

Explicitly not used: gradients, glassmorphism/blur, glows, drop-shadow stacks, pill-shaped
everything, purple/indigo accents, decorative illustrations, hero sections.

## Tokens

Defined once in `frontend/src/app/globals.css` and exposed to Tailwind via `@theme inline`.

### Surfaces and text

| Token | Light (Carbon Gray 10) | Dark (Carbon Gray 100) | Use |
|---|---|---|---|
| `--background` | `#f4f4f4` | `#161616` | page |
| `--card` | `#ffffff` | `#262626` | panels, tables |
| `--foreground` | `#161616` | `#f4f4f4` | primary text |
| `--muted-foreground` | `#525252` (7.8:1 on white) | `#c6c6c6` (9.6:1 on `#262626`) | secondary text |
| `--border` | `#c6c6c6` | `#525252` | 1 px dividers |
| `--input` | `#8d8d8d` | `#8d8d8d` | form-control borders (≥ 3:1, WCAG 1.4.11) |
| `--ring` | `#0f62fe` | `#ffffff` | focus ring only, never data |
| shell header | `#161616` in both themes | | Carbon UI-shell header |

### Status colour (the only hues in the product)

| Token | Value | Ink on fill | Meaning | Redundant cue |
|---|---|---|---|---|
| `--p1` | `#da1e28` (Red 60) | white | P1 Critical | ◆ diamond, "P1 Critical" |
| `--p2` | `#ff832b` (Orange 40) | `#161616` | P2 High | ▲ triangle, "P2 High" |
| `--p3` | `#f1c21b` (Yellow 30) | `#161616` | P3 Medium | ■ square, "P3 Medium" |
| `--p4` | `#4a6fa5` light / `#78a9ff` dark | white / `#161616` | P4 Low (slate-blue) | ● circle, "P4 Low" |
| `--ok` | `#24a148` / `#42be65` | | Normal / healthy | check icon + text |
| `--stale` | `#8d8d8d` | | bad quality / comm loss | dashed box + "?" |

Every ink/fill pair above meets WCAG AA 4.5:1 for the 11–12 px badge text.

**Palette validation.** The four priority fills were run through the dataviz palette validator
(`validate_palette.js`). Results, light surface `#ffffff`:

- CVD separation **PASS** (worst adjacent pair Yellow/Orange ΔE 9.3 deutan).
- Normal-vision separation **PASS** (ΔE 15.0). An earlier orange `#eb6200` failed at 11.7 against
  red and was replaced with Orange 40.
- Lightness band / chroma floor flag Yellow 30 (too light) and slate-blue (low chroma). Both are
  intentional: yellow is the industry convention for Medium, and slate-blue was specified to sit
  quietly below the other three. Because these are *status* colours and not chart series, the
  required relief is in place everywhere: each indicator carries the P-number and label text and
  a unique shape, and yellow fills get a darker 1 px border on light surfaces.
- Contrast vs. surface WARN for yellow/orange on white (< 3:1): satisfied by the text label inside
  every badge and by the row-level left border being paired with the badge.

### Typography

IBM Plex Sans (UI) and IBM Plex Mono (tags, values, times), self-hosted via `@fontsource` (no
runtime font CDN). Base 14 px / 18 px line height / 0.16 px tracking (Carbon `body-compact-01`).
Page titles 20 px regular (Carbon `heading-03` weight 400), section titles 14 px semibold,
labels 12 px. **All numbers use `tabular-nums`** (`.tabular`, and the `Table` component sets it),
so values, timestamps and ages never jitter as they update.

### Spacing, shape, elevation

- 4 px base grid (Tailwind spacing = Carbon's 2/4/8/12/16/24/32 scale).
- Radius 2 px (`--radius: 0.125rem`) on controls and cards. The only round elements are the
  status dot, avatar and switch thumb.
- No shadows. Separation is by 1 px borders and the surface step (`--background` → `--card`).
- Touch targets: primary phone actions use `size="lg"` (44 px). Bottom navigation items are 56 px.
  Alarm rows on phones are ≥ 64 px.

### Motion

- Unacknowledged alarms blink at **1 Hz** with a step function (ISA-101 convention; well below the
  WCAG 2.3.1 three-flashes-per-second limit). The banner flashes three times on a new annunciation.
- `prefers-reduced-motion: reduce` disables both.
- Theme switching uses `next-themes` with `disableTransitionOnChange`, so there is no
  colour-transition flash. The theme class is applied before paint (no FOUC).

## Component inventory

Hand-written following the shadcn/ui source structure (the shadcn CLI registry was unreachable
from the build sandbox; the components are the same Radix + `cva` + `cn` pattern):

| Component | Primitive | Notes |
|---|---|---|
| `Button` | Radix Slot | variants: default, destructive, outline, secondary, ghost, link; sizes sm/default/lg/icon |
| `Badge` | — | default / outline / muted / ok |
| `Card` (+Header/Title/Description/Content) | — | flat, 1 px border, `min-w-0` so long content can't widen phone layouts |
| `Input`, `Textarea`, `Label` | Radix Label | 1 px `--input` border, 2 px focus outline |
| `Dialog` | Radix Dialog | **viewport-centred on every size**; used for step-up 2FA |
| `Sheet` | Radix Dialog | bottom drawer on phones, right panel ≥ md; used for alarm detail |
| `Select` | Radix Select | popper, trigger-width |
| `Tabs` | Radix Tabs | Carbon line tabs (2 px indicator, no pills) |
| `DropdownMenu` | Radix DropdownMenu | account menu |
| `ToggleGroup` | Radix ToggleGroup | segmented control for priority filters |
| `Switch` | Radix Switch | "Unacked only" |
| `Separator` | Radix Separator | |
| `Table` | — | Carbon data-table look: grey header row, 40 px rows, tabular numbers |
| `Skeleton` | — | |
| Toasts | `sonner` | restyled to flat cards |

Domain components: `PriorityBadge`, `PriorityShape`, `StateBadge`, `AlarmBanner`,
`AlarmDetailSheet`, `Sparkline`, `StepUpProvider`, `AppShell`.

### Alarm state presentation

| State | Badge | Row |
|---|---|---|
| Active Unacked | solid border, bold | bold description, priority badge blinks |
| Active Acked | thin border | regular weight, steady |
| Cleared Unacked | dashed border | bold, steady |
| Shelved | grey fill | muted text, dashed tile border on HMI |

### Sparkline (the one chart)

Single series, so no legend. 2 px line in a neutral ink (`--chart-line`), never a priority colour.
Setpoint as a dashed reference line with a direct "SP" label, recessive baseline, crosshair +
tooltip on hover/touch, and an `aria-label` that states the latest value. Discrete points render
as a step line.

## Accessibility checklist

- Keyboard: every control is a native button/link or Radix primitive. Alarm table rows are
  focusable and open on Enter/Space. Dialog and sheet trap focus and restore it on close.
- Focus: 2 px outline in `--ring` (blue in light, white in dark) with offset, visible on every
  surface including the dark header.
- Announcements: a new annunciated alarm is announced via `role="alert"`; the queue count is
  `aria-live="polite"`; form errors use `role="alert"`.
- Colour is never the only cue (see redundant cues above).
- Contrast: body and secondary text ≥ 7:1, badges ≥ 4.5:1, control borders ≥ 3:1.
- At 390 px nothing scrolls horizontally except wide tables inside their own container.

## Visual audit

`e2e/visual-audit.mjs` signs in, enrols 2FA, injects a realistic fault set (leak, CRAC fan
failure, UPS on battery, AHU filter, Modbus gateway comm loss), sets a roster, and screenshots
every screen at **1280×800** and **390×844**, light and dark, into `docs/screenshots/` (20 images).

Final audit findings and fixes:

| Finding | Fix |
|---|---|
| Phone: Security cards overflowed the viewport because of long user-agent strings | `min-w-0` on cards and header content; sessions show "Chrome on Linux" with the full UA in a tooltip |
| HMI: rack-row tiles wrapped values onto two lines at 4 columns | rack rows use compact tiles with a single large value; values `whitespace-nowrap` |
| HMI: hatched background behind bad-quality values hurt legibility | dashed outline + "?" prefix + screen-reader text "(bad quality)" |
| Delivery log rows cramped on phones | flexible middle column with truncation; status column no-wrap |
| Screenshots caught badges mid-blink | audit captures with animations disabled |

Screens reviewed: alarm queue, alarm detail sheet, HMI overview, on-call, security. Both themes
pass the checks above at both sizes.
