# Prompt for the frontend builder (paste this into ChatGPT Codex)

You are the lead frontend engineer for **AGNIMARG**, a wildfire risk, incident-response and evacuation-support platform for Indian forests. Build the entire new web
app. The standard is a billion-dollar product: interactive, fast, accessible, beautiful, and honest. It must not look like a college project.

## Read first (they are in the repository on this computer)
- `C:\Soham\college work\agnimarg_backend\docs\FRONTEND_PLAN_V2.md` : the full plan (roles, visual language, every screen, stack, acceptance bars, milestones). Treat it as the specification.
- `C:\Soham\college work\agnimarg_backend\CLAUDE.md` : project rules and current state.
- `C:\Soham\college work\agnimarg_backend\docs\API.md` and the live OpenAPI schema at `http://127.0.0.1:8742/openapi.json` (interactive docs at `/docs`). The backend runs locally with Docker; start it with `docker compose up -d` in that folder if it is not running.

## Where to work (important)
Do NOT edit anything outside `web/`. Do not touch `backend/`, `ml/`, `migrations/`, `tests/`, `config/` or the old `frontend/` folder. To avoid disturbing the backend checkout, create your own worktree:
`cd "C:\Soham\college work\agnimarg_backend"` then `git worktree add ..\agnimarg_web -b frontend/web-app` and put the app in `..\agnimarg_web\web\`. Commit there as you go with clear messages under the user's own git identity (no AI trailers, no session links). Do not push; the user will review first.

## What to build
1. **Landing page with Three.js** (scroll-driven, one persistent canvas): procedural Himalayan terrain with fog, a glowing fire front with ember particles and bloom, an India globe scene with detection points, a pinned 4-step "how it works" sequence, product tour, trust section, call to action. Lazy-load the 3D code; provide poster and no-WebGL/low-power/reduced-motion fallbacks; pause when off-screen.
2. **Auth**: login, register, forgot password, role-aware app shell, session-expiry flow. Roles: visitor, citizen, field_staff, viewer, official, authority. The backend now has `POST /api/login`, `/api/v1/auth/register`, `/confirm`, `/forgot`, `/reset`, `/me`, `/logout`, `/me/prefs` and the authority-only `/api/v1/admin/users` endpoints: use the real ones (see section 8 of the plan and `/openapi.json`). Only for things the backend still lacks (web push, live updates, PDF bulletin, my-subscriptions list) use a typed **mock adapter** and list the exact shapes you need in `web/src/api/CONTRACT_REQUESTS.md`.
3. **Public experience**: map (MapLibre GL JS, free vector tiles, no paid keys) with state then district picker, risk bands, detections, incidents, villages; daily bulletin; burning advice; alerts feed with Atom/CAP links; email subscribe.
4. **Officials' console**: incident queue and detail with threat cones and exposure table, status actions (verify, contain, close, dismiss), a deliberate two-step "issue alert" flow, patrol list, field-report review, devices (one-time key reveal), audit log with chain verification (authority).
5. **Field staff**: report-a-fire form with map pin, time, size, note, photo (client-side type and size checks), my reports.
6. **Settings**: English and Hindi, dark and light themes, subscriptions.

## Stack and quality (non-negotiable)
React 18 + TypeScript strict + Vite, React Router, TanStack Query, Zustand, Zod validation of every API response, Tailwind + Radix primitives with design tokens, three + @react-three/fiber + drei + postprocessing, GSAP ScrollTrigger + Framer Motion, MapLibre GL JS, react-i18next, Vitest + Testing Library, Playwright, ESLint + Prettier. Generate API types with `openapi-typescript`. Vite dev proxy `/api` to `http://127.0.0.1:8742`.
Bars: WCAG 2.2 AA (axe: zero serious issues), initial JS under 250 KB gzipped excluding the lazy 3D chunk, LCP under 2.5 s, no layout shift, loading/empty/error states everywhere, strict-CSP-friendly code, escape all API text, no secrets in the bundle, token kept in memory plus sessionStorage (never localStorage).

## Truthfulness rules (these override aesthetics)
- Always show the API's SAMPLE-data and not-live banners and the limits text on every risk view. Never invent statistics: landing numbers must come from the API or from a cited source in `docs/research/INDIA_PROBLEM.md`, otherwise label them illustrative.
- Shelters are "unverified candidates" unless the API says verified. Show the evacuation disclaimer wherever a cone or route appears. The product is decision support, not an order.
- Free tools and free fonts only; attribute data sources (NASA FIRMS, Copernicus, ESA WorldCover, OpenStreetMap, etc.) in the footer and About page.

## How to work and report
Follow the milestones M0 to M7 in the plan, running `npm run lint`, `npm run test`, `npm run build` and the Playwright suite at the end of each milestone, fixing failures before moving on. Test against the real local backend using the demo users (`citizen1`, `field1`, `viewer1`, `official1`, `authority1`); their passwords are in `backend/auth.py` and must never be printed in the UI. Keep a running `web/PROGRESS.md` with what is done, what is verified, and what is not. At the end give: how to run it, screenshots at 360, 768 and 1440 px, the test results, and an honest list of anything unfinished or unverified.
