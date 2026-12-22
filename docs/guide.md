# PhotoArchiveMax user guide

[Install and run](../README.md#install-and-run) · [Русская версия](guide.ru.md)

[Scanning](#scanning) · [Command line](#command-line) · [Duplicates and moves](#duplicates-and-moves) · [Statistics](#statistics) · [In-depth](#in-depth) · [Timeline](#timeline) · [Tasks](#tasks) · [Storage and privacy](#storage-and-privacy)

## Scanning

The [launcher](../launcher.py) remembers your folders in `settings.json`.
Add the top folder of each collection. You can run the web interface while
the scanner works. The status bar shows progress. Click **refresh** to update
the charts. When you open a page during a scan, **Selection** may wait until
the scan finishes to load thumbnails. Click **show them now** to load them sooner.

- **Read EXIF** indexes new and changed photos. If the set of metadata fields changes after an upgrade, the scanner can reread older files.
- **Analyse images** measures colour, brightness, contrast, clipping and sharpness. Choose 1–8 processes in **Settings**. The launcher defaults to one. You can stop and resume the analysis.
- **Sign files** computes content signatures for duplicate detection. Run it again after adding or changing files.

### RAW and JPEG

Install [ExifTool](https://exiftool.org/) for RAW previews and camera-specific
metadata. On Windows, keep `exiftool_files` next to `exiftool.exe` if you
install it manually. On macOS with Homebrew, run `brew install exiftool`.

Tick **include RAW and DNG** before **Read EXIF**. When two indexed files
share a case-insensitive filename stem and an EXIF capture time to the second,
the JPEG represents the pair, even across folders. The card shows the **RAW**
badge and companion paths. A file modification date cannot establish a pair.
Unpaired RAW files appear separately. Clearing the checkbox leaves existing
catalogue entries in place. Ratings, tags and comments stay with their own files.

## Command line

The launcher creates `.venv` and installs [the dependencies](../requirements.txt)
on first use. To work without the launcher, run the following in the project
folder with Python 3.10 or later. These examples use a macOS or Linux shell.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python scan.py "$HOME/Pictures"
python app.py
```

On Windows use PowerShell and substitute your photo folder.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scan.py "D:\Photos"
.\.venv\Scripts\python.exe app.py
```

The server opens [the interface](http://127.0.0.1:5577/). Press **Ctrl+C** to
stop it. For the remaining examples, `python` means the interpreter in `.venv`.
Use the same working directory or pass the same `--db` file to both scripts.

| Scan option | Effect |
|---|---|
| Default | New `.jpg` and `.jpeg` files must be at least 50 KB. The threshold does not remove existing entries. |
| `--min-size 0` | Include smaller files. The size is in KB. |
| `--raw` | Add RAW and DNG. |
| `--all` | Scan all recognised extensions, including PNG, TIFF, HEIC, AVIF, WebP and RAW. Preview support depends on the installed decoders. |
| `--ext jpg,jpeg,jfif` | Replace the default extension list. |
| `--full` | Reread metadata for every matching file in the specified folders. |

Run these separately as needed. The first three work on the existing catalogue.

```sh
python scan.py --colors-only
python scan.py --hash-only
python scan.py --hash-full
python scan.py --check-dups "/path/to/card"
```

For all options, use `python scan.py --help` and `python app.py --help`.

## Duplicates and moves

**Check a folder** compares a card or folder with the catalogue in read-only
mode. The report separates new files, matches in the archive, duplicates within
the folder and files already scanned at the same path.

By default, the scanner compares the filename, exact byte size and EXIF capture
time. Files without EXIF times can match each other by name and size.
**Sign files** also finds renamed copies. It checks the size and samples up to
64 KB at each end. Use `--hash-full` to read every byte. Switching modes
recomputes signatures. The web interface uses signatures once all visible
photos have them. A folder check also needs signatures for paired RAW files.

To verify a match, choose **Has duplicates** in Statistics, expand a row marked
`×N` and click **Show duplicate group**. Review the paths and files before
removing anything yourself. The app leaves the originals in place.

After moving files, select both the old and new folders in the launcher.
**Rescan folders** checks all configured folders if none are selected.
Leave **Apply changes automatically after rescan** off to review the report
before clicking **Apply changes**. A matched move keeps ratings,
tags and comments. A copy gets a new record if the original remains in place.
Missing photos retain their records but disappear from results and exports.
Resolve ambiguous matches and unreadable paths before rescanning.

For a terminal preview, save the plan outside the folders being checked.
Review the plan before running the second command.

```sh
python scan.py --rescan-plan preview.json "/path/to/photos"
python scan.py --apply-rescan preview.json
```

## Statistics

Click a bar to filter **Selection**. Combine a month, camera, lens or location.
In **When**, click several months or use **Shift** to select a range.
The camera and lens timelines show the share of each month's photos taken
with the selected equipment. Remove a filter using its chip below the header.

**Folders** lists indexed folders, file counts, successful colour and sharpness
measurements and total size, including subfolders. **Analyse** applies a folder
filter in Statistics. **Refresh** reloads the tree from the catalogue.
To pick up moves or deletions on disk, run **Rescan folders** first.

### Selection and photo cards

Switch between **files**, **folders** and **photos**. Expand a row for a summary,
hover over a thumbnail for a preview or click it to open the card. Use **←**
and **→** to browse the current set. Double-click the picture to fill the window.
**Esc** returns to the card and a second **Esc** closes it.

- **Rating** overrides the imported stars. Choose **✗**, one to five stars or **5+**. Click the same rating again to restore the imported value.
- **Tags** lets you add up to five tags, each up to 24 characters long. Use letters, digits, underscores or hyphens. Tags ignore case. The name `__none__` is reserved. Choose a suggestion or press **Enter** to add a tag. Selecting multiple tags matches any of them.
- **Comment** holds one line of up to 256 characters. **Enter** saves it and **Esc** cancels the edit. Clear the field to remove the comment.

**export CSV** includes metadata, tags and comments. **export paths as CSV**
gives one full path per line under a `Path` header. Both respect your filters.

### Reading image measurements

The scanner groups colours on a 48×48 grid. It compares the whole frame with
a central square. A leading colour with less than 25% of the sample appears as
**mixed**. A dark subject against a bright background can give different
dominant and centre colours.

Sharpness uses a greyscale preview with a long side of up to 1,500 pixels.
The scanner measures local detail in 64-pixel squares and uses the 90th
percentile for the centre and edges separately. **Focus** compares those
scores. Fog and featureless sky can score low. Grain can raise the score.
Check the photo itself before rejecting it.

## In-depth

### Heatmap

Choose **X axis** for columns, **Y axis** for rows and **Value** for the
measure. Try **Shutter speed**, **Focal length** and **Average sharpness**.
The map starts with the whole archive independently of Statistics filters.
A paired JPEG represents its RAW companions, including for file size calculations.

Use **Year**, **Camera brand**, **Camera model** and **Lens** above the axes to
search and select multiple values. Each photo must match one checked value in
each active filter. Each list updates immediately based on the other three.
For example, select two years to see equipment used in either year. Selecting
a brand narrows the available models and lenses while still letting you add
another brand. Checked values with no current matches stay visible with
**0 photos** so you can uncheck them or broaden the other filters.
The filters apply to the map, totals, cell selection and path
export. **Clear** beside **Reset** returns all four filters to **All** while
keeping the axes and measure. **Clear** inside a list resets only that list.

Use **⇄** to swap axes. For shutter speed, aperture, ISO and both focal lengths,
**Exact values** switches the selected axis from Statistics ranges to individual
EXIF values. Missing axis values form a separate group. Long axes have pages.
Totals use the original samples across all pages.

Click any value column heading, including **Total**, to sort rows from highest
to lowest. Click again for ascending order and a third time for the original
order. The browser sorts unrounded values across all pages, with missing values
last. The top left heading controls the order of the Y axis.

**Average sharpness** averages the sharper region of each photo. The **centre
and edges** variant gives each region equal weight. Each region is also
available separately. The fixed red-to-green scale uses anchors at 0, 12, 23,
37 and 55. Averages skip missing measurements. Run **Analyse images** to
measure sharpness, brightness and contrast.

**Good photos** counts ratings of 4, 5 and 5+. **% of all** divides by all
photos and **% of rated** divides by rated photos, including **bad**.
Personal ratings take precedence over EXIF. The 5+ and bad percentages use all
photos. A dash means no data. Zero is a valid result.

**Minimum photos per cell** dims small samples. **Log scale** makes differences
in counts, sizes and contrast easier to see. Both settings only affect the
display. Hover for details or click a populated cell to open **Selection**
below the map with all photos at that intersection, including unmeasured ones.
**Reset** clears the controls and closes the selection.

### XY plot

Choose **In-depth → XY plot** to see **Brightness** on the horizontal axis
and **Sharpness** on the vertical axis. Each photo contributes one point at
its measured values. Brighter areas of the cloud indicate more photos.
Sharpness uses the sharper of the centre and edges. You can also choose
their average, either zone, contrast, ISO, shutter speed, aperture or
either focal length on either axis. **⇄** swaps the axes and recalculates
the trend. ISO and shutter speed support **Log scale** for positive values.

The plot shares the heatmap's year and equipment filters. Photos missing
either measurement are counted separately. Run **Analyse images** if image
measurements are missing. Hover over the plot for values and sample sizes.

**Trend** shows the mean or median Y for small intervals of X. By default
200 intervals give a brightness step of 0.5 percentage points. For EXIF
settings with at most that many distinct X values, each value gets its own
sample. **Min photos** leaves gaps where samples are too small (default 10).
These settings affect only the line. Choose **Off** to see just the points.

Use **+** and **−** for independent X and Y zoom. The mouse wheel zooms
both axes around the pointer inside the plot, or just one axis over its
tick labels. Drag to pan. **Reset zoom** restores the full range while
keeping your filters and chart settings. Zooming preserves the trend
calculated for the full filtered sample.

Choose **Z · Point colour** to colour the points by a third measurement.
For example, select ISO to see how sensitivity varies across the brightness
and sharpness plot. The colour scale stays fixed while you zoom. ISO and
shutter speed also support logarithmic colour scales. For numeric scales,
photos sharing a pixel use their mean measured Z. Hover or tap to see
the value and sample size.

Choose **Dominant colour** to paint each point with its photo's dominant
shade. Hover or tap to see its **#RRGGBB** code. Where points overlap, one
photo's shade is shown and **Selection** includes all the photos. Missing
colours appear grey with a dash in the tooltip. Run **Analyse images** to
measure them.

Set **Z min** or **Z max** to limit the colour scale. For example, set
**Z max** to 3200 for ISO. An ISO 32000 photo then takes the top colour
and its tooltip still shows 32000. Leave either limit blank for automatic
scaling or click **Auto** to clear both. Limits affect only colour. Enter
brightness in percent and shutter speed in seconds.

Two additional Z options use the camera clock. **Time of day** compares
capture times across days. **Capture date and time** colours photos in
chronological order. Their limits accept times or full dates and times,
respectively. The clock is shown as recorded. Photos dated only by file
modification time appear grey.

Drag a rectangle on the plot to open **Selection** below it. When zoomed,
hold **Shift** while dragging to select instead of panning. You can also
press **Select area** before dragging, including on a touch screen.
**Esc** cancels a drag. The selection includes every photo inside the X
and Y limits, including overlapping points and photos without Z. Zooming
or changing the trend or colour keeps the selection. **Close selection**
removes the rectangle without resetting the plot.

### 3D plot

Open **In-depth → 3D plot** to explore brightness, sharpness and ISO together.
When switching from **XY plot**, the chart carries over distinct numeric
axes. Z can also show **Time of day** or **Capture date and time**.
Choose **Dominant colour** under **Point colour** to see each photo's
measured shade while keeping Z as a spatial axis. Grey marks missing colours.
The chart counts and skips photos missing any of the three coordinates.

Drag with a mouse or finger to rotate, or focus the chart and use the arrow
keys. Scroll or press **+** and **−** to zoom. Hold **Shift** and drag to pan.
**XY**, **XZ** and **YZ** show the cloud straight on for each pair of axes.
**Reset view** restores the starting angle and zoom while keeping the filters
and axes. Hover or tap a point to see its values.

## Timeline

**Timeline** has its own filters. The default **Good only** includes 4, 5 and 5+
ratings. **Include unrated** is also on by default. To see just your top picks,
choose **5+ only** and clear **Include unrated**. **Filter** adds a year, camera,
lens, 35 mm equivalent focal length or aperture. **Tags** matches any selected tag.

**15 per day** selects highlights by rating after filtering. **Show all** expands
the remaining matches for a day. Within each day, 5+ photos come first and
rejected photos come last. Each group follows capture order. **Show sharpness**
shows the centre score above the edge score. **Analyse day** opens every shot
from that day in Statistics, regardless of Timeline filters.

**Add tags** and **Remove tags** under a date affect every match for that day,
including photos hidden by **15 per day**. If an addition would put even one
photo over the five-tag limit, the entire addition is blocked. Choose fewer tags.

### Portfolio and Flow

**Portfolio** lays out photos in capture order within each day. **Show dates**
adds a date tile, **Show day borders** outlines each day and **Show big pics**
enlarges 5-star and 5+ photos and displays their comments.

**Flow** plays a continuous stream in chronological or random order. It has
its own rating filter. Higher-rated photos move faster in the foreground.
Use **Speed** and **Density** to adjust playback. Press **Space** to pause,
scroll to move through recent photos or click a photo to inspect it.
**F** opens full screen and **Esc** exits.

## Tasks

Under **Tags**, select **No tags** to find untagged photos. Selecting tags
as well includes photos with any of those tags. Combine **Dominant colour**
and **Centre colour** to filter the whole frame and its centre independently.
**Focus** compares centre and edge sharpness using the Statistics categories.

Choose a year, month or hour in **Time filter**. Combine it with a camera,
lens, focal length, aperture, ISO or shutter speed in **Extra filter**.
**Focal length** uses the actual focal length and **Focal length (35 mm)**
uses the 35 mm equivalent. Each list counts photos matching the other filters.

Select photos under **Filters**, choose **Add tags** or **Remove tags** under
**Task**, then use **Choose tag** to find an existing tag. In **Add tags** you
can also type a new tag such as `north_sea-2026` and click **Use tag** or
press Enter. Check the photo count and click **Run task**. A new tag appears
in the list once applied to a photo. The task covers every matching photo, including pages
you haven't loaded. With no filters it covers the entire visible archive.

The result shows how many photos changed. Adding a tag ignores duplicates and
reports how many photos were skipped because they already had five other tags.
**Undo** reverses the last bulk change in Tasks during this browser session,
even after changing filters or reloading the page. Restarting the server clears
the undo record. If later edits conflict with the reversal, Undo leaves all
photos unchanged.

For a file list, choose **Export file list**, optionally tick **Include paired RAW**
and click **Download CSV**. This exports the paths of all matching photos.

## Storage and privacy

The default server address is `127.0.0.1:5577`. To use another device on a trusted
network, stop the server, tick **allow access from the local network** and click
**Open interface**. Use the address shown in the launcher. **There is no password.**
Anyone who can reach the server can see photos, paths and locations and edit
ratings, tags and comments. Opening files in other programs is disabled in this
mode. The launcher resets network access to off at startup.

The places list works offline. Opening the map loads Leaflet from unpkg.com
and map tiles from OpenStreetMap. Tile requests reveal the area being viewed.

### Move the database or thumbnail cache

Stop the server and all scans, including any started from a terminal, then
close PhotoArchiveMax. Copy `photos.db` into the new database folder. If
`photos.db-wal` or `photos.db-journal` remain beside it after shutdown, copy them too. The
`photos.db.backups` folder is optional.

For thumbnails, copy the contents of `cache/thumbs` (or the current cache
folder), including its subfolders. You can also create an empty folder and let
thumbnails rebuild as you browse. Reopen the launcher, click **Settings**,
choose the destination folders and click **Save**.

For terminal runs, pass `--db` to `scan.py` and `app.py`, and `--cache-dir`
to `app.py`. The launcher passes these options automatically.

### Backups and recovery

Keep `photos.db`, its backups, `settings.json`, thumbnails and CSV exports
private. Before migrating a nonempty catalogue, the app creates a checked
SQLite snapshot in `photos.db.backups/` beside the default database. Back up
your original photos separately.

To restore a snapshot, stop the launcher, server and all scans. Keep the
current database and its associated files together in a separate folder.
Copy the chosen backup to the original database path as `photos.db`, keeping
old journal and WAL files away from it. Restart the app and check your catalogue.
[Database diagnostics](http://127.0.0.1:5577/api/db/diagnostics) are available
while the local server is running.

### Troubleshooting

- **Unexpected dates.** Missing capture times fall back to file modification times. The shooting history starts at 1990 by default. Use `python app.py --min-year 1980` for older photos.
- **Missing image metrics.** Run **Analyse images**. Sharpness needs a preview at least 600 pixels on its long side.
- **Missing RAW previews.** Check `exiftool -ver` and the file's embedded preview. After fixing the decoder, `python scan.py --recolor` repeats image analysis for the catalogue.
- **Launcher fails to start.** Check that Python includes Tk and can create virtual environments. On Linux you may need the `python3-tk` and `python3-venv` packages.

## Credits

- [ExifTool](https://exiftool.org) by Phil Harvey — optional, for RAW and
  maker-specific tags
- [Pillow](https://python-pillow.org), [Flask](https://flask.palletsprojects.com),
  [exifread](https://github.com/ianare/exif-py)
- [Leaflet](https://leafletjs.com) (BSD-2-Clause) and map data from
  [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors
  (ODbL) — loaded only if you ask for the map

See the [CI workflow](../.github/workflows/smoke.yml) for test commands and
[the benchmark script](../tools/db_benchmark.py) for database performance checks.
