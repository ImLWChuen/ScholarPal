# ScholarPal UI Standard for Auth, Catalogue, and Workspaces

Design handoff · Updated 2 December 2026

Apply this guide across ScholarPal’s authentication pages (`/login`, `/register`, `/finish-signup`, `/forgot-password`, `/reset-password`), guest scholarship browsing, the signed-in student workspace, and the administrator’s catalogue console.

---

## 1. Overall visual direction

ScholarPal combines a calm, warm academic aesthetic with high-contrast near-black and golden-yellow accents. Use soft grey (`#E7E6E4`) as the outer framing canvas, warm ivory (`#FFF8EB` / `#FFFDF8`) and subtle light-yellow gradients (`#FFFDF7` → `#FFF8EB` → `#FFF1C9`) for shells and cards, near-black (`#0C0B08`) for primary text and active navigation states, and golden yellow (`#FDC408`, hover `#F2B800`) selectively for primary actions, active focus borders, and text selection.

Build hierarchy through alignment, proximity, and restrained borders (`#DFD8CA` / `#CCC7BE`). Keep routine cards flat with gently rounded corners (`12px–16px`), and reserve drop shadows for elevated outer shells (`24px–36px` radius) and overlays.

---

## 2. Palette and typography

### Colour tokens

| Colour | Hex / Token | Application |
|---|---|---|
| Warm ivory | `#FFF8EB` (`--sp-ivory`) / `#FFFDF8` (`--sp-shell-bg`) | Workspace shell, card surfaces, and light gradient stops (`#FFFDF7` → `#FFF8EB` → `#FFF1C9`). |
| Golden yellow | `#FDC408` (`--sp-gold`) / `#F2B800` (`--sp-gold-hover`) | Primary action fill with `#0C0B08` text; `#F2B800` for button hover, active link hover, focused input border, and `::selection` text highlight; `#FDC408` for active sidebar text/icon. |
| Near-black | `#0C0B08` (`--sp-ink`) | Wordmark, headings, body labels, icons, active sidebar background, and spotlight card surface. |
| Soft grey | `#E7E6E4` (`--sp-soft-grey`) | Outer canvas behind workspace and auth shells, input field fills, and unselected sidebar hover fill. |
| Warm-grey outline | `#DFD8CA` (`--sp-outline`) / `#CCC7BE` | Thin `1px` borders for cards, inputs, headers, and dividers. |

### Typography (`Montserrat` throughout)

Load `Montserrat` (`400`, `500`, `600`, `700`) and apply it consistently across authentication, catalogue, and workspace views (`--sp-font-serif`, `--sp-font-sans`, `--sp-font-auth`, `--font-family`).

| Element | Weight | Treatment |
|---|---|---|
| ScholarPal wordmark and page headings | `600–700` | Centred on auth forms (`2.125rem` desktop, `1.65rem` mobile); leading edge on workspace hero/section headers. |
| Record titles, section headings, and active nav | `600` | Clear visual hierarchy, subordinate to hero/page titles. |
| Navigation items, buttons, and field labels | `500–600` | Concise labels with consistent weight across student and admin views. |
| Body copy, `16px` input values, dates, and metadata | `400` | Readable supporting details (`#4E493F` / `#5C574E` muted ink on light surfaces). |

---

## 3. Authentication pages (`/login`, `/register`, and recovery)

### Split-screen shell & Liquid Glass registration panel

- **Shared shell**: Centred two-column grid (`max-width: 1264px`, `36px` outer radius, layered drop shadow) with a `10px` inset around the photograph (`26px` inner radius).
  - **Sign In (`/login`)**: Photograph on the left, form on the right, over an enlarged blurred campus photo backdrop with `#E7E6E4` overlay. Footer places `Terms of Service` on the bottom-left and `Privacy Policy` on the bottom-right without a divider line.
  - **Create Account (`/register`)**: Mirrored layout (form on the left, photograph on the right) using an Apple Liquid Glass–inspired translucent ivory/light-yellow form panel (`backdrop-filter: blur(18px)`) over a calm `#E7E6E4` → `#FFF8EB` backdrop with a subtle top-left gold glow (opaque fallback when `backdrop-filter` is unavailable; lighter `8px` blur on mobile).
- **Dynamic campus photo carousel**: Cycles through 3 distinct Pexels student-library photographs per page every `10s` with a `1500ms` horizontal slide transition, dot indicators, and a **Pause/Play** + **Next** skip control (`prefers-reduced-motion: reduce` disables motion).

### Form controls, links, and interaction states

- **Inputs (`48px` height, `11px` radius)**: `#E7E6E4` fill (including `:-webkit-autofill`), `#CCC7BE` border, leading `lucide-react` icon (`User`, `Mail`, `Lock`), and password visibility toggle wrapped in `:focus-within`. Selecting/focusing any text field changes its `1px` border to `--sp-gold-hover` (`#F2B800`) without an outer glow; invalid fields retain `#A63A24` error borders.
- **Buttons (`48px` height, `11px` radius)**: Email/password form appears above the solid `#FDC408` primary button, with `"or"` divider and official Google & Apple buttons below. On fine-pointer hover (`@media (hover: hover) and (pointer: fine)`), enabled action buttons scale to `1.025` over `150ms ease-out` and settle to `scale(0.99)` on press.
- **Text links**: Near-black (`#0C0B08`) with no underline at rest; `#F2B800` with `3px` underline offset on pointer hover; independent `1.5px` `#0C0B08` `:focus-visible` outline.
- **Terms & Privacy consent**: Two checkboxes (`I agree to the Terms of Service` and `Read how we use your information Privacy Policy`) with `#FDC408` checked fill and `#0C0B08` checkmark. First-time checkbox clicks before opening a document open an in-page modal dialog (`role="dialog"`) so form inputs stay mounted and preserved.

---

## 4. Signed-in workspace, navigation, and student dashboard

### Shell, persistent sidebar, and mobile drawer

- **Workspace frame**: Centred rounded shell (`max-width: 1400px`, `24px` radius) on `#E7E6E4`.
- **Persistent left sidebar (`~17%` width on desktop)**: White/ivory surface (`#FFFDF8`) with `ScholarPal` wordmark at the top, icon-and-label navigation (`Dashboard`, `Profile`, `Scholarships`, `Applications`, `Interviews`, `Comparison` for students; `Review queue`, `Scholarships` with `Admin console` label for administrators), and `Log out` anchored at the bottom.
  - **Active row**: Rounded `#0C0B08` background with `#FDC408` icon and text.
  - **Other rows**: `#0C0B08` at rest, `#E7E6E4` soft grey on hover.
- **Narrow screens (`<= 900px`)**: Sidebar collapses into a hamburger-triggered overlay drawer (`Escape`, backdrop click, and focus return to the hamburger button).

### Top header and shared footer

- **Top header**: Pill-shaped scholarship search bar on the left (submitting navigates to `/scholarships?q=...`); Notifications bell button (with live alert count popover) and user initials account menu (`Profile`, `Log out`) on the right.
- **Shared footer**: Single horizontal row containing `Copyright © [year] ScholarPal. All rights reserved.`, `Privacy Notice` (`/privacy`), `Terms of Service` (`/terms`), and `Malaysia`, wrapping cleanly on mobile.

### Student dashboard 3-row layout (`/`, `/dashboard`)

1. **First row (`58:42`)**:
   - **Left (`#FDC408` gold card)**: `Explore scholarships` heading, profile match summary, light `Explore now` CTA (`/scholarships`), and right-aligned academic icon artwork.
   - **Right (`#0C0B08` near-black card)**: Surfaces the most urgent actionable item (interview overlap conflict, upcoming interview, nearest future deadline, or clear empty state) with a `#FDC408` CTA and compact Malaysian-time (`MYT`) date tile.
2. **Middle row (3 equal cards)**: `Scholarships` section heading + `View all` link above 3 light cards showing scholarship title, funding/coverage summary, and provider monogram/name linking to `/scholarships/:id`.
3. **Lower row (`60:40`)**:
   - **Left (`60%`)**: `2 × 2` academic photography grid linking to **My profile**, **My applications**, **Interview planner**, and **Compare scholarships**.
   - **Right (`40%`)**: Chronologically sorted **Upcoming deadlines** list in Malaysian time (`Asia/Kuala_Lumpur`, explicit `TBA` for unknown dates), each row showing date tile, title, provider, and trailing arrow linking to `/scholarships/:id`.
