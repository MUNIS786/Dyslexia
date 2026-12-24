# DyslexAid V2 — Frontend Design Refinement Audit (Phase 1)

**Date:** December 24, 2026  
**Repository:** `https://github.com/MUNIS786/Dyslexia.git`  
**Branch:** `main` (HEAD at `1157e4b`, synchronized with `origin/main`)  
**Mode:** Read-only design audit — **zero frontend source files modified, no commit or push performed.**  
**Scope:** Existing React 18 + Vite 5 + Tailwind CSS 3.3.5 frontend (`142` files in `frontend/src/`). No rebuild, no library replacement, no backend changes, no DPDP Phase 2D/2E work.

---

## 1. Existing Frontend Architecture

- **Stack (`frontend/package.json`):** React `18.2.0`, Vite `5.0.0`, Tailwind CSS `3.3.5`, PostCSS `8.4.31`, React Router `6.20.0`, Axios `1.6.0`, `react-hot-toast` `2.4.1`, ESLint `8.53.0`.
- **Tests:** No frontend unit/E2E test runner (`vitest`/`jest`/`playwright`) is configured. Scripts are `dev`, `build`, `lint`, `preview`.
- **Directory Layout (`142` source files):**
  - `src/components/ui/index.jsx` — Shared design-system primitives (`Spinner`, `LoadingScreen`, `Card`, `Button`, `Input`, `Select`, `Textarea`, `Badge`, `ProgressBar`, `StatCard`, `EmptyState`, `PageHeader`, `Modal`, `Alert`, `ReadingText`, `TTSButton`, `Skeleton`).
  - `src/components/shared/` — `Layout.jsx` (sidebar + sticky header + notification popover), `LanguageSelector.jsx`.
  - `src/components/accessibility/` — `AccessibilitySettingsCard.jsx`, `AccessibilityToolbar.jsx`, `ReadingRuler.jsx`, `VisualTintOverlay.jsx`.
  - `src/components/authoring/`, `content/`, `insights/`, `recommendations/`.
  - `src/features/` — `gamification/`, `learner/`, `learning/`, `parent/`, `reading/`, `teacher/analytics/`, `teacher/interventions/`, `tutor/`.
  - `src/pages/` — `LandingPage.jsx`, `auth/AuthPages.jsx`, `parent/ParentDashboardPage.jsx`, 20 `student/` pages, 8 `teacher/` pages.
  - `src/context/` — `AccessibilityContext.jsx`, `AuthContext.jsx`, `NotifContext.jsx`.
  - `src/i18n/` — `en.js`, `hi.js`, `mr.js`.
- **Strengths to Preserve:** Clean React Router role separation, lazy-loaded route chunks (`222` modules, fast 4.57s build), solid `AccessibilityContext` architecture, skip link, reduced-motion & high-contrast toggles, keyboard focus outlines, and cohesive light indigo/slate/amber/emerald identity on newer pages (`LandingPage`, `AuthPages`, `ReadingCoachPage`, `AdaptiveLearningPage`).

---

## 2. Current Design System & Token Drift

### Intended Foundation (`tailwind.config.js` & `src/index.css`)
- Primary: Indigo `#4F46E5` (`brand-600`) / `#4338CA` hover / `#EEF2FF` light.
- Secondary: Teal `#0D9488` (`secondary`) / `#F0FDFA` light.
- Accent: Amber `#F59E0B` (`accent`) / `#FEF3C7` light.
- Neutrals: Slate `#F8FAFC` canvas, `#FFFFFF` surface, `#1E293B` text, `#64748B` muted, `#E2E8F0` border.
- Radii: `xl` (`0.75rem`), `2xl` (`1rem`), `3xl` (`1.5rem`).
- Custom shadows: `shadow-card`, `shadow-card-hover`, `shadow-modal`.

### Measured Token Drift Across `142` Files
| Category | Distribution | Observation |
|---|---|---|
| **Neutrals (3-way split)** | `slate-`: **956 hits / 69 files**<br>`stone-`: **765 hits / 43 files**<br>`gray-`: **273 hits / 21 files** | Almost half the codebase still uses warm `stone-` or `gray-` instead of `slate-` (e.g., `AccessibilitySettingsCard.jsx`, `ReadingRuler.jsx`, `TutorPromptChips.jsx`, teacher modals). |
| **Brand vs Secondary** | `indigo-`: **606 hits / 78 files**<br>`teal-`: **232 hits / 45 files** | Whole pages like `AccessibilitySettingsCard.jsx` use `teal-700` for primary buttons, active tabs, borders, and sliders, visually clashing with the indigo sidebar/header. |
| **Semantic Greens / Reds** | `emerald-`: 265 / 53 files vs `green-`: 17 / 5 files<br>`rose-`: 121 / 23 files vs `red-`: 56 / 12 files | Minor inconsistency between `emerald`/`green` and `rose`/`red` across badges and alerts. |
| **Hardcoded Legacy Hex** | `#FFF8F0`: **8 hits / 5 files**<br>`#E8A020`: **6 hits / 5 files**<br>`#1A6B6B`: **1 hit / 1 file** | `AccessibilityContext.jsx` uses legacy `#E8A020` for `--ruler-color` (overriding `#F59E0B` in `index.css`). Warm cream `#FFF8F0` bleeds into global backgrounds via legacy user settings. |
| **Border Radii** | `rounded-2xl`: 228 / 80 files<br>`rounded-xl`: 224 / 73 files<br>`rounded-3xl`: 94 / 56 files | Sibling cards and banners mix `rounded-2xl` and `rounded-3xl` unpredictably. |
| **Z-Index Layering** | `z-30` header, `z-40` backdrop & `ReadingRuler`, `z-50` sidebar/modals/popovers/ruler controls, `z-[9999]` skip link | `ReadingRuler` (`z-40` overlay + `z-50` pill) competes directly with `Modal` (`z-50`) and mobile sidebar (`z-50`). |

---

## 3. Font & Typography Audit

### Exact Font Loading State
| Font | Status | Exact Locations & Findings |
|---|---|---|
| **OpenDyslexic** | **Loaded TWICE from different packages** | `index.html:9` loads `open-dyslexic@1.0.3` (with hyphen) from jsDelivr; `index.css:5,12` loads `opendyslexic@1.0.3` (no hyphen) via `@font-face` (`OpenDyslexic-Regular.otf` / `Bold.otf`). |
| **Lexend** | **Loaded TWICE (duplicate request + render-blocking)** | `index.html:14` loads via `<link>`; `index.css:1` re-imports via CSS `@import url(...)` (also pulls `Comic Neue`). |
| **Inter** | **NOT loaded or referenced anywhere** | **0 references** in `index.html`, `index.css`, `tailwind.config.js`, and all `142` `src/` files. |
| **Comic Neue** | Loaded via render-blocking `@import` | Only 2 references (`AccessibilitySettingsCard.jsx`). |

### Typography & Hierarchy Bugs
1. **Conflicting default font stacks cause FOUT/CLS on load:**
   - `index.css:20` & `tailwind.config.js:44`: `'Lexend', 'OpenDyslexic', ...` (`line-spacing: 1.75`, `letter-spacing: 0.04em`).
   - `AccessibilityContext.jsx:14–18`: `'OpenDyslexic, Lexend, sans-serif'` (`lineSpacing: 2.0`, `letterSpacing: 0.08`, `wordSpacing: 0.05`) — immediately overrides CSS defaults on mount.
2. **Global `body` ergonomics distort UI chrome:** Applying `OpenDyslexic` + `18px` + `0.08em` letter-spacing + `0.05em` word-spacing + `2.0` line-height globally to `body` (instead of reading/content blocks, while respecting user font preference!) expands sidebar labels, KPI cards, and badges — causing visible truncation (`Personalized Acti...`, `Mrs. Anjali Sha...`, `Storie...`, `Comp...`, `Readi...`, `Active_...`, `Practi...`, `Milest...`).
3. **Font selector value mismatch (`AccessibilitySettingsCard.jsx:16–19`):** Default `preferences.font` is `'OpenDyslexic, Lexend, sans-serif'`, which does not match any `<option value>` (`'Lexend, sans-serif'`, `'OpenDyslexic, sans-serif'`, etc.), causing the dropdown to display **"Lexend (Clean & Accessible)"** while **OpenDyslexic** is actually rendered on the page.
4. **`.dyslexia-text { color: var(--text-color); }` breaks dark-background contrast (436 usages):** Because `.dyslexia-text` sets `color: var(--text-color)` directly on child elements, **inherited `text-white` from parent colored containers is overridden with `#1E293B` dark slate**. Confirmed visually in `parent-dashboard.png` (**"Aarav Sharma"** on dark indigo banner) and `adaptive-learning.png` (**"Lvl 1 Foundation"** on solid indigo card).
5. **Paragraph widths:** `main` applies `--reading-max-width` (`56rem`) to student pages (`Layout.jsx:304`), which works well for prose, though narrow `contentWidth` (`36rem`) restricts dashboard card grids on desktop unnecessarily.

---

## 4. CSS Quality Findings

### Non-Existent / Uninstalled Tailwind v3.3.5 Utility Classes (**187 total dead classes**)
These classes silently compile to **zero CSS** under Tailwind `3.3.5` (no `tailwindcss-animate` plugin installed):

| Class | Occurrences | Affected Files | Impact |
|---|---:|---:|---|
| `shadow-2xs` | **78** | **42** | Tailwind v4 utility — cards/buttons render flat with no subtle elevation |
| `shadow-xs` | **61** | **41** | Tailwind v4 utility — active pills/badges/header lose subtle elevation |
| `fade-in` | **11** | **10** | Requires `tailwindcss-animate` (not installed) |
| `animate-fade-in` | **8** | **7** | Undefined animation — popovers/modals snap abruptly |
| `backdrop-blur-xs` | **8** | **8** | Tailwind v4 utility — modal backdrops lose blur |
| `py-0.2` | **7** | **5** | Invalid spacing key — badges lose intended vertical padding |
| `border-3` | **6** | **5** | Undefined border width — **`Spinner` (`size="md"`) renders with missing border thickness** |
| `animate-in` / `zoom-in-95` | **3 each** | **3** | Requires `tailwindcss-animate` (not installed) |
| `w-13` / `h-13` | **1 each** | **1** | Invalid sizing key in **`StatCard` icon container** (`components/ui/index.jsx:311`) |

### Other CSS Quality Defects
- **Reset ordering (`index.css:65–69` & `183–185`):** Unlayered `* { box-sizing: border-box; margin: 0; padding: 0; }` sits above `@tailwind base; @tailwind components; @tailwind utilities;` — should live inside `@layer base`.
- **Duplicate `border`/`shadow` overrides:** `Layout.jsx`, `Card`, `Modal`, and feature components re-specify conflicting `border`, `rounded-*`, and `shadow-*` classes on top of `<Card>`.
- **10 custom modal implementations bypass `<Modal>`** (`components/ui/index.jsx`): `ContentReviewModal.jsx`, `ContentVersionHistoryModal.jsx`, `CelebrationModal.jsx`, `InteractiveTaskPlayer.jsx`, `DifficultWords.jsx`, `LearnerAnalyticsModal.jsx`, `CreateInterventionModal.jsx`, `InterventionDetailModal.jsx`, `InterventionReviewModal.jsx`, `ContentAuthoringPage.jsx` — inconsistent backdrop opacity (`bg-black/50`, `bg-stone-900/40`, `bg-stone-900/60`, `bg-slate-900/40`), padding, Escape key handling, and focus management.
- **Invalid `StatCard` color props (`TeacherHome.jsx:137, 149`):** Passes `color="primary"` (`2` occurrences) and `color="emerald"` (`1` occurrence), which are missing from `StatCard`'s color map (`indigo`, `teal`, `amber`, `green`, `red`, `purple`) and silently fall back to `indigo`.

---

## 5. Findings by Page & Component

*(Visual observations below come from inspecting the 10 existing `1920x1080` desktop screenshots in `project-media-package/screenshots/` alongside direct source inspection.)*

- **Global Shell (`Layout.jsx`):**
  - Student sidebar lists **18 flat ungrouped navigation items** with no section headers (Learn / Practice / Tools / Account).
  - Sidebar width (`w-64`) + wide `OpenDyslexic` text truncates **`Personalized Acti...`** and **`Mrs. Anjali Sha...`**.
  - Top header keeps a clean sticky layout; `notifOpen` popover uses non-existent `animate-in fade-in zoom-in-95`.
- **Landing Page (`LandingPage.jsx` — `language-selection.png`):**
  - Strongest visual page. Minor polish: `GB` / `IN` country codes render as plain letters on Windows inside `LanguageSelector` dropdown; `py-0.2` on the `V2` badge is invalid; hero mockup spacing looks sharp.
- **Auth Pages (`AuthPages.jsx` — `login.png`, `registration.png`):**
  - Clean, calm centered card. Password visibility toggle uses a **`🙈` emoji** instead of a clean SVG eye icon; `bg-slate-50/70` is overridden by inline `var(--bg-color)`.
- **Student Dashboard (`StudentHome.jsx` — `student-dashboard.png`):**
  - Warm cream `#FFF8F0` background leaks from default user settings instead of crisp `#F8FAFC`.
  - Sidebar truncation (`Personalized Acti...`).
  - Hero, tasks, and profile cards look well structured; `Your Cognitive Profile` card shows `"No significant indicators / low level"` on the seeded screenshot despite Aarav's seeded profile (data-display discrepancy to keep in mind — backend out of scope here).
- **Parent Dashboard (`ParentDashboard.jsx` — `parent-dashboard.png`):**
  - **Critical visual bug:** `lg:grid-cols-6` KPI row inside `max-w-6xl` minus `260px` sidebar gives ~135px per card, truncating **every single label** (`Storie...`, `Comp...`, `Readi...`, `Active_...`, `Practi...`, `Milest...`).
  - **Critical contrast bug:** `"Aarav Sharma"` heading inside the dark indigo hero banner renders dark slate text due to `.dyslexia-text { color: var(--text-color); }`.
  - Uses `gray-500` in loading state alongside `slate-` elsewhere.
- **Teacher Dashboard (`TeacherHome.jsx` — `teacher-dashboard.png`):**
  - Greeting bug: `user?.name?.split(' ')[0]` outputs **`"Welcome, Mrs.!"`** instead of `"Welcome, Anjali!"` (or full name/title).
  - Classroom code `DA-DEMO` sits very tight against the `Copy` button inside the glass container.
  - `StatCard` receives invalid `color="primary"` / `color="emerald"`.
  - `View Roster →` wraps onto 2 lines inside the narrow `Cohort Status Triage` footer.
- **Reading Coach (`ReadingCoachPage.jsx`, `ReadingControls.jsx` — `reading-assistance.png`):**
  - Very strong visual hierarchy and readability.
  - Minor layout polish: `Read Aloud` button wraps onto row 2 alone and `Hide Tools` wraps onto row 3 alone on desktop (`flex-wrap` inside `ReadingControls.jsx`).
- **Accessibility Settings (`AccessibilitySettingsCard.jsx` — `accessibility-settings.png`):**
  - **Severe palette clash:** Styled entirely in legacy `teal-700` + `stone-*`, inconsistent with the rest of the indigo/slate app.
  - **Font dropdown bug:** Shows `Lexend` while actual active font is `OpenDyslexic`.
- **AI Tutor (`TutorPage.jsx`, `TutorPromptChips.jsx` — `ai-tutor.png`):**
  - Quick Ask chips clip `"How do I spel"` on the right edge with no visual scroll affordance.
  - Uses `stone-500` and `shadow-2xs`/`shadow-xs`.
  - `"OFFLINE GUIDE"` label is very small/low contrast.
  - Conversation scroll height clips the top user message bubble right under the header.
- **Adaptive Learning (`AdaptiveLearningPage.jsx`, `TierProgressionCard.jsx` — `adaptive-learning.png`):**
  - Very clean overall.
  - **Critical contrast bug:** Active **`Lvl 1 Foundation`** tile inside `bg-indigo-600 text-white` renders dark slate text because of `.dyslexia-text { color: var(--text-color); }`.
  - `Refresh Tasks` wraps awkwardly onto 2 lines in the header action slot.

---

## 6. Responsive Design Findings

> **Verification Transparency Note:** Live interactive Chrome DevTools resizing at `320px`, `375px`, `430px`, `768px`, `1280px`, and `1440px` was **not** captured in this audit session. Findings below combine visual inspection of the existing `1920x1080` desktop captures with static analysis of Tailwind breakpoint classes (`sm:`, `md:`, `lg:`).

- **320px / 375px / 430px (Mobile):**
  - `TierProgressionCard.jsx` uses an un-responsive **`grid-cols-5`** (`gap-2`), giving each tier tile ~50–60px width at `320–375px` — tight for emoji + `"Lvl 1"`.
  - `TutorPromptChips.jsx` uses `overflow-x-auto` without scroll affordance/fade indicators.
  - `TeacherHome.jsx` classroom code box (`font-mono text-3xl tracking-widest` + `Copy` button) risks horizontal overflow at `320px`.
  - `ParentDashboard.jsx` KPI row is `grid-cols-2` on mobile (readable), shifting to cramped `sm:grid-cols-3` and broken `lg:grid-cols-6`.
  - Custom modals using `p-4` without `max-w-[calc(100vw-1.5rem)]` risk touching viewport edges on `320px`.
- **768px (Tablet):**
  - `Layout.jsx` keeps the sidebar hidden until `lg:` (`1024px`), which leaves generous tablet canvas width; however, `ReadingControls.jsx` wraps tool rows awkwardly between `640px` and `1024px`.
- **1280px / 1440px (Desktop):**
  - `ParentDashboard.jsx` `lg:grid-cols-6` severely clips KPI cards at `1280px`, `1440px`, **and** even `1920px`.
  - `Layout.jsx` constrains student content to `var(--reading-max-width, 56rem)` — good for prose, slightly narrow for multi-card grids (`AdaptiveLearningPage`, `StudentHome`).

---

## 7. Accessibility Issues

1. **WCAG AA/AAA Contrast Failure — `.dyslexia-text` overrides `text-white` (High):** Dark `#1E293B` text renders on `#4F46E5` indigo banners/tiles (`ParentDashboard`, `TierProgressionCard`, potentially `LearnerProfileHeader` and `ContentPreview`).
2. **Broken focus/modal consistency (Medium-High):** 10 custom modals bypass the shared `<Modal>` component, missing standardized focus placement, Escape closing, and accessible `role="dialog"` / `aria-labelledby` wiring.
3. **Font selector misrepresents active font (Medium):** Users trying to switch fonts see `"Lexend"` selected when `"OpenDyslexic"` is active.
4. **Tiny low-contrast labels (Medium):** `10px–11px` muted labels (`"OFFLINE GUIDE"`, `"Accessible Reading Platform"`, hero badges) fall below comfortable dyslexia readability guidelines.
5. **No visible scroll affordance on horizontal chip strips (Low-Medium):** `TutorPromptChips.jsx` clips the 4th chip cleanly off-screen without fade/wrap hint.
6. **Emoji-only UI controls (Low):** Password visibility toggle (`🙈`) and decorative emojis in action labels lack clean iconography (especially on screen readers if not `aria-hidden="true"`).

---

## 8. Ten Highest-Priority Improvements

| # | Improvement | Visual Impact | Accessibility Impact | Regression Risk | Primary File(s) |
|---:|---|---|---|---|---|
| **1** | **Fix `.dyslexia-text { color: var(--text-color); }` cascade override** (remove hardcoded `color` so text inherits from parent surfaces) | **Very High** | **Critical (WCAG)** | Low | `src/index.css` |
| **2** | **Fix `ParentDashboard` 6-column KPI grid** (`grid-cols-2 md:grid-cols-3` instead of `lg:grid-cols-6`) | **Very High** | High | Low | `src/features/parent/ParentDashboard.jsx` |
| **3** | **Fix dead Tailwind v3.3.5 classes (187 hits)** (`shadow-2xs`, `shadow-xs`, `backdrop-blur-xs`, `border-3`, `w-13/h-13`, `py-0.2`, `animate-in/fade-in/zoom-in-95`) via minimal Tailwind config extensions + class cleanup | **High** | Medium | Low | `tailwind.config.js`, `src/index.css`, `src/components/ui/index.jsx`, affected components |
| **4** | **Deduplicate font loading & fix `AccessibilityContext` ↔ `AccessibilitySettingsCard` default mismatch** (single `Lexend` + single `OpenDyslexic` load, remove render-blocking CSS `@import`, match dropdown value cleanly, optionally add `Inter` only if desired for crisp UI chrome while keeping user reading font intact) | **High** | **High** | Low-Med | `index.html`, `src/index.css`, `src/context/AccessibilityContext.jsx`, `AccessibilitySettingsCard.jsx` |
| **5** | **Unify `AccessibilitySettingsCard` (and key `stone-`/`teal-` components) to Indigo + Slate tokens** | **High** | Medium | Low | `src/components/accessibility/AccessibilitySettingsCard.jsx`, `ReadingRuler.jsx`, `TutorPromptChips.jsx` |
| **6** | **Scope heavy dyslexia spacing/sizing to content/reading surfaces rather than truncating compact UI chrome** (keep sidebar nav, KPI labels, and buttons readable while honoring user font choice) | **High** | **High** | Medium | `src/index.css`, `src/components/shared/Layout.jsx`, `src/components/ui/index.jsx` |
| **7** | **Group the 18-item student sidebar into clean collapsible/titled sections** (*Learn*, *Practice & AI*, *Tools*, *Account*) to stop truncation & cognitive overload | **High** | **High** | Low | `src/components/shared/Layout.jsx` |
| **8** | **Fix `TeacherHome` greeting (`"Welcome, Mrs.!"`), `StatCard` invalid colors (`primary`/`emerald`), classroom code spacing, and `View Roster →` wrapping** | **Medium-High** | Medium | Low | `src/pages/teacher/TeacherHome.jsx`, `src/components/ui/index.jsx` |
| **9** | **Standardize `ReadingControls`, `TutorPromptChips` overflow, `AdaptiveLearning` `Refresh Tasks` wrap, and `TierProgressionCard` mobile `grid-cols-5`** | **Medium-High** | Medium-High | Low | `ReadingControls.jsx`, `TutorPromptChips.jsx`, `TierProgressionCard.jsx`, `AdaptiveLearningPage.jsx` |
| **10** | **Consolidate the 10 custom modals onto shared `<Modal>` + replace `🙈` password emoji with crisp SVG icon + normalize `gray-`/`stone-` to `slate-`** | **Medium** | **High** | Medium | `AuthPages.jsx`, `ContentReviewModal.jsx`, `ContentVersionHistoryModal.jsx`, `DifficultWords.jsx`, teacher modals |

---

## 9. Recommended Implementation Order (Safe, Phased)

- **Phase 2A (High-Impact Core Fixes — Very Low Risk):**
  - Remove `color: var(--text-color)` from `.dyslexia-text` + move CSS reset into `@layer base`.
  - Fix dead Tailwind v3.3.5 classes (`tailwind.config.js` utilities/animations + `Spinner`/`StatCard` fixes).
  - Deduplicate `Lexend`/`OpenDyslexic` font loading, fix `AccessibilitySettingsCard` dropdown match, fix legacy `#E8A020` ruler color default.
- **Phase 2B (Dashboard Layout & Visual Polish — Low Risk):**
  - Fix `ParentDashboard` KPI grid (`md:grid-cols-3`).
  - Fix `TeacherHome` greeting, `StatCard` color props, classroom code box, `View Roster →`.
  - Fix `ReadingControls`, `TutorPromptChips`, `TierProgressionCard` mobile responsiveness, `AdaptiveLearning` header action.
  - Group student sidebar sections in `Layout.jsx`.
- **Phase 2C (Design Token Unification & Modal Consistency — Low-Medium Risk):**
  - Align `AccessibilitySettingsCard.jsx` and `ReadingRuler.jsx` from `teal-`/`stone-` to `indigo-`/`slate-`.
  - Replace password toggle `🙈` emoji with accessible SVG eye icon; improve `LanguageSelector` flag label fallback on Windows.
  - Migrate custom modals incrementally to shared `<Modal>` with proper focus/Escape handling.
- **Phase 2D (Visual Verification Across All 6 Breakpoints):**
  - Verify live in browser at `320px`, `375px`, `430px`, `768px`, `1280px`, and `1440px` and re-capture updated screenshots.

---

## 10. Files Likely to Require Modification in Phase 2+

- Core tokens & styles: `frontend/index.html`, `frontend/tailwind.config.js`, `frontend/src/index.css`, `frontend/src/context/AccessibilityContext.jsx`
- Shared UI & shell: `frontend/src/components/ui/index.jsx`, `frontend/src/components/shared/Layout.jsx`, `frontend/src/components/shared/LanguageSelector.jsx`
- Accessibility & controls: `frontend/src/components/accessibility/AccessibilitySettingsCard.jsx`, `ReadingRuler.jsx`, `frontend/src/features/reading/ReadingControls.jsx`
- Key pages & features: `ParentDashboard.jsx`, `TeacherHome.jsx`, `TierProgressionCard.jsx`, `TutorPromptChips.jsx`, `AdaptiveLearningPage.jsx`, `AuthPages.jsx`, `StudentHome.jsx`
- Custom modals (incremental): `ContentReviewModal.jsx`, `ContentVersionHistoryModal.jsx`, `CelebrationModal.jsx`, `InteractiveTaskPlayer.jsx`, `DifficultWords.jsx`, `LearnerAnalyticsModal.jsx`, `CreateInterventionModal.jsx`, `InterventionDetailModal.jsx`, `InterventionReviewModal.jsx`, `ContentAuthoringPage.jsx`

---

## 11. Current Verification Baseline (Phase 1)

- **ESLint:** `npm run lint` (`eslint . --ext js,jsx --report-unused-disable-directives --max-warnings 0`) → **Exit 0** (0 errors, 0 warnings).
- **Production Build:** `npm run build` (`vite build`) → **Exit 0** (`222` modules built in `4.57s`; `dist/assets/index-BF0s5guY.css` `83.04 kB`, `dist/assets/index-DmQ1FVg8.js` `361.43 kB`).
- **Frontend Unit/E2E Tests:** None configured in `frontend/package.json`.
- **Source Files Modified:** **0** (only this audit report was created).
