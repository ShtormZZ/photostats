# ![PhotoArchiveMax](docs/images/banner.jpg)

**[Download](https://github.com/ShtormZZ/photostats/releases/latest)** · [Install and run](#install-and-run) · [Examples](#examples) · [User guide](docs/guide.md) · [Русская версия](README.ru.md)

**PhotoArchiveMax** turns your photo archive into interactive charts. Click July,
then choose a camera and lens. **Selection** shows the July photos you took
with that combination. The app stores EXIF data, ratings, tags and comments
in a local SQLite database. Your original files stay untouched.

[![Shooting history and time of day for 12,840 photos, with the matching photos on the right](docs/images/statistics.png)](docs/images/statistics.png)

## Install and run

1. Install [Python](https://www.python.org/downloads/) 3.10 or later with Tk. On Windows, select **Add python.exe to PATH** and keep **tcl/tk and IDLE** enabled.
2. Extract the ZIP from the [latest release](https://github.com/ShtormZZ/photostats/releases/latest). On Windows, open **PhotoArchiveMax.bat**. On macOS or Linux, run `python3 launcher.py` from the extracted folder. The first run needs internet access to install dependencies.
3. Click **Add folder**, choose your photo folder and click **Read EXIF**. The scan includes subfolders.
4. Click **Open interface** to see your statistics in the browser. Run **Analyse images** for colour, brightness, contrast and sharpness. You can browse while the analysis runs.

By default, the scanner adds `.jpg` and `.jpeg` files of at least 50 KB.
For RAW, install [ExifTool](https://exiftool.org/) and tick **include RAW and DNG**
before scanning. [Other formats and command-line options](docs/guide.md#command-line).

## Examples

*Click a screenshot to enlarge it. The examples use AI-generated photos and simulated shooting data.*

### Pick the best shots from a day

In **Timeline**, turn on **15 per day** and **Show sharpness**. Here the app
picks 15 highlights from 25 photos taken on 16 May, using their ratings.
Each thumbnail shows centre sharpness above edge sharpness. Click a photo
to rate it and add tags.

| Timeline | Photo card |
|:---:|:---:|
| [<img src="docs/images/timeline.jpg" alt="15 highlights from one day with ratings and sharpness scores" width="480">](docs/images/timeline.jpg) | [<img src="docs/images/photo-card.jpg" alt="A mountain lake with exposure settings, a 5+ rating, two tags and a comment" width="480">](docs/images/photo-card.jpg) |

### Find and tag photos

- In **In-depth → Heatmap**, choose **Year**, **Month** and **Photo count**. July 2026 was the busiest month in this archive. Click **343** to see every shot from that month.
- In **Tasks**, select **Rating → 5+** and **Tags → No tags**. Choose **Add tags → Choose tag**, type `portfolio` and press **Enter**. Check the count before clicking **Run task**. Here the tag will apply to all 250 matching photos.

| Photos by month and year | Bulk tagging |
|:---:|:---:|
| [<img src="docs/images/heatmap.png" alt="Heatmap showing a peak in July 2026" width="480">](docs/images/heatmap.png) | [<img src="docs/images/tasks.jpg" alt="Filters and a preview of how many photos will receive the portfolio tag" width="480">](docs/images/tasks.jpg) |

### Compare shooting settings

In **In-depth → XY plot**, compare brightness and sharpness. Drag a rectangle
around a group of points to see the photos below the chart. In **3D plot**,
choose ISO for the third axis and drag to rotate the plot.

| XY plot | 3D plot |
|:---:|:---:|
| [<img src="docs/images/xy-plot.png" alt="Brightness versus sharpness with a mean trend line and points coloured by contrast" width="480">](docs/images/xy-plot.png) | [<img src="docs/images/3d-plot.png" alt="Rotatable scatter plot of brightness, sharpness and ISO" width="480">](docs/images/3d-plot.png) |

### Browse your favourites

In **Timeline → View**, choose **Portfolio** and enable **Show big pics**
for larger tiles on 5-star and 5+ photos. Switch to **Flow** to watch
photos drift by at different speeds. Press **F** for full screen and **Space** to pause.

| Portfolio | Flow |
|:---:|:---:|
| [<img src="docs/images/portfolio.jpg" alt="Mosaic with larger tiles for favourite photos" width="480">](docs/images/portfolio.jpg) | [<img src="docs/images/flow.gif" alt="Full-screen photo stream with three moving layers" width="480">](docs/images/flow.gif) |

## Manage your archive

- **Folders → Analyse** opens statistics for a folder and its subfolders.
- **Check a folder** looks for possible duplicates without adding files to the catalogue. After moving files, use **Rescan folders** and review the report before applying changes.
- **Tasks → Export file list** exports file paths as CSV. You can include paired RAW files.

**Privacy.** By default, only this computer can access the interface. If you enable
network access, anyone on the local network can view photos, paths and locations
and edit ratings, tags and comments without a password. The places list works
offline. Opening the map loads Leaflet and requests tiles for the area you view
from OpenStreetMap.

[User guide](docs/guide.md) · [Changelog](CHANGELOG.md) · [AGPL-3.0](LICENSE) · [Commercial licence](COMMERCIAL.md)

Copyright © 2026 Sergey Inyutin.
