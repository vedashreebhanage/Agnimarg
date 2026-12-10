# Frontend plan v2: the AGNIMARG web app (`web/`)

Goal: a product that looks and behaves like a well-funded company's (think Linear, Vercel, Stripe, Planet Labs, Watch Duty's clarity), not a student project.
It must also be truthful: a polished surface never hides sample data, limits or disclaimers.

## 1. Who uses it
| Role (from the API) | Signs in? | What they get |
|---|---|---|
| Visitor | no | Landing page, public map with risk bands, district picker, daily bulletin, burning advice, public alerts, email subscribe |
| `citizen` | yes | Saved districts, alert preferences, subscription management, report-a-fire (needs backend work, see section 8) |
| `field_staff` | yes | Fire report form with photo, my reports, review status |
| `viewer` | yes | Read-only operations view |
| `official` | yes | Incident queue, incident detail, exposure map, verify/contain/close, issue alert, patrol list, report review, devices, webhooks |
| `authority` | yes | Everything an official has, plus audit log and chain verification, metrics, user administration (needs backend work) |

## 2. Look and feel
- Mood: calm mission control. Near-black blue canvas (#070B12), warm ember accent (#FF6A3D to #FFB24A gradient), cool teal for safe states (#3DD6B0), restrained red only for danger. Plenty of space, hairline borders, subtle glass panels, one strong idea per screen.
- Type: Inter (UI) and Space Grotesk or Sora (headings), JetBrains Mono for numbers and coordinates. Free fonts only, self-hosted.
- Motion: purposeful. Page and panel transitions 200-400 ms with easing; scroll-linked storytelling on the landing page; number count-ups; map layers fade, never pop. Everything respects `prefers-reduced-motion`.
- Dark theme first, polished light theme second. Real design tokens (CSS variables), 4/8 px grid, one icon set (Lucide).
- Risk colours use a colour-blind-safe ramp (not just red to green) and always carry a text label.

## 3. Landing page (Three.js, scroll-driven)
Sections, each a scene in one persistent WebGL canvas:
1. **Hero.** A procedurally generated Himalayan terrain (noise-displaced mesh, fog, slow camera drift) with ember particles rising from a glowing fire front (custom shader, bloom). Headline: "See the fire before it spreads." Subline in one sentence. Two buttons: "Open live map" and "Sign in". A live pill shows data freshness from `/api/v1/meta` (never a made-up number).
2. **The problem.** Camera pulls back to an India globe with detection points drifting in (sample points labelled as illustration). Three stat cards that come from real, cited sources in `docs/research/INDIA_PROBLEM.md`, each with a source link. No invented statistics.
3. **How it works.** A 4-step pinned scroll: Satellites detect, Model scores risk, Officers verify, Communities get routes and alerts. Each step morphs the 3D scene (grid cells light up, a threat cone sweeps, a route draws itself).
4. **Product tour.** Looping, muted screen captures or live component demos of the map, incident console and alert flow inside device frames.
5. **Trust.** Data sources and licences, audit log and approval flow, "decision support, not an order" statement, open-source badges.
6. **Call to action** and footer (attributions, limits, contact, legal pages).
Performance rules: three/r3f code-split and loaded after first paint; poster image while loading; adaptive pixel ratio; pause when off-screen; mobile and low-power devices (and no WebGL) get a static or lightly animated fallback; target 60 fps on a mid laptop and a usable score on a mid phone.

## 4. Authentication and accounts
- `/login`: split layout, animated brand panel on the left, form on the right. Username and password, show/hide, caps-lock hint, clear errors ("Invalid username or password"), rate-limit message on 429, loading state, "Continue as visitor". Remember me = keep token in memory plus sessionStorage by default (never localStorage for the token unless the team decides otherwise).
- `/register` (citizen), `/forgot-password`, email confirmation screens. **The backend does not have these yet** (section 8): build the screens against the typed mock adapter and clearly mark them in the code.
- Role-aware app shell: after login, route by role; hide what the role cannot use; every protected screen handles 401 (sign-in again) and 403 (friendly "your role cannot do this").
- Session UX: expiry notice with one-click re-login that returns to the same page; sign out clears everything.
- Demo accounts exist only when the backend runs without a users file (localhost). Show a small "Demo mode" ribbon when `/api/v1/meta` warnings mention demo sign-in; never print demo passwords in the UI.

## 5. Information architecture and screens
Public: `/` landing, `/map`, `/alerts`, `/bulletin`, `/advice`, `/about` (method, data, limits), `/subscribe`.
Signed in: `/app` (role home), `/app/reports`, `/app/reports/new`, `/app/incidents` (queue), `/app/incidents/:id`, `/app/patrol`, `/app/devices`, `/app/alerts`, `/app/audit`, `/app/settings`.

Key screens:
- **Map** (MapLibre GL JS, free vector tiles such as OpenFreeMap or self-hosted Protomaps; no paid keys): state then district picker (`/regions`, `/regions/{code}/districts`); layers for risk cells (probability bands), satellite detections, verified incidents, villages, devices; time and freshness banner; legend; "SAMPLE DATA" banner when the API says so; click a cell for probability, band, district, and what the number means. Smooth camera fly-to on selection. Mobile bottom sheet.
- **Bulletin and advice**: today's danger by district as a ranked list with sparkline week outlook; burning advice card with the mandatory disclaimer; share button.
- **Alerts**: list plus Atom/CAP links; empty state that reassures ("No active alerts").
- **Incident console** (officials): left queue with live badges and "minutes since first detection"; centre map with threat cones (1h/3h/6h) and affected villages coloured by advice level; right panel with timeline, actions (Verify, Contain, Close, Dismiss) and "Issue alert" as a deliberate two-step confirm showing exactly what will be sent and to how many subscribers; optimistic UI with rollback on error.
- **Exposure panel**: affected villages table (name, km from fire, level, nearest safe shelter, population if known), CSV export, limits text always visible.
- **Patrol**: ranked cells with band chips, district filter, CSV, "open on map".
- **Reports**: field form (location picker on map, time, size, note, photo with client-side size and type check), my reports, official review queue with confirm/reject and note.
- **Devices**: table with online state, last reading sparkline, register device (one-time key shown once with copy button and warning), deactivate.
- **Audit** (authority): chronological log, filter by actor/action, "Verify chain" button showing OK or the first bad entry.
- **Settings**: language (English and Hindi), theme, subscriptions list and unsubscribe.

## 6. Technical stack (decided; no paid services)
React 18 + TypeScript (strict) + Vite; React Router; TanStack Query (server state); Zustand (small client state); Zod (validate every API response); Tailwind CSS + Radix primitives (shadcn/ui style) with design tokens; three, @react-three/fiber, @react-three/drei, @react-three/postprocessing; GSAP ScrollTrigger and Framer Motion; MapLibre GL JS; react-i18next (en, hi); Vitest + Testing Library; Playwright (smoke and visual); ESLint + Prettier; `openapi-typescript` to generate types from `http://127.0.0.1:8742/openapi.json`. PWA shell later. Storybook optional.
Dev: Vite proxy `/api` to `http://127.0.0.1:8742`. Production: the built `web/dist` can be served by the same FastAPI app or any static host.

## 7. Quality bars (acceptance)
- Accessibility: WCAG 2.2 AA, full keyboard use, visible focus, screen-reader labels on map controls, no information by colour alone, reduced-motion support. axe has zero serious issues on every page.
- Performance: initial route under 250 KB gzipped JavaScript excluding the lazy 3D chunk; LCP under 2.5 s on a mid laptop; no layout shift on load; images and fonts optimised.
- Resilience: every API failure shows a human message with a retry; empty, loading and error states for every list and map; offline notice; 503 "not published yet" explained.
- Truthfulness: SAMPLE and not-live banners from the API are always visible; limits text on every risk view; no invented numbers; sources cited; shelters labelled unverified unless the API says verified; the evacuation disclaimer shown wherever a route or cone is shown.
- Security: token handling as in section 4, no secrets in the bundle, escape all API text, strict CSP-compatible code (no inline script), external links `rel="noopener noreferrer"`.
- Tests: unit tests for adapters and role guards; Playwright flows: visitor browse, login, verify an incident and issue an alert (against the real local backend with demo users), report a fire, logout; screenshots at 360, 768, 1440 px.

## 8. Backend: accounts now exist (built 2026-12-11); a few gaps remain
Built under `/api/v1/auth/*` and `/api/v1/admin/*`: `POST /auth/register`, `GET /auth/confirm?token=`, `POST /auth/forgot`, `POST /auth/reset`, `GET /auth/me`, `POST /auth/logout`, `PUT /auth/me/prefs`, `GET/POST /admin/users`, `PATCH /admin/users/{username}` (authority only). Login stays `POST /api/login` (423 when an account is locked after 8 wrong passwords, 429 when rate-limited). Citizens can now `POST /api/v1/reports` (5 per day, they see only their own reports). Generate types from `/openapi.json`; do not hand-write them.
Still missing (use the typed mock adapter and list shapes in `web/src/api/CONTRACT_REQUESTS.md`): web push subscription, live incident updates (SSE or polling), PDF bulletin, a "my subscriptions" list for signed-in users.

## 9. Milestones
M0 scaffold, tokens, shell, API client with generated types, auth store, mock adapter. M1 login/register and role routing. M2 landing page (all scenes, fallbacks). M3 public map, bulletin, advice, alerts. M4 officials' incident console, exposure, alert issue flow. M5 reports, patrol, devices, audit. M6 i18n, light theme, accessibility and performance passes. M7 Playwright suites, screenshots, README, handover notes.
