"""Breezarr: match a Radarr library to HTFanControl wind tracks.

config    saved settings and the Radarr API key
radarr    reads the movie library
tracks    loads and parses the wind track list
matching  decides which track belongs to which movie
library   the HTFanControl folder: import, rename, index
downloads fetches track files from AVS Forum
server    the local web page and its API
"""
__version__ = "0.10.0-beta"
