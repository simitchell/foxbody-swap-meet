# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A marketplace for buying/selling parts for 1979–1993 ("Fox body") Mustangs —
"for enthusiasts, by enthusiasts." Proof-of-concept stage: auth, listings,
search, cart, image uploads, and Django admin work; payments, disputes, ratings,
and shipping are not built yet (see `TO-DO.md`).

Two deployable pieces in one repo:
- `backend/` — Django 4.2 + Django REST Framework API (Python 3.12)
- `frontend/` — React 18 SPA built with Vite, MUI, and styled-components

Production: frontend on Netlify (`foxbodyswapmeet.com`), backend on Railway
(`finalproject-production-bb8b.up.railway.app`), media on S3.

## Commands

### Backend (run from `backend/`)
The venv lives at `backend/venv` (gitignored). Use `venv/bin/python`.
```bash
venv/bin/python manage.py runserver 8000
venv/bin/python manage.py migrate
venv/bin/python manage.py makemigrations
venv/bin/python manage.py test                 # uses backend/.env's local DB (see below)
venv/bin/python manage.py createsuperuser
```

### Frontend (run from `frontend/`)
```bash
npm install
npm run dev        # Vite dev server on :5173, auto-loads .env.development
npm run build
npm run lint       # eslint, --max-warnings 0
```

### Local full-stack testing — DO NOT hit the prod database
With `DEBUG` off, `settings.py` refuses to start (ImproperlyConfigured) when
`SECRET_KEY` is missing or a known placeholder; with `DEBUG` on it uses a
throwaway local key.
`settings.py` loads `backend/.env`, which holds **local-only** values (as of Nov
2026): the local `foxbody_local` Postgres, blank AWS keys (uploads go to local
`mediafiles/`), `SKIP_IMAGE_MODERATION`, Cloudflare's always-pass Turnstile test
secret, and no Resend key (emails print to the console). So a bare `manage.py`
command is safe. Production values live only in Railway Variables, never in a
local file; use `railway run <command>` for a deliberate one-off prod command.
New machine: `cp backend/.env.example backend/.env` and fill in the two `<...>`
placeholders. **Never put prod secrets back into `.env`**: a prod `DATABASE_URL`
or `DB_*` there would point every local command (`migrate`, `shell`,
`send_signup_digest`) at the production database.
```bash
venv/bin/python manage.py migrate
venv/bin/python manage.py runserver 8000
```
`dev.sh` also exports the local overrides (`DATABASE_URL`, `DEBUG`, blank
`AWS_ACCESS_KEY_ID`, `SKIP_IMAGE_MODERATION`) as a backstop; shell exports beat
`.env` (django-environ only fills unset variables).
`npm run dev` reads `.env.development`, which points `VITE_API_BASE_URL` at
`http://127.0.0.1:8000`, so the local UI talks to the local backend automatically.
Don't `git stash` while `runserver` is up: the auto-reloader can restart on the stashed
(settings-less) files and leave the server in a broken state.

### Seeding local data
`manage.py seed_dev_data` fills the local DB with believable users, profiles,
listings with placeholder images, and cart items. Run from `backend/`:
```bash
venv/bin/python manage.py seed_dev_data                     # 25 users, about 120 listings
venv/bin/python manage.py seed_dev_data --flush             # delete seeded data, then re-seed
venv/bin/python manage.py seed_dev_data --flush-only        # delete seeded data and stop
venv/bin/python manage.py seed_dev_data --users 40 --seed 7
venv/bin/python manage.py seed_dev_data --images-dir PATH   # use real photos as listing images
venv/bin/python manage.py seed_dev_data --unstamped         # leave them unreported, to test the digest
```
- Every seeded user has the password `foxbody-dev-123`; `seed_demo` is the known login.
- **It refuses to run** unless the database is `foxbody_local` on a local host with
  `DEBUG` on, and it deliberately has no `--force`. Never run it against production.
- Seeded users are found by email domain (`@seed.example.com`), so `--flush` can't
  touch other accounts, including plain `@example.com` ones like `alice` and `bob`.
- Profiles, listings, and cart items cascade from the user. `--flush` also deletes the
  seeded listings' image files. One leftover: a cart item on a *non-seeded* account
  copied from a seeded listing stays behind with a broken image.
- It writes directly through the ORM, so it skips the welcome email and Rekognition.
  If storage is S3 (an exported `AWS_ACCESS_KEY_ID`), it skips images entirely.
- Data lives in `backend_app/seed_data.py`; the same `--seed` picks the same data.

## Architecture

### Backend
- Single Django app: `backend_app`. All URLs are defined in
  `backend_project/urls.py` (no per-app `urls.py`).
- Models (`models.py`): `Listing`, `Cart`, `Profile`. Uses Django's built-in
  `User` for auth. A `post_save` signal auto-creates a `Profile` for every new
  `User`. Note the `Cart` FK field is named `user_id` (it holds a User instance,
  not an int) — a migration-history artifact; preserve the name.
- Listing `category` and `fits` are `TextChoices`, stored as short slugs. Blank
  means "Not set": older listings stay visible, and the serializer requires both
  to save, on create and on any edit (it checks the value the listing would end
  up with, so a PATCH of only the price on a Not-set listing gets a 400). The
  response also has read-only `category_label` and `fits_label`. Title (100
  chars), description (250) and price (whole dollars, $1 to $1,000,000) are
  required the same way. The database also has them NOT NULL and title as
  `varchar(100)` (migration 0039); the other limits and the messages live only
  in the serializer, and an empty description is still possible in the DB.
- Listing dates, on purpose two fields: `created_at` is when it was first posted
  and never changes (null for listings from before Nov 2026, never an invented
  date). `bumped_at` is what "Newest" sorts by; a future paid bump will set it to
  now, so a bump can't rewrite a listing's real age. Both are read-only in the API
  and `ListingSerializer.to_representation` only returns them to the listing's
  owner. The create view sets both from one timestamp so they start out equal.
- API surface: DRF `DefaultRouter` registers `cart/`, `listing/`, `profile/`
  ViewSets. Standalone paths: `register/`, `token/`, `token/refresh/`, `logout/`,
  `cart/item/<pk>/` (delete). `profile/` and `cart/` use `user_id` as the lookup
  field and `get_queryset` filters to the requesting user.
- Auth: SimpleJWT. `CustomTokenObtainPairSerializer` adds `userId`, `username`,
  and `name` to the token response. Logout blacklists the refresh token. Access
  token lives 30 minutes, refresh 10 days, with rotation + blacklist-after-rotation
  (each refresh issues a new 10-day refresh token, so it's an idle timeout). The
  short access lifetime relies on the frontend's automatic refresh (`apiFetch`).
  `RegisterView` logs the new user in: its 201 response adds the same `access`,
  `refresh`, `userId`, and `username` as `/token/`, built with
  `CustomTokenObtainPairSerializer.get_token` (only after validation, Turnstile,
  and save succeed). `LogoutView` takes only the refresh token (`AllowAny` with
  `authentication_classes = []`, since SimpleJWT 401s an expired Bearer header
  even on `AllowAny`), so logout still blacklists it after the access token dies.
  Throttles are per view and per IP (`NUM_PROXIES=1` for Railway's proxy), in
  `DEFAULT_THROTTLE_RATES`: `register/` 5/hour, `token/` 20/hour (every
  attempt counts; per IP so nobody can lock a seller out). Counters live in the
  in-memory cache, so a restart resets them; tests that hit these views call
  `cache.clear()` in `setUp`.
- `GET /listing/` is paginated and filtered, by `ListingPagination` and
  `ListingFilter` (`filters.py`, using django-filter), on that view only. The
  response is `{ count, next, previous, results }`; a page past the end is a 404,
  and an invalid value is a 400 keyed by the parameter.

  | Param | Meaning |
  |---|---|
  | `q` | Every word must appear in the title, description, or brand name, any case |
  | `min_price`, `max_price` | Inclusive, whole dollars |
  | `condition`, `category` | Repeatable, matches any |
  | `brand` | Repeatable approved-brand slugs, matches any; a pending or unknown slug is a 400 |
  | `fits` | `four_eye` or `aero` also return `all`; `all` returns only `all`; Not set never matches |
  | `state` | The seller's two-letter state, from their `Profile` |
  | `user` | The seller's user id |
  | `ordering` | `-listed` (default), `listed`, `price`, `-price` |
  | `page`, `page_size` | 24 per page, `page_size` up to 100 |

  `listed` is a public alias for `bumped_at`, so URLs never name the field. Never
  add `created_at` to the orderings: sorting by it reveals owner-only dates. Every
  ordering ends in `-id` so pages can't shuffle. Add new sorts to
  `LISTING_ORDERINGS`.
- `Brand` is a table managed in the Django admin, so a new brand needs no deploy.
  `Listing.brand` is optional and uses `PROTECT`; to remove a brand in use, run the
  admin's **Merge into…** action. Never add brands by editing migration 0038: it
  won't run again. `GET /brands/` is public and lists approved brands with
  `listing_count`, unpaginated. `POST /brands/suggest/` (signed in) returns a brand
  with that name if one exists (any case, extra spaces ignored), and otherwise
  creates it pending, capped per user. Pending brands show on listings that use
  them but not in `/brands/` or the `brand` filter. Listings write `brand` by slug,
  with read-only `brand_name`.
- Permissions: per-view. `ListingViewSet` uses `IsAuthenticatedOrReadOnly` +
  custom `IsOwnerOrReadOnly` (owner-only writes, public reads). There is **no**
  global `DEFAULT_PERMISSION_CLASSES` — every view sets its own, so check
  permissions explicitly when adding views.
- Media: `image_url` on `Listing` is an `ImageField`. Storage is environment-
  switched in `settings.py` — S3 (`django-storages`) when `AWS_ACCESS_KEY_ID` is
  set, local `mediafiles/` otherwise. On listing create/update, uploaded images
  run through `check_image_moderation` (AWS Rekognition); flagged images raise a
  `ValidationError`.
- Admin user impersonation: `django-hijack` is installed (`hijack` +
  `hijack.contrib.admin` apps, mounted at `hijack/` in `urls.py`). Lets staff
  "log in as" another user from the Django admin to reproduce their view.
  `HIJACK_ALLOW_GET_REQUESTS = True` is set, which relaxes the default
  POST-only/CSRF protection — convenient but a known weakening; keep this admin-
  only.
- Static files: `WhiteNoise` serves Django's own static assets (admin CSS/JS,
  DRF browsable API) in production, since Railway has no separate static server.
  It's the `whitenoise.middleware.WhiteNoiseMiddleware` (placed right after
  `SecurityMiddleware`) plus `STATICFILES_STORAGE =
  CompressedManifestStaticFilesStorage`, which serves compressed, hashed files
  from `STATIC_ROOT` (`staticfiles/`). The Procfile runs `collectstatic` on
  deploy to populate it. WhiteNoise only handles `static/`; user-uploaded media
  still goes to S3.

### Frontend
- `src/main.jsx` defines all routes via `createBrowserRouter`; `routes/` files are
  thin wrappers that render the real UI in `components/`.
- **All API calls must import `API_BASE_URL` from `src/config.js`** — never
  hardcode the backend URL. `config.js` reads `VITE_API_BASE_URL` and falls back
  to the prod Railway URL.
- Auth tokens are stored in `localStorage` (`access_token`, `refresh_token`,
  `username`, `userId`), saved only by `utils/session.js#startSession`, which
  both `LoginForm` and `RegisterForm` call before a full page load. After a
  successful signup `RegisterForm` sets a one-shot `just_registered`
  `sessionStorage` flag and loads `/profile/`, which reads and clears it to open
  the edit form with a welcome toast. **`AuthContext` is the
  source of truth for UI auth state**: read `isAuth` / `username` / `logout` from
  `useAuth()` (the provider wraps everything in `routes/root.jsx`), never check
  `localStorage` for a token to decide if someone is signed in. On mount it
  decodes the tokens (`utils/jwt.js`, decode only, not verify): if the refresh token is
  missing or expired, the visitor is signed out quietly. If only the access token
  expired, it refreshes in the background. Pages that need an account sit under
  the `RequireAuth` layout route in `main.jsx`, which sends signed-out visitors
  to `/login?next=…` (no "session expired" toast); add new ones there.
- **Authenticated requests go through `utils/apiFetch.js`**: `apiFetch(path,
  options)` adds `API_BASE_URL` and the Bearer header, sets JSON Content-Type
  for string bodies (never for FormData), and returns the `Response`. On a 401
  it calls `/token/refresh/` once (a single shared in-flight refresh, because
  rotation + blacklist makes parallel refreshes with the same token fail),
  stores the new access **and** refresh tokens, and retries once. If refresh
  fails, `utils/session.js#handleSessionExpired` clears auth and does a full
  redirect to `/login?next=…`, where `LoginForm` shows "Your session expired"
  and returns the user to `next` (relative paths only, to block open redirects).
  Public GETs (listings, search) stay on plain `fetch` with no token: SimpleJWT
  401s a bad token even on public endpoints, which would bounce browsing users
  to login. `/token/`, `/token/refresh/`, `/register/`, and the logout call
  don't use `apiFetch`.
- User feedback: use the shared `components/Toast.jsx` (MUI Snackbar) and
  `utils/apiErrorMessage.js`. After a redirect, pass the message via
  `navigate(path, { state: { toast } })`; `ListingDetail` and the profile page show it.
  The detail route renders only `ListingDetail`, which owns the listing and an
  `isEditing` flag and swaps its right column for the prop-driven `EditListing` form
  (`listing`/`onSaved`/`onCancel`). Saves PATCH only the changed fields and update
  the listing from the response, with no refetch.
- Listing cards (`ListingCard`) show "Brand · Category" and a `FitTag` (colors and
  labels in `utils/fitment.js`), not the seller; the seller and state only appear
  on listing detail. Not-set listings show neither on cards, but the row keeps its
  height so grids line up. Prices go through `utils/formatPrice.js`.
- Both listing forms share `BrandField`, `CategoryField` and `FitsField`, with options and the
  inline checks in `utils/listingChoices.js`. Those values must match `Category`
  and `Fits` in `models.py`; there's no endpoint for them.
- Owner-only listing age: because the API only sends dates to the owner, owner
  views must fetch with a token. `DisplayUserListings` uses `apiFetch`, and
  `ListingDetail` does its public `fetch` and then a second `apiFetch` only if the
  viewer is the owner. `undefined` means no dates were sent; `null` means the
  listing is from before Nov 2026. Wording and the 60-day stale rule are in
  `utils/listingAge.js`. Only `/profile` passes `showListingAge`.
- `/browse` (`BrowsePage`) keeps every filter in the URL, under the listing API's
  param names, and `useSearchParams` is the only source of truth, so never copy
  filters into `useState`. That's what makes back, refresh, and shared links work.
  Helpers are in `utils/browseFilters.js`: `withChanges` drops `page` and leaves
  empty values and the default sort out of the URL. At 1024px and up, the sidebar
  applies each change immediately. Below that, `BrowseFiltersDrawer` edits a draft
  and only writes to the URL on "Show N results". A 404 for a page past the end
  drops `page`, and a brand slug that's no longer listed gets dropped quietly,
  because the API would 400 on it.
- Navbar search goes to `/browse?q=term` and always starts fresh, dropping other
  filters. Old `/search/...` URLs redirect there (`routes/searchredirect.jsx`).
- Styling: per-feature styled-components modules under
  `components/GlobalStyles/` (`Style*.jsx`), mixed with MUI components.

## Conventions & gotchas
- Migrations 0014–0024 are a long rename war on the Cart user field; don't try to
  "clean them up." Just add new migrations going forward.
- When adding a hostname, update `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, and
  `CORS_ALLOWED_ORIGINS` together. Exception: `healthcheck.railway.app` (the
  Host Railway's health checker sends) is in `ALLOWED_HOSTS` only, since it
  isn't a browser.
- `GET /health/` is Railway's health check (web service only, never the cron):
  a plain Django view, not DRF, so a bad Authorization header can't 401 it.
  It returns 200 after `SELECT 1`, or 503 with no details if Postgres is down.
  Keep it cheap and don't add S3/Resend checks: Railway polls it after deploy
  too and restarts a server that fails it.
- Email: `settings.py` uses django-anymail's Resend backend only when
  `SEND_REAL_EMAIL=true` and `RESEND_API_KEY` are set, else the console backend.
  Never key off the API key alone, so a stray key can't send real mail.
  `django-anymail` is pinned to 14.0 (15.x requires a newer Django than 4.2).
  Emails live in `emails.py` with templates under `templates/emails/`.
  `send_welcome_email` runs from `RegisterView` and swallows errors so signup
  never breaks.
- Weekly signup digest: `manage.py send_signup_digest` emails
  `SIGNUP_DIGEST_TO` a summary of profiles whose `signup_digest_sent_at` is
  null, then stamps exactly those profiles. It also lists every pending brand
  (oldest first, with an admin link filtered to pending) and adds "N brands to
  review" to the subject only when some wait; brands aren't stamped, so one
  repeats weekly until approved or merged. Unlike the welcome email it fails
  loudly: a send error stamps nothing and raises `CommandError`, so the people
  roll into the next digest. `--dry-run` prints and stamps nothing. It runs on
  a separate Railway cron service, `signup-digest` (`0 13 * * 5`, Fridays
  13:00 UTC; start command is the digest command, not the Procfile; variables
  `DATABASE_URL`, `SECRET_KEY`, `RESEND_API_KEY`, `SEND_REAL_EMAIL`). Never run
  it locally against the prod DB: it would stamp real users while the email
  only prints to your console. Set
  `BACKEND_URL=http://127.0.0.1:8000` locally if you want working admin links.
- Plain-text email templates (`.txt`) are still auto-escaped by Django; wrap
  them in `{% autoescape off %}` (HTML templates keep escaping on, never `|safe`).
