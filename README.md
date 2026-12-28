# Breezarr

Finds [HTFanControl](https://github.com/nicko88/HTFanControl) wind tracks for the
movies in your Radarr library, then renames and imports them.

The track list comes from [Wind Track Finder](https://sreenathkc.github.io/avs-windtracks/)
by [sreenathkc](https://github.com/sreenathkc/avs-windtracks). Breezarr reads its public page
and copies none of its code. Titles and links from HTFanControl's own track list are added
too (checked at most once a day). **app file** links open in your browser.
All credit for the tracks goes to their authors on
[AVS Forum](https://www.avsforum.com/threads/4d-theater-wind-effect-diy-home-theater-project.3152346/).

## What it does and doesn't do

- It matches your Radarr library to the tracks listed, and renames and imports tracks you have downloaded into HTFanControl's `windtracks` folder.
- It does not include any wind tracks. They belong to their authors.
- It does not get around AVS Forum's block on automated downloads. If AVS refuses, it stops and you download by hand.
- It does not bulk-download tracks or repeatedly poll anyone's servers. Downloads run one at a time, only for the movies you ticked, and stop at the first refusal from a site.
- It only talks to Radarr (your address), the Wind Track Finder page, HTFanControl's track list, avsforum.com links, and, only when you tick **Prefer Fingerprint**, the HTFanControl app's files on Google Drive (with a pause between files). Your API key stays on your computer.

## Requirements

- Python 3.8 or newer (no extra packages)
- Radarr, and its API key (Settings > General > Security)
- HTFanControl

## Run

    python breezarr.py

A page opens at http://127.0.0.1:8765. Add `--no-browser` to only start the server.

## Use

1. Enter the Radarr address (tick **SSL** if you use https) and API key, and choose your HTFanControl folder.
2. Click **Search**. Each movie shows its wind tracks with the author and two manual download buttons: **Wind Track only** (the AVS attachment) and **Wind Track with Fingerprints** (the HTFanControl app's zip, which can hold audio fingerprints). A grey button means that file is not available.
3. Tick the movies you want and use **Download Selected** or **Download All** (also at the bottom of the Found and Close lists). A **Downloads** list appears: blue while Breezarr tries, green when it worked, orange when it failed. AVS currently refuses automated downloads, so expect to use the manual buttons.
   - **Prefer Fingerprint** makes the automatic download fetch the app's file instead, which is the only one that can include fingerprints. It is only needed for audio sync and makes files much bigger.
   - For failures, use the manual download buttons, then click **Collect manual downloads** and select the files (the dialog opens in your Downloads folder). They are moved into `Import`.
4. Under **Import & Renaming**, check the movie for each file, then **Import & Rename**.

On close (orange) matches the words in red are what differs from your movie, such as a wrong year or an edition.

| Colour | Meaning |
|---|---|
| Green | Title, year and cut agree |
| Orange | Probably right; confirm it yourself |
| Grey | No track found |

Always glance at the downloaded file: a matching title does not guarantee the same cut.

## Upgraded files

HTFanControl finds a track by the movie's filename. When Radarr upgrades a movie (say HD to
UHD) the filename changes and the track stops matching. Click **Check for upgraded files**
to compare your `windtracks` folder with Radarr's current filenames and rename what is out of date.

- Tracks tied to a movie by its Radarr ID (imported by Breezarr, or named exactly like the movie file when last checked) are ticked for you.
- Tracks you added by hand are matched by title and year only. These are **not** ticked: a new release can have a different cut or runtime, so check it is still the right track.
- A track is never renamed over another file.
- Tracks that are one part of a movie cut in two (for example *The Lord of the Rings* parts 1 and 2) are listed as "left alone" and never renamed. HTFanControl loads one track per movie file, so a part cannot stand in for a single-file movie. Use a whole-movie track for those films.

The same check runs without the page, for example from Windows Task Scheduler:

    python breezarr.py --check            list what no longer matches
    python breezarr.py --check --apply    also rename the certain ones

It uses your saved settings (tick **Remember** once), or `RADARR_URL`, `RADARR_API_KEY` and
`HTFC_DIR`. On Windows the saved key can only be read by the same Windows account, so schedule
the task as yourself. It also answers Radarr's "Test" button, so it can be used as a Radarr custom script
(Settings > Connect > Custom Script, on Import and Upgrade) through a small `.bat` or `.sh` that runs the line above.
That route has not been tested with a real Radarr yet.

## Lite import

Most tracks from HTFanControl come as a zip holding the wind track (`commands.txt`) and
an audio fingerprint file, which is most of the size. The fingerprints are only used to
sync with a microphone. If you play through Plex, Kodi and the like over the network,
tick **Lite import** to keep just the wind track (saved as a `.txt`). Leave it off if you
use audio sync: HTFanControl fails without the fingerprints.

## The index

`windtracks/windtracks_index.csv` lists the tracks you have, with the Radarr ID of each movie where known. It is brought up to date
on **Check folder**, **Search** and **Import**, including files you added or removed by hand.
Titles for hand-added files are guessed from their names.

## Your API key

A Radarr API key gives **full control** of Radarr, so treat it like a password.

- It is only saved if you tick **Remember**. Only do this on a computer you trust; leaving it unticked is safest. **Forget saved settings** deletes it.
- Windows: encrypted for your Windows account. Other systems: a file only your user can read.
- It is never sent back to the web page, and only used with the address it was saved for.
- It does not protect against malware running as you, or other people using your account.
- Over `http://` the key crosses your network unencrypted. Do not expose Radarr or
  this program to the internet. This program only listens on your own computer.

Settings live in `%APPDATA%\breezarr` (Windows) or `~/.config/breezarr`.
The environment variables `RADARR_URL`, `RADARR_API_KEY`, `HTFC_DIR` and
`BREEZARR_DATA` can be used instead of, or to relocate, saved settings.

## Your own track list

Put `tracks.csv` (columns `title,url`) or `tracks.html` (saved page source of Wind
Track Finder) next to `breezarr.py` to use it instead of the website.

## Code

| File | Job |
|---|---|
| `breezarr/config.py` | Settings and API key |
| `breezarr/radarr.py` | Reads the library |
| `breezarr/tracks.py` | Loads and reads the track list |
| `breezarr/matching.py` | Matches tracks to movies |
| `breezarr/library.py` | HTFanControl folder, import, index |
| `breezarr/upgrades.py` | Follows movie files that Radarr renamed |
| `breezarr/cli.py` | `--check` without the page |
| `breezarr/downloads.py` | AVS and app-file downloads, moving your own downloads into Import |
| `breezarr/server.py` | Local web server |
| `breezarr/web/` | The page |

Run the tests with `python -m unittest discover tests`.

## Ideas for later

Run as a background service or Docker container, check for new tracks on a schedule,
and react to Radarr's webhook when a movie is downloaded (the upgrade check is already one function, so a webhook would just call it). The matching and import
code does not depend on the web page, so these can be added alongside it.

## Licence

MIT, see `LICENSE`. Wind Track Finder and HTFanControl are separate projects with their own authors and terms.
