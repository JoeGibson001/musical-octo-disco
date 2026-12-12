# CLAUDE.md - Tastebud

This file gives Claude Code the context, decisions and conventions for building **Tastebud**, a self-hosted, mobile-first web app for watching vertical videos and judging them with Tinder-style swipes. Read this whole file before starting any work, and keep it up to date when decisions change.

This is a rebuild. The original Tastebud (previously named Verdict) was lost along with its source and design doc, so this file is now the source of truth. Where a detail below is marked **(assumed)**, it is a best guess. Raise it with Joe if it looks wrong rather than quietly changing it.

## 0. First run: set up git before anything else

At the start of the first session, before writing any code, check whether the repo is set up:

```powershell
git rev-parse --is-inside-work-tree
git config user.name
git remote -v
```

If it isn't a git repo, `user.name` isn't `JoeGibson001`, or `origin` isn't `https://JoeGibson001@github.com/JoeGibson001/musical-octo-disco.git`, **stop and ask Joe to run the setup**. Ask him for the email address to commit with, then give him this block with his email filled in, and wait until he confirms the push worked:

```powershell
cd "C:\Users\JoeGibson\Claude Code\Test"
git init -b main
git config user.name "JoeGibson001"
git config user.email "<email Joe gives you>"
git remote add origin https://JoeGibson001@github.com/JoeGibson001/musical-octo-disco.git
git add CLAUDE.md
git commit -m "Add CLAUDE.md"
git push -u origin main
```

Tell him that the first push opens a browser window, and he should sign in to GitHub as **JoeGibson001**. Git Credential Manager then keeps that sign-in for this repo only.

Joe runs these himself because the sign-in is interactive. Don't run them for him, and skip any step he has already done (e.g. drop `git init` and `git remote add` if they already exist; use `git remote set-url` if `origin` points somewhere else). Once he confirms, check again with the three commands above, then start Phase 1.

## 1. Purpose

Tastebud is Joe's video feed, used mainly for **recipe videos**. The importer pulls videos from sites such as YouTube by watching creators, tags and playlists, and the app plays them in a full-screen vertical feed.

- **Vertical scrolling** like TikTok or Reels: one full-screen video at a time, scroll up for the next.
- **Swipe right to like, swipe left to dislike.** A verdict moves to the next video.
- The feed shows **unwatched** videos ordered by **popularity on the source website**, with a slight lean towards what the user likes.
- Likes go into an automatic **Liked** collection. Users can also make their own collections and browse by **mood**.
- An **admin menu** manages the media library, tags, creators, sources, watches and users.

### Users and roles

| Who | Can do |
|---|---|
| **Guest** (not logged in) | Watch only: the popularity feed and moods, limited to the sources the admin has made visible to guests. No swiping, liking, collections or taste screen. |
| **User** (shown as "Standard") | Everything in the player: swipe, Favourites heart, collections, moods, taste screen. Sees only the sources visible to them. |
| **Requester** | Everything a user can do, plus the request panel (burger > Requests): import a URL, create and manage watches, **Follow** a creator from a video's info sheet (Joe, 8 Dec 2026; section 20), and "Fetch more" / "Watch" on a tag (Joe, 6 Dec 2026). Fetch more runs an instant import of the latest `REQUEST_IMPORT_LIMIT` (default 30) videos, built from the source's creator or tag URL suffix, on sources visible to them. |
| **Admin** | Everything a requester can do, plus the advanced admin page (`/admin`), limited to the sources they can see themselves (Joe, 7 Dec 2026): other sources' videos, recipes, tags, creators, watches, jobs and schedule are left out, and with videos off for them there are no Videos, Tags or Creators tabs. They manage only accounts (and the guest and new-user settings) that see nothing beyond their own reach, can't make super admins, can't add sources, and don't see the importer status or yt-dlp plugins. |
| **Super admin** | Everything, whatever their own visibility. Existing admins became super admins in v0.1.25; the first admin from env is one. There must always be at least one active super admin. |

- Accounts are **created by an admin** in the admin menu. There is no self sign-up.
- The first admin account is created from env (`ADMIN_USERNAME`, `ADMIN_PASSWORD`) on first start if no users exist.
- Everything user-specific (verdicts, views, scores, collections, moods, visibility) is keyed by `user_id`.

### Out of scope (for now)

- Self sign-up, social features, comments or sharing.
- Transcoding to multiple renditions or HLS/DASH. Videos are served as single MP4 files (section 9).
- Native Android or iOS apps. The PWA is the app.

## 2. Architecture

Two Docker services and one `docker-compose.yml`:

| Service | Job |
|---|---|
| `tastebud` | The web app: PWA front end, REST API, feed and ranking, scoring, collections, moods, admin menu, serving video files. |
| `tastebud-importer` | Separate app that downloads videos and metadata with `yt-dlp`, runs scheduled watches, refreshes popularity metrics, and registers videos with `tastebud`. Has its own API, which `tastebud`'s admin menu uses. |

They share a media volume. The importer writes files into it; `tastebud` only reads from it (apart from deleting files when an admin deletes a video, which goes through the importer API). The importer tells `tastebud` about videos through `tastebud`'s internal API (section 10), never by writing to its database.

## 3. Tech stack

| Area | Choice |
|---|---|
| Language | Python 3.12 for both services |
| Web framework | FastAPI |
| Front end | Plain HTML, CSS and JavaScript (ES modules), no build step and no SPA framework. Served as static files by FastAPI. Swipe and scroll gestures written with Pointer Events, not a gesture library. |
| PWA | Web app manifest, service worker caching the app shell (not videos), installable on Android and iOS, standalone display, portrait. |
| Database | SQLite (WAL mode) via SQLAlchemy 2.x, migrations with Alembic. Each service has its own database file. |
| Claude API | The official `anthropic` SDK (2.x, on `httpx2`) in the importer only, for date idea research (approved by Joe 11 Dec 2026; section 22). |
| Downloader | `yt-dlp` with plugin support (section 11), and `ffmpeg`, in the importer image. Plus **Deno** (copied from the official `denoland/deno:bin-<version>` image), the JavaScript runtime yt-dlp needs for full YouTube formats (approved by Joe 5 Dec 2026). |
| Scheduler | APScheduler inside the importer. |
| Auth | Local accounts, passwords hashed with argon2 (`argon2-cffi`), long-lived server-side session cookie (the phone should stay logged in). Service-to-service calls use shared bearer tokens from env. |
| Server | `uvicorn`, started with `--factory` (`app.main:create_app`). |
| HTTP client | `httpx` (FastAPI's test client, and calls between the services). |
| Dev tools | `pytest` and `ruff`, in `requirements-dev.txt` only. |

Vendor any front-end files into `static/vendor/`. No CDNs.

### Development workflow

- This PC has **no local Python**. Run checks inside Docker with `.\scripts\check.ps1` (builds a `dev` image per service, mounts the repo at `/src`, then runs `ruff format`, `ruff check` and `pytest`, both services side by side; about 2 minutes). Tastebud's tests copy a database migrated once per run (`tests/conftest.py`) and turn off the startup popularity refresh (`refresh_on_start`); `run_migrations` returns straight away when the database is already at the latest revision.
- Each Dockerfile has three stages: `base` (runtime deps), `dev` (adds dev deps) and `runtime` (the app). Build from the repo root, e.g. `docker build -f tastebud/Dockerfile .`.
- Both services use the package name `app`, an app factory `create_app(settings)` that stores settings, engine and sessionmaker on `app.state`, and run their Alembic migrations on start. Tests build an app per test with a temp DB.
- The local `.env` keeps data in git-ignored folders in the repo so Joe can see them (Joe, 5 Dec 2026): `TASTEBUD_DATA_PATH=./appdata/tastebud`, `IMPORTER_DATA_PATH=./appdata/importer` (plugins in `appdata\importer\yt-dlp-plugins`), `SECRETS_PATH=./appdata/secrets`, `MEDIA_PATH=./media`. The old named volumes (`tastebud_*`) are left as a backup. It also sets `COOKIE_SECURE=false`. It also holds a local-only test admin (`TEST_ADMIN_USERNAME` / `TEST_ADMIN_PASSWORD`) for browser testing.
- Front-end checks: the desktop app's built-in browser pane doesn't support service workers; check those in Chrome. `/static` is served with `Cache-Control: no-cache` so updates show at once.

## 4. Data model (tastebud)

Core tables (names indicative):

- `users`: id, username, password_hash, role (`superadmin` / `admin` / `requester` / `user`), is_active, created_at, last_login_at, experimental (section 19).
- `sources`: a **website** videos come from, e.g. YouTube. Fields: id, name, platform (matches the yt-dlp extractor key, e.g. `youtube`), base_url (e.g. `https://www.youtube.com`), **creator_url_suffix** (e.g. `/@{name}/shorts`), **tag_url_suffix** (e.g. `/hashtag/{name}/shorts`), is_enabled, use_proxy, **show_links** (Joe, 6 Dec 2026: when off, nothing in the app links back to that site: no "Open on" button, the API leaves out its video and creator URLs, and links to its host in descriptions show as plain text), created_at. The suffixes build the URL when a watch is added for a creator or tag (section 11). `{name}` is replaced with the creator handle or tag, URL-encoded.
- `creators`: id, source_id, name, handle, external_id, url, avatar_path, follower_count, is_hidden.
- `videos`: id, source_id, creator_id, platform, external_id (unique with platform), title, description, original_url, file_path, thumb_path, metadata_path, duration_s, width, height, published_at, imported_at, status (`ready` / `missing` / `hidden`), plus the latest metrics cached on the row (view, like, comment and repost counts, metrics_fetched_at, popularity) so the feed doesn't need a join, and what found it (`found_job_id`, `found_kind` = watch / follow / fetch / import / obsession, `found_label` = the watch name or URL, `found_by_user`; set once by the first job that downloaded it, v0.1.33), and for spotting reposts `fingerprint` (from the importer) and `repost_group` (section 6, v0.1.62).
- `video_metrics`: video_id, view_count, like_count, comment_count, repost_count, fetched_at, plus a computed `popularity` (section 6). Keep a small history (one row per refresh) so the trend can be used later; the feed uses the latest.
- `tags`: id, name (lowercased, trimmed, unique), is_hidden. `video_tags`: video_id, tag_id. `tag_aliases`: name (primary key), tag_id, created_at: merge rules (Joe, 11 Dec 2026). Merging tags (or renaming one) keeps the old names pointing at the kept tag, merged tags' own rules move with them, and every place tags are made from names (`media.tags_by_name`: video registration, recipe tags, admin re-tags) gives the kept tag instead, once. A tag can't be renamed to a name merged into another tag; deleting a tag drops its rules.
- `verdicts`: user_id, video_id, value (`like` / `dislike`), created_at, updated_at. One row per user and video; changing your mind updates it.
- `views`: user_id, video_id, watched_s, completed, passed (scrolled on past it, v0.1.38), last_viewed_at, first_viewed_at (null before v0.1.27; the daily allowance counts it).
- `scores`: user_id, entity_type (`creator` / `tag`), entity_id, likes, dislikes, score.
- `collections`: id, user_id, name, kind (`liked` / `favourites` / `custom`), sort_order. `collection_items`: collection_id, video_id, added_at.
- `moods`: id, user_id, name, icon, kind (`custom` / `following`), mode (`include` / `exclude`, v0.1.35), sort_order, plus `mood_rules` holding the tags and creators that put a video in the mood (e.g. "Comfort food" = tags curry, pie, stew; creator andy_cooks). An `exclude` mood holds everything except those (with no rules, everything); `services/moods.py` `clause(mood, model)` works for videos and recipes. Moods are smart groups from rules; collections are lists.
- `visibility`: subject (`guest`, `new_users` or a user_id), mode (`all` / `all_except` / `only`), `videos` (off = recipes only), plus `visibility_sources` listing source ids (section 8).
- `account_links`: two linked users (lower id first), created_at, and each side's seen time for new matches. `link_invites`: one short-lived link code per user (SHA-256 only), expires_at (section 18).
- `experiment_settings`: one row per user with experimental features: timed mode (enabled, longest timer, cooldown, timer and cooldown end times) shrinking videos and fading colour (enabled, rate, restore time each), cook one (enabled, likes between asks), daily allowance (enabled, items a day), slowing down (enabled, items before it starts, extra seconds each) and obsession mode (enabled, likes between asks, length in hours with 0 = until midnight, the current creator and end time, fetch depth, last fetch and its job), go deeper (enabled, minutes, mood, session start and last seen) and fast scroll (enabled, clip length 1 or 2 seconds, glide) (section 19). `obsession_counts`: user_id, creator_id, times, last_at (how often each creator was the obsession; merged creators add up).
- `follows`: user_id, creator_id, created_at (section 20).
- `creator_fetches`: creator_id (no foreign key), job_id, depth, fetched_at: the last fetch opening a creator's videos started (section 6).
- `rest_messages`: id, title, body, sort_order, created_at: the headings and messages timed mode's "Time's up" screen picks from (section 19).
- Picks (section 22): `picks` (Movies and TV, and Date ideas), `pick_tags`, `pick_verdicts`; `date_areas` (a normalised place key and label, last research), `date_homes` (each user's area), `date_trips` (travel mode), `date_research` (every research request, with reason and error), and `app_settings` (key/value, e.g. the date research settings).
- `obsession_starts`: user_id, creator_id, started_at: every obsession started from v0.1.50, for Stats per period (section 21; `obsession_counts` keeps the totals, from before too). Merging creators moves them.

Each user gets two built-in collections on creation:
- **Liked**: every like is added automatically, and removing the like removes it. It can't be edited by hand, renamed or deleted.
- **Favourites**: hand-picked, can't be renamed or deleted. **(assumed)** Joe asked for a Liked collection; Favourites is kept from the original design. Drop it if it's not wanted.

## 5. Scoring

- **A like** adds to the score of the video's **creator** and **every one of its tags**.
- **A dislike** counts against the **creator only**. Tags are never marked down.
- Changing or removing a verdict reverses the old effect first.
- Creator score: smoothed like ratio, e.g. `(likes + 1) / (likes + dislikes + 2)`, so an unseen creator is 0.5.
- Tag score: tags only collect likes, so use a saturating count, e.g. `1 - 1 / (1 + likes / k)` with `k` around 3, so 0 is neutral and it climbs towards 1.
- A video's **preference score** is a blend of its creator score and its best few tag scores (weights in config).
- Keep all formulas in `services/scoring.py` so they are easy to tune. Show scores on the Taste screen.

## 6. Feed and ranking

- The feed shows **unwatched videos only**, from sources visible to the viewer (section 8), excluding hidden videos, creators and tags.
- A video counts as **watched** once it has had a verdict, has played for at least `WATCHED_SECONDS` (default 3) **(assumed)**, or the viewer scrolled on past it (the player posts a view with `passed` whenever a video stops being the one on screen, so reloading the feed never brings back videos already shown; Joe, 9 Dec 2026). Watched videos stay reachable through collections, moods, the Liked collection and history, just not the main feed.
- **Ranking**: popularity first, with a slight lean towards the user's taste:

  `rank = (1 - w) * popularity + w * preference`, with `w` = `PREFERENCE_WEIGHT`, default `0.2`.

- **Popularity** comes from the source site's metrics, normalised to 0 to 1 **within each source**, because view counts on different sites aren't comparable:
  - Based mainly on log view count, plus an engagement bonus from like and comment counts relative to views.
  - Adjust for age so a two-day-old video with 200k views can beat a two-year-old video with 1M (e.g. views per day since publish, with a floor).
  - Videos with missing metrics get the source's median.
  - Keep this in `services/ranking.py`, with the weights in config.
- **Guests** get the popularity order only (`w = 0`). Their watched list is kept in the browser's localStorage so they don't see repeats.
- Feed filters: mood, collection, creator, tag, source, plus liked and disliked history. Filtered views use the same player but show watched videos too. Each collection and mood stores a sort (`feed_sort`: `added` (collections only), `popular` (the mood default), `newest`, `oldest`, `shuffle` (the collection default, Joe, 11 Dec 2026)) and an "Only new" switch (`new_only`) that leaves out watched videos and judged recipes (Joe, 6 Dec 2026; on by default for new moods, Joe, 11 Dec 2026). Only-new feeds page by exclusion like the main feed (`next_cursor` `more`); shuffle uses a `seed` the client picks per visit. The feed request can override both (`sort`, `new_only`). Filter strings: `creator:<id>`, `tag:<id>`, `source:<id>`, `collection:<id>`, `mood:<id>`, `search:c<id>,t<id>,...` (Search: at most one creator and up to 10 tags, every one of them on the video or recipe; only new unless it ends `,all`; guests send what they've seen as `exclude`), `history` (watched) and `disliked`; Liked is a collection. Video feed only (Joe, 12 Dec 2026): `like:<video id>` (**More like this**, from the info sheet: videos sharing the most tags with it, rarer tags counting for more (inverse document frequency), or by its creator, with a little popularity; unwatched first, never disliked ones; guests too) and `following` (**New from people you follow**, signed in: unwatched videos from followed creators published, or imported, in the last `FOLLOW.fresh_days` (14), newest first). Both page by exclusion. `GET /following/new` counts them (a repost once, at most 99) for the landing page.
- **Reposts** (Joe, 12 Dec 2026; `services/reposts.py`): the importer fingerprints each video (a 64-bit difference hash of a 9x8 greyscale frame at a quarter, half and three quarters of the way through, 48 hex digits) and tastebud puts videos in a `repost_group` (the lowest id in it) when their lengths match within 1.5 s or 5% and every frame differs in at most 10 bits. Measured on the local library: different videos (even the same creator's) differ by 25 bits or more, a re-encoded copy with a watermark by at most 6, one trimmed by 0.7 s by at most 8. Feeds of things you haven't seen (the main feed, only-new moods, collections and searches, More like this, following) show a group once and none of it after you've seen one of them; feeds opened on purpose (a creator, history) show them all.
- **Opening a creator's feed fetches more** (Joe, 9 Dec 2026): for signed-in viewers, opening `creator:<id>` asks the importer for more of them (a one-off import of the source's creator URL, origin `fetch`, `REQUEST_IMPORT_LIMIT` deep, twice as deep each time it's opened again within a day, up to 1000; at most one per creator every 10 minutes and never while one runs; `services/creator_fetch.py`). The app polls `GET /creators/{id}/fetch?after=<id>` every 4 s while the job runs (for up to 20 minutes, while the feed stays open) and adds the creator's newly registered videos after the ones loaded, with a small pill under the top bar saying how it's going and, when it's over, how many arrived or that there are none ("That's all of X's videos" when the job found nothing new and its listing ended before the limit, `exhausted`; Joe, 10 Dec 2026) (`player.addNew`; when you're on the end message, the first new one takes its place on screen, since a snapped feed otherwise stays on the message); filtered feeds leave out videos they already hold when paging.
- **Names follow visibility** (Joe, 10 Dec 2026): a creator, tag or source the viewer can't see is never named to them: feed titles are left out (`taste.feed_title`), Taste only hides, lists and scores ones they can see, mood rules they can't see are left out of the mood (but kept when it's saved), the follow list leaves them out, "Fetch more" and Follow answer 404 for them, and a hidden creator's picture is for admins only. A creator is visible when it isn't hidden and its source is; a tag when it isn't hidden and is on a video or recipe they can see (`taste.visible_ids`).
- Taste screen hiding (`user_hidden` table) is per user: it removes the creator or tag from that user's main feed and moods only, not from collections, history or a feed opened on purpose.
- The API returns the feed in pages (e.g. 10 at a time) and the front end requests the next page before running out.

## 7. Front end

Mobile-first, dark theme, full-bleed video. **The video should be covered as little as possible.**

### Landing page (Joe, 11 Dec 2026)

The app opens on a landing page (`#/`) with a tile for each section the viewer has: under the heading **Spark** (Joe, 11 Dec 2026: the umbrella name for the cards you swipe with a linked account) Date ideas and Movies & TV (signed-in users only, section 22) and Recipes, in that order; then Videos (when on), separate below. Under Videos, signed-in viewers with new videos from creators they follow get a "6 new from people you follow" button that opens that feed (`#/feed/following`). Guests get a Log in button under the tiles. The main video feed is `#/videos`. Burger > Home goes back to it, and logging out does too.

### Player screen (main)

- One video fills the screen, autoplays muted and loops. Sound only changes with the mute icon; a tap never turns it on (Joe, 6 Dec 2026).
- **Favourites heart** at the right of the caption (logged-in users): one tap adds the video to Favourites or takes it out (filled pink when in). It fades with the caption and comes back on tap. Keyboard: `f`.
- The only permanent overlays are a small, semi-transparent **burger icon at the top right** and a small mute icon. The caption at the bottom is only the creator's profile picture and name (their name, not the @handle; no title, which is in the info sheet; Joe, 7 and 12 Dec 2026); tapping them opens the creator page (Joe, 12 Dec 2026). It fades out after a few seconds and comes back on tap.
- **Scroll up / down**: next or previous video, with snap scrolling.
- **Scrub bar** (Joe, 12 Dec 2026): a faint 2 px line along the bottom of each video shows how far through it is; drag along it (an 18 px touch area) to move, with the time showing (`0:57 / 2:21`). Hidden with fast scroll. **Press and hold** (450 ms without moving) on the left half plays at half speed, on the right half at double speed (Joe, 12 Dec 2026), with a small `0.5x` or `2x` badge until you let go; letting go isn't a tap. The browser's long-press menu on videos is turned off.
- **Swipe right**: like. **Swipe left**: dislike. The video follows the finger and tilts, a LIKE or NOPE stamp fades in, and releasing past a threshold commits the verdict and moves to the next video. Releasing early snaps it back. Guests can scroll but not swipe.
- Decide on the gesture axis in the first few pixels so swiping never fights scrolling.
- **Tap** shows a minimal control row for a few seconds: dislike, add to collection, info, undo last verdict, like (thumbs up). It hides again on its own.
- **Info sheet**: slide-up panel with title, creator, source, tags, published date, popularity metrics, how many of the creator's videos the viewer can see (`creator.video_count`, filled only by `GET /videos/{id}`), "Found by" (the importer job, what kind and who asked; guests don't see who) and the full description (recipe videos usually have the recipe there, so keep line breaks and make links clickable). Tapping a creator opens their **creator page** (below). Tapping a tag opens a feed filtered by it; for requesters and admins it first offers Show videos, Fetch more and Watch. A **More like this** button under the chips opens `like:<id>`. "Open on <source>" shows only when the source's links are on.
- **Creator page** (Joe, 12 Dec 2026; `#/creator/<id>`, `static/js/creator.js`): their picture, name, handle, source and how many of their videos the viewer can see, then Follow, Fetch more and Obsess sharing the width of one line, then every one of those videos three thumbnails wide, newest first (`GET /feed?filter=creator:<id>&sort=newest`; creator, tag and source feeds take `sort`), loading more as you scroll. Tapping one plays their feed from there in that order (`player.startWith`; the back chip returns to the page as it was). Signed in: **Fetch more** (the creator fetch below; new videos join the grid in date order as they're registered). Requesters and up: **Follow** / Following (section 20). With experimental features on: **Obsess**. The caption, Taste, Stats and the info sheet open it for video creators. `GET /creators/{id}` answers only for creators the viewer may see (not hidden, source visible, videos on), else 404 as for one that doesn't exist; it never links to the site. Opening the page doesn't fetch; opening `creator:<id>` any other way (Search, a link) still does.
- Preload the next two videos (and the previous one) so scrolling is instant; unload ones that are far away to save memory. Slides keep a fixed height (`--slide-h`) while scrolling and take the screen's new height only once it stops (a phone's address bar changes it mid-swipe), keeping the same video in view (8 Dec 2026).
- Going from the main video feed into a filtered feed (creator, tag, mood, collection) or the recipes keeps the main feed aside in the player (`keepMain` / `restoreMain` in `static/js/player.js`), and coming back shows it again on the same video, without posting the branched-from video as passed (Joe, 9 Dec 2026). Putting it back turns scroll snapping off for a few frames (`holdPosition`, class `no-snap`), because phone browsers re-snapped to the first video. It is kept for an hour; `forgetMain` drops it when the main feed must change (another account, timed mode unlocking, obsession mode starting or ending, a Go deeper change).

### Burger menu

Slides in from the right over the video, and closes when you tap outside it. Items:
- Home (the landing page)
- Videos (the video feed)
- Recipes (the recipe card feed, section 17)
- Movies & TV and Date ideas (signed in; section 22)
- Search (Joe, 10 Dec 2026): creators and tags by name, only ones on videos or recipes the viewer can see, guests too. Tapping picks one creator and any number of tags (Joe, 11 Dec 2026); Show opens a `search:` feed of what has all of them (recipes when they have no videos for the viewer, or from the recipe feed), with an "Only new" switch, on by default. Enter picks the first result, or on an empty box shows. A search for just a creator also fetches more of them, like their feed. Keyboard: `/`. `openSearch` in `static/js/library.js`, on `GET /api/v1/creators` and `/tags`.
- Moods (tiles laid out like Collections: the thumbnail of the mood's most popular video, or recipe, with its counts; no plate icon. Joe, 8 Dec 2026)
- Collections (Liked, Favourites, custom)
- Taste: top creators and tags by score, with counts; hide a creator or tag for yourself
- Stats (signed in): your week, month, year or all time (section 21)
- Matches: linked accounts and the recipes, movies and TV and date ideas you both like (sections 18 and 22)
- Settings: change password, autoplay and auto-scroll (only with videos on; auto-scroll is off by default and, like autoplay, kept per device: when a video ends the next one comes on instead of it looping, held while a sheet or the control row is open; Joe, 9 Dec 2026), "Install as an app", and Experimental features (only for accounts an admin turned them on for, section 19)
- After logging in, a popup shows how to install Tastebud as an app on Android (Chrome menu > Install app) and iPhone or iPad (Safari Share > Add to Home Screen), this device first, with an Install button where the browser offers one. Not shown in the installed app or after "Don't show this again" (Joe, 7 Dec 2026; `static/js/install.js`).
- **Requests** (requesters and admins): the request panel
- **Admin** (shown only to admins): opens the advanced admin page `/admin`
- Log in / log out

No bottom bar.

### Admin menu (admins only)

Every admin route and API checks the role on the server; hiding the menu item isn't the protection.

Two places (Joe, 6 Dec 2026): the **request panel** (burger > Requests, requesters and admins) has only the import features (import a URL, watches, recent imports), and the **advanced admin page** at `/admin` (non-admins are redirected to `/`) has tabs for Videos (search, filter, sort, edit title, re-tag, hide, delete), Tags (similar-name groups, merge, rename, hide, delete), Creators (merge on the same source, rename, hide; obsession counts summed over users, sortable), Users and access (create users as Standard, Requester or Admin, role, disable, reset password, and each viewer's source visibility, guests included), Sources (name, base URL, creator profile and tag URL suffixes with a preview of the links they build, enabled, proxy, link to the site, add a source), Importer (today's schedule, rate-limit resets, yt-dlp plugins) and Storage (super admins only: space used by each media folder, the database and backups, and used and free space on the media disk and, when it's another one, the app data disk; `GET /api/v1/admin/storage`, `services/storage.py`; Joe, 8 Dec 2026) and Time's up (super admins only: the timed mode messages, section 19; Joe, 11 Dec 2026). Like and dislike counts there are Tastebud users' verdicts, never the source site's likes. Lists sort by user likes, dislikes, videos and more. The admin page never links to the source site (Joe, 6 Dec 2026).

- **Media library**: search and filter all videos (by source, creator, tag, status, date, popularity), view metadata and metrics, edit title and tags, hide or unhide, delete (removes the DB rows, video, thumbnail and metadata JSON), re-download, refresh metrics.
- **Tags**: list with video counts, rename, merge, hide, delete, and each tag's merge rules ("Imports also merge", with a button to remove one: `DELETE /api/v1/admin/tags/{id}/aliases/{name}`). "Watch this tag" on a source that has a tag suffix.
- **Creators**: list with video counts and scores, edit, merge, hide. "Watch this creator" on their source.
- **Sources**: add, edit or disable websites, including base URL and the creator and tag URL suffixes, with a preview of the URL each would build.
- **Watches**: section 11. List, add (creator, tag or URL), enable or disable, rename, view or change the URL (Joe, 6 Dec 2026), check now, see the next run, last result, new videos found and errors.
- **Users**: create users, set role, reset password, disable.
- **Visibility**: section 8.
- **Importer**: job queue and history, yt-dlp version, installed plugins (section 11), cookies file status, and a button to update yt-dlp.

## 8. Source visibility

An admin sets which sources each viewer can see, for **guests**, **themselves** and **each user**. Each one has a mode:

| Mode | Meaning |
|---|---|
| `all` | All sources, including ones added later. |
| `all_except` | All sources except the listed ones. New sources are visible automatically. |
| `only` | Only the listed sources. New sources are **not** visible until added. |

- Default for new users: `all`. Default for guests: `only` with an empty list (guests see nothing until an admin allows it).
- **Videos switch** (Joe, 7 Dec 2026): each viewer (guests, each user) also has a Videos on/off switch. Off means recipes only: every video source is hidden from them whatever the mode says (feed, files, collections, moods), the burger menu has no Videos item, and the app opens on Recipes (video routes go to the matching recipe route). `/auth/me` returns `videos`. Nothing the viewer sees mentions videos then: no Playback settings, and the Moods, Collections, Taste, Matches and Requests text talks about recipes only (Joe, 7 Dec 2026).
- **New users default**: Admin > Users and access has a "New users" entry (subject `new_users`) with the same mode, sources and Videos switch. An account an admin creates starts with a copy of it; existing users keep theirs. Without one, new users get `all` with videos.
- Visibility applies everywhere a viewer sees videos: the feed, moods, collections, search, video URLs and thumbnails. A video from a source the viewer can't see returns 404.
- Admin screens show everything to super admins, and only the admin's own sources to (limited) admins (`services/scope.py`). Limited admins can't change a source's base URL or proxy setting (Joe, 10 Dec 2026). Requesters' request panel (watches, jobs, imports) is limited the same way, and a URL must be on a site they can see. Admins can also open any video directly on the sources they manage (video page, file, thumbnail), because the media library needs that; their own feed still follows their own rule.

## 9. Video storage and playback

Files on the shared media volume:

```
/media/videos/<platform>/<external_id>.mp4
/media/thumbs/<platform>/<external_id>.jpg
/media/metadata/<platform>/<external_id>.json
/media/avatars/<platform>/<creator id, handle or name>.jpg
```

- **Keep the full metadata for every imported video** in the JSON file: the yt-dlp info JSON, plus a small `tastebud` block with the watch that found it, import time and metric refresh times. Write it on import and update it whenever metrics are refreshed. The DB holds what the app queries; the JSON is the full record and must be enough to rebuild the DB. The one exception: `automatic_captions` is reduced to its language codes, because on YouTube it is around 10 MB of signed URLs that expire within hours.
- Download as **H.264 video + AAC audio in MP4**, max 1080p, so every browser plays it natively. Use yt-dlp format selection to prefer that, and ffmpeg to remux or transcode only when needed. Use `-movflags +faststart` so playback starts straight away.
- `tastebud` serves video with **HTTP range requests** (FastAPI `FileResponse`; check seeking works on Android Chrome and iOS Safari). Video and thumbnail URLs check the viewer's visibility.
- A nightly check marks videos whose file has gone as `missing` and hides them from the feed.
- Admin "rebuild from metadata" action: re-import any JSON files on disk that aren't in the DB.

## 10. APIs

### tastebud REST API (`/api/v1`)

Used by the front end (session cookie, CSRF protection on writes) and documented by FastAPI's OpenAPI page.

- Feed: `GET /feed?filter=...&cursor=...`
- Videos: `GET /videos/{id}`, `PUT /videos/{id}/verdict`, `DELETE /videos/{id}/verdict`, `POST /videos/{id}/view`, `PUT` / `DELETE /videos/{id}/favourite`
- Collections and moods: CRUD plus items or rules
- Scores: `GET /scores?type=creator|tag`
- Linked accounts: `GET /links`, `POST /links/invite`, `DELETE /links/invite`, `POST /links` (`{code}`), `DELETE /links/{user_id}`; `GET /recipes/matches/new`, `POST /recipes/matches/seen`. A recipe like returns `matches` (linked users who like it too).
- Experimental features: `GET` / `PUT /experiments` (the user's settings and timed mode state), `POST /experiments/timer` (`{minutes}`). `POST /experiments/cook` (`{kind: video|recipe, id}`) adds to "To cook". While timed mode blocks a user, the feeds, video and recipe pages and `/media` files answer 423 with `{code: "timed", state, until}`. When today's allowance is used up, the main video and recipe feeds answer 423 with `{code: "allowance", daily, used, resets_at}`. `POST /experiments/obsession` (`{video_id}` or `{creator_id}` of a past obsession) starts obsession mode with that creator; `GET /experiments/obsessions` lists past obsessions with `times` (open even with experimental features off, for Taste); until it ends the feed returns only them (`obsession` in the answer, `next_cursor` `more`), and every other feed, video, recipe and `/media` file answers 423 with `{code: "obsession", creator_id, name, until}`. With Go deeper on, the main video feed returns `deeper` (`{mood_id, name, share}`) and marks the mood's videos `deeper: true`; `PUT /experiments` takes `deeper_mood_id` (one of the user's moods).
- Creator page (guests too): `GET /creators/{id}` (name, handle, picture, source, `video_count`, `can_fetch`, `can_follow`, `following`).
- Creator fetch (signed in): `POST /creators/{id}/fetch` (starts one if it's time; returns `status` and `after`, the newest video id the viewer can see), `GET /creators/{id}/fetch?after=<id>` (status and the creator's videos registered since). Both return `new` and `exhausted` once the job is done.
- Search (guests too): `GET /creators?q=` and `GET /tags?q=` (only ones the viewer can see, most items first).
- Stats (signed in): `GET /stats?period=week|month|year|all&offset=<periods back>` (section 21).
- Picks (signed in, section 22): `GET /picks/{watch|date}/feed?filter=&exclude=`, `GET /picks/item/{id}`, `PUT` / `DELETE /picks/item/{id}/verdict`, `GET /picks/dates/setup`, `PUT` / `DELETE /picks/dates/home`, `POST /picks/dates/trips`, `DELETE /picks/dates/trips/{id}`, `GET /picks/links/{user id}` (both-like counts per category). Posters at `/media/pick-thumbs/{id}`. Admin: `POST /admin/sources/{id}/sync`, `GET /admin/dates`, `PUT /admin/dates/settings`, `POST /admin/dates/areas/{id}/research`.
- Request endpoints under `/api/v1/requests/...` (requesters and admins): `GET /sources`, `POST /import`, `POST /fetch` (`{kind: creator|tag, id, source_id}`), jobs and watches, `GET /follows`, `PUT` / `DELETE /follows/{creator_id}`.
- Admin endpoints under `/api/v1/admin/...`, admin role only, which call the importer API where needed.

### tastebud internal API (`/internal`)

Bearer token (`IMPORTER_TOKEN`), only for the importer, not routed through SWAG.

- `POST /internal/videos`: register a downloaded video with its metadata (platform, external_id, title, description, creator, tags, duration, dimensions, file, thumb and metadata paths, published_at, metrics). Idempotent on platform + external_id.
- `POST /internal/metrics`: bulk update of popularity metrics for existing videos.
- `POST /internal/thumbs`: thumbnails the importer made for videos that had none. Only fills in a missing `thumb_path`, never changes anything else.
- `POST /internal/fingerprints`: fingerprints of videos registered before the importer sent `fingerprint` with each one (section 6, Reposts).
- `POST /internal/origins`: which job found videos registered before the importer sent `found_by` with each video. Only fills in videos with none.
- `GET /internal/sources/{platform}/credentials`, `POST /internal/picks`, `POST /internal/picks/present`: Jellyfin settings, registering movies, series and date ideas, and what a full Jellyfin sync found (section 22).

### Importer API

Bearer token (`IMPORTER_API_TOKEN`). Called by `tastebud`'s admin menu over the compose network; not exposed through SWAG.

- `POST /api/import` with `{ "url": "..." }`: one-off download of a single video or playlist. Optional `origin` (`import`, `fetch`, `follow`, `obsession`) and `requested_by` (username) are kept on the job (and watches have an `origin` of `watch` or `follow`), sent with each video as `found_by` and written to the metadata JSON's `tastebud` block.
- Watches: `GET /api/watches`, `POST /api/watches`, `PATCH /api/watches/{id}`, `DELETE /api/watches/{id}`, `POST /api/watches/{id}/check`, `GET /api/schedule` (today's order and times).
- Jobs: `GET /api/jobs`, `GET /api/jobs/{id}`.
- Plugins: `GET /api/plugins`, `POST /api/plugins` (upload), `DELETE /api/plugins/{name}`.
- `POST /api/ytdlp/update`, `DELETE /api/videos/{platform}/{external_id}` (remove files).

## 11. Importer behaviour

### Watches

A watch is something the importer checks for new videos:

| Type | URL |
|---|---|
| `creator` | source `base_url` + `creator_url_suffix` with `{name}` = handle, e.g. `https://www.youtube.com/@andy_cooks/shorts` |
| `tag` | source `base_url` + `tag_url_suffix` with `{name}` = tag, e.g. `https://www.youtube.com/hashtag/pasta/shorts` |
| `url` | Any channel or playlist URL entered by hand |

- Watches are added and managed in the admin menu (Watches screen, or "Watch this creator / tag" buttons). A changed URL is matched to a source by host again and starts like a new watch (the first check takes `INITIAL_IMPORT_LIMIT` videos).
- Each check downloads **only new content**. Use a yt-dlp download archive plus the importer DB, so nothing is downloaded twice and videos an admin deleted aren't fetched again. A video is looked up before it's downloaded (`Downloader.download(..., known=)`), so one whose listing entry had no id isn't downloaded just to find we have it. A video that fails to download is kept as a `failed` row and tried again after `DOWNLOAD_RETRY_DAYS` (7), `DOWNLOAD_MAX_FAILURES` (3) tries in all (rate limits don't count). Files placed for an import that then fails are removed again (Joe, 10 Dec 2026).
- Jobs count their `attempts`; one the importer stopped in the middle of `JOB_MAX_ATTEMPTS` (2) times is failed on the next start instead of retried. If saving a job's end fails, it's saved again in a fresh session so it never stays "running".
- A new watch imports only the most recent `INITIAL_IMPORT_LIMIT` videos (default 30) **(assumed)**, not the full history. Every check downloads up to that many (first check) or `WATCH_CHECK_LIMIT` (later checks, default 30) videos it doesn't have yet, listing further back (twice as deep each time) until it has that many, reaches the end of the listing, or has looked `WATCH_SCAN_MAX` deep (default 1000), because sources that rarely post would otherwise never turn up anything (Joe, 7 Dec 2026). Videos it already has get their metrics refreshed.
- Watches, the daily schedule (`schedule` table, one row per planned check) and cooldowns live in the importer DB. tastebud's admin API builds creator and tag URLs from the source suffixes and passes them to the importer; a URL watch is matched to a source by host. Cooldowns are keyed by platform (or host for unmatched URL watches).

### Scheduling (avoiding "too many requests")

- Every day at midnight `Australia/Sydney`, build that day's schedule: **shuffle the enabled watches into a new random order** and **space them evenly across the 24 hours** (interval = 24h / number of watches), with a little random jitter on each start time (e.g. up to 10% of the interval).
- A watch added during the day goes into the largest remaining gap. "Check now" runs it immediately and doesn't change the rest of the schedule.
- Only one watch runs at a time. Downloads within a watch run one at a time with yt-dlp's sleep options between requests (`--sleep-requests`, `--sleep-interval`, values in env).
- On HTTP 429 or a similar rate-limit error, stop that watch, put the source in a cooldown (env, default 2 hours, doubling on repeats), and skip that source's watches until the cooldown ends. Show it in the admin menu, with a **Reset rate limiter** button that clears the cooldown and its strikes.

### Popularity metrics

- On download, store every popularity metric yt-dlp provides (`view_count`, `like_count`, `comment_count`, `repost_count`, `channel_follower_count`, plus `upload_date` / `timestamp`).
- Refresh metrics while videos are young: when a watch runs, take the metrics from the listing for videos already imported and send them in bulk to `/internal/metrics`. Videos older than `METRICS_REFRESH_DAYS` (default 30) stop being refreshed. **(assumed)**
- Refreshes also update the metadata JSON.

### Metadata and tags

- Write the info JSON to `/media/metadata/<platform>/<external_id>.json` for every video (section 9).
- When a site gives no thumbnail, the importer saves a frame of the video (1 s in, at most 720 px wide) with ffmpeg instead. Earlier downloads without one get a frame once after each importer start, sent through `POST /internal/thumbs`.
- Every download is fingerprinted for spotting reposts (`transcode.fingerprint`: three ffmpeg frame grabs, about 1.3 s a video; `""` on `downloads.fingerprint` when it can't be made) and the fingerprint goes with the registration. Earlier downloads are fingerprinted `FINGERPRINT_BACKFILL` (100) per video job, newest first, and sent through `POST /internal/fingerprints` (`downloads.fingerprint_sent`).
- Creator profile pictures go to `/media/avatars/<platform>/<creator>.jpg`, fetched once per creator: from `uploader_avatar` or `channel_avatar` in the info (plugins can set these; yt-dlp has no standard field), or from the YouTube channel page (`avatar_uncropped`). Converted to a JPEG of at most 512 px. A creator without one shows the thumbnail of their most popular ready video instead, served by tastebud at the same avatar URL and cropped to a circle on screen (no file is written), until a real picture arrives (Joe, 6 Dec 2026). Creators imported earlier are backfilled when a check lists one of their videos. Listings that return full video entries are downloaded from each entry's `webpage_url` with its `extractor_key`, never from the media file `url`.
- Tags come from yt-dlp `tags`, `categories` and hashtags in the title and description, lowercased and de-duplicated. Creator = uploader / channel handle.

### yt-dlp plugins

- Plugins live on a volume at `/data/yt-dlp-plugins` and are loaded with yt-dlp's plugin directory support (follow yt-dlp's plugin folder layout, `<plugin>/yt_dlp_plugins/...`).
- Admins can upload a plugin as a zip, remove one, and see which plugins and extra extractors loaded, in the admin menu. Joe can also drop a plugin into the folder directly.
- Optional `EXTRA_PIP_PACKAGES` env var, installed when the container starts, for plugins distributed on PyPI.
- Reload yt-dlp after a plugin change (restart the worker), and show load errors rather than failing silently. The importer restarts itself (SIGTERM once the job queue reaches the restart marker) and Docker's `unless-stopped` policy starts it again. Uploaded zips may have `yt_dlp_plugins/` at the top or inside one top folder. `EXTRA_PIP_PACKAGES` is installed by `docker-entrypoint.sh` (as root) via `python -m app.pip_extra`, with the network guard on; plain package specs only.
- Override plugins (a subclass of a built-in extractor with `plugin_name=`) are supported: the importer runs with `YTDLP_NO_LAZY_EXTRACTORS=1` (lazy extractors match links with the built-in URL patterns only), loads plugins before yt-dlp builds its extractor list, and reports overrides as "replaces <IE_NAME>", with an error if one is not in use.

### Network

- `PROXY_URL` (Joe's privoxy, `http://10.38.1.2:8119`, unauthenticated): all HTTP/S traffic to sources must go through it when it is set, with no leakage. Each source has a `use_proxy` setting (default on; Admin > Sources). A source set to skip it connects directly; the importer asks tastebud (`GET /internal/sources`) per job and uses the proxy whenever unsure. The proxy is only required on Unraid; the local `.env` leaves it commented out. yt-dlp gets `proxy` and `external_downloader: native`; `services/netguard.py` also refuses direct connections to public addresses from the importer process while a proxy is set.
- No plaintext DNS: outside names are resolved over DNS over HTTPS (`DOH_URLS`, IP-literal endpoints), via the proxy when set, with no fallback. Only dotless container names and localhost use Docker's resolver.
- Anything new in the importer that talks to the network (yt-dlp updates, pip for `EXTRA_PIP_PACKAGES`, plugin downloads) must go through the proxy too; child processes inherit `HTTP(S)_PROXY`.

### Other

- Optional cookies file per source (path in env or uploaded in admin) for sites that need a login. Never commit it or log its contents.
- Log a clear error when yt-dlp fails because it's out of date. The admin update button and the README cover updating it.

## 12. Deployment

- **Production**: Joe's **Unraid** server with the **Docker Compose Manager** plugin, behind his **SWAG** reverse proxy, **reachable from the internet**.
- **Development**: Windows with Docker Desktop, in `C:\Users\JoeGibson\Claude Code\Test`.
- **Unraid folders** (Joe's choice): appdata `/mnt/user/appdata/tastebud`, media `/mnt/user/transcode/tastebud`.
- **Unraid access**: Claude drives the Unraid web UI through Claude in Chrome. Use it **only** to deploy and update Tastebud. Ask Joe before touching anything else there (other containers, SWAG, shares, settings). Never run the tests on Unraid. Never type secrets into Unraid; generate them on the server (e.g. `openssl rand -hex 32`).
- `docker-compose.yml` with both services and volumes for `/data` (each service's DB, config, plugins, cookies) and `/media` (shared). Unraid-friendly paths in `.env.example` (e.g. `/mnt/user/appdata/tastebud` and `/mnt/user/media/tastebud`) and `PUID` / `PGID` so files are owned correctly, plus `UMASK` (default `002`) so Unraid users can change them over SMB. On start the entrypoints make existing `/data` files (and, once, the media folder) group-writable; secrets and the initial admin password file stay owner-only.
- **The Unraid stack** is a git stack that builds from `deploy/unraid/docker-compose.yml` (paths, ports, users and web security written in). Its own `.env` (Edit Stack > .env) holds only what that file reads: proxy, DoH, tuning, and the Jellyfin and Claude API settings; `deploy/unraid/.env.example` lists them all. A new setting must be added to **both** compose files (and both examples), or Unraid never sees it (11 Dec 2026). Joe types the keys into the Unraid `.env` himself.
- Only `tastebud` is exposed through SWAG. The importer and `/internal` routes stay on the compose network.
- Sample SWAG conf in `deploy/swag/` with range-request friendly settings (no buffering of video responses) and the `/internal` path blocked.
- Because it's internet-facing: secure, HttpOnly, SameSite cookies; CSRF protection; login rate limiting (e.g. 5 failures per 15 minutes per account and per IP); minimum password length 12; trusted proxy headers configured for SWAG so the real client IP is used.
- Health check endpoints on both services.
- Nightly SQLite backup of both DBs into `/data/backups`, keep 14 days.

## 13. Project structure

```
tastebud/                 web app service
  app/
    main.py config.py db.py
    models/ schemas/
    services/             feed, ranking, scoring, verdicts, collections,
                          moods, visibility, media, users
    routers/              api_v1, admin, internal, web
  static/
    index.html manifest.webmanifest sw.js
    css/ js/ icons/ vendor/
  migrations/ tests/
  Dockerfile
importer/                 importer service
  app/
    main.py config.py db.py
    services/             downloader, watches, schedule, metrics,
                          metadata, plugins, tastebud_client
    routers/
  migrations/ tests/
  Dockerfile
deploy/swag/
scripts/                  check.ps1 (ruff + pytest in Docker)
docker-compose.yml
.env.example
VERSION
CHANGELOG.md
README.md
CLAUDE.md
```

Business logic lives in `services/`. Routers stay thin.

## 14. Build phases

Work through these in order. Finish, test and commit each phase before starting the next. Tick them off here as they complete.

- [x] **Phase 1: Foundation** (v0.1.0): (only after the section 0 git setup is confirmed) skeleton, both Dockerfiles and compose, config, DBs and migrations, users and roles, login, first admin from env, health checks.
- [x] **Phase 2: Importer** (v0.1.2): sources with URL suffixes (seed YouTube), one-off import, metadata JSON, metrics, registration via the internal API, job history. Test with the test feed (section 15).
- [ ] **Phase 3: Player** (code complete in v0.1.3; waiting on Joe's real-phone test before ticking): PWA shell, full-screen vertical player, burger menu, range-request serving, preloading, info sheet, guest mode.
- [ ] **Phase 4: Verdicts and feed** (code complete in v0.1.4; waiting on Joe's real-phone test before ticking): swipes and controls, undo, Liked collection, scoring rules, unwatched popularity-ranked feed with the preference lean.
- [x] **Phase 5: Library** (v0.1.5): collections, moods with rules, filtered views, Taste screen.
- [x] **Phase 6: Watches** (v0.1.6): creator, tag and URL watches, daily shuffled and evenly spaced schedule, rate-limit cooldowns, metric refreshes.
- [ ] **Phase 7: Admin** (in progress; advanced admin page in v0.1.11; request panel, requester role and Sources / Importer tabs in v0.1.16; super admin and limited admin tiers in v0.1.25): media library, tags, creators, sources, watches, users, visibility, importer screen, yt-dlp plugins.
- [ ] **Phase 8: Operate**: SWAG sample conf, internet-facing hardening, backups, missing-file check, rebuild from metadata, README with Unraid deployment and yt-dlp update steps.
- [ ] **Phase 9: Recipes** (code complete in v0.1.19; waiting on Joe's test before ticking) (Joe, 6 Dec 2026; see section 17): recipe sources and scraper, recipe data and tags, card feed, verdicts and scoring, collections, recipe watches, admin.
- [ ] **Later**: Android share target (share a link to Tastebud), offline downloads, popularity trends, passkey login (Joe, 6 Dec 2026: WebAuthn via the `webauthn` library, needs his OK to add it; passwords stay as a fallback; works only on the HTTPS domain through SWAG, not the bare IP).

## 15. Testing

- **Test feed**: `https://www.youtube.com/@andy_cooks/shorts`. Use it as a creator watch on the YouTube source (`base_url` `https://www.youtube.com`, creator suffix `/@{name}/shorts`, tag suffix `/hashtag/{name}/shorts`). Keep live tests small (e.g. limit 5 videos) and mark them so they don't run on every `pytest` (e.g. `pytest -m live`).
- Unit tests for: scoring (likes hit creator and tags, dislikes hit creator only, reversal), ranking and popularity normalisation, watched rules, visibility modes (including new sources under each mode), schedule building (even spacing, daily shuffle, gap insertion), importer URL building from suffixes, "new content only", and every API endpoint's role checks.
- Test the player on a real phone (Android Chrome at minimum) before ticking off Phase 3 or 4.

## 16. Conventions

- **Versioning**: semantic version in `VERSION`, starting at `0.1.0`. Increment the patch number (`0.1.x`) on every change, and add a line to `CHANGELOG.md`. Show the version on the Settings screen.
- **Git**: repo `https://github.com/JoeGibson001/musical-octo-disco.git`, pushed as the **JoeGibson001** GitHub account. This PC's global git config belongs to a different account, so this repo uses **repo-level** settings only. Never change the global git config or the credentials stored for other accounts.
  - The remote URL includes the username, so Git Credential Manager uses the JoeGibson001 sign-in for this repo: `https://JoeGibson001@github.com/JoeGibson001/musical-octo-disco.git`
  - `user.name` and `user.email` are set with `git config` (no `--global`) inside the repo.
  - Before the first push, check with `git config user.name` and `git remote -v`. If a push fails with a 403 or "permission denied", stop and tell Joe rather than trying other credentials.
- **End of every change**: Claude does the whole loop itself and does **not** hand Joe commands to run (Joe's instruction, 5 Dec 2026):
  1. Run `.\scripts\check.ps1` (tests on Windows Docker only, never on Unraid).
  2. Bump `VERSION`, add a `CHANGELOG.md` line, `git add -A`, `git commit -m "v0.1.5: ..."`, `git push`.
  3. Rebuild and restart locally (`docker compose build; docker compose up -d`).
  4. Update the Unraid deployment (section 12, "Unraid deployment").
- Keep working through the build phases without stopping for confirmation; ask only when a decision is genuinely Joe's.
- Australian English in the UI ("Favourites", "colour").
- Dates shown as `5 Dec 2026`, times in `Australia/Sydney`. Store UTC in the DBs.
- Type hints everywhere. Format with `ruff format`, lint with `ruff check`. Run `pytest` before each commit.
- Never log tokens, passwords or cookies.
- Ask before adding a new dependency that is not listed in section 3.

## 17. Recipes (Phase 9)

Text recipes from recipe websites (first: RecipeTin Eats), in a **separate card feed**. The video feed stays as it is. Decisions (Joe, 6 Dec 2026):

- **Sources** have a `kind`: `video` (default) or `recipe`. Visibility, hiding, proxy and the "Link to the site" switch work as for videos. A URL on a recipe source's host is imported as recipes (tastebud tells the importer `media: recipe`).
- **Scraper** (importer, `services/recipes.py`): no new dependencies. Pages are fetched through yt-dlp's networking (same proxy, network guard and DoH) with a few seconds between requests (`RECIPE_SLEEP`, default 3 s) and an honest user agent. It reads the schema.org `Recipe` JSON-LD on each page (plus the `Article` node for site categories and comment count). Listings are a sitemap (`sitemap_index.xml` and its sub-sitemaps, newest `lastmod` first) or any HTML page (its same-site links). Pages without a `Recipe` are remembered as not recipes and never fetched again.
- **Stored per recipe**: a JPEG thumbnail (max 900 px wide) at `/media/thumbs/<platform>/<slug>.jpg` and metadata JSON at `/media/metadata/<platform>/<slug>.json` with the raw `Recipe` node, the parsed fields and a `tastebud` block. The method stays on the site: the app shows the description, ingredient list, times, servings and rating, and links to the recipe.
- **Tags** are shared with videos (one `tags` table), so taste carries across both feeds. `recipe_tags` has a kind: `ingredient` (parsed from the ingredient lines against a vocabulary with synonyms in `services/ingredients.py`; staples such as salt, pepper, oil, water, sugar and flour are left out), `course` (`recipeCategory`), `cuisine` (`recipeCuisine`) and `category` (the site's categories). The site's `keywords` are ignored.
- **Creator** = the recipe's author.
- **Popularity**: per source, from log rating count and log comment count per day since publishing, times the star rating. Same `PREFERENCE_WEIGHT` lean as videos; guests get popularity only.
- **Scoring**: a like adds to the author and every tag. A dislike counts against the author and, lightly (`RECIPE_DISLIKE_WEIGHT`, 0.5), against the recipe's course and cuisine tags. That light dislike is recipes only; video dislikes still never touch tags.
- **Feed**: burger > Recipes. A stack of cards (photo, title, time, rating, a few ingredient chips): drag right to like, left to dislike, with like, dislike, undo and info buttons underneath. Tap opens a sheet with the description, ingredients and "Open recipe". A recipe is seen once it has a verdict. Guests get a Next button instead of verdicts (seen list in localStorage). A category button at the top left (Joe, 6 Dec 2026) opens a picker of course, cuisine, site category and ingredient tags with counts of unjudged recipes (`GET /api/v1/recipes/categories`); picking one narrows the main feed to that tag (`?category=<tag id>`, route `#/recipes/category:<id>`), still unjudged only and ranked the same way.
- **Collections**: Liked and Favourites (and custom collections) hold both videos and recipes (`recipe_collection_items`). Moods match recipes by the same tag and creator rules.
- **Watches**: a URL watch on a recipe source (usually its sitemap). The first check imports up to `RECIPE_INITIAL_LIMIT` (default 3000, the whole catalogue, spread out by `RECIPE_SLEEP`); later checks import up to `RECIPE_CHECK_LIMIT` (default 100) new recipes and refresh ratings for up to 10 young ones.
- **Admin**: the Sources tab sets a source's kind ("Imports": Videos or Recipes); a Recipes tab lists, hides and deletes recipes.
- **Notes (v0.1.19)**: the front end route is `#/recipes` (or `#/recipes/<filter>`, same filter strings as videos). The scraper resolves an author given as an `@id` reference to its Person node and drops a " | Site name" suffix, works out the total time from prep plus cook when `totalTime` is missing, strips "Recipe video above." from descriptions and tidies ingredient text such as "(, toasted)".

## 18. Matches (linked accounts)

Two users link their accounts to compare recipe likes (Joe, 7 Dec 2026):

- **Linking**: burger > Matches. One person shows a code (8 characters from an alphabet without 0, O, 1, I or L, shown as `ABCD-EFGH`, valid 30 minutes, works once, stored as a SHA-256), the other enters it. A new code replaces the old one. At most `MAX_LINKS` (10) links per account. Either side can unlink. Guests can't link.
- **Shared**: recipe likes only. Dislikes, videos, collections and moods stay private.
- **Compare**: each link shows how many recipes you both like and how many they like that you haven't judged yet ("new to you"), counted on recipes the viewer can see. Both open as recipe feeds: `match:<user id>` (both like, newest match first) and `partner:<user id>` (their likes you haven't judged, their latest first, paged by exclusion). These filters are recipe feed only; the video feed rejects them.
- **It's a match**: liking a recipe a linked account already likes returns `matches` and the front end shows a full-screen "It's a match!" (both initials, the recipe photo, floating hearts, a short vibration on phones; still under reduced motion), with Open recipe and Keep swiping. Matches the other person made while you were away (they liked it after you, since your last look) are shown the next time you open Recipes or come back to the app on it (at most once a minute), then marked seen. Matches from before linking aren't "new".
- Code: `services/links.py` (links and codes), the recipe queries in `services/recipes.py`, `routers/links.py`, `static/js/links.js`.

## 19. Experimental features (Joe, 7 Dec 2026)

Ways to discourage endless scrolling. An admin turns experimental features on per account (Admin > Users and access > Experimental); the user then turns each feature on or off and sets it up in Settings > Experimental features. Code: `services/experiments.py`, `routers/experiments.py`, `static/js/experiments.js`, `static/js/wear.js`.

- **Timed mode**: before browsing, the user sets a timer (1 minute up to their own "longest timer", default 30, at most 240). The time left shows small and faint at the top left. When it runs out a cooldown starts (default 60 minutes, 0 to 1440), and nothing loads until it ends: a full-screen "Time's up" countdown with only Log out. Its heading and message are picked at random each time it opens, never the same as last time on that device (Joe, 11 Dec 2026), from the `rest_messages` list sent with `GET /experiments` (only with timed mode on). Super admins add, edit and remove them on the admin page's "Time's up" tab (`/api/v1/admin/rest-messages`; heading up to 60 characters, message up to 200); migration 0027 seeded 24. With none, the screen says "Time's up". After it, the next visit asks for a new timer. The server enforces it (`deps.content_gate`: the video and recipe feeds, video and recipe pages, and every `/media` file answer 423), and the timed mode settings are locked while a timer or its cooldown runs, so it can't be switched off half-way. Before a timer starts it can be turned off from the timer screen. An admin turning experimental features off lifts everything. Timer state is on the server, so it follows the user across devices.
- **Shrinking videos** (only shown with videos on): while a video plays, it slowly gets smaller with black bars around it, at the user's rate in percent of full size per minute of watching (default 1, 0.1 to 100), down to 1% of full size (Joe, 8 Dec 2026). After 5 minutes without watching videos it grows back to full size over the user's restore time (default 10 minutes, 1 to 120). The progress is kept per user on each device (localStorage); the settings are on the server.
- **Fading colour**: the same idea for both feeds: the video and the recipe photos slowly turn grey as you browse (playing a video, or touching the recipe feed in the last 30 seconds), at the user's rate in percent of the colour per minute (default 2, 0.1 to 20), and the colour comes back after 5 minutes away over the restore time (default 10 minutes). `static/js/wear.js` does both.
- **Cook one**: after every `cook_every` likes (default 5, 2 to 20) in a feed, a grid of tiles shows the ones just liked (photo and title) and asks "Which one will you cook?". The pick goes into a custom collection called "To cook" (made when first needed); "None of these" carries on. Undoing or changing a like takes it out of the next grid.
- **Daily allowance**: at most `allowance_daily` (default 40, 5 to 500) new videos and recipes a day in the main feeds (including a recipe category), counted per Sydney day: videos first watched or judged today plus recipes judged today. A page holds no more than what's left after the items the app already has, and once it's used up the feed ends with "That's your 40 for today" and a button to Collections. Collections, moods, history, filtered feeds and matches stay open. While it's used up the allowance settings are locked until midnight.
- **Slowing down**: after `friction_after` items in a session (default 20; a session starts again after 5 minutes away), each next video or recipe waits `friction_step` seconds longer (default 0.5, 0.1 to 3, at most 10 s) behind a dark veil that slowly lifts; the video starts once it's gone.
- **Obsession mode** (only shown with videos on; Joe, 7 Dec 2026): a variant of cook one. After every `obsession_every` video likes (default 5, 2 to 20), a grid of the creators just liked asks "Who's your obsession?". The pick makes that creator the only one for `obsession_hours` (default 1; 1, 2, 3, 4 or 6 in Settings, or 0 for the rest of the day until midnight Sydney; Joe, 9 Dec 2026): the main feed shows all their videos the viewer can see (watched and liked ones too, never disliked ones; new to the user first, then by popularity), and everything else (filtered feeds, other videos, recipes, collections and moods, other media files) answers 423 and the app goes back to the feed with a toast. A small pill at the top left says who. The feed asks the importer for more of the creator (a one-off import of their source's creator URL, first `REQUEST_IMPORT_LIMIT` deep, then twice as deep each time up to 1000) at most every 3 minutes while fewer than 10 of their videos are new to the user and no fetch is still running. Once the app has every video, the feed loops: full pages of shuffles, where no video comes back within 5 of being shown. Obsession mode and cook one can't both be on, and neither can change until the obsession ends. The pill and messages say when it ends ("until 3:45 pm" or "until midnight"). The daily allowance doesn't apply to the obsession feed. Every pick is counted (`obsession_counts`): the picker shows the likes first, then "Or revisit an old obsession" with past picks the viewer can still see (a badge with how many times, e.g. `3x`), and Taste ends with an Obsessions list, most picked first (Joe, 8 Dec 2026). Migration 0017 counts an obsession already stored once. An obsession can also start from a video's info sheet (tap the creator > Obsess, then a length: 1, 2, 3, 4 or 6 hours or until midnight; `POST /experiments/obsession` with `creator_id` and `hours`), for any account with experimental features on, even with obsession mode's own setting off (Joe, 9 Dec 2026). An admin can end a user's obsession early (Admin > Users and access shows "Obsessed with @name until ..." and End obsession; `DELETE /api/v1/admin/users/{id}/obsession`, `experiments.end_obsession`; Joe, 9 Dec 2026), and turning a user's experimental features off ends it too, for good. The pick still counts. The app notices an obsession that ended early (from `/experiments` or a feed page without `obsession`) and reloads the normal feed.
- **Go deeper** (only shown with videos on; Joe, 8 Dec 2026): the user picks one of their moods (from tiles like Collections) and a time (`deeper_minutes`, default 30, 5 to 240). At the start of a session the mood's videos are kept out of the main feed (they only fill in once the rest runs out); the mood's share of each page then escalates with browsing time, `expm1(4x) / expm1(4)` where x is the elapsed part of the time (about 3% at a quarter, 12% half way, 36% at three quarters), until it's the whole feed (`services/experiments.py` `deeper_share`). Each place on a page goes to the mood's best video with that chance, else to the best of the rest (`feed.main_feed(deeper=...)`; up to 200 of the mood's videos join the candidates). The mood's videos have a pink border, and the bars around them (letterboxing and shrinking) are pink instead of black. A session is kept on the server (started and last seen, touched by main feed pages and views) and starts again after 5 minutes away or when the mood changes. Filtered feeds, moods and collections aren't changed; turning it (or experimental features) off stops it at once. Changing any Go deeper setting reloads the main video feed when Settings closes, so videos already loaded follow it.
- **Fast scroll** (only shown with videos on; Joe, 9 Dec 2026): each video plays a 1 or 2 second clip (`fast_seconds`, default 1) from a random place in it (Joe, 11 Dec 2026: picked again each time a video comes round, so a video seen again shows a different part; `clipStart`, `forgetClip`), then the next one comes on by itself. Videos loading ahead start buffering at the clip. It holds (the clip plays again) while the control row or a sheet is open, a finger is down or there is no next video yet. `static/js/player.js` `moveOn` does it, and auto-scroll too. **Glide** (`fast_glide`, "How it moves", Joe, 9 Dec 2026) keeps the feed moving instead, one screen per clip length with scroll snapping off, and every video on screen plays its clip (two at once while one slides out and the next slides in; only the one filling most of the screen has sound). A finger, a tap (the buttons), a sheet, a swipe, a pause or the slowing-down veil holds it on the video filling most of the screen, and it moves on again 1.2 s after (`glideTick`, `playVisible`).

## 20. Following creators (Joe, 8 Dec 2026)

- Requesters and up follow a creator from the info sheet (tap their name > Follow). It replaces Fetch more and Watch for creators; tags keep those. Code: `services/follows.py`, the follow routes in `routers/requests.py`.
- **Follow**: a `follows` row, the creator added to the user's Following mood, an instant fetch (an import of the creator URL, `REQUEST_IMPORT_LIMIT` deep, origin `follow`) and a creator watch with origin `follow`. If a watch for that URL already exists it's reused (and turned on if it was off).
- **Unfollow**: the row and the mood rule go. When nobody follows the creator any more, their watch is removed if its origin is `follow`; a watch someone added by hand stays.
- **Following mood**: built in for every user (`kind = following`, first in the list, made by migration 0019 for existing users and on account creation; "Followed creators" if the user already had a mood called Following). Its rules follow the follows; only its icon, sort and only-new switch can change, and it can't be deleted. Standard users can't follow, so it's hidden from them while it's empty.
- **Feed**: followed creators' preference goes up by `FOLLOW.preference_bonus` (0.3, at most 1), and their videos get up to `FOLLOW.fresh_boost` (0.4) added to the rank, fading to nothing over `FOLLOW.fresh_days` (14) since publishing (`services/ranking.py`). Up to 100 of their newest unwatched videos join the main feed's candidates so new ones can surface before they're popular.
- Merging creators moves follows to the kept creator. Admin > Creators shows "Followed by" (Tastebud users) next to the site's follower count.

## 21. Stats (Joe, 11 Dec 2026)

Burger > Stats, for signed-in users: a scrolling sheet of your own activity. Code: `services/stats.py`, `routers/stats.py`, `schemas/stats.py`, `static/js/stats.js`.

- **Periods**: Week, Month, Year and All time, in Sydney time (weeks start on Monday), with arrows to earlier ones (`offset`). All time runs from the month of your first activity, a bar a month (a bar a year past 24 months).
- **Totals**: videos seen (views first seen in the period) and watch time, likes and dislikes (videos and recipes, by when the verdict was last set), like rate, recipes judged, favourites added, saved to your own collections, follows, obsessions, recipe matches (recipes you liked that a linked account likes too) and active days. Each is compared with the same stretch of the period before (the whole of it once the period is over). Seen opens History, Likes the Liked collection, Dislikes Disliked, Favourites the Favourites collection.
- **Trend**: a bar chart over the period (each day, or each month), switching between seen, likes, dislikes and recipes judged; tap or hover a bar for its count. Days still to come are faded.
- **Habits**: your busiest day of the week and hour, your current streak of days in a row (still counting until today ends) and your longest.
- **Lists** (tap to open the feed): top creators (by likes, then videos seen), top tags (on what you liked), your moods by how many of the period's likes fall in them, obsessions (per period from `obsession_starts`; All time from `obsession_counts`) and the most popular things you liked (opens that creator).
- Counts are all your own, but names follow visibility (section 6): creators and tags you can't see are left out of the lists, and only videos and recipes you can see are shown. With videos off, only recipe stats show.

## 22. Picks: Movies and TV, Date ideas (Joe, 11 Dec 2026)

Tinder gets things started; Tastebud keeps the magic happening. Two more card categories that linked accounts (section 18) swipe together, each showing what you both like. Code: `models/picks.py`, `services/picks.py`, `routers/picks.py`, `static/js/picks.js`; importer `services/jellyfin.py` and `services/date_research.py`.

- **Categories** (`kind`): `watch` (Movies and TV) and `date` (Date ideas). One `picks` table holds both: source, platform + external id (unique), title, subtitle, description, image (`/media/thumbs/<platform>/<id>.jpg`), link, `info` JSON (year, type, runtime, rating, genres; for dates price, when, where, address, event dates), tags (shared `tags` table, `pick_tags`), popularity, status, and for dates the area it's for. `pick_verdicts` holds likes and dislikes (one per user and pick). Signed-in users only; no guests. Sources have kinds `watch` and `date`, and visibility (section 8) applies as for other sources. The timed mode, allowance and obsession gates (section 19) apply like the recipe feed.
- **Feed**: burger > Movies & TV and Date ideas, `#/picks/<kind>[/<filter>]`, a card stack like Recipes (drag right to like, left to dislike, undo, info sheet with the details and the link). The main feed is unjudged picks by popularity. Filters: `liked`, `disliked`, `match:<user id>` (both like), `partner:<user id>` (they like, you haven't judged), and for dates `trip:<id>`. Liking something a linked account likes shows "It's a match!" (as recipes), and the Matches screen lists both-like counts per category.
- **Admins** (plain admins too, not only super admins; Joe, 11 Dec 2026) manage everything for these on the admin page: the Jellyfin source's switches and "Sync now" (Sources tab), and the date idea research settings, areas and recent runs (Date ideas tab, `/api/v1/admin/dates`). Sources of kind `watch` and `date` aren't sites the request panel imports links from.
- **Movies and TV (Jellyfin)**: set in `.env` for now (Joe, 11 Dec 2026): `JELLYFIN_URL` (the server as the importer reaches it), `JELLYFIN_API_KEY` and optionally `JELLYFIN_LINK_URL` (where phones open items; defaults to the URL). With `JELLYFIN_URL` set, tastebud makes or updates a source "Movies & TV" (platform `jellyfin`, kind `watch`, proxy off) on start (`services/jellyfin_source.py`), and its hourly background task makes sure the importer has the daily sync watch. The key is never stored in the database or shown; the importer reads it through `GET /internal/sources/{platform}/credentials`. A sync (a URL watch on the server with media `jellyfin`, daily, plus "Sync now") lists every movie and series (`/Items`, recursive, or the first administrator's `/Users/{id}/Items` on older servers), saves posters (only when the image tag changes), writes metadata JSON, registers each with `POST /internal/picks` (only when something changed), and after a complete sync marks ones no longer on the server as gone (`POST /internal/picks/present`). Popularity: community rating, with a lean towards recently added. "Open in Jellyfin" goes to `<link_url>/web/#/details?id=<id>&serverId=<server id>`; the source's "Link to the site" switch applies. (The `sources` table also has `link_url` and `api_key` columns, for adding servers on the admin page later.)
- **Date ideas**: researched by the Claude API (official `anthropic` SDK in the importer, approved by Joe 11 Dec 2026; `ANTHROPIC_API_KEY` in `.env`, which Joe sets himself; model `claude-opus-5-5`, Joe's choice) with web search, through the proxy like other traffic. Each user sets a home area (free text, e.g. "Newtown, Sydney"); the date feed shows ideas for your area and your linked accounts' areas, so couples share a pool. Research runs (a job in the importer, origin `research`) add about 20 ideas for an area. Each place is researched **once** (Joe, 11 Dec 2026): when someone first sets it as their area (others choosing the same place share its ideas, no second run), and once per trip. A regular refresh (`weekly_refresh`, every `refresh_days`) and "find more when someone runs out" (`more_when_out`, at most `user_daily` runs per account a day) exist but are off by default. Settings (admins): on/off, monthly cap, ideas per run, those two switches and their numbers.
- **Cost cap** (Joe, 11 Dec 2026): `monthly_cap`, default US$5 a month (Sydney months), set on the admin page's Date ideas tab and sent with each research request. The importer works out each run's cost from Claude's token and web search counts (`services/claude_budget.py`, prices per model; unknown models are costed like the dearest), keeps it on the job (`jobs.cost_usd`), and refuses a run (409, and again when a queued run starts) when this month's spend plus a typical run (this month's average, at least US$1.25) would pass the cap. The tab shows the month's spend. The importer's own fallback cap is `CLAUDE_MONTHLY_CAP` (default 5).
- **Travel mode**: add a trip (place, from and to dates); it gets its own research run for those dates (events on then included) and its own feed (`trip:<id>`), shared with linked accounts too. Date ideas top left button > "Your area and trips" sets both (`static/js/picks.js` `openDateSetup`).
- **How research works** (importer `services/date_research.py`, `services/pick_jobs.py`): tastebud asks `POST /api/research` (place, area key, dates, count, titles the area already has); the job calls Claude with `web_search_20260318`, `web_fetch_20260318` and a strict `save_date_ideas` tool (adaptive thinking, effort medium, server-side fallbacks, streaming, `pause_turn` handled), checks every idea it gets back, fetches a photo (the image Claude found, else the `og:image` / `twitter:image` preview picture on the idea's own page; only public addresses, checked on every redirect too, since these links come from the web), writes metadata JSON and registers each idea. The feed's `researching` flag stays on only until that area's ideas arrive (or 30 minutes). A new area's first run is recorded with reason `area`. The daily cap per account and the 6 hour gap per area are in `services/date_ideas.py`. A run costs about US$1 to $1.50.
- **Names**: the burger menu says Movies & TV and Date ideas; code and this file call the two together "picks". **Spark** (Joe, 11 Dec 2026) is the name people see for Recipes, Movies & TV and Date ideas together (the landing page heading).
