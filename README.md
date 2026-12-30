# Breezarr

> **Beta (0.11.0).** Works for me, not tested by anyone else yet. Be the first? Please report problems (see [Known limitations and feedback](#known-limitations-and-feedback)).

Finds [HTFanControl](https://github.com/nicko88/HTFanControl) wind-tracks for the
movies in your Radarr or Kodi library, then renames and imports them.

The track list comes from [Wind Track Finder](https://sreenathkc.github.io/avs-windtracks/)
by [sreenathkc](https://github.com/sreenathkc/avs-windtracks). Breezarr reads its public page
and copies none of its code. Titles and links from HTFanControl's own track list are added
too (checked at most once a day). **app file** links open in your browser.
All credit for the tracks goes to their authors on
[AVS Forum](https://www.avsforum.com/threads/4d-theater-wind-effect-diy-home-theater-project.3152346/).

This was entirely coded using AI, directing it as best I could, because I really wanted this program to exist (and I wouldn't have managed to make this without it). Hopefully its of use to the amazing members of this niche home theatre community!    

## Link your Radarr or Kodi library, and let Breezarr search for matching wind-tracks
<img width="1702" height="1005" alt="Breezar_Found_Matches_Screenshot" src="https://github.com/user-attachments/assets/e6d87afc-a3ba-42c5-951e-21aedb6b04c0" />
Select some or all, with or without audio fingerprints, to queue up for download.   

## Review matches that need attention
<img width="1660" height="831" alt="Breezarr_Close_Matches_Screenshots" src="https://github.com/user-attachments/assets/dee2ae9b-934f-466f-8cb5-6fa346d40d67" />
Be it slight title mismatches or conflicting versions.

## Your selection gets downloaded
<img width="1702" height="657" alt="Breezarr_Downloads_Screenshot" src="https://github.com/user-attachments/assets/381f122d-1db5-45f3-81c8-5b904a0fa675" />
Or do so manually with ease at the click of a button

## Process and import the wind-tracks
<img width="1669" height="953" alt="Breezarr_Import_and_Renaming_Screenshot" src="https://github.com/user-attachments/assets/d0acc95e-a5a1-4d95-8777-ef5c59c5599b" />
Breezarr can rename wind-tracks to match your movie filenames upon import,
so HTFanControl knows which track to load.

## Even when filenames change, Breezarr keeps track
<img width="1657" height="602" alt="Breezarr_Upgraded_Files_Screenshot" src="https://github.com/user-attachments/assets/175ea057-c74b-4920-aefb-589d2188ccdc" />
Radarr changing a movie to a different quality profile can break wind-track links.
Breezarr helps managing your wind-tracks so they keep working with dynamic libraries.

## Tag movies in your Kodi library dynamically
<img width="1655" height="426" alt="image" src="https://github.com/user-attachments/assets/de4f3fef-065b-42f5-b600-46cec58a6205" />
And never lose track again of your wind powered movies. Simply filter by tag or create a Smart Playlist 
to easily group and find movies for which you have the wind track.


Feature requests? Bug reports? Takedown requests? Just open an issue on GitHub and I'll get back to you.


## What it does and doesn't do

- It matches your Radarr and Kodi (Omega) library to the tracks listed, and renames and imports tracks you have downloaded into HTFanControl's `windtracks` folder.
- It does not come packed with wind tracks.
- It does not get around AVS Forum's block on automated downloads. If AVS refuses, it stops and you download by hand.
- It does not bulk-download tracks or repeatedly poll anyone's servers. Downloads run one at a time, only for the movies you ticked, and stop at the first refusal from a site.
- It only talks to Radarr or Kodi (your address), the Wind Track Finder page, HTFanControl's track list, avsforum.com links, and, only when you tick **Prefer Fingerprint**, the HTFanControl app's files on Google Drive (with a pause between files). Your API key stays on your computer.

## Tested on

Automated tests and a scripted browser run cover the matching, import, rename, upgrade check,
the download list and the security checks, using a pretend Radarr and Kodi instance. I've tested as many cases by hand as I could think of with a real instance of Radarr and Kodi, running Breezarr on Windows. Not yet tried by anyone else: macOS, other
Radarr versions, Kodi versions besides Omega, and automatic downloads from AVS Forum and Google Drive (AVS currently refuses them).
The Raspberry Pi version has been run on a Raspberry Pi 3B+ (Raspberry Pi OS "Trixie", 64-bit), reached both through an SSH tunnel and over the network, with Radarr and Kodi on other devices. Other Pi models, 32-bit systems and other Linux distributions are untested.

## Download

Get the file for the device Breezarr will run on from the [Releases page](https://github.com/RelinquishedAll/Breezarr/releases). Each one holds only what that device needs.

| Breezarr runs on | Download |
|---|---|
| **Windows** (it is plain Python, so macOS or a Linux desktop should work too, but only Windows has been tested) | `Breezarr-VERSION-Windows.zip` |
| **A Raspberry Pi** (or another Linux device without a screen) that runs HTFanControl | `Breezarr-VERSION-RaspberryPi.tar.gz`, then follow the [Raspberry Pi guide](https://github.com/RelinquishedAll/Breezarr/blob/main/docs/Raspberry-Pi.md) |
| A Windows PC you use to reach Breezarr on a Pi through an SSH tunnel | `Open_Breezarr_SSH_tunnel.bat` (a small helper; also in the Raspberry Pi download) |

## Requirements

- Python 3.8 or newer (no extra packages)
- Radarr and its API key (Settings > General > Security), **or** Kodi with its web server on (see below)
- HTFanControl

## Run

Unzip the download, open a terminal in the unzipped folder and run:

    python breezarr.py

A page opens at http://127.0.0.1:8765. Add `--no-browser` to only start the server, or `--port N` to use another port.
`python breezarr.py --help` lists all options. HTFanControl on a Raspberry Pi? See [Running on a Raspberry Pi](#running-on-a-raspberry-pi-or-another-linux-device).

## Use

1. Choose your **Library source** (Radarr or Kodi), enter its address (tick **SSL** if you use https) and API key or Kodi login, and choose your HTFanControl folder. **Test Connection** checks the address and login and tells you why if it fails. With **Remember** ticked, a test that works also saves those settings, so you do not have to search first. **Cancel** stops a test that is taking too long (a test gives up after 10 seconds by itself). If you switch between Radarr and Kodi, what you typed for the other one is kept.
2. Click **Search**. Each movie shows its wind tracks with the author and two manual download buttons: **Wind Track only** (the AVS attachment) and **Wind Track with Fingerprints** (the HTFanControl app's zip, which can hold audio fingerprints). A grey button means that file is not available.
3. Tick the movies you want and use **Download Selected** or **Download All** (also at the bottom of the Found and Close lists). A **Downloads** list appears: blue while Breezarr tries, green when it worked, orange when it failed. AVS currently refuses automated downloads, so expect to use the manual buttons.
   - **Prefer Fingerprint** makes the automatic download fetch the app's file instead, which is the only one that can include fingerprints. It is only needed for audio sync and makes files much bigger.
   - For failures, use the manual download buttons, then click **Collect manual downloads** and select the files (the dialog opens in your Downloads folder). They are moved into `Import`.
4. Under **Import & Renaming**, click **Refresh** to list the files in `Import` (or **Open Folder** to drop files in by hand, **Empty Folder** to clear it). Check the movie for each file, choose the options, then **Process and Import**. You are asked to confirm first.
   - **Rename tracks to match movie filenames** is what lets HTFanControl find the track. Leave it on unless you want to keep the file names.
   - **Replace tracks that already exist** overwrites a track that is already in `windtracks`. Without it, an existing track is left alone, except that a full zip (with fingerprints) replaces a plain `.txt` for the same movie.
   - **Lite import** keeps only the wind track from zips. If a `.txt` already exists for the movie, a lite zip is skipped.
   - The result lists what was **Imported** and what was **Skipped**, with the reason. **Logs** shows the full detail.

Close (orange) matches list each movie once, with a row per candidate track underneath. Tick at most one track per movie; with nothing ticked, Download All uses the first usable track (never one part of a split movie). The words in red are what differs from your movie, such as a wrong year or an edition, and the Note column says why it is uncertain.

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
- A track you renamed by hand still keeps its link if the name contains Radarr's `{imdb-…}` or `{tmdb-…}` tag.
- Other tracks you added by hand are matched by title and year only. These are **not** ticked: a new release can have a different cut or runtime, so check it is still the right track.
- A track is never renamed over another file.
- Tracks that belong to no movie in your library (a movie you no longer have, an older release, or a location that cannot be reached) are listed under **Orphaned files**, ticked by default. **Delete Selected** removes them from `windtracks` after a confirmation. Untick any you want to keep. Nothing is deleted without that confirmation.
- When the renamed track already exists (say you imported the new release's track yourself), the old one is a leftover. Tick it and use **Remove selected** to delete it (after a confirmation). Only such leftovers can be removed this way.
- Tracks that are one part of a movie cut in two (for example *The Lord of the Rings* parts 1 and 2) are listed as "left alone" and never renamed. HTFanControl loads one track per movie file, so a part cannot stand in for a single-file movie. Use a whole-movie track for those films.

The same check runs without the page, for example from Windows Task Scheduler:

    python breezarr.py --check            list what no longer matches
    python breezarr.py --check --apply    also rename the certain ones

It uses your saved settings (tick **Remember** once), or `RADARR_URL`, `RADARR_API_KEY` and
`HTFC_DIR`. On Windows the saved key can only be read by the same Windows account, so schedule
the task as yourself. It also answers Radarr's "Test" button, so it can be used as a Radarr custom script
(Settings > Connect > Custom Script, on Import and Upgrade) through a small `.bat` or `.sh` that runs the line above.
That route has not been tested with a real Radarr instance yet.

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

## Using Kodi instead of Radarr

Breezarr can read your movie list from Kodi (tested with Kodi 21 Omega). In Kodi, switch on **Allow remote control via HTTP**
in the Services settings (the same setting HTFanControl needs to follow Kodi playback). Then pick **Kodi** as the library source
and enter Kodi's address (for example `127.0.0.1:8080`, or the address of another device running Kodi) and, if you set one, the
web server username and password.

- Title, year and file name are read from Kodi's JSON-RPC interface. Kodi's database files are never opened.
- The track name is the movie's file name without extension, as HTFanControl derives it from Kodi. A `(year)` in the file name is used
  as the year, because wind tracks are named that way; otherwise Kodi's year is used.
- If Kodi's library is out of date, entries for files that no longer exist are left out, so old releases you replaced do not show up. This only happens when Breezarr can see your files (it runs on the same computer, or the same drives are connected) and most of the files are found; the page says how many were left out. **Clean library** in Kodi removes such entries for good.
- Several files of the same movie (two releases on disk) are listed separately, with the file name under the title.
- Movies Kodi stores as stacked files, through add-ons, or as disc folders have no single file name and are left out. The page says how many.
- The password goes to Kodi unencrypted (Kodi's web server uses plain http), so only use it on your home network.
- **Tag movies in Kodi** (shown when Kodi is the source) gives every Kodi movie that has a wind track the tag **Wind track** (you can pick another name), and removes it from movies that no longer have one. In Kodi you can then filter by the tag, for example in a smart playlist (rule: Tag is Wind track), to get a collection of movies with wind effects.
  - A movie counts as having a wind track when a file in `windtracks` has exactly the name HTFanControl will look for. A track that no longer matches a renamed movie file does not count; fix it with **Check for upgraded files**.
  - This is the only thing Breezarr writes to Kodi. It adds or removes just that one tag and keeps the movie's other tags. It shows how many movies will change and asks first. Backing up Kodi's library before the first run is sensible.
  - Kodi's documentation does not say whether tags survive an NFO refresh, so run it again if they go missing.
- **Check for upgraded files** works with Kodi too, matching by the `{imdb-…}`/`{tmdb-…}` tag in file names or by the movie's IMDb or TMDB id that Kodi holds, and otherwise by title and year.

## Running on a Raspberry Pi (or another Linux device)

If HTFanControl runs on a Raspberry Pi, Breezarr can run on the same Pi as a service. You then open it from any computer or phone on your
network (with a username and password) or through an SSH tunnel, and it writes straight into HTFanControl's `windtracks` folder.
Buttons that would open windows on the Pi itself are replaced by file upload in your browser.

**The full guide is in [docs/Raspberry-Pi.md](https://github.com/RelinquishedAll/Breezarr/blob/main/docs/Raspberry-Pi.md)**
(install, the two ways of opening it, the login, troubleshooting). It also covers a problem you may meet first: **HTFanControl's current
Raspberry Pi release may not start on a recent Raspberry Pi OS**, with the fix.

## Your API key

A Radarr API key gives **full control** of Radarr, so treat it like a password.

- It is only saved if you tick **Remember**. Only do this on a computer you trust; leaving it unticked is safest. **Forget saved settings** deletes it.
- Windows: encrypted for your Windows account. Other systems (including a Raspberry Pi): a file only your user can read, not encrypted.
- It is never sent back to the web page, and only used with the address it was saved for.
- It does not protect against malware running as you, or other people using your account.
- Over `http://` the key crosses your network unencrypted. Do not expose Radarr or
  this program to the internet. By default this program only listens on your own computer; listening on the network
  needs a login (see the [Raspberry Pi guide](https://github.com/RelinquishedAll/Breezarr/blob/main/docs/Raspberry-Pi.md)).

Settings live in `%APPDATA%\breezarr` (Windows) or `~/.config/breezarr`.
The environment variables `RADARR_URL`, `RADARR_API_KEY`, `HTFC_DIR` and
`BREEZARR_DATA` can be used instead of, or to relocate, saved settings. The login for network access is stored next to them.

## Your own track list

Put `tracks.csv` (columns `title,url`) or `tracks.html` (saved page source of Wind
Track Finder) next to `breezarr.py` to use it instead of the website.

## Code

| File | Job |
|---|---|
| `breezarr/config.py` | Settings and API key |
| `breezarr/auth.py` | The login for network access: password hashing, sessions, guess limiting |
| `breezarr/radarr.py` | Reads the library |
| `breezarr/tracks.py` | Loads and reads the track list |
| `breezarr/matching.py` | Matches tracks to movies |
| `breezarr/library.py` | HTFanControl folder, import, index |
| `breezarr/kodi.py` | Reads the movie library from Kodi |
| `breezarr/upgrades.py` | Follows movie files that Radarr or Kodi renamed |
| `breezarr/cli.py` | `--check` without the page |
| `breezarr/downloads.py` | AVS and app-file downloads, moving your own downloads into Import |
| `breezarr/server.py` | The web server, and which addresses and browsers it answers to |
| `install/install.sh` | Installs Breezarr as a service on a Raspberry Pi |
| `install/Open_Breezarr_SSH_tunnel.bat` | Opens the SSH tunnel from Windows, with instructions on screen |
| `docs/Raspberry-Pi.md` | The Raspberry Pi guide |
| `tools/make_release.py` | Builds the Windows and Raspberry Pi downloads |
| `breezarr/web/` | The page |

Run the tests with `python -m unittest discover tests` (the tests are in the source on GitHub, not in the downloads).

## Known limitations and feedback

- AVS Forum refuses automated downloads, so expect to use the manual download buttons and **Collect manual downloads**.
- Tracks split into parts (so far only the Lord of the Rings films) cannot be played by HTFanControl as parts. Breezarr leaves them alone; use a whole-movie track.
- When a movie has several candidate tracks, the automatic download takes the first usable one. The others have their own manual buttons.
- Matching is by title, year and edition. Always check that the track is for the same cut as your file.
- Only Radarr and Kodi (Omega) are supported for now. Kodi support is new and has only been tried on one library.
- The Raspberry Pi version is new and has been tried on one Pi (see **Tested on**). Direct network access is plain HTTP behind a login: fine at home, not for the internet.

Found a bug or a wrong match? Open an issue on GitHub or reply in the AVS Forum thread, with
what you clicked and what you expected. Never post your API key.

## Ideas for later

A Docker container, check for new tracks on a schedule,
and react to Radarr's webhook when a movie is downloaded (the upgrade check is already one function, so a webhook would just call it). The matching and import
code does not depend on the web page, so these can be added alongside it.

## Licence

MIT, see `LICENSE`. Wind Track Finder and HTFanControl are separate projects with their own authors and terms.
