# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

## [1.20.0] — 2026-12-21

- Timeline adds **Flow**, a looping photo stream with three depth layers
  based on ratings, chronological or random playback, adjustable speed and
  density, and full-screen viewing.
- In-depth adds a rotatable 3D scatter plot with zoom, panning and XY, XZ
  and YZ views. Colour points by the Z coordinate or each photo's dominant
  colour. Hover or tap a point to inspect its three values.
- In-depth adds an XY plot for 11 image and exposure measurements. Compare
  photos with a mean or median trend, colour points by a third measurement,
  time of day or capture date and time, or show each photo's dominant shade.
  Set colour limits to keep outliers from compressing the scale.
  Zoom either axis independently and pan across
  the plot. Drag a rectangle to open the corresponding photos in Selection
  or export their paths.
- Tasks can filter untagged photos, dominant and centre colours, and focus.
  A separate time filter works alongside camera and exposure settings,
  including ISO, shutter speed and actual or 35 mm equivalent focal length.
- Tasks can add or remove a tag across all matching photos, including those
  on pages you haven't opened. Undo reverses the last bulk change in the
  current browser session.
- Tags now accept underscores and hyphens. Tag searches match both characters literally.
- Each photo can have up to five tags. Editors show a count and the Selection
  list shows how many tags are hidden when the column is narrow.

## [1.19.0] — 2026-12-13

- **In-depth** builds heatmaps across 22 dimensions. Filter by multiple
  years, camera brands, models and lenses. Each list shows choices that
  match the other filters. Switch between grouped and exact exposure settings,
  compare sharpness, ratings, photo counts and file sizes, and open a cell's
  photos in Selection. Click a column heading to sort all rows in the browser.
- The application is now called PhotoArchiveMax. On Windows, launch it with
  `PhotoArchiveMax.bat`. Existing shortcuts to `photostats.bat` still work.
- **Tasks** exports filtered file paths as CSV with an option to include paired
  RAW files. **Selection** offers file, folder and photo views.
- Launcher settings let you choose the database and thumbnail cache locations
  and set the number of workers for image analysis.

## [1.18.1] — 2026-12-01

- Timeline, Portfolio and Statistics show larger, uncropped hover previews with
  the photo's metadata. In Statistics, use a thumbnail in the strip, a filename
  or the thumbnail in an expanded row. The preview appears after the image is
  ready, with the photo and metadata together.
- Timeline and Portfolio put the extra filter on the right of the toolbar.
  Controls wrap on narrower screens, selected tags stay below the controls,
  and **Help** starts collapsed.
- The launcher shows the photo count, database size and thumbnail-cache size.
  Storage sizes refresh in the background.
- **Show duplicate group** in an expanded Selection row lists matching files
  across folders. Click a path to open the photo card.
- The launcher reports a busy port. On Windows, the server rejects a second
  instance on the same address, so an older instance cannot share the port.

## [1.18.0] — 2026-11-30

- Portfolio starts with a continuous square grid in capture order. **Show dates**,
  **Show day borders** and **Show big pics** can be enabled independently. Large
  tiles pack around neighboring photos. Capture time is available in thumbnail
  tooltips and at the top of the photo card.
- Timeline and Portfolio prioritize visible thumbnails while scrolling. The
  server can reuse cached previews and embedded thumbnails, and versioned
  thumbnail URLs refresh when the source photo changes.
- Rating, tag and comment edits stay in sync across Statistics, Timeline,
  Portfolio and photo cards. Bulk tag edits refresh photos already loaded in the
  browser.
- Statistics uses a single database snapshot per request. Statistics responses
  and folder totals are cached against the catalogue revision. The duplicate
  rule reports database errors instead of interpreting them as unsigned photos.
- **Rescan folders** reports unreadable paths and continues with verified
  changes. An incomplete folder affects discovery in that branch. A file that
  cannot be read defers only the moves it could make ambiguous.
- Scan, signature and rescan writes use one writer per catalogue. Temporary
  heartbeat write failures leave the job running, and a new run can recover
  after an interrupted writer has exited.

## [1.17.1] — 2026-11-26

- Find missing files through **Rescan folders**. Web requests use the saved
  catalogue status for lists and exports.

## [1.17.0] — 2026-11-25

- Timeline adds **Portfolio**: a continuous full-width mosaic with ordinary-size
  date tiles and no day headers, separators, day action buttons or Show all,
  badge-free photos, and larger 5+/five-star images on a grid of ordinary
  squares sized to match Timeline where four columns fit. Comments overlay
  the bottom of the image. The client orders 5+,
  five stars and all remaining photos as three capture-time groups, also used by
  card navigation.
  **15 per day** shows exactly 15 matching photos per day, excluding its date
  tile; shorter days show all matches. Date tiles stay in date order. Each day
  forms one connected area with a thin muted outline in the gutters, and
  neighboring days pack into free space alongside large photos.
  Resizing keeps the selection; disabling the limit automatically loads full
  days with pagination and virtualization. View switches keep filters and position.
  5+/five-star images span 3×4, 4×3 or 4×2 cells by aspect ratio. A very sharp
  centre with soft or very soft edges takes 4×4 when both sharpness measurements
  are available. Thumbnails fill their tiles with a centred crop. Blank,
  ordinary-size squares fill the remaining gaps with a blend of nearby photo
  colors or 50% gray. Day outlines and dates can be hidden independently.

- **Rescan folders** previews new, changed, moved and missing files in selected
  folders. Applying a match preserves the photo ID and annotations. Missing
  records stay in the catalogue and are excluded from web results and exports.
  The web server regularly checks indexed paths while the interface is open.
  The EXIF pass no longer removes missing records and clears stale signatures
  and image analysis when file size or modification time changes.

- Photo information shows each linked RAW file's full path and a **Show RAW in
  Explorer** button in Selection and Timeline. Multiple companions have separate
  actions; photos without RAW show neither. Reveal uses the current catalogue
  pair and retains local-only file action restrictions.

- RAW and JPEG files with the same Unicode-normalised, case-insensitive filename
  stem and EXIF capture time to the second are paired across all indexed folders.
  The JPEG carries a RAW badge in Selection, Timeline and photo cards; paired RAW
  files are excluded from lists, statistics, filters, maps, tag counts, bulk tag
  edits and exports. Unpaired RAW files remain visible. Pairing follows catalogue
  changes automatically and transfers no annotations. New RAW discovery still
  requires including RAW in the scan. Migration preserves existing file rows.

- Timeline's **Focal lengths** filter uses 35mm-equivalent values for option
  counts, day selection, highlights, full-day pages, cards and bulk tag updates.
  Client matching uses the same field, included in lightweight photo records.
  Missing equivalents appear as **not specified**, without falling back to actual
  focal length. Statistics' equivalent toggle remains independent.

- The web navigation calls the folder tree **Folders**. Existing links to the
  tree still work. The launcher uses the same dark palette as the web interface.
- The Timeline tag menu stays within narrow screens when the toolbar wraps.

## [1.16.0] — 2026-11-15

- Timeline adds **Remove tags** under each day. Its searchable checklist includes
  every tag on photos matching the current filters, with per-tag counts. Removal
  affects the whole filtered day, including photos hidden by the 15-photo limit,
  and warns about excluded photos. Multiple selected tags are removed atomically
  from a frozen target set, including when removing the current filter tag;
  unrelated tags and excluded photos are preserved. Stale previews require review.
  Saving refreshes Timeline membership, tooltips, badges and Statistics data.

- Timeline adds **Add tags** under each day: a searchable tag picker adds existing
  or new tags to every match after all Timeline filters, including photos hidden
  by the 15-photo preview. It previews affected/excluded counts and warns when
  filters hide part of the day. Existing tags are preserved; duplicates ignored.
  A single transaction freezes the target set and rejects the whole batch if any
  photo would exceed three tags. Concurrent archive edits require reviewing fresh
  counts before retrying. Saving refreshes day thumbnails and Statistics data.

- Timeline thumbnail tooltips include camera model, lens, a single line of
  exposure settings, tags and comment. Separate tag and comment-bubble badges at
  bottom right indicate each annotation independently; empty lens/tag/comment rows are
  omitted from tooltips. Annotation edits update tooltips
  and badges in visible and cached day selections. Required metadata is included
  in thumbnail records without per-hover requests; paths, coordinates and image
  analysis remain in full-card responses.

- Timeline orders both highlights and full days on the client: 5+ first,
  other rated and unrated photos next, bad last even after unrated. Each group
  follows capture time, using photo IDs to stabilise equal timestamps. Highlight membership
  retains its rating/seed rules. Visible expanded days collect lightweight
  metadata in batches before sorting and revealing thumbnails, avoiding jumps
  when later batches contain earlier photos. Card navigation uses the displayed
  order; server SQL is unchanged. Browser tests deliberately reorder responses
  across batches and exercise duplicate timestamps and rating edits between groups.

- Timeline adds a single extra filter for year, camera model, lens, focal-length
  range or aperture range, combined with its tag/rating options before the daily
  display limit. A searchable option picker loads 30 values at a time, supports
  Unicode and More, and clears its value when changing dimensions. Ranges share
  Statistics definitions. The selection is kept in memory only; Analyse day
  continues to open the entire day. API and browser regressions cover the picker,
  pagination, range boundaries and obsolete option responses.

- Server, scanner and job tracking now use one transactional, versioned schema.
  Legacy catalogues upgrade without rescanning or losing photo IDs and annotations;
  expression indexes are rebuilt when their definition changes. Nonempty catalogues
  get a verified SQLite backup before migration. A transactional data revision
  tracks photo, annotation and signature-mode changes for future caching.

- SQLite planner statistics are bootstrapped for existing catalogues and refreshed
  after index changes or substantial scanning/analysis changes, outside GET requests.
  `/api/db/diagnostics` reports schema history, revision and maintenance results.
  Database regression tests and a reproducible, privacy-preserving benchmark cover
  migrations, concurrency, rollback and Timeline distributions. Server request
  connections are closed explicitly. Smoke and licence checks no longer hide an
  incorrect page or reject a valid licence because of line wrapping. Test output
  uses UTF-8 on Windows; SQLite failure-injection checks support Python 3.10.

- **Timeline** has independent multi-tag selection (match any), three rating
  modes (good to bad, good only, 5+ only), an Include unrated toggle and an
  independent 15 per day display limit. The limit applies after every filter;
  Show all expands every matching photo when more than 15 remain. With the limit
  off, every match is shown with paged loading and virtual thumbnails, regardless
  of the unrated setting. Counts, cards and day cursors
  share the filters. Rating/tag edits refresh the affected day. New options reset
  on reload; Back and page switching retain the current view. Analyse day still
  opens the entire day in Statistics. Stable seeded ordering, date order, Refresh
  and lightweight metadata are preserved. API and real-browser regressions cover
  filter combinations, large-day paging, edits and obsolete network responses.

- A **Directories** page shows the whole indexed archive as an expandable,
  searchable tree, with recursive file counts, successful colour-and-sharpness
  counts and total sizes. **Analyse** applies a directory and its descendants to
  Statistics while keeping other filters. **Refresh** updates the snapshot on
  demand and keeps expanded branches. Directory names containing SQL wildcard
  characters are matched literally when selecting files.

- Sharpness filters use indexes on the centre and edge measurements instead of
  repeatedly scanning the whole archive for the statistics panels. Existing
  databases get the indexes when the server or scanner next starts.

- Brightness, contrast, aperture, shutter speed, 35mm-equivalent focal length
  and colour/black-and-white filters are indexed as well. A capture-time index
  speeds up the default photo-list order. Both programs add these automatically
  to existing databases.

- HTTP request logs include server response time in milliseconds alongside the
  URL and status, in both the launcher window and the terminal. Timing ends when
  response headers start being sent, excluding body transfer and browser rendering.

### Known limitations

- Files moved or renamed outside the program are not reconciled with their old
  catalogue records. A normal EXIF scan can remove the old record and its user
  annotations, then import the new path as a separate photo. Missing-file cleanup
  currently checks the whole catalogue, including unselected folders; an offline
  drive can therefore lose catalogue records. Filesystem reconciliation remains
  planned work; schema migration backups do not make EXIF scanning a safe relink.
- Re-reading EXIF after content changes at the same path currently retains old
  signatures and image-analysis results. A forced EXIF pass also leaves missing
  records in the catalogue. These scanner limitations are unchanged in this release.

## [1.15.0] — 2026-10-29

- Sharpness, in the centre and at the edges, and a **Focus** panel that
  compares the two: soft throughout, centre sharper, edges sharper, evenly
  sharp. The image pass decodes each photo a second time, grey, at 1500 pixels
  on the long side, and measures the variance of the Laplacian in 64-pixel
  squares; empty squares are left out and each region scores its sharpest
  tenth, so a portrait against a background out of focus still reads sharp.
  The bands started out as fifths of a real 130 000-photo archive and live in
  `app.py`, so they can be tuned without a re-scan. The photo card and the
  expanded row show the bands with their numbers, and the CSV export has two
  more columns. The list sorts by sharpness — the sharper region, the centre or
  the edges — and while it does, its last column shows that number instead of
  the focal length.
  Colour is decoded exactly as before, so no colour changes. An archive whose
  colours are done only has sharpness measured; it carries its own version
  counter, `SHARP_VERSION`, kept per photo, so re-measuring sharpness never
  re-counts colour. The pass takes about twice as long.
  Pillow 10.3 or newer is now required; the launcher upgrades an older one by
  itself.

- The page shows what the scanner is doing. A small line at the top says which
  pass is running and how far it has got, with a bar, and after it ends whether
  it finished, was stopped or failed, and when. It works however the pass was
  started — window, terminal or schedule — because the passes write their
  progress into a new `jobs` table that the page polls; nothing leaves the
  computer. A pass killed by the Stop button cannot report that itself, so each
  writes a heartbeat from a thread of its own and a silent one reads as stopped
  after twenty seconds. The numbers are not reloaded behind your back: the line
  offers *refresh* instead. The folder check is not shown, as it still writes
  nothing.
  A page opened while a pass runs holds the Selection panel back — its
  thumbnails are read off the disk the scanner is busy with, and the two
  together crawled. It fills in when the pass ends, or at *show them now*.

- The interface can be opened from a tablet or a phone on the same network. The
  launcher has an *allow access from the local network* box with a red warning
  under it: there is no password, and anyone on that network sees the archive
  and can change ratings, tags and comments. The box is off at every start and
  locked while the server runs. The server then listens on the computer's
  private home-network address only — never on every adapter, and not at all if
  the only address is public.
  *Show in explorer* and *Open file* now work only from the computer running
  photostats and only while it listens on `127.0.0.1`; otherwise the buttons are
  gone from the page and the server refuses them with 403. They act on the
  server's computer, and from the sofa they would open windows on an empty desk.

## [1.14.0] — 2026-10-01

- Comments on photos. Any photo takes one line of your own text, up to 256
  characters counted as characters — Cyrillic and emoji fit as well as Latin.
  It is written and read in full in the photo card, under the tags; in the list
  and on the thumbnails a comment shows only as an icon, with the text on hover.
  There is no panel or filter for comments, by design. They are stored in a new
  `comment` column of `photos` that, like `mark`, no scan ever writes, and they
  come out in the CSV export as a column of their own.

- Grey survives daylight, and the centre of the frame is the subject rather than
  the room. `ALGO_VERSION` goes to 14, so the next scan re-analyses the archive;
  on 400 random frames the dominant colour changes for 10% and the centre colour
  for 20%.
  - **A pixel is achromatic below 0.14 saturation, not 0.10.** The old line sat
    under the tint daylight itself leaves on a neutral surface — grey paving in
    October sun measures a median of 0.12 — so half of it counted as coloured
    and a grey cat on grey stone came out yellow. Grey, black and white together
    go from 14% of the archive to 20%. Not higher than 0.14: by 0.18 it is 26%,
    and frames that are merely muted start being counted as black and white.
  - **The centre region is a quarter of the frame area, not half** — the middle
    half in each direction. Half the area is still mostly the room: a baby in a
    white hat in a dark restaurant scored 37% black against 32% white there, and
    the background won the one measure meant for the subject. A subject placed
    off centre now falls outside the square, which is the price of the change.

- The selection exports as a bare list of paths — *export paths as CSV* in the
  selection panel. One full path per line under a `Path` header, sorted by path,
  following whatever is filtered, so `Import-Csv` reads it without arguments and
  a script can copy what you rated 5+ or delete what you marked bad. The
  separator is a comma rather than the semicolon of the other export: this file
  is one column read by a program, not a table read by Excel, and a folder named
  "Photos, 2019" only comes through as one field when the comma is the separator
  that quotes it.
  The program still never moves, renames or deletes a photo of its own accord.
  It hands over the list; what runs next is the decision of whoever runs it.

- Warm colours are named more like the eye names them. Three rules changed, and
  `ALGO_VERSION` goes to 13 with them, so the next scan re-analyses the archive.
  Brown was the commonest colour in an archive of 105 000 photos and is now
  fourth: on 700 random frames it falls from 153 to 93, orange rises from 72 to
  109 and yellow from 54 to 70.
  - **A merged family is named by its own average colour** rather than by the
    group in it with the most pixels. A golden maple was 43% brown against 28%
    orange and 21% yellow — its shaded half outnumbered each of the lit halves
    separately — so a plurality of 43% named the whole 92%. The average is the
    swatch shown beside the name, so a frame can no longer be called brown while
    displaying an ochre chip. Where the average falls outside the family,
    counting decides as before: the name must be a colour the frame really has.
  - **Brown ends at half brightness, not at 0.62.** The old line meant a
    brightest channel of 158, and rgb(158, 102, 43) is ochre, not chocolate. It
    made brown 30% of the archive; at 0.55 it was still 22%, at 0.50 it is 13%.
    What brown gives up divides between the two colours the eye would have used
    anyway: muted light tones read as gold, vivid ones as orange. It does not go
    lower — at 0.45 brown is 5% and orange inherits everything, tans included,
    which only moves the crowding from one name to another.
  - **Orange gives way to yellow at 40°, not 45°.** A sunlit autumn crown
    measures 35 to 50° at nearly full purity and reads as yellow all through;
    below 40° are the hues nobody calls yellow — skin, terracotta, a ripe orange.
  The purity ceiling that separates gold from a ripe orange is untouched, and so
  is the brightness below which a warm tone is not a colour at all.

- The photo card flips through the selection: arrows over the edges of the
  picture, or the ← and → keys, with no going back to the list in between. The
  set flipped through is the one the card was opened from — the sorted list from
  a row, the ten random frames from the preview strip — so a thumbnail never
  drops you somewhere else in the archive. Walking past the end of what the list
  has loaded fetches the next page instead of stopping at the three hundredth
  photo of six thousand, and at the ends of the selection the arrow with nowhere
  to go is hidden rather than dimmed. Both work in the whole-window view, which
  keeps the sharper copy as you go; the arrow keys stay out of it while a tag is
  being typed, where they belong to the text.

- Photos take tags: up to three a photo, one word each, letters and digits of
  any alphabet, stored in lower case so `Sea`, `SEA` and `sea` stay one tag. The
  field sits under the rating in an expanded row and in the photo card, and
  offers the tags already in the archive as you type, with the number of photos
  on each — from the whole archive rather than the current selection, or a tag
  used elsewhere would not be offered and the same word would be typed in twice.
  A panel of its own counts them; picking several shows the photos carrying any
  of them. Photos with no tag are not a row there — they are the bulk of an
  archive being tagged, and a bar for them would leave every real tag too short
  to compare. The list has a tags column, and so does the CSV export.
  Tags live in a `photo_tags` table the scanner never writes to, so no pass can
  wipe them, and a trigger clears them when a photo is dropped from the database.
  Case is folded in Python, which folds Cyrillic — SQLite's own `lower()` does
  not — and spellings are composed to NFC, so the two shapes of "й" cannot
  become two tags.

- The photo card opens to the whole browser window on a double-click of the
  picture: card, margins and metadata all step aside. Escape backs out of it one
  step at a time rather than closing everything at once. A sharper copy is
  fetched to match — the thumbnail ceiling went from 1400 to 2800 pixels, which
  is what a full window on a dense display actually needs, and the bigger copy
  only replaces the one on screen once it has arrived, so nothing blinks.

- Photos have a rating. Stars are read from the file's own EXIF (`Rating`, the
  tag a camera writes and Explorer shows — not `xmp:Rating`, so Lightroom's own
  stars stay invisible), and you can rate photos in the interface on top of that:
  one to five stars, a red ✗ for a bad frame, or 5+ for the best. One of the three
  at a time, and clicking what is set clears it, which hands the photo back to
  whatever EXIF said. A group of its own lists the scale — the ratings given,
  not the unrated majority, which set the scale for every other bar — the
  selection can be sorted by it, and the control sits both in an expanded row and
  over a thumbnail in the preview strip.
  Ratings you give live in the database and nowhere else; no file is ever written
  to. They are kept in a `mark` column the scanner does not own, so re-reading
  metadata — which this release does, `EXIF_VERSION` having changed — cannot wipe
  them.

- Comments and docstrings across the program are in English. They were Russian in
  `app.py`, `scan.py`, `launcher.py`, `dupkey.py`, `web/index.html`, the batch file
  and `.gitignore`, which put half the reasoning in the code out of reach of anyone
  who does not read it. No code changed: the colour names in `COLOR_RENAME` and the
  Cyrillic seconds suffix in `rstrip` are data and stayed as they were.

- A folder can be checked against the archive before it is added: **Check a
  folder** in the window, or `scan.py --check-dups FOLDER`. It reports how many
  of the files are copies of what you already have and how many are new. The
  database is opened read-only, so the check cannot write to it; files that are
  in the archive at that very path are counted apart from copies, since they are
  the archive rather than duplicates of it. The rule is the one the duplicate
  panel uses, and both now read it from one place — `dupkey.py`.
- Fixed: `scan.py --hash-only` refused to start, and with it the **Sign files**
  button. The argument check demanded a folder from a pass that works off the
  database and takes none.
- Fixed: stopping the folder check from the window printed nothing. Windows
  sends CTRL_BREAK to a stopped task, which Python ends the process on rather
  than raising KeyboardInterrupt, so the summary never got out.
- Fixed: the map in **Places** painted over the photo card, so opening a photo
  while the map was shown left the map on top of the picture. Leaflet stacks its
  own tiles, controls and attribution far higher than anything in the interface,
  and none of it stayed inside the map's box.

- The program has an icon: viewfinder corners around three bars, in the same
  palette as the interface. It sits on the launcher window, in the taskbar, on
  the browser tab and to the left of the name in the header. At 16 and 24 pixels
  a separate drawing is used — just the bars, no frame, because at that size the
  two run together. `tools/make_icon.py` redraws all of it.

## [1.13.0] — 2026-08-22

- The launcher explains itself. Steps are numbered, every button and the RAW
  checkbox carry a line saying what they do and roughly what they cost, and a
  line at the top says what to do next — worked out from the database, not from
  a fixed script. The passes also show how much is left rather than "not run
  yet".

## [1.12.1] — 2026-08-22

- "Show all" and "show fewer" in a panel no longer reload anything. Expanding a
  list changes nothing about the selection, but it used to refetch everything
  and reset the selection along with its scrolling and expanded rows.

## [1.12.0] — 2026-08-22

- The centre-colour panel is always shown once images have been analysed,
  instead of appearing only after a dominant colour was picked. It is useful on
  its own — picking a centre colour pulls out frames by their subject.

## [1.11.1] — 2026-08-22

- Fixed: the header and the filter bar still scrolled away. A sticky element
  only holds inside its parent's box, and `body` had `height: 100%`, so that box
  ended at the first screenful. The smoke test now guards the rule.

## [1.11.0] — 2026-08-22

- Forest litter no longer comes out red. Dark, muted reddish tones at 345–8°
  now count as brown; wine and dark brick keep their red thanks to a purity
  ceiling on that stretch of the arc. A frame of woodland floor was reported as
  red because those pixels edged out yellow by one point inside the warm family
  and gave it their name. Archives re-analyse themselves on the next image pass.

## [1.10.0] — 2026-08-22

- Only `.jpg` and `.jpeg` are read by default. `.jpe` and `.jfif` are still
  JPEG but are how browsers save pictures, so they moved behind `--ext`.
- Files under 50 KB are skipped as thumbnails, and any already in the database
  are dropped. `--min-size` changes or disables the threshold.

## [1.9.0] — 2026-08-22

- Several values can be picked at once in the When group: months, hours, years
  and months of the timeline. Shift-click selects a range.
- The filter bar is pinned under the header instead of scrolling away.
- The selection list sorts by capture time, file name, file size, camera or
  folder, in either direction.
- The selection can be shown as the folders the photos live in, with counts and
  date ranges; clicking one narrows the selection to that folder.

## [1.8.0] — 2026-08-22

- One `photostats.bat` replaces the five batch files. It finds Python, says
  where to get it if it is missing, sets up the environment on first run and
  opens a small window with the three passes and the interface button.
- Passes and the server now genuinely run at the same time. The database gets a
  busy timeout and WAL where the filesystem allows it; without them roughly half
  the server's queries failed with "database is locked" while a scan was
  running — 891 read errors in a three-second test, now zero.
- Stopping a pass from the window interrupts it the way Ctrl+C does, so the
  batch it has not committed is not lost. Closing the window asks first if
  anything is still running.
- Folders and the RAW setting are remembered in `settings.json`, which is kept
  out of git — it holds your paths.

## [1.7.0] — 2026-08-22

- Licence is now the GNU AGPL v3, with commercial licensing available — see
  COMMERCIAL.md. This replaces the brief move to PolyForm Noncommercial: the
  AGPL is real open source, recognised by OSI and FSF and by GitHub, while still
  giving companies a reason to buy a licence rather than build on it silently.
- The interface header carries a source link, as section 13 of the AGPL expects
  from anything reachable over a network.
- `tools/check_license.py` verifies that LICENSE holds the canonical AGPL text;
  CI runs it on every push.

## [1.6.1] — 2026-08-22

- Licence changed from MIT to the PolyForm Noncommercial License 1.0.0.
  Noncommercial use stays free; commercial use needs a licence — see
  COMMERCIAL.md. Note that this makes the project source-available rather than
  open source.

## [1.6.0] — 2026-08-22

- Neighbouring hue groups now merge when the subject runs across the boundary
  between them: a graded sky no longer splits into cyan and blue and lose to a
  smaller patch of something else. Merging only happens where pixels form a
  continuous band across the boundary, so separate patches of red and purple
  stay separate. The boundaries around green are excluded on purpose — that is
  where one subject usually meets another. Archives re-analyse themselves on the
  next image pass.

## [1.5.0] — 2026-08-22

- The photo card now shows the centre colour. It was only ever visible in the
  expanded list row.
- Brown, orange and yellow now compete as one family when the dominant colour is
  picked, and the winner is named after its largest member. They are separated
  by brightness and purity rather than hue, so that split should not decide which
  colour wins: autumn leaves used to scatter into three groups and lose to solid
  green. Archives re-analyse themselves on the next image pass.

## [1.4.0] — 2026-08-22

- Brown is now only a dark warm tone: wood, bark, chocolate, earth. Wheat,
  straw, sand and sepia used to be called brown and are now yellow, which is
  how they read — light and muted warm is golden, not brown. Bright, pure warm
  tones stay orange. Archives re-analyse themselves on the next image pass.

## [1.3.0] — 2026-08-22

- Olive is now green, not yellow. Sunlit foliage sits at the hue of a lemon and
  was making green frames come out yellow; purity times brightness separates
  the two. Archives re-analyse themselves on the next image pass.

## [1.2.1] — 2026-08-22

- Fixed: the selection list took about forty seconds on a 40,000 photo archive
  and looked empty. Counting the size of a duplicate group scanned the whole
  table for every row on screen; an index on the key expression brings that to
  80 ms.
- The selection pane now says when a request fails instead of showing nothing.

## [1.2.0] — 2026-08-22

- Duplicates now match on capture time as well as name and size. Two different
  frames can share a name and an exact byte count — the second of capture tells
  them apart, and no re-scan is needed since the time was already stored.
- New optional pass `scan.py --hash-only` stores a content signature (size plus
  the first and last 64 KB). Once every file has one the duplicate panel uses
  it, which also finds copies that were renamed. `--hash-full` reads every byte.
- The panel says which rule it is using.

## [1.1.1] — 2026-08-22

- Duplicates are easier to read: the list marks group boundaries, a name with
  copies gets `×N`, and the expanded row shows the exact byte count. Sizes were
  always compared byte for byte, but rounded megabytes on screen made two
  different files look like a wrong match.

## [1.1.0] — 2026-08-22

- Duplicate detection: a new metric with *no duplicates* / *has duplicates*.
- Shooting timeline: the strip and the year axis now share one width. They used
  to drift apart on large archives, and the later years fell off the strip.

## [1.0.0] — 2026-08-22

First public release.

### Scanning

- Walks folders, reads EXIF, stores everything in a single SQLite file.
- JPEG by default; `--raw` adds RAW and DNG, `--all` every supported format,
  `--ext` a custom list. The scanner reports how many files of other formats
  were left out.
- Incremental: only new and changed files are re-read. Rows are updated in
  place, so re-reading metadata never destroys the image analysis.
- ExifTool is used when available (RAW support, maker-specific lens tags),
  otherwise exifread and Pillow.
- Optional image analysis pass (`--colors`, `--colors-only`): dominant colour,
  colour of the central half of the frame, brightness, contrast, chroma and
  clipping. Resumable — Ctrl+C keeps whatever is done.
- Analysis rules carry a version: when they change, the archive is
  re-analysed automatically.

### Interface

- Local web interface, no build step, no external dependencies at startup.
- Panels grouped into When, EXIF metrics, Image metrics and Where; each group
  collapses.
- Cross-filtering: every panel filters the selection, and each panel keeps
  showing its own dimension in full so there is always somewhere to go next.
- Shooting timeline as a film strip; months, hours, camera brands, models,
  lenses, focal lengths, aperture, shutter, ISO, file size and format.
- Camera and lens over time: appears once a camera or lens is picked, with
  first and last frame, days in service and a monthly strip.
- Dominant colour in eleven groups plus `mixed`, with a sub-panel for the
  colour in the centre of the frame — a black cat on a white sheet is white
  dominant, black centre.
- Places: coordinate clusters computed server-side, with an optional map.
- Selection pane: ten random photos, then a text list where any row expands to
  a thumbnail and a summary.
- Duplicate detection by file name and size, case-insensitive; selecting them
  sorts the list by name so copies sit together.
- Current selection exports to CSV.

### Privacy

- Nothing leaves the machine. The map is the only outbound request, it is
  opt-in behind a button, and the reason is spelled out before you press it.
