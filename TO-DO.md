# TO-DO

> Status: this project is currently a proof of concept. The core marketplace
> (auth, listings, search, cart, image uploads, admin) works. The items below
> are not built yet.

## Transactional email (Resend)

> `RESEND_API_KEY` already lives in `backend/.env`. These hook into
> `RegisterView` in `backend/backend_app/views.py`.

- [x] Welcome email: on registration, send from `noreply@foxbodyswapmeet.com`
      (or similar) to the new user's email address.
- [x] Admin notification email: on registration, send to
      `sam@foxbodyswapmeet.com` announcing the new account (username + email).
      (Done as a weekly digest instead of one email per signup; see
      feature/weekly-signup-digest below.)
- [x] Verify `foxbodyswapmeet.com` as a sending domain in Resend (SPF/DKIM)
      so mail doesn't land in spam.
- [ ] Move slow external calls off the request path: send email asynchronously,
      and do the same for the synchronous AWS Rekognition moderation call in
      `check_image_moderation` (views.py) so a slow/failing third party can't
      break registration or listing uploads. Handle send/mod failures gracefully.
      (Welcome email currently sends synchronously after commit with a 5s/15s
      timeout; failures are logged and never break signup. Still to do: async.)

## Make it demoable

- [x] `.env.example` documenting every required env var (no real secrets).
      (backend/.env.example, chore/local-env; frontend/.env.example already existed)
- [ ] README quickstart that actually works from a clean clone.
- [x] Seed-data script so the site has listings to browse on first run (#46).
- [ ] Basic smoke tests (registration, create listing, add to cart) —
      `tests.py` is currently empty.

## Hardening & correctness (near-term)

> Concrete issues in the current code, not future features.

- [x] Registration bypasses password validation: `RegisterView` calls
      `make_password()` directly without running `AUTH_PASSWORD_VALIDATORS`, so
      weak passwords are accepted. Run `validate_password` in `UserSerializer`.
- [x] (fix/secret-key-and-login-throttle; DEBUG was already env-driven) Make `SECRET_KEY` and `DEBUG` env-driven and fail loudly in production.
      `SECRET_KEY` currently falls back to the literal `"your secret key"` and
      there is no explicit `DEBUG` setting in `settings.py`.
- [x] Add DRF throttling on `register/` — `ScopedRateThrottle` (5/hour per IP,
      `NUM_PROXIES=1` for Railway's proxy). Scoped to this view only, so the
      rest of the API (including `token/`) is unaffected.
- [x] (fix/secret-key-and-login-throttle: 20/hour per IP) `token/` (login) is still brute-forceable — no throttling on it yet.
- [x] Honeypot field on registration — hidden form field real users never
      fill in; rejects with a generic error if it's non-empty.
- [x] Cloudflare Turnstile on registration — frontend widget + backend
      `siteverify` check (stdlib `urllib`, fails closed). PR #28.
- [ ] Email verification before account activation: gate login (not just
      listing creation) on a confirmed email, to make bot/junk signups
      harmless rather than just harder. Recommended approach: a signed,
      expiring token (Django's `signing.TimestampSigner`) rather than a new
      DB model/migration, riding in the same Resend email as the welcome
      message. Explicitly out of scope for PR #28 (registration bot
      protection) — revisit separately.
- [ ] Refresh token is stored in `localStorage` (set in `LoginForm.jsx`), which
      is XSS-exposed. Consider httpOnly cookies, or document as a known risk.
- [x] (#49) Add pagination to `listing/` (no `DEFAULT_PAGINATION_CLASS` today) — the
      home page fetches every listing in one request.
- [x] (#49, #50) Extend search beyond title: `search_fields = ["title"]` only, so the
      "search by keywords" goal is half-built. Include description/keywords.

## Data model

> Schema changes that will get harder to make once there's real data.

- [ ] Prices are `IntegerField` on both `Listing` and `Cart` — no cents
      (`$19.99` is not representable). Move to `DecimalField(decimal_places=2)`
      or commit to storing integer cents everywhere.
- [ ] Cart items are denormalized copies (`cart_item`/`image_url`/`price` as
      plain fields) instead of an FK to `Listing` + a quantity. Carts go stale
      when a listing changes or is deleted, and there's no quantity or real
      order/transaction record. Model the cart as `FK(Listing)` + quantity.
- [ ] `Listing` is missing fields the product vision calls for: `keywords` and
      a category. (README lists these; condition has been added.)

## UI / Design

- [x] Listing detail page redesign: two-column card layout, prominent price
      badge, condition dot indicator (blue=New, green=Good/Great, amber=Fair),
      structured seller/condition info card, matching edit form card.
- [ ] Update responsive design for ListingDetail.jsx
- [x] Homepage listing cards: carry over price badge (green background) and
      condition dot indicator from the listing detail redesign for visual
      consistency across the browsing experience.

## Ops

- [x] (feature/health-check: GET /health/) Health-check endpoint for Railway.
- [ ] Error monitoring (e.g. Sentry) — there's no `LOGGING` config today and no
      visibility into production failures.

## Back burner

- [ ] Stripe payment integration / real checkout flow

## Not started

- [ ] Dispute / ticket system
- [ ] Seller ratings & feedback
- [ ] Transaction & shipping tracking
- [ ] Add field for email address on profiles
- [ ] Fix EditListing.jsx useEffect loop (dependency array should be [] not [listingDetail])

## Styling consistency (from Claude Code audit, Aug 4)

- [ ] Uncomment + populate GlobalStyles/Colors.jsx — root cause;
      hex values currently hand-duplicated across StyleCard,
      StyleCart, StyleListingDetail
- [ ] Create/Edit listing form parity — EditListing has a card
      wrapper, ListingForm (StyleCreateListing) has none
- [ ] Decide: fully off MUI, or keep it? ListingForm, ListingDetail,
      CartDetail still on MUI buttons; EditListing already migrated
      to styled-components (this is the destination, not the drift)
- [ ] EditListing button hexes #1976d2 / #c62828 are MUI defaults,
      not FBSM branding — resolves once Colors.jsx lands
- [ ] EditListing image preview — DEFER into multi-image work

## Email

- [x] Welcome email at account creation (done —
      feature/welcome-email branch, Resend + django-anymail)
- [x] Admin alert on new signup (done as the weekly signup digest,
      feature/weekly-signup-digest)

## Multi-image listings

- [ ] ListingImage model (FK to Listing, order field), data-migrate
      existing Listing.image rows, then drop the field
- [ ] Rekognition loop + max image count (~6-8)
- [ ] Thumbnail strip first, lightbox (native <dialog>) second
- [ ] Create flow first, edit flow as separate PR

## Profile page

- [ ] Iconography pass: decide whether to install @mui/icons-material (or use inline SVGs) and add icons to Seller Tools buttons + elsewhere
- [x] Profile page redesign (feature/profile-redesign): welcome panel,
      equal-height Current Information + Seller Tools panels, view/edit
      modes with Cancel/Save, active listing count, phone-width layout
- [x] Shared Toast no longer hidden under the site header
- [ ] Format birthdate for display (currently raw 1990-05-17)
- [ ] Decide whether "Save changes" with no edits should just close edit
      mode instead of showing the "No changes to save." error toast

## Listing detail

- [x] Edit listing in place (feature/listing-detail-edit-in-place): owner
      Edit/Delete buttons, prefilled form in the right column, Replace photo
      under the image, changed-fields-only PATCH
- [x] Delete confirmation Dialog (replaces window.confirm), with a
      "was deleted" toast on /profile
- [x] Detail card stacks on phones; removed the unlinked /editlisting/:id/ route
- [ ] Preview the replacement photo before saving
- [x] Add to Cart shows "Added to your cart!" before the request finishes,
      even if it fails; move it to the shared Toast after a successful response

## Session expiry & auth (fix/session-expiry)

- [x] utils/apiFetch.js: Bearer header, silent refresh on 401 with a single
      shared in-flight refresh, saves rotated refresh token, retries once
- [x] utils/jwt.js isTokenExpired (decode only, no library)
- [x] Expired session: clear auth, redirect to /login?next=…, "Your session
      expired" Toast, return to the original page (relative paths only)
- [x] AuthContext is the source of truth (navbar, home, logout); checks
      tokens on load and signs out quietly if the refresh token is dead
- [x] All authenticated calls use apiFetch; Add to Cart and cart removal
      show success/error Toasts (resolves the "Added to your cart!" item
      under Listing detail); login alert() replaced with the error Toast
- [x] Access token lifetime 2 days -> 30 minutes (refresh stays 10 days)
- [ ] Consider httpOnly-cookie JWT storage instead of localStorage (XSS
      hardening) — larger backend/CORS change, separate PR
- [x] (fix/required-fields-and-route-guards) Logout with an expired access token can't blacklist the refresh token
      (/logout/ requires auth); refresh first, or let /logout/ accept just
      the refresh token
- [x] (fix/required-fields-and-route-guards) Route guards: signed-out visitors on /profile, /cart, /createlisting
      see empty states instead of being sent to /login?next=…
- [ ] A network error during refresh logs the user out; consider keeping
      the session and showing a "Couldn't reach the server" Toast instead

## Homepage on phones (feature/home-mobile-signed-out)

- [x] Fix home row alignment: transient $justify prop (was rendering
      [object Object]) and a 24px gap between welcome text and login form
- [x] Compact signed-out welcome card on phones (<=640px): headline,
      one-line tagline, Log In / Register buttons, How it Works / About Us
      links; long welcome text + login form hidden there via media queries
- [x] "Current Listings" heading row with a listing count on phones
- [x] Homepage welcome paragraph moved into the About Us intro
- [x] Compact 2-column listing grid on phones (shared Card component) — separate PR
- [ ] Shrink the logo banner on phones (about 180px above the welcome card)
- [ ] Signed-in phone homepage still shows the long welcome text; first
      listing starts around 790px. Consider a short signed-in header instead

## Listing grid on phones (feature/listing-grid-2col)

- [x] Shared ListingCard component for home, search, and Your Listings
      (Your Listings now gets the hover shadow too)
- [x] 2-column listing grid at <=640px on all three pages
- [x] Compact phone cards: square photos, titles up to 2 lines, price
      stacked above condition, tighter spacing
- [ ] Search page crashes if the search request fails: listingSearch stays
      undefined and the "No data found" check reads listingSearch.length

## Landscape phones and tablet widths (fix/landscape-phone-layout)

- [x] Listing grid at 641–1023px: minmax(220px, 1fr) instead of
      minmax(280px, 400px), so tablets and landscape phones get 3 columns
      instead of one 400px column (home, search, Your Listings)
- [x] Shared breakpoints (GlobalStyles/breakpoints.js): phone, compactHome
      (portrait phones OR short landscape screens), navMenu
- [x] Compact signed-out welcome card on landscape phones too (centered,
      max 560px); heading row with listing count on landscape phones
- [x] Homepage welcome text + login side by side down to ~860px, then
      stacked with the login card centered (was stuck on the left when the
      row wrapped, up to ~1100px wide)
- [x] Shrink the logo banner on phones, portrait and landscape
      (137/187px -> 86px)
- [x] Nav collapses to the hamburger menu up to 1023px (was 768); the
      signed-in links ran off the screen at 844
- [ ] Long usernames can still overflow the desktop nav at ~1024–1070px;
      cap the username link's width with an ellipsis
- [ ] Desktop nav is 57px tall but the page reserves 50px for it (7px
      overlap, hidden by the banner padding)
- [ ] npm run lint fails on routes/home.jsx:52 (unescaped ' in '79-'93),
      already on main
- [ ] Check landscape on a real iPhone (notch safe areas narrow the
      usable width)

## Local backend/.env holds prod secrets (next, after the signup digest)

- [x] backend/.env has the prod DB password, prod AWS keys, and the prod
      Resend key, and settings.py loads it, so any bare manage.py command
      (runserver, migrate, shell, send_signup_digest) hits production unless
      the dev.sh / CLAUDE.md overrides are exported. .env is gitignored, so
      Railway never reads it; prod gets its values from Railway Variables.
- [x] Before changing anything: confirm every value is set in Railway
      Variables, and save a copy of the prod secrets in a password manager
- [x] Rewrite backend/.env with local values: local DATABASE_URL, blank AWS
      keys, a throwaway dev SECRET_KEY, no RESEND_API_KEY
- [x] Use `railway run <command>` for deliberate one-off prod commands
      (documented in CLAUDE.md)
- [x] Update CLAUDE.md's "DO NOT hit the prod database" section and dev.sh
      comments to match (overrides become a backstop, not the only guard)
- [x] (deleted in the Railway dashboard, Dec 18) Remove the unused PROFILE_NOTIFICATION_EMAIL variable from Railway
      (leftover from feature/profile-email-notifications; no code reads it)
- [x] (fix/required-fields-and-route-guards) RENDER_EXTERNAL_HOSTNAME block in settings.py (duplicated, from the old
      Render hosting) can be deleted

## Weekly signup digest (feature/weekly-signup-digest)

- [x] Profile.signup_digest_sent_at (null = not reported yet); migration 0034
      backfills existing profiles so the first digest lists only new signups
- [x] send_signup_digest email + templates: new accounts oldest first, with
      state, signup time (ET), profile fields filled, listing count, admin
      link; site totals; still sends on zero-signup weeks
- [x] `manage.py send_signup_digest` command: stamps only the profiles it
      emailed, after a successful send; a failed send stamps nothing and
      exits non-zero; --dry-run prints and stamps nothing
- [x] SignupDigestTests (stamping, zero-signup week, activity counts, send
      failure, dry run, HTML escaping)
- [x] Railway signup-digest cron service: `0 13 * * 5` (Fridays 13:00 UTC),
      start command `python manage.py send_signup_digest`, variables
      DATABASE_URL, SECRET_KEY, RESEND_API_KEY, SEND_REAL_EMAIL
- [x] After merge + web deploy: `railway cron run`, confirm the run completes
      and the email arrives
- [x] Sign up a test account, trigger a run (it's listed), trigger again
      ("No new signups this week")
- [ ] First scheduled Friday: email arrives and reads well on a phone
- [ ] welcome.txt autoescapes like HTML, so a username with & or < shows as
      &amp; / &lt; in the plain-text welcome email (wrap it in
      {% autoescape off %} like signup_digest.txt)

## Register button stuck disabled (fix/turnstile-explicit-render, #42)

- [x] Turnstile implicit mode scanned the page once, before React mounted the
      register form, so the widget never rendered and nobody could sign up.
      Now loaded with render=explicit and rendered from RegisterForm
- [x] Re-disable the button on expired/error; reset the widget after a failed
      submit (tokens are single-use)
- [ ] Find out how long signups were blocked (compare recent date_joined
      values with when Turnstile was added)

## Log in automatically after registering (feature/register-auto-login)

- [x] /register/ returns the same tokens as /token/ (built only after
      validation, Turnstile, and save succeed), with tests
- [x] startSession() in utils/session.js, shared by LoginForm and RegisterForm
- [x] RegisterForm: save the session, load /profile/; falls back to /login if
      the response has no tokens; no more alert()
- [x] Profile page: new users land in the edit form with a welcome toast and
      "Welcome, <name>!"
- [ ] The welcome toast closes after 4s like every toast; it's long enough
      that a slower reader may miss it (consider a longer duration for it)

## Logo banner and nav shift between pages (fix/layout-auto-margins)

- [x] Logo banner and Main use margin: 0 auto, so flex auto margins no longer
      split a short page's leftover height and move the logo
- [x] Main uses flex: 1 0 auto instead of min-height: calc(100vh - 500px), so
      the footer sits at the bottom of short pages without a magic number
- [x] scrollbar-gutter: stable on html, so classic scrollbars no longer shift
      the nav and centered content sideways between pages
- [ ] Known tradeoff: with classic scrollbars, short pages show a 15px pale
      strip beside the nav and footer (accepted; revisit if it bothers anyone)

## Dev seed data (chore/dev-seed-data)

- [x] `manage.py seed_dev_data`: 25 users, about 120 listings with placeholder
      images, cart items, and a `seed_demo` login, reproducible from --seed
- [x] Refuses to run unless on foxbody_local on a local host with DEBUG on;
      no --force
- [x] --flush / --flush-only remove only @seed.example.com users and their
      image files; re-running without --flush is blocked
- [x] --images-dir for real photos; images skipped if storage is S3
- [x] SeedDevDataTests, CLAUDE.md and README docs

## Found while testing with seed data

- [x] BUG: /cart at phone width pushed Remove off-screen, and body's
      overflow-x: hidden meant you couldn't scroll to it. Fixed with
      align-items: stretch at <=768px (fix/cart-phone-overflow), and cart
      titles now wrap to 2 lines at that width
- [ ] Cart titles are still tight around 769-900px, where the checkout panel
      stays beside the items and titles stay on one line (about 115px at 769)
- [ ] A listing with no image renders a broken <img> with no source; needs a
      fallback (only "Bob spoof attempt" locally, but the API allows it)
- [ ] "Your Listings" empty state just says "No data found"; a friendlier
      message with a link to create a listing would help new sellers
- [x] Listing has no created date or default sort order, so the homepage order
      is whatever Postgres returns; needed before sorting or pagination
- [x] Listing display ideas from browsing with fuller data (to be added)

## Listing fields: Category, Fits, owner-only dates (feature/listing-category-fits)

- [x] Category and Fits on listings, required to save, blank means "Not set"
- [x] created_at (real posting date, null for older listings) and bumped_at
      (drives "Newest"), both returned only to the listing's owner
- [x] Create and edit forms share CategoryField and FitsField, with inline errors
- [x] Cards drop the seller line and show category + fit tag; phone card puts price
      and condition on one row
- [x] Listing age on Your Listings and the owner's detail page, amber at 60+ days
- [x] Prices show commas everywhere, including cart totals
- [x] Seed data has realistic categories, fits, and dates, and seed_demo shows
      every state
- [ ] Paid listing bump (future): ListingBump model (listing, user, amount, payment
      id, created_at), a bump endpoint that sets bumped_at = now, a once-per-7-days
      limit, Stripe checkout, maybe a 'Bumped' badge. bumped_at is already in place
      and drives Newest sorting.
- [x] Default sort order still isn't applied: the older "no created date or default
      sort order" item above is half done, and the sort comes in PR 2
- [ ] Age text wraps to 2-3 lines on phone Your Listings cards ("Listed Oct 2, 2025
      · 400 days ago"); consider shorter wording there
- [x] (fix/required-fields-and-route-guards) The listing forms don't require title, price, or description, and those
      model fields are null=True, so the API may accept them empty; worth checking
- [ ] Add PropTypes or turn off react/prop-types: new listing components add to the
      lint errors that chore/lint-cleanup is working through

## Listings API pagination and filters (feature/listings-api-filters)

- [x] /listing/ is paginated: 24 per page, page_size up to 100, listing view only
- [x] Filters: q, min_price, max_price, condition, category, fits, state, user
- [x] ordering: -listed (default), listed, price, -price, with -id as the tie-breaker.
      This finishes the older "no default sort order" item
- [x] Sorting by created_at is rejected, which closes a small leak of owner-only dates
- [x] Your Listings asks for one seller instead of filtering in the browser
- [x] Homepage shows only the newest 100 until PR 4 (see TODO(PR 4))
- [ ] Your Listings shows at most 100 for a seller with more; needs pagination
      controls if anyone gets there
- [ ] Listing detail URLs also run the filters, so /listing/5/?fits=aero can 404.
      Nothing does this today

## Brand (feature/listing-brand)

- [x] Brand table managed in the Django admin, starting with 37 brands, with
      case-insensitive unique names and slugs for URLs
- [x] Admin actions: approve, and merge with a confirmation page
- [x] GET /brands/, POST /brands/suggest/ (pending, 5 per user), ?brand= filter, and
      q searches brand names
- [x] Brand field on the create and edit forms, with "Add …" for unlisted names
- [x] "Brand · Category" on cards (two lines below desktop) and Brand on detail
- [x] Seed data has brands, some unbranded, and two pending
- [x] (the Friday digest now lists them every week until handled) Review pending brands regularly: a seller at 5 pending can't suggest more
- [ ] A listing posted in the instant after choosing "Add …" can save with no brand;
      consider disabling Post Listing while a suggestion is saving
- [ ] Sellers aren't told when a suggested brand is approved or merged
- [x] (feature/digest-pending-brands) Add pending brands to the Friday digest email: how many are waiting, their
      names, and a link to the admin filtered to pending

## Browse page (feature/browse-page)

- [x] /browse with filters, sort, active tags and pagination, all kept in the URL
- [x] Desktop sidebar applies immediately; phone and tablet drawer uses a draft and
      shows the matching count
- [x] Navbar search lands on /browse with a fresh search, and old /search URLs
      redirect
- [x] BUG: typing in the navbar search jumped to the homepage on every keystroke
- [x] BUG: Your Listings crashed the profile page when the API rejected the session
      (from the pagination PR)
- [x] BUG: the Browse link pushed the signed-in nav off screen around 1024-1100px
- [ ] Remember the visitor's 'Fits my car' choice (localStorage) and preselect it on
      /browse — later.
- [ ] A very long username could still crowd the nav just above 1024px
- [ ] Keyword placeholder says "Title or description" but it also searches brands
- [ ] Brand dropdown options use MUI's default font rather than Work Sans
- [ ] Direct links to old search URLs with a dot, like /search/5.0, show a blank page
      on the Vite dev server. Netlify should serve them via _redirects; unconfirmed

## Homepage Fresh Listings (feature/home-fresh-listings)

- [x] Homepage shows the newest 12 (8 on phones) with Browse all links, replacing
      the older "homepage shows all listings / pagination" need
- [x] Brand · Category wraps to two lines at every width
- [ ] Consider two-line titles on desktop: four columns cut off long titles sooner

## Ideas for later

- [ ] Support multiple photos on a listing

## Text pages on phones (fix/text-pages-mobile)

- [x] About Us and How it Works ran edge to edge on phones: Text gets a 16px
      side gutter (desktop line length unchanged; the homepage welcome opts out
      with $gutter={false})
- [x] Phones: lists indent 20px instead of 40px (nested too) and h2 is 20px
- [ ] Logout page h1 is the global 3.2em; invisible today because /logout
      redirects to / right away, but would be huge on a phone if it ever stays
- [ ] routes/howitworks.jsx has an unused Text import (and aboutus.jsx a
      commented-out one); tidy up with the lint cleanup

## Required fields, route guards, logout fix (fix/required-fields-and-route-guards)

- [x] API requires title (up to 100 chars), description (up to 250) and a
      whole-dollar price from $1 to $1,000,000, on create and on the value a
      PATCH would leave; readable 400s like Category/Fits
- [x] Create and edit forms mark title, price and description required, with
      matching min/max/step/maxLength (browser convenience; the API enforces)
- [x] RequireAuth layout route: signed-out visitors on /profile, /cart and
      /createlisting go to /login?next=… and come back after logging in
- [x] /logout/ takes the refresh token alone, so an expired access token no
      longer leaves the refresh token usable
- [x] Removed the duplicated RENDER_EXTERNAL_HOSTNAME blocks from settings.py
- [x] (chore/listing-fields-not-null, migration 0039) Make Listing title/price/description non-null (after checking prod for
      nulls with the SELECT from this PR), in its own PR with a migration.
      Prod checked Dec 18: 10 listings, no nulls or blanks, none over the new
      limits, so the migration is safe. Plan to also set max_length=100 on title.
- [ ] A title of only spaces gets past the browser (required counts spaces);
      the API catches it, so only add a pattern if it ever matters
- [ ] An older listing with no saved description can't be edited until the
      seller adds one; fine, but watch for confused sellers

## Phone menu closes after navigating (fix/mobile-menu-close)

- [x] BUG: the phone menu stayed open over the new page after tapping a link
      (NavBar lives in the root layout, so menuOpen carried over); it now
      closes on any URL change: menu links, logos, search, Back, redirects
- [x] Tapping the current page's link closes it too (one click handler on
      the menu list)
- [x] Hamburger button has aria-expanded / aria-controls; Escape closes the
      menu and returns focus to the button; tapping outside closes it

## Listing fields NOT NULL (chore/listing-fields-not-null)

- [x] Migration 0039: title, price and description NOT NULL, title
      varchar(100); no default on purpose, so a stray null fails loudly
- [x] Tests that needed null or over-long rows removed or switched to an
      empty description
- [ ] filters.py still sorts price with nulls_last; harmless now that price
      can't be null, could be simplified someday

## Pending brands in the Friday digest (feature/digest-pending-brands)

- [x] Digest lists every pending brand, oldest first: suggester, when, listing
      count, admin link, plus "Approve or merge them all" (admin filtered to
      pending); text and HTML, light and dark mode
- [x] Subject adds "N brands to review" only when some are waiting
- [ ] After merging, confirm the signup-digest cron service picked up the new
      code before Friday 13:00 UTC (it may not redeploy with the web service)

## Secret key and login throttle (fix/secret-key-and-login-throttle)

- [x] With DEBUG off, settings refuse to start if SECRET_KEY is missing or a
      placeholder ("your secret key", .env.example's); DEBUG gets a local key
- [x] token/ throttled to 20 attempts an hour per IP, with a plain "Too many
      login attempts. Please wait N minutes" message that LoginForm shows
- [ ] Throttle counters are in-memory (one gunicorn worker): a redeploy
      resets them. Move to a shared cache only if we add workers or servers
- [ ] Consider a per-username throttle only alongside a way to unlock (it
      lets anyone lock an account out), e.g. after email verification exists

## Health check (feature/health-check)

- [x] GET /health/: 200 after SELECT 1, 503 with no details if Postgres is
      down; plain Django view, no auth, no-store; healthcheck.railway.app in
      ALLOWED_HOSTS
- [ ] After this deploys: web service → Settings → Healthcheck Path
      `/health/` (not on signup-digest), then watch the next deploy pass it
- [ ] Error monitoring (Sentry or at least a LOGGING config) would show the
      health check's logged database errors; see the Ops item above

## Up next (paused Dec 23, after the health check PR)

- [ ] Set Railway's Healthcheck Path once this is live (item above)
- [ ] Confirm the signup-digest cron ran Friday Dec 25 with pending brands
- [ ] Prod checks: direct /search/5.0 links, an expired session on /profile,
      and the Filters panel on a phone
- [ ] Redo chore/lint-cleanup on fresh main
- [ ] TO-DO tidy pass: several open items point at code that's since changed
