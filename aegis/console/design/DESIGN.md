# J.A.R.V.I.S — Aegis Operator Console

> **Category:** Themed & Unique
> **Dark Mode Only:** Yes — no light mode by design
> **Core Identity:** Amber glow on deep space canvas

---

## 1. Visual Theme & Atmosphere

J.A.R.V.I.S is a **dark futuristic AI operations console**. The visual language draws from three sources:

1. **Fighter-jet HUD** — dense data readouts, monospace telemetry, angular precision
2. **Space/Operations center** — deep near-black canvases with luminous accent glows
3. **Premium engineering** — compressed typography, shadow-as-border technique, subtle gradients

The overall impression should be: *a window into an intelligent system — calm, capable, and always watching.*

**Atmosphere keywords:** engineered, nocturnal, precise, glowing, data-dense, calm authority.

---

## 2. Color Palette & Roles

### Surface System (3 levels of depth)

| Token | Value | Role |
|-------|-------|------|
| `--bg` | `#0a0b0d` | Page background — deepest layer |
| `--surface` | `#0d0f12` | Window / panel surface |
| `--surface-warm` | `#101418` | Elevated card / content surface |
| `--surface-hot` | `#0f1216` | Hot / interactive card state |
| `--ink` | `#0a0c0f` | Code block background / deepest inset |

### Border System (2 levels)

| Token | Value | Role |
|-------|-------|------|
| `--border` | `rgba(255,255,255,0.09)` | Stronger visible border |
| `--border-soft` | `rgba(255,255,255,0.06)` | Subtle separator border |

### Foreground / Text (8 levels)

| Token | Value | Role |
|-------|-------|------|
| `--fg` | `#EDEEF0` | Primary text (highest contrast) |
| `--fg-2` | `#D4D7Dc` | Secondary / body text |
| `--fg-3` | `#C9CDD3` | Tertiary / metadata text |
| `--fg-4` | `#9AA0A8` | Caption / label text |
| `--fg-5` | `#8b9098` | Placeholder / disabled text |
| `--fg-6` | `#7f858e` | Very low contrast / subtle hints |
| `--fg-7` | `#5F656E` | Muted border labels |
| `--fg-8` | `#4a5058` | Barely visible / decorative text |

### Accent Family (amber/gold)

| Token | Value | Role |
|-------|-------|------|
| `--accent` | `#E8A33D` | Primary brand accent — controls, active states |
| `--accent-hi` | `#FFCB6B` | Hover / highlight accent |
| `--accent-lo` | `#F2C27B` | Subtle accent glow / secondary |
| `--cream` | `#F6DFB4` | Warm cream for status text |

### Semantic Colors

| Token | Value | Role |
|-------|-------|------|
| `--success` | `#46D07E` | Green — OK / running / passed |
| `--danger` | `#F0574C` | Red — error / failed / critical |
| `--info` | `#7C96C4` | Blue — informational / neutral |

---

## 3. Typography

### Font Stacks

- **Display / UI:** `"Space Grotesk", ui-sans-serif, system-ui, sans-serif`
- **Body / Labels:** `"Space Grotesk", ui-sans-serif, system-ui, sans-serif`
- **Code / Data:** `"JetBrains Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace`

### Type Scale

| Level | Size | Weight | Line Height | Letter Spacing | Usage |
|-------|------|--------|-------------|----------------|-------|
| `--text-xs` | 9.5px | 600 | 1.2 | 0.10em | Chips, badges, keys |
| `--text-sm` | 10px | 500/600 | 1.3 | 0.06em | Nav counts, status labels |
| `--text-base` | 11.5px | 400/500 | 1.5 | — | Code output, metadata |
| `--text-md` | 12px | 500/600 | 1.4 | — | Card titles, stat values |
| `--text-lg` | 13px | 400/500 | 1.5 | — | Body text, input text |
| `--text-xl` | 16px | 600 | 1.3 | — | Section headings |
| `--text-2xl` | 20px | 700 | 1.2 | -0.02em | Page titles |
| `--text-3xl` | 24px | 700 | 1.1 | -0.02em | Hero / large display |

### Typography Rules

- All UI labels use 500–600 weight for clarity at small sizes
- Code and data are always `--font-mono`
- Headlines use negative tracking (condensed) for engineered feel
- Chips (status badges) use 9.5px / 600 weight / 0.10em tracking

---

## 4. Component Stylings

### Top Bar

- Height: 42px fixed
- Background: linear gradient `#15181d` → `#111418`
- Bottom border: 1px `--border`
- Three macOS-style traffic light dots (12px, 4px gap)
- Title centered: `--font-mono`, 12px, 500 weight, `--fg-6` color, 0.06em tracking

### Navigation Rail (Left)

- Width: 246px (collapsible to 0)
- Background: `--rail` (`#0b0d10`)
- Right border: 1px `--border-soft`
- Brand section: 20px bold title + 9.5px mono subtitle in amber
- Nav items: 38px height, 13px sans, `--fg-4` resting, amber background on active
- Active item: 3px amber left bar mark + amber dot

### Prompt Bar

- Container: 14px border-radius, `--surface` background, 1px `--border` + 0 4px 24px `--elev-raised`
- Caret: amber `❯`, 14px mono
- Input: transparent, 14px mono, `--fg` color
- Run button: amber background, `#0a0b0d` text, 11px mono 600 weight, 10px radius, 0 2px 8px amber glow

### Toolbar Buttons

- `.tb-btn`: glassy semi-transparent background, 11px mono, `--fg-6` resting
- Hover: subtle lift + border glow
- Active: amber tinted background (`rgba(232,163,61,0.12)`), amber border, amber text
- Active glow: `0 0 12px rgba(232,163,61,0.15)` box-shadow + inset glow
- Icon: 14px with drop-shadow on active

### Content Cards (`.task`)

- Background: `--surface-hot` (`#0f1216`)
- Border: 1px `--border-soft`
- Radius: 12px
- Header (`.thd`): 14px padding, bottom border, flex row with gap
- Body (`.tbody`): 16px padding
- Query text (`.q`): 13.5px sans, `--fg-2`, 1.5 line-height

### Chips / Status Badges

- 9.5px mono, 600 weight, 3px 8px padding, 5px radius
- `.chip.ok`: green text on green tinted bg
- `.chip.bad`: red text on red tinted bg
- `.chip.run`: amber text on amber tinted bg

### History Sidebar

- Width: 320px, collapsible
- Background: `--rail`
- Left border: 1px `--border-soft`
- Items: 10px 12px padding, 8px radius, hover reveals border

### Right Rail (Vitals)

- Width: 314px, collapsible
- Background: `--rail`
- Section labels: 10px mono, 600 weight, `--fg-6`, 0.16em tracking
- Vital bars: 6px height track + fill with amber/green colors

### Bottom Status Bar

- Position: fixed bottom, full width
- Background: `rgba(13,17,23,0.95)` with backdrop blur 12px
- 6px 16px padding, 11px mono
- Connection dot: 6px, green/red circle

---

## 5. Layout Principles

### Spacing Grid

Base unit: 4px (all spacing derives from multiples of 4)

| Token | Value | Usage |
|-------|-------|-------|
| `--space-1` | 4px | Micro gaps |
| `--space-2` | 8px | Between related elements |
| `--space-3` | 12px | Between grouped items |
| `--space-4` | 16px | Card padding, section gaps |
| `--space-6` | 24px | View padding, major sections |
| `--space-8` | 32px | Between major blocks |
| `--space-12` | 48px | Page-level spacing |

### Layout Structure

```
┌──────────────────────────────────────────────────┐
│  Bar (42px)                                      │
├──────┬─────────────────────────────┬──────────────┤
│      │                             │              │
│ Rail │  Center (flex-1)           │ Right Rail   │
│  -L  │  ┌─────────────────────┐   │  (314px)     │
│ 246px│  │  View Content       │   │  Vitals      │
│      │  │  (scrollable)       │   │  Learning    │
│ Nav  │  │                     │   │              │
│      │  ├─────────────────────┤   │              │
│ Stat │  │  Prompt Bar         │   │              │
│      │  └─────────────────────┘   │              │
├──────┴─────────────────────────────┴──────────────┤
│  Status Bar (36px, fixed)                         │
└──────────────────────────────────────────────────┘
```

### Responsive Breakpoints

| Breakpoint | Behavior |
|------------|----------|
| >1400px | All panels visible |
| 1100–1400px | History sidebar hidden |
| 820–1100px | Right rail hidden |
| 640–820px | Nav rail collapses |
| <640px | Mobile — full-width single column |

---

## 6. Depth & Elevation

### Shadow System

| Level | Token | Value |
|-------|-------|-------|
| Flat | `--elev-flat` | `0 0 0 1px rgba(255,255,255,0.06)` |
| Ring | `--elev-ring` | `0 0 0 1px rgba(255,255,255,0.09)` |
| Raised | `--elev-raised` | `0 4px 24px rgba(0,0,0,0.3), 0 0 0 1px rgba(255,255,255,0.04)` |
| Focus | `--focus-ring` | `0 0 0 3px rgba(232,163,61,0.3)` |
| Glow | `--glow-amber` | `0 2px 8px rgba(232,163,61,0.3)` |

### Border Technique

Use `box-shadow: 0 0 0 1px ...` instead of `border` for hairline borders that don't affect layout:

```css
/* Instead of: */
border: 1px solid var(--border);

/* Use: */
box-shadow: 0 0 0 1px var(--border);
```

---

## 7. Motion & Animation

| Token | Value | Usage |
|-------|-------|-------|
| `--motion-fast` | 100ms | Micro-interactions, hover states |
| `--motion-base` | 200ms | General transitions toggles |
| `--motion-slow` | 300ms | Panel slides, view transitions |
| `--ease-standard` | `cubic-bezier(0.4, 0, 0.2, 1)` | Standard easing curve |

### Animation Patterns

- Button hover: 150ms ease transform + background
- Panel (rail/sidebar) collapse: 200ms ease width + opacity
- Dropdown appear: 150ms with 6px translateY → 0
- Spinner: 800ms linear infinite rotate
- Agent step: 250ms slide-in from left
- Progress bar: 400ms ease width update

---

## 8. Agent Prompt Guide

### Quick Token Reference

```css
/* Surfaces */
--bg: #0a0b0d;
--surface: #0d0f12;
--surface-warm: #101418;

/* Accent */
--accent: #E8A33D;
--accent-hi: #FFCB6B;
--accent-lo: #F2C27B;

/* Text */
--fg: #EDEEF0;
--fg-2: #D4D7Dc;

/* Semantic */
--success: #46D07E;
--danger: #F0574C;
--info: #7C96C4;

/* Typography */
--font-display: "Space Grotesk", sans-serif;
--font-mono: "JetBrains Mono", monospace;
```

### Example Prompt

> "Generate a system monitor dashboard using J.A.R.V.I.S design tokens. Use `--bg: #0a0b0d` for the page, `--surface: #0d0f12` for cards, `--accent: #E8A33D` for active states, and `--font-mono: 'JetBrains Mono'` for data readouts. Follow the 8px spacing grid and use amber glow shadows for depth."

### Iteration Guide

1. Start with `--bg` for page canvas
2. Layer `--surface` containers
3. Use `--border-soft` for subtle separation
4. Apply `--accent` sparingly — 10-15% of UI elements max
5. All data/code in `--font-mono` at `--text-base` (11.5px)
6. All labels in `--font-display` at `--text-md` (12px) 500 weight
7. Use `--elev-raised` for floating elements, `--elev-flat` for contained elements

---

## 9. Do's and Don'ts

### Do
- Use amber for the primary accent — it's the brand identity
- Keep backgrounds very dark (`#0a-0d` range)
- Use negative tracking on headlines (`-0.02em` to `-0.03em`)
- Use JetBrains Mono for all data-heavy displays
- Apply subtle glow effects to active UI elements
- Use `--motion-fast` (100ms) for micro-interactions

### Don't
- Don't introduce light backgrounds or light mode
- Don't overuse amber — it loses impact
- Don't use colorful accents beyond amber (keep it monochromatic-amber)
- Don't apply large border radii to data tables or code blocks
- Don't use serif or decorative fonts
- Don't add unnecessary decorations — let the data speak
- Don't exceed 200ms for micro-interaction animations

---

*This design system follows the Open Design token schema (4-layer: A1-identity, A1-structure, A2, B-slot). All tokens are defined in `tokens.css`.*
