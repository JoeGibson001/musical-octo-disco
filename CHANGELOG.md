# Changelog

All notable changes to Tastebud. Versions follow `VERSION` (semantic versioning).

## 0.1.64 - 12 Dec 2026

- Creator pages show videos three wide, and Follow, Fetch more and Obsess share the full width of their line.
- Tapping the creator's picture or name on a video opens their page, and the caption shows their name instead of their @handle.

## 0.1.63 - 12 Dec 2026

- Creator pages: tapping a creator opens a page with all of their videos you can see, two wide and newest first. Tap one to play their videos from there. Follow, Fetch more (new videos appear in the grid as they download) and Obsess are on the page.
- Press and hold the right half of a video to play it at double speed (the left half still plays at half speed).
- Tapping the creator's picture or name on a video opens its details.

## 0.1.62 - 12 Dec 2026

- Scrub bar: a faint line along the bottom of each video shows how far through it is; drag along it to move to another part, with the time showing. Press and hold a video to play it at half speed until you let go.
- More like this: a button in a video's info sheet opens a feed of the videos most like it (shared tags, rarer ones counting for more, and the same creator), ones you haven't watched first.
- New from people you follow: the landing page shows how many new videos there are from creators you follow (from the last two weeks), and opens a feed of just those, newest first.
- Reposts: the importer fingerprints every video (three tiny frames) and the same clip uploaded again is shown once in your feeds of unseen videos, and not again after you've seen it. Earlier downloads are fingerprinted 100 at a time as the importer runs jobs.

## 0.1.61 - 12 Dec 2026

- The play button that shows on a paused video no longer stays in the middle of the screen after leaving the video feed (for example logging out at the end of a timed session).

## 0.1.60 - 11 Dec 2026

- Logging out (or changing account) now empties the video player completely: the feed you were on, and the one kept aside, can't be reopened or played as a guest any more.
- After logging out, the app asks the server what guests may see, so the Videos tile and menu item only show when guests are allowed videos.

## 0.1.59 - 11 Dec 2026

- Fixed a stray "null" on the Date ideas "Your area and trips" sheet (no linked accounts' areas, or no trips yet) and on Stats (an empty list, or Obsessions with videos off).

## 0.1.58 - 11 Dec 2026

- Date ideas, Movies & TV and Recipes are now grouped as **Spark** at the top of the landing page, in that order, with Videos separate below.

## 0.1.57 - 11 Dec 2026

- Claude spending cap: date idea research stops for the month once it would pass the limit, US$5 a month to start (admin page, Date ideas tab, which also shows this month's spend). Each run's cost is worked out from Claude's token and search counts.
- Each place is researched once (about 20 ideas). Someone choosing a place that already has ideas shares them instead of starting another run. The regular refresh and "find more when someone runs out" are now switches on the Date ideas tab, off by default.
- The Recipes tile on the landing page has a brighter icon.

## 0.1.56 - 11 Dec 2026

- Date ideas get a photo from the idea's own web page (its preview picture) when Claude didn't find a working one. Those links are only followed to public addresses, never the home network.
- The date feed stops saying "Finding date ideas" as soon as the ideas arrive, instead of for 6 hours.
- The admin page lists a new area's first research run as "new area" instead of "ran out", and the cost notes now say about US$1 to $1.50 a run (the first real run: about 200k input tokens and 20 searches).

## 0.1.55 - 11 Dec 2026

- The Unraid compose file now passes the Jellyfin settings, the Claude API key and model, and `REQUEST_IMPORT_LIMIT` to the containers (they only reached local Docker before). New `deploy/unraid/.env.example` lists every setting the Unraid stack's .env can hold.

## 0.1.54 - 11 Dec 2026

- New landing page: the app opens on tiles for Videos, Recipes, Movies & TV and Date ideas instead of going straight into a feed. The video feed moved to `#/videos`; burger > Home goes back.
- Movies & TV: movies and series from a Jellyfin server (set in `.env`: `JELLYFIN_URL`, `JELLYFIN_API_KEY`, `JELLYFIN_LINK_URL`) as swipe cards, synced daily or with Sync now on the admin page.
- Date ideas: researched with the Claude API and web search for your area and your linked accounts' areas, weekly and when you run out. Travel mode: add a trip and get ideas there, events included. Needs `ANTHROPIC_API_KEY` in `.env`.
- Linked accounts get "It's a match!" and both-like counts for Movies & TV and Date ideas too. Admins (not only super admins) get a Date ideas tab with the research settings, areas and recent runs.

## 0.1.53 - 11 Dec 2026

- Merging tags keeps a merge rule: later imports of videos and recipes (and admin re-tags) with a merged tag's name get the kept tag. Renaming a tag keeps its old name the same way. The Tags tab shows each tag's rules with a button to remove one.

## 0.1.52 - 11 Dec 2026

- The "Time's up" messages are now kept in the database (seeded with the 24 from 0.1.51) and super admins can add, edit and remove them on a new "Time's up" tab of the admin page.

## 0.1.51 - 11 Dec 2026

- Timed mode's "Time's up" screen picks one of 24 headings and messages at random each time it opens (never the same one twice in a row on a device).

## 0.1.50 - 11 Dec 2026

- New Stats screen (burger > Stats): your week, month, year or all time, and earlier ones. Totals (videos seen, watch time, likes, dislikes, like rate, recipes judged, favourites, saves, follows, obsessions, matches, active days) compared with the same stretch of the period before, a chart over the period, your habits and streaks, and your top creators, tags, moods, obsessions and most popular likes. Tap any of them to open its feed.
- Obsessions are now logged with their date, so Stats can count them per period (totals from before still show under All time).

## 0.1.49 - 11 Dec 2026

- Fast scroll plays its clip from a random place in each video instead of the middle, picked again each time a video comes round, so you see a different part of it.

## 0.1.48 - 11 Dec 2026

- Search can pick one creator and any number of tags, then Show opens a feed of what has all of them (`search:c12,t3,t5`). It shows only videos you haven't watched and recipes you haven't judged, unless you turn Only new off.
- New moods show only new ones by default (existing moods keep their setting), and collections shuffle by default (ones you set a sort for keep it).

## 0.1.47 - 10 Dec 2026

- More places that could name creators and tags you can't see now leave them out: Taste scores, the list of creators you follow, and "Fetch more" (a tag or hidden creator you can't see answers "not found" instead of naming it in the import URL). Follow refuses hidden creators, and a hidden creator's picture is only shown to admins.

## 0.1.46 - 10 Dec 2026

- Search (burger > Search, or `/` on a keyboard): find creators and tags by name and open their feed. Only ones on videos or recipes you can see; guests can search too (`GET /api/v1/creators` and `/tags` no longer need a login).
- Opening a creator shows a small pill while it looks for more of their videos ("Looking for more videos...", then "3 new videos added"), and says when there are none: "No new videos from X just now", or "That's all of X's videos" once their listing on the site has run out. `CreatorFetchOut` gains `new` and `exhausted`.
- The last video stops playing (and counts as passed) on "You're all caught up", instead of playing on off screen.
- Undo goes back to the video you judged only if it's in the feed that's open, instead of scrolling the open feed to the same position.
- Names of creators, tags and sources you can't see no longer show anywhere: feed titles, the Taste hide list (you can only hide ones you can see) and mood rules (rules you can no longer see stay on the mood, unnamed).
- Only super admins can change a source's base URL or proxy setting.
- Importer: a job the importer stopped in the middle of twice is failed instead of retried on every start (`jobs.attempts`). Videos that fail to download are remembered and tried again after 7 days, 3 tries at most (`downloads.failures`, `failed_at`; migration 0006). A video is looked up before it's downloaded, so one we already have isn't downloaded again just to find that out. Files are removed again if an import fails half-way, and a job is never left "running" when saving its result fails.

## 0.1.45 - 10 Dec 2026

- New videos that arrive while you're on "You're all caught up" (or the loading spinner) now show in its place, instead of one video above the message.

## 0.1.44 - 9 Dec 2026

- Opening a creator's videos (Show videos, or tapping them for standard users) asks the importer for more of them straight away, and new videos join the open feed as they arrive, with a "3 new videos added" note when the fetch is over. At most one fetch per creator every 10 minutes, twice as deep each time within a day (up to 1000), never while one is running. Signed-in users only. `POST` / `GET /api/v1/creators/{id}/fetch`, new `creator_fetches` table (migration 0025).
- Coming back from a creator, tag or other feed lands on the video you left again on phones: scroll snapping is off while the main feed is put back (the browser re-snapped to the first video).

## 0.1.43 - 9 Dec 2026

- The video info sheet shows how many of the creator's videos you can see in Tastebud (also in the creator's Show videos hint). With experimental features on, tapping the creator offers Obsess: pick 1, 2, 3, 4 or 6 hours or until midnight, and obsession mode starts with them straight away (obsession mode's own setting needn't be on). `POST /api/v1/experiments/obsession` takes an optional `hours`.

## 0.1.42 - 9 Dec 2026

- Admin > Users and access shows who a user is obsessed with (experimental obsession mode) and until when, with an End obsession button. Turning a user's experimental features off now ends their obsession for good, so turning them back on doesn't bring it back. The user's app goes back to the normal feed as soon as it notices.

## 0.1.41 - 9 Dec 2026

- Experimental fast scroll can now glide (Settings > Experimental features > Fast scroll > How it moves): the feed keeps moving, one screen per clip length, and every video plays as soon as it is on screen, so two play at once while one slides out and the next slides in. Tap to hold it on a video.

## 0.1.40 - 9 Dec 2026

- Auto-scroll: Settings > Playback has a new switch, off by default. When it's on, the next video comes on when one ends instead of it playing again. It waits while a sheet or the buttons are open.
- Experimental fast scroll (Settings > Experimental features): each video plays a 1 or 2 second clip from its middle, then the next one comes on by itself. Tap to bring up the buttons and it stays on that video.

## 0.1.39 - 9 Dec 2026

- Going from the video feed into a creator, tag, mood, collection or the recipes and back now returns to the same feed, on the video you left, instead of loading a new one. The video you branched from isn't counted as scrolled past, so you can still judge it. The kept feed lasts an hour; logging in as someone else, timed mode ending, obsession mode starting or ending, and changing Go deeper load a new one.

## 0.1.38 - 9 Dec 2026

- Videos you scroll past without judging no longer come back when the feed reloads: leaving a video counts it as seen, however short the look. Views already stored count too.
- Go deeper: changing it in Settings reloads the video feed when you close Settings, so videos already loaded get (or lose) the pink border and mix straight away.
- Obsession mode lasts an hour by default. Settings > Experimental features > Obsession mode > "How long it lasts" offers 1, 2, 3, 4 or 6 hours, or the rest of the day (until midnight). The pill and messages say when it ends.

## 0.1.37 - 8 Dec 2026

- Go deeper: the bars around the mood's videos (letterboxing, and the bars from shrinking videos) are pink instead of black, as well as the pink border.

## 0.1.36 - 8 Dec 2026

- New experimental feature, Go deeper (Settings > Experimental features): pick a mood and how long it should take. At first its creators and tags are kept out of your main feed; the longer you scroll, the more of it comes in, faster and faster (about 3% a quarter of the way in, 12% half way, 36% at three quarters), until it's all of the feed at the set time. Its videos have a pink border. It starts again after 5 minutes away. Filtered feeds, moods and collections aren't changed.
- The mood picker for Go deeper uses the same tiles as Moods and Collections.

## 0.1.35 - 8 Dec 2026

- Moods now look like Collections: a tile for each with the thumbnail of its most popular video (or recipe), how many videos and recipes it holds, and a button to edit it. The plate icon is gone (a mood's own icon still shows when it has nothing to show yet).
- Exclusionary moods: set "In this mood" to "Everything except these" to get everything but the chosen creators and tags.

## 0.1.34 - 8 Dec 2026

- Follow creators (requesters and admins): tap a creator's name in the info sheet and choose Follow. It fetches their latest videos straight away and keeps a watch on them; Unfollow takes them out again, and their watch goes once nobody follows them (a watch someone added by hand stays). Follow replaces Fetch more and Watch for creators; tags keep both.
- Followed creators get a lift in your feed, and their new videos (up to two weeks old) show up much sooner.
- New built-in Following mood, first in everyone's Moods: it holds the creators you follow and updates itself. Its icon and sort can change; it can't be renamed or deleted.
- Admin > Creators shows how many Tastebud users follow each creator ("Followed by"), and the site's own count is now "Site followers". Watches made by following are marked "followed" in Requests.

## 0.1.33 - 8 Dec 2026

- Each video now says what found it, in the info sheet ("Found by") and on the admin Videos tab: a watch, Fetch more, a one-off import or obsession mode, with the watch or URL, who asked and the importer job number. The importer records why every job ran, and fills this in for videos downloaded before.
- The admin Creators tab shows how many times users picked each creator in obsession mode, and can sort by it.

## 0.1.32 - 8 Dec 2026

- Smoother scrolling up on phones: when the address bar slides in or out part-way through a swipe, the videos keep their size until scrolling stops, then take the new screen height while staying on the same video (they used to all resize at once, so the feed lurched).

## 0.1.31 - 8 Dec 2026

- New Storage tab on the admin page (super admins): how much space Tastebud's videos, thumbnails, metadata, profile pictures, database and backups take, and how much is used and free on the disk.
- Shrinking videos (experimental) can now shrink at 0.1 to 100% a minute (was up to 10), and down to 1% of full size (was 30%).
- The full check runs about three times faster: tests copy a database built once instead of running every migration each time, skip the startup popularity refresh, and the two services are tested side by side.

## 0.1.30 - 8 Dec 2026

- Fixed the video feed jumping to the wrong video on phones when scrolling back up (worse the further down the feed). When the address bar showed or hid, the player moved the scroll position on top of the browser's own correction; now it leaves that to the browser, and works out the current video from the exact slide height.

## 0.1.29 - 8 Dec 2026

- Obsession mode remembers who you've picked. The picker shows your recent likes, then "Or revisit an old obsession" with the creators you've picked before and how many times. Taste has a new Obsessions list at the bottom, most picked first. An obsession already running when this version is installed counts once.

## 0.1.28 - 7 Dec 2026

- New experimental feature, Obsession mode (Settings > Experimental features, with videos on): after every few likes, pick one creator from a grid. Until midnight the feed is only them, watched and liked videos included, and nothing else opens. More of their videos are fetched as you go, and when there's nothing new the feed loops in a shuffle. It replaces Cook one while it's on.

## 0.1.27 - 7 Dec 2026

- Video captions show only the creator's profile picture and username; the title is in the info sheet.
- New experimental features (Settings > Experimental features): Fading colour (the feed slowly turns grey as you browse, and comes back after 5 minutes away), Cook one (after every few likes, pick the one you'll cook from a grid; it goes into a To cook collection), Daily allowance (at most so many new videos and recipes a day in the main feed; collections stay open; locked once used up until midnight) and Slowing down (after a while each next video or recipe waits a little longer behind a fading veil).

## 0.1.26 - 7 Dec 2026

- Experimental features, turned on per account by an admin (Admin > Users and access > Experimental). The user sets them up in Settings > Experimental features.
- Timed mode: set a timer (up to your own longest timer) before browsing; the time left shows at the top left. When it runs out, nothing loads until your cooldown is over, then the next visit asks for a new timer. The server enforces it, and the settings are locked while a timer or its cooldown runs.
- Shrinking videos: videos slowly get smaller as you watch (black bars around them) at your chosen rate, down to 30% of full size. After 5 minutes without videos they grow back to full size over your chosen time.

## 0.1.25 - 7 Dec 2026

- Two tiers of admin. Existing admins are now super admins and see everything. The new Admin role sees the admin page only for the sources they can see themselves: other sources' videos, recipes, tags, creators, watches and schedule are left out, and with videos off for them there are no Videos, Tags or Creators tabs. Admins manage only accounts that see nothing beyond their own reach, can't make super admins or add sources, and don't see the importer status or yt-dlp plugins. The request panel (watches, recent imports, imports) is limited to visible sources for requesters and admins too.
- With videos off, nothing mentions videos: Settings has no Autoplay, and the Moods, Collections, Taste, Matches and Requests text talks about recipes. Mood rules can now be built from recipe tags and authors too.
- After logging in, a popup shows how to install Tastebud as an app on Android and on iPhone or iPad (also in Settings > Install as an app).

## 0.1.24 - 7 Dec 2026

- Videos are optional: Admin > Users and access has a Videos switch for guests, for each user, and in a new "New users" entry that accounts you create from now on start with (along with its sources). With videos off a viewer gets recipes only: no video feed or Videos menu item, the app opens on Recipes, and video files, collections and moods leave videos out.

## 0.1.23 - 7 Dec 2026

- Watches look further back: instead of only the latest 30 videos (and stopping after three it already had), a check keeps listing further back, twice as deep each time, until it finds `WATCH_CHECK_LIMIT` (30) videos it doesn't have, reaches the end of the listing, or has looked `WATCH_SCAN_MAX` (new, default 1000) deep. Sources that rarely post now fill in their older videos.

## 0.1.22 - 7 Dec 2026

- Matches: link your account with someone else's (burger > Matches; one of you shows a code, the other enters it) to compare recipe likes. Each link shows how many recipes you both like and how many they like that you haven't judged yet, and opens either as a recipe feed. Liking a recipe a linked account already likes shows an "It's a match!" screen; matches they make while you're away show the next time you open Recipes. Only recipe likes are shared. Either side can unlink.

## 0.1.21 - 6 Dec 2026

- Collections and moods each have a sort order (recently added for collections, most popular, newest first, oldest first or shuffle) and an "Only new" switch that hides videos you've watched and recipes you've judged. Set them with the '⋯' on a collection tile (every collection, Liked and Favourites too) or in the mood editor. Applies to both the video and recipe feeds.

## 0.1.20 - 6 Dec 2026

- Recipes: a category button at the top left of the recipe feed. It opens a picker of courses, cuisines, the site's categories and ingredients, each with how many recipes you haven't judged yet, with a search box. Picking one narrows the feed to that category; "All recipes" goes back.

## 0.1.19 - 6 Dec 2026

- Recipes (Phase 9): a separate card feed (burger > Recipes) for text recipes from recipe websites, first RecipeTin Eats. Drag a card right to like or left to dislike, or use the buttons; tap for the description, ingredients, times and rating, with "Open recipe" for the method. Guests get a Next button.
- The importer scrapes schema.org Recipe data from a site's sitemap or any listing page, through the proxy, a few seconds apart, and remembers pages that aren't recipes. It saves a photo and the full metadata JSON, and tags each recipe by ingredient, course, cuisine and the site's categories.
- Tags and creators are shared with videos, so taste carries across both feeds. A recipe dislike counts lightly against its course and cuisine. Liked, Favourites and custom collections hold recipes too.
- Admin: a source's kind (Videos or Recipes) in Sources, and a Recipes tab to list, hide and delete recipes. Requests send recipe-site URLs to the recipe scraper.

## 0.1.18 - 6 Dec 2026

- Watches can be edited in the request panel: change the name, see the URL and change it. A new URL is matched to its source again and starts like a new watch.

## 0.1.17 - 6 Dec 2026

- Videos from sites that give no thumbnail (e.g. Redgifs) now get one: the importer saves a frame of the video. Videos imported earlier get theirs the next time the importer runs a job.
- Creators without a profile picture now show the thumbnail of their most popular video, cropped to a circle, until a real picture arrives.
- Scrolling back up keeps the right order: the active video now comes from the scroll position, the slide stays put when the address bar changes the screen height, and a late "move to next" no longer pulls you forward after you've scrolled yourself.
- The admin page no longer links video titles or creator names to the source site.
- New per-source "Link to the site" switch (Admin > Sources). When off, nothing links back to that site: no "Open on" button, no video or creator URLs from the API, and links to it in descriptions show as plain text.

## 0.1.16 - 6 Dec 2026

- A tap no longer turns the sound on. Sound only changes with the mute button; the Sound setting is gone.
- Favourites heart beside the caption: one tap adds the video to Favourites or takes it out (keyboard `f`). The Like button in the tap row is now a thumbs up.
- New Requester role (Admin > Users and access): a standard user who can also import a URL, create and manage watches, and use Fetch more or Watch on a creator or tag from a video's info sheet. Fetch more imports the latest 30 (`REQUEST_IMPORT_LIMIT`) from the source's creator or tag link.
- The admin pop-out is replaced by a request panel (menu > Requests) with only the import features. Menu > Admin now opens the advanced admin page.
- Advanced admin has new Sources (name, base URL, creator profile and tag URL suffixes with link previews, enabled, proxy, add a source) and Importer (today's schedule, rate-limit resets, yt-dlp plugins) tabs.
- API: import, fetch, jobs and watches moved from `/api/v1/admin` to `/api/v1/requests`; new `PUT` / `DELETE /api/v1/videos/{id}/favourite`.

## 0.1.15 - 6 Dec 2026

- The player's caption shows the creator's profile picture beside the title and creator line (hidden when the creator has none or it fails to load).

## 0.1.14 - 6 Dec 2026

Files on Unraid can be changed over SMB.

- Both containers now use `UMASK` (default `002`): new folders are 775 and files 664, so Unraid users (group `users`) can change them from Windows. Before, everything was 755/644 and only the containers' `nobody` user could change it.
- On start, existing files in each service's `/data` folder are made group-writable, and the importer does the same once for the media folder. The first admin password file and the secrets folder stay owner-only. Set `UMASK=022` to keep files owner-only.

## 0.1.13 - 6 Dec 2026

Creator profile pictures, and full details for videos from API-based listings.

- Listings that give full video entries (search, explore, niche, tag and user listings from API-based extractors) were downloaded from the raw media file link, so yt-dlp used its Generic extractor: no title, creator, tags or popularity numbers, and the "already imported" check never matched. The importer now downloads each one from its video page with the site's own extractor.
- Creator profile pictures are saved to `/media/avatars/<platform>/<creator>.jpg` (JPEG, at most 512 px), once per creator: from `uploader_avatar` or `channel_avatar` in the video's info (set by plugins), or from the YouTube channel page. Creators imported earlier get theirs on the next check that lists one of their videos.
- Tastebud stores the picture on the creator (new internal endpoint `POST /internal/creators/avatar` for earlier creators), serves it at `/media/avatars/<creator id>` with the source's visibility, and shows it on the info sheet and the admin Creators tab. Merging creators keeps a picture.

## 0.1.12 - 5 Dec 2026

Override plugins work.

- yt-dlp plugins that override a built-in extractor (`class X(BuiltInIE, plugin_name=...)`) now handle the new kinds of link they add. The importer turns off yt-dlp's lazy extractors (`YTDLP_NO_LAZY_EXTRACTORS=1`), which matched links against the built-in URL patterns only, and builds the extractor list after the plugins load.
- Admin > yt-dlp plugins lists override plugins as "replaces <extractor>" instead of saying the plugin adds nothing, and shows an error if yt-dlp wouldn't use one.

## 0.1.11 - 5 Dec 2026

Advanced admin page.

- New admin page at `/admin` (link at the top of the Admin pop-out), with tabs. The pop-out keeps the quick tools.
- Videos: search, filter by source, status, creator or tag, sort by imported, published, popularity, site views, user likes or dislikes, or title. Edit the title, re-tag, hide or unhide, and delete (removes the files too, and watches won't fetch it again).
- Tags: groups of similar names (spacing, punctuation, accents, case, plural 's') with one-click merge, plus tick-and-merge, rename, hide and delete. Counts show videos and Tastebud users' likes and dislikes, not the source site's.
- Creators: the same, with a source filter and a followers sort. Merging is limited to one source.
- Users and access: create users (including admins), change role, disable, reset passwords, and set which sources each user and guests can see.
- Re-tagging, merging and deleting rebuild users' taste scores from their verdicts.
- Local development keeps app data and media in visible folders (`appdata\`, `media\`, git-ignored) rather than Docker volumes.

## 0.1.10 - 5 Dec 2026

yt-dlp plugins.

- The importer loads yt-dlp plugins from `/data/yt-dlp-plugins` (Unraid: `/mnt/user/appdata/tastebud/importer/yt-dlp-plugins`), one folder or zip per plugin in yt-dlp's layout (`<plugin>/yt_dlp_plugins/extractor/*.py`, `.../postprocessor/*.py`), plus plugins installed from PyPI.
- Admin > yt-dlp plugins: upload a plugin zip (yt_dlp_plugins at the top, or inside one top folder as in GitHub's Download ZIP), remove one, see what each plugin loaded and any load errors, and restart the importer to pick up plugins copied in by hand. Zips are checked: no unsafe paths, links or zip bombs; 20 MB limit.
- After a change the importer restarts itself once the jobs already queued have run (yt-dlp loads plugins once per process), and Docker starts it again. Queued jobs carry over.
- `EXTRA_PIP_PACKAGES`: plain PyPI package names, installed each time the importer starts, through the network guard (proxy, DNS over HTTPS). The result and pip's output show in Admin; a failure never stops the importer starting.

## 0.1.9 - 5 Dec 2026

Reset the rate limiter.

- A source cooling down after a rate limit or bot check now has a **Reset rate limiter** button, on its watches and in Today's schedule (Admin). It clears the cooldown and its strikes, so the next rate limit starts from the base cooldown again.
- Checks already skipped today stay skipped, so the site isn't hit with all of them at once; use **Check now** to try one straight away.
- API: importer `DELETE /api/cooldowns/{source_key}`, admin `DELETE /api/v1/admin/cooldowns/{source_key}`.

## 0.1.8 - 5 Dec 2026

Proxy or direct, per source.

- Each source has a "use the proxy" setting (Admin > Sources), on by default for every source, including new ones. Untick a source and its imports and watch checks connect directly instead of through `PROXY_URL`. DNS stays on HTTPS either way.
- The importer asks tastebud (`GET /internal/sources`) at the start of each job. If it can't tell (tastebud unreachable, or a URL that matches no source), it uses the proxy, so nothing leaks by accident. The job log says which way it went.
- Only the job's own thread may go direct; the leak guard still blocks everything else.

## 0.1.7 - 5 Dec 2026

Importer network: proxy only, and no plaintext DNS.

- `PROXY_URL` (e.g. privoxy at `http://10.38.1.2:8119`): every yt-dlp request goes through it, and yt-dlp's own downloader is forced so ffmpeg never fetches anything itself.
- No leaks: while a proxy is set, the importer refuses any direct connection to a public address (only the proxy and private addresses such as the tastebud container are allowed). If the proxy is down, checks fail; they never fall back to a direct connection. Child processes get the proxy too (`HTTP(S)_PROXY`), and tastebud is always reached directly over the compose network.
- DNS over HTTPS: outside names are never looked up with plaintext DNS. They are resolved over HTTPS (`DOH_URLS`, default Cloudflare `1.1.1.1` then Google `8.8.8.8`, by IP so no lookup is needed to reach them), through the proxy when one is set. No fallback to plaintext. Container names and localhost still use Docker's built-in resolver, which answers them on the host.
- The importer status (Admin) shows the proxy, the DNS mode and a count of blocked connections.
- A bot check ("confirm you're not a bot") is now reported as the site refusing us, and only watch jobs mention the pause.
## 0.1.6 - 5 Dec 2026

Phase 6: Watches.

- Creator, tag and URL watches. Creator and tag URLs are built from the source's suffixes (e.g. `https://www.youtube.com/@andy_cooks/shorts`); a URL watch is matched to its source by host.
- Daily schedule: at midnight Australia/Sydney the enabled watches are shuffled and spaced evenly across the day, each with up to 10% random jitter. A watch added during the day goes into the largest gap left; if the importer starts mid-day, today is planned over what is left of it. Only one watch runs at a time; checks still due after the day ends are skipped.
- A new watch imports its most recent `INITIAL_IMPORT_LIMIT` videos (default 30). Later checks look `WATCH_CHECK_LIMIT` deep (default 30) and stop downloading after three videos in a row they already have.
- Rate limits: on HTTP 429 (or a "confirm you're not a bot"), the watch stops and its source cools down for `RATE_LIMIT_COOLDOWN_HOURS` (default 2), doubling on repeats; that source's checks are skipped until it ends, and a successful check resets it.
- Metrics from each check's listing are sent to tastebud (and written to the metadata JSON) for videos published in the last `METRICS_REFRESH_DAYS` (default 30).
- Admin sheet: a Watches section to add a creator, tag or URL watch (with a preview of the URL it checks), turn watches on and off, check now, remove, see the next and last check, cooldowns and today's schedule.
- Importer API: `/api/watches` (CRUD and `/check`) and `/api/schedule`; tastebud admin passthroughs under `/api/v1/admin/watches` and `/api/v1/admin/schedule`.
- Compose passes the feed and importer settings through (`WATCHED_SECONDS`, `PREFERENCE_WEIGHT`, `INITIAL_IMPORT_LIMIT`, `WATCH_CHECK_LIMIT`, `METRICS_REFRESH_DAYS`, `RATE_LIMIT_COOLDOWN_HOURS`, `SLEEP_*`), documented in `.env.example`.
## 0.1.5 - 5 Dec 2026

Phase 5: Library.

- Collections screen (menu > Collections): Liked, Favourites and your own collections as tiles with a cover and count. Create, rename and delete your own; Liked and Favourites can't be renamed or deleted, and Liked fills itself from likes.
- Save to collection: a new bookmark control (and the s key) opens a sheet with a tick for each collection, plus making a new one on the spot.
- Moods (menu > Moods): smart groups from creators and tags, with an icon. The editor searches the tags and creators you can see, most videos first.
- History and Disliked feeds, from the Collections screen.
- Filtered feeds for collections (newest first), moods (most popular first), history and dislikes. They include watched videos and follow source visibility.
- Taste screen (menu > Taste): your creators and tags by score with like and dislike counts. Hide one to keep it out of your main feed and moods (only for you); show it again from the same screen.
- API: `/api/v1/collections` (+ items), `/api/v1/moods`, `/api/v1/hidden`, `/api/v1/creators` and `/api/v1/tags` search; feed filters `collection:<id>`, `mood:<id>`, `history`, `disliked`.
## 0.1.4 - 5 Dec 2026

Phase 4: Verdicts and feed (code complete; still needs a test on a real phone).

- Swipe right to like, left to dislike: the video follows the finger and tilts, a LIKE or NOPE stamp fades in, and releasing past the threshold (or flicking) commits the verdict and moves on. Releasing early snaps back. The gesture axis is locked in the first few pixels so swiping never fights scrolling. Guests can scroll but not swipe.
- Tap controls: dislike, info, undo and like. Keyboard on desktop: arrows, u (undo), i (info), m (mute), space.
- Verdict API (`PUT`/`DELETE /api/v1/videos/{id}/verdict`) with undo, plus view tracking (`POST /api/v1/videos/{id}/view`).
- Each user gets built-in Liked and Favourites collections; likes go into Liked automatically and leave it when the like is removed.
- Scoring: a like counts for the creator and every tag, a dislike only against the creator; changing a verdict reverses the old effect. `GET /api/v1/scores`.
- Popularity per source from view count, views per day (2 day floor) and engagement, as percentiles; missing metrics get the source median. Recomputed on import, on metric refreshes and hourly.
- Main feed shows unwatched videos only (a verdict, or 3 seconds of play), ranked by popularity with a 20% lean towards your taste. Guests get popularity order and keep their watched list in the browser.
- Source visibility per guest and user (all, all except, only), applied to the feed, video pages and media files. Admin > Guest access sets which sources guests see.
## 0.1.3 - 5 Dec 2026

Phase 3: Player (code complete; still needs a test on a real phone).

- Installable PWA: web app manifest (logo pack icons, standalone, portrait) and a service worker that caches the app shell only, never videos or the API.
- Full-screen vertical player with snap scrolling. Videos autoplay muted and loop; the first tap turns sound on and the choice is remembered. The next two videos (and the previous one) are preloaded; far away ones are unloaded to save memory.
- Only a small burger icon and mute icon stay on screen. The title and creator fade after a few seconds and come back on tap; a tap also shows a control row (Info for now).
- Info sheet with title, creator, source, tags, published date, views, likes, comments, length and the full description (line breaks kept, links clickable). Tapping a creator, tag or source opens a filtered feed; the back button returns.
- Burger menu: Feed, Settings (sound, autoplay, change password, version), Admin (admins only), Log in / Log out.
- A first Admin sheet: import a URL, follow the job history and logs, and choose which sources guests can see.
- Source visibility per viewer (all / all except / only), with admin API endpoints. Guests see nothing until an admin allows a source; users see everything by default.
- Video and thumbnail files are served with HTTP range requests and the same visibility checks (404 when hidden).
- Guest mode: guests can watch and scroll the sources they're allowed to see.
- Static files are revalidated on every load, so updates show up straight away.
## 0.1.2 - 5 Dec 2026

Phase 2: Importer.

- Sources with base URL and creator / tag URL suffixes; YouTube is seeded. Watch URLs are built from the suffixes.
- One-off imports of a video, channel or playlist (`POST /api/import` on the importer, `POST /api/v1/admin/import` for admins), run one at a time by a background worker with a job history and log.
- Downloads are H.264 + AAC MP4 (shorter side up to 1080, so vertical videos stay full HD), remuxed with faststart, or transcoded only when needed. Thumbnails are saved as JPEG.
- Full yt-dlp metadata saved to `/media/metadata/<platform>/<id>.json` with a `tastebud` block (job, import time, metric refreshes). Expiring auto-caption URLs are reduced to their language codes.
- New content only: a download archive plus the importer DB, so nothing is fetched twice and deleted videos are not fetched again. Later runs refresh metrics for videos already imported.
- Videos, creators, tags and metric history are registered with tastebud through `/internal/videos` and `/internal/metrics`; failed registrations are retried on the next job.
- A rate-limit error (HTTP 429) stops the job; an out-of-date yt-dlp is logged with a clear hint.
- Deno added to the importer image for full YouTube format support.
## 0.1.1 - 5 Dec 2026

- Unraid deployment: `deploy/unraid/docker-compose.yml` builds from GitHub, publishes on port 5001 to match SWAG's `tb.subdomain.conf`, and trusts SWAG's forwarded client IP.
- Service tokens are generated on first start into a shared `/secrets` folder; the first admin's password is generated into `initial-admin-password.txt` when `ADMIN_PASSWORD` is empty. No secrets need typing in.
- `/internal` returns 404 for anything that came through a reverse proxy.
- Logo pack icons added (favicon, app icons, login page).

## 0.1.0 - 5 Dec 2026

Phase 1: Foundation.

- Two services, `tastebud` (web app) and `tastebud-importer`, each with a Dockerfile, plus `docker-compose.yml` and `.env.example`. Containers run as `PUID` / `PGID`.
- SQLite databases in WAL mode with Alembic migrations, run automatically on start.
- Users with `admin` and `user` roles. Passwords hashed with argon2, minimum 12 characters.
- First admin created from `ADMIN_USERNAME` / `ADMIN_PASSWORD` when there are no users.
- Login, logout and change password. Long-lived server-side sessions (365 days, extended on use) in HttpOnly, SameSite cookies, with CSRF protection on writes.
- Login rate limiting: 5 failures per 15 minutes per account and per IP.
- Admin API to list, create and edit users (role, enable or disable, reset password). There is always at least one active admin.
- `/internal` API on tastebud and `/api` on the importer, each behind its own bearer token.
- Health checks on both services (`/health`), used by Docker.
- Minimal login page; the player arrives in Phase 3.
- `scripts/check.ps1` runs ruff and pytest for both services inside Docker.
