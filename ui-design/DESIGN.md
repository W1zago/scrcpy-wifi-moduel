---
name: Quiet Teal
colors:
  surface: '#101417'
  surface-dim: '#101417'
  surface-bright: '#363a3d'
  surface-container-lowest: '#0b0f12'
  surface-container-low: '#181c1f'
  surface-container: '#1c2023'
  surface-container-high: '#262a2e'
  surface-container-highest: '#313539'
  on-surface: '#e0e3e7'
  on-surface-variant: '#bec9c6'
  inverse-surface: '#e0e3e7'
  inverse-on-surface: '#2d3134'
  outline: '#899391'
  outline-variant: '#3f4947'
  surface-tint: '#8dd3cb'
  primary: '#8dd3cb'
  on-primary: '#003733'
  primary-container: '#5fa59d'
  on-primary-container: '#003834'
  inverse-primary: '#1c6962'
  secondary: '#e8c084'
  on-secondary: '#432c00'
  secondary-container: '#5d4211'
  on-secondary-container: '#d5af74'
  tertiary: '#a7cbe7'
  on-tertiary: '#0a344a'
  tertiary-container: '#7a9db8'
  on-tertiary-container: '#0b344b'
  error: '#ffb4ab'
  on-error: '#690005'
  error-container: '#93000a'
  on-error-container: '#ffdad6'
  primary-fixed: '#a8f0e7'
  primary-fixed-dim: '#8dd3cb'
  on-primary-fixed: '#00201d'
  on-primary-fixed-variant: '#00504a'
  secondary-fixed: '#ffdead'
  secondary-fixed-dim: '#e8c084'
  on-secondary-fixed: '#281900'
  on-secondary-fixed-variant: '#5d4211'
  tertiary-fixed: '#c9e6ff'
  tertiary-fixed-dim: '#a7cbe7'
  on-tertiary-fixed: '#001e2f'
  on-tertiary-fixed-variant: '#264a62'
  background: '#101417'
  on-background: '#e0e3e7'
  surface-variant: '#313539'
typography:
  headline-lg:
    fontFamily: Inter
    fontSize: 32px
    fontWeight: '600'
    lineHeight: 40px
    letterSpacing: -0.02em
  headline-lg-mobile:
    fontFamily: Inter
    fontSize: 24px
    fontWeight: '600'
    lineHeight: 32px
    letterSpacing: -0.015em
  headline-md:
    fontFamily: Inter
    fontSize: 24px
    fontWeight: '600'
    lineHeight: 32px
    letterSpacing: -0.015em
  headline-sm:
    fontFamily: Inter
    fontSize: 18px
    fontWeight: '600'
    lineHeight: 26px
    letterSpacing: -0.01em
  title-md:
    fontFamily: Inter
    fontSize: 16px
    fontWeight: '500'
    lineHeight: 24px
  body-lg:
    fontFamily: Inter
    fontSize: 15px
    fontWeight: '400'
    lineHeight: 22px
  body-md:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: '400'
    lineHeight: 20px
  body-sm:
    fontFamily: Inter
    fontSize: 13px
    fontWeight: '400'
    lineHeight: 18px
  label-md:
    fontFamily: Inter
    fontSize: 12px
    fontWeight: '500'
    lineHeight: 16px
    letterSpacing: 0.01em
  label-sm:
    fontFamily: Inter
    fontSize: 11px
    fontWeight: '500'
    lineHeight: 14px
    letterSpacing: 0.02em
  mono-md:
    fontFamily: JetBrains Mono
    fontSize: 13px
    fontWeight: '400'
    lineHeight: 18px
  mono-sm:
    fontFamily: JetBrains Mono
    fontSize: 12px
    fontWeight: '400'
    lineHeight: 16px
rounded:
  sm: 0.25rem
  DEFAULT: 0.5rem
  md: 0.75rem
  lg: 1rem
  xl: 1.5rem
  full: 9999px
spacing:
  gutter: 1rem
  margin: 1.5rem
  space-xs: 0.25rem
  space-sm: 0.5rem
  space-md: 1rem
  space-lg: 1.5rem
  space-xl: 2rem
---

## Brand & Style

This design system is built for a calm, muted, and professional developer tool UI. The target audience consists of engineers, infrastructure operators, and technical practitioners who spend extended hours monitoring systems, inspecting network traffic, and managing configurations. The interface should evoke quiet focus, clarity, and reliability—free from visual noise, aggressive contrast, or distracting ornamentation.

The design style blends **Minimalism** with **Corporate / Modern** utility:
- **Zero neon or glow effects:** Strictly no glowing box-shadows, no text-shadows, and zero purple hues.
- **Tactile restraint:** Surfaces are differentiated through subtle tonal shifts in deep graphite, paired with crisp, low-contrast borders and a subtle dot-grid canvas (`#2A3339`) that grounds the workspace.
- **Technical precision:** Clean sans-serif UI typography is paired with monospaced data formatting for IP addresses, ports, status codes, and traffic metrics.

## Colors

The palette is anchored in deep graphite neutrals with muted, low-saturation accents to prevent eye strain during long sessions.

- **Canvas & Surfaces:**
  - `background`: `#111518` (Graphite) — primary application canvas, optionally layered with a subtle dot-grid pattern in `#2A3339`.
  - `surface`: `#171C20` — primary card, panel, and sidebar surface.
  - `surface-2`: `#1D2429` — elevated containers, hover states, and nested table headers.
  - `border`: `#2A3339` — structural dividers, card outlines, and input borders.
- **Typography:**
  - `text`: `#DCE2E5` — primary readable copy and headings.
  - `text-muted`: `#8C979E` — secondary labels, timestamps, and metadata.
- **Brand & Interactive:**
  - `primary`: `#5FA59D` — muted teal (capped around ~35% saturation) for primary actions and active states.
  - `primary-strong`: `#4F8F88` — hover and pressed states for primary interactive elements.
  - `on-primary`: `#0F1F1D` — high-contrast dark text placed on primary-filled buttons and badges.
  - `accent`: `#C9A46A` — muted sand for secondary highlights, warnings, or key callouts.
- **Semantic Status:**
  - `success`: `#7BB38E` (Sage green) — healthy states, active connections, and successful operations.
  - `danger`: `#CF7C74` (Terracotta) — errors, disconnections, and destructive actions.
  - `info`: `#7A9DB8` (Slate blue) — informational notices and neutral system events.

## Typography

The typography system pairs **Inter** for all general UI, navigation, and prose with **JetBrains Mono** for technical telemetry.

- **UI & Hierarchy (`Inter`):** Used for headings, body copy, form labels, and navigation. Weights are kept restrained (`400` Regular, `500` Medium, `600` SemiBold) with tight negative tracking on larger headlines for a compact, engineered feel.
- **Technical Data (`JetBrains Mono`):** Strictly applied to IP addresses, port numbers, status codes, cryptographic hashes, and network traffic counters (`mono-md` and `mono-sm`). Tabular figures should be enabled where supported to keep numeric columns aligned.

## Layout & Spacing

This design system uses a **12-column fluid grid** optimized for dense developer dashboards and inspector panels.

- **Desktop (>= 1024px):** 12 columns with `1rem` (`16px`) gutters and `1.5rem` (`24px`) outer canvas margins. Sidebars and navigation rails remain fixed-width while main data tables and metric cards stretch fluidly.
- **Tablet (640px – 1023px):** Collapses to an 8-column fluid grid with `1rem` gutters and `1.5rem` margins. Multi-column card rows reflow into 2-column pairs.
- **Mobile (< 640px):** Collapses to a 4-column fluid grid with `0.75rem` gutters and `1rem` outer margins. Data-heavy panels stack vertically with horizontal scroll containers reserved for wide monospaced tables.
- **Spacing Rhythm:** Component padding and element gaps strictly follow the `space-*` scale (`4px`, `8px`, `16px`, `24px`, `32px`) to maintain predictable alignment across dense views.

## Elevation & Depth

Hierarchy is established primarily through **tonal layers** and **low-contrast outlines**, with minimal use of shadow:

- **Tonal Layering:** The `#111518` graphite canvas sits at the base, topped by `#171C20` (`surface`) for primary cards and `#1D2429` (`surface-2`) for nested panels or interactive hover states.
- **Low-Contrast Outlines:** Every elevated container uses a crisp `1px` border in `#2A3339` to separate surfaces cleanly without heavy visual weight.
- **Soft Dark Shadows:** Floating elements (such as dropdown menus, popovers, and modals) use a single soft dark shadow: `0 8px 24px rgb(0 0 0 / 0.25)`. Glowing box-shadows and text-shadows are strictly prohibited.

## Shapes

The shape language balancesapproachable modern geometry with technical precision:

- **Cards & Panels:** `16px` (`1rem`) border radius for primary containers, dashboard cards, and modals.
- **Buttons & Inputs:** `12px` (`0.75rem`) border radius for all interactive controls, text fields, and select menus.
- **Status Badges & Pills:** Full pill radius (`9999px`) for status indicators, tags, and compact metric chips.

## Components

- **Buttons:**
  - *Primary:* Filled with `#5FA59D` (`primary`), text in `#0F1F1D` (`on-primary`), `12px` border radius, `1px` transparent border. Hover transitions smoothly to `#4F8F88` (`primary-strong`).
  - *Secondary / Ghost:* `#1D2429` (`surface-2`) or transparent background with a `1px` `#2A3339` border and `#DCE2E5` text.
- **Cards:**
  - `#171C20` (`surface`) background, `1px` solid `#2A3339` border, `16px` border radius, and `1.5rem` (`space-lg`) internal padding.
- **Input Fields:**
  - `#111518` (`background`) or `#171C20` (`surface`) fill, `1px` solid `#2A3339` border, `12px` border radius, and `#DCE2E5` text with `#8C979E` placeholders. Focus state shifts the border to `#5FA59D` without any outer glow.
- **Status Badges & Chips:**
  - Pill-shaped (`9999px` radius) with subtle tinted backgrounds (10–15% opacity of the semantic color) and matching text/border in `#7BB38E` (success), `#CF7C74` (danger), `#7A9DB8` (info), or `#C9A46A` (accent).
- **Lists & Data Tables:**
  - Clean horizontal dividers in `#2A3339`, `#1D2429` (`surface-2`) for table headers and row hover states. Monospaced columns (`JetBrains Mono`) for IPs, ports, and traffic metrics.
- **Checkboxes & Radio Buttons:**
  - `1px` `#2A3339` border on `#111518` background; checked state fills with `#5FA59D` and uses `#0F1F1D` for the checkmark or inner dot.