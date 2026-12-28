# ResuMatch redesign: implementation handoff

Live design canvas (for humans to look at): https://claude.ai/artifact/XjEesitaYej72WpE5AiJoS

The two files next to this one are the **source of truth** for layout, copy and styling:

| File | Becomes | Notes |
|---|---|---|
| `landing.design.html` | Route `/` (landing page) | Marketing page. Buttons "Try it free", "Check my match", "Check my resume" go to `/app`. |
| `workspace.design.html` | Route `/app` (workspace) | One screen with 3 steps: Report → Tailor → Review & download. |

These are design-canvas files, not React. Read them for structure, copy, spacing and colours.
Their `{{...}}` holes are filled by the `renderVals()` script at the bottom of each file, and
`<sc-if>` / `<sc-for>` are conditionals and loops. Port them to idiomatic React components;
do not copy the template syntax or the sample data.

## Non-negotiables

- **Keep the existing behaviour.** Upload, job URL / pasted text, analyze, tailor and download
  logic and API calls stay as they are. This is a UI rebuild, not a backend change.
- **Use real data only.** Sample content in the designs (Jordan Lee, UX Researcher at Brightpath,
  69% → 84%, keyword lists, "Fits in: bullet 2", the score formulas) is placeholder. If the
  backend doesn't provide something the design shows, flag it and hide that piece rather than faking it.
- **Name:** ResuMatch (not "ResumeMatch").

## Design tokens

One theme only: Ink Navy. The design files contain a "palette" switch with a Deep Teal option
used during exploration; ignore it and build Ink Navy only (no theme switcher).

| Token | Value | Used for |
|---|---|---|
| accent | `#1E3A6E` | Primary buttons, score tile, links, active step |
| cream | `#F6F3EE` | Page background, secondary buttons |
| soft | `#E4EAF4` | Tinted panels |
| line | `#E3DED4` | Borders, dividers, bar tracks |
| matched | `#DAE4F5` | "On your resume" highlight and chips, icon tiles |
| missing | `#F8E2BE` | "Missing" highlight, must-have chips, ATS tile |
| missing-line | `#E0A33A` | Nice-to-have chip outline, headline underline |
| missing-text | `#5A3B0A` | Text on the missing colour |

Text: `#1C1C1A` body, `#45443F` secondary, `#5E5C55` muted. Cards are white (`#FFFFFF`).

**Colour rule:** gold/peach means "missing" only. Decorative icons all use the matched tint with accent icons.

**Fonts** (Google Fonts): **Fraunces** (400, italic 400) for the big headlines, score numbers and
job-post text only; **Plus Jakarta Sans** (400–800) for everything else.

**Shape:** cards use 22–28px radius, panels 32–36px; buttons and chips are pills (999px).
No hard rules between sections; use white space.

## Score mapping

| Backend field | UI label |
|---|---|
| combined score | Match score (big number) |
| semantic | Overall fit |
| keyword | Keyword coverage |
| experience | Experience match |

## Workspace behaviour

- **Top bar:** logo (links to `/`), current job title and company pill, "+ New match", account.
- **Step bar:** Report → Tailor → Review & download. Finished steps show ✓, and every step is clickable.
- **Inputs panel** (left, collapsible): resume file name and size, Replace file, job post
  preview and source (pasted or link), Edit, Re-run match.
- **Report:** score tile with 3 bars, ATS check tile, keyword chips ("Already on your resume" vs
  "Missing"; filled = must-have, outlined = nice to have), CTA "Choose what to fix →".
- **Tailor:** job post with matched and missing keywords highlighted; a checklist of missing keywords
  (priority tag, optional "Fits in" hint), a sticky bar with the count picked and "Tailor my resume →".
  This replaces the old multiselect dropdown.
- **Review:** tailored resume preview with added text highlighted, a "Show changes" toggle,
  Undo/Restore per changed bullet (only if the backend returns individual changes; otherwise show
  the diff without per-change undo and say so), before → after score with per-signal deltas,
  Download .docx, "← Change keywords".
- **Be honest about the score:** if tailoring lowers a score, show it as it is (for example −1). Never show a success message that hides a drop.

## Accessibility and responsiveness

- Real `<button>`, `<a>`, `<label>` and `<input>` elements; `aria-label` on icon-only buttons.
- Text contrast of at least 4.5:1; touch targets of at least 44px.
- Respect `prefers-reduced-motion` (highlight fade-in, score count-up).
- At phone width, the hero, tiles and workspace columns stack to one column.

## Suggested build order

1. Tokens and fonts (CSS variables or a theme file)
2. Landing page
3. Workspace shell (top bar, step bar, inputs panel)
4. Report step, wired to the analyze response
5. Tailor step, wired to the tailor request
6. Review step, with download
