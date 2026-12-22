from __future__ import annotations

import spotipy
import sys
import os
import re
from functools import cache
from http.client import HTTPException, HTTPResponse
from decimal import Decimal, InvalidOperation
from math import ceil
from pathlib import Path
from urllib.request import Request, urlopen
from spotipy.oauth2 import SpotifyOAuth
from datetime import datetime
from dotenv import load_dotenv
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from spotipy import Album


@cache
def monthly_listeners(artist_id: str) -> int | None:
    url = f"https://open.spotify.com/artist/{artist_id}"
    request = Request(url, headers={"Accept-Language": "en-US"})
    try:
        with cast(HTTPResponse, urlopen(request, timeout=5)) as response:
            head = response.read(8192)
            match = re.search(
                rb"(\d[\d,]*(?:\.\d+)?)\s*([KMB]?) monthly listeners?\b", head, re.I
            )
            if not match or match[2]:
                exact = re.search(
                    rb"(?<![\d.,])(\d[\d,]*) monthly listeners?\b",
                    head + response.read(512 * 1024),
                    re.I,
                )
                if exact:
                    return int(exact[1].replace(b",", b""))
    except (OSError, HTTPException) as error:
        print(f"Keeping releases from {url}: {error}", file=sys.stderr)
        return None

    if not match:
        print(f"Keeping releases from {url}: no listener count found", file=sys.stderr)
        return None

    count, suffix = match.groups()
    scale = {b"": 1, b"K": 1_000, b"M": 1_000_000, b"B": 1_000_000_000}
    return int(float(count.replace(b",", b"")) * scale[suffix.upper()])


if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help"):
    print(
        """Usage:
  python main.py ARTIST_ID "PLAYLIST_NAME" [MORE_ARTIST_IDS ...] [OPTIONS]
  python main.py


scrobble like how i scrobble,

Parameters:
  ARTIST_ID       Spotify artist ID or link. Add more after the playlist name.
  PLAYLIST_NAME   Name for the new playlist. Still required with --replace.

Options:
  -a ALBUM        Include all tracks from an album ID or link if it passes
                  the filter. Repeat -a to include more albums.
  --replace LIST  Replace tracks in an existing playlist by ID or link.
                  Its name stays the same.
  --chris         Put newest releases first. (homage)
  --cutoff PCT    Require other lead artists to have at least PCT percent of
                  the smallest supplied artist's monthly listeners (default 6%).
  --chud, --chuds Disable the filter and skip all monthly listener lookups.
  -h, --help      Show this help and exit.

Example:
  python main.py ARTIST_ID "My playlist" OTHER_ARTIST_ID --cutoff 2.5 --chris"""
    )
    sys.exit(0)

env_path = Path(".") / ".env"
_ = load_dotenv(dotenv_path=env_path)

CLIENTID = os.getenv("SPOTIPY_CLIENT_ID")
CLIENTSECRET = os.getenv("SPOTIPY_CLIENT_SECRET")

if CLIENTID == "" or CLIENTSECRET == "" or CLIENTID == None or CLIENTSECRET == None:
    print(
        "Go to the spotify dashboard and put in your client id and secret into the .env file"
    )
    with open(".env", "w") as f:
        _ = f.write("SPOTIPY_CLIENT_ID=\nSPOTIPY_CLIENT_SECRET=")
    exit(1)

artistsID: list[str] = []
extraAlbumID: list[str] = []
playlistName = ""

chrisSorting = False
filterMonthly = True
cutoff = Decimal(5)
targList = ""

if len(sys.argv) > 2:
    artistsID.append(sys.argv[1])
    playlistName = sys.argv[2]

    album = False
    existingList = False
    readCutoff = False
    for i in range(3, len(sys.argv)):
        if album:
            extraAlbumID.append(sys.argv[i])
            album = False
            continue
        if existingList and targList == "":
            targList = sys.argv[i]
            continue
        if readCutoff:
            try:
                cutoff = Decimal(sys.argv[i])
            except InvalidOperation:
                sys.exit("--cutoff requires a number, e.g. --cutoff 2.5")
            if not cutoff.is_finite() or cutoff < 0:
                sys.exit("--cutoff must be a non-negative percentage")
            readCutoff = False
            continue
        if sys.argv[i] == "-a":
            album = True
            continue
        if sys.argv[i] == "--replace":
            existingList = True
            continue
        if sys.argv[i] == "--chris":
            chrisSorting = True
            continue
        if sys.argv[i] == "--cutoff":
            readCutoff = True
            continue
        if sys.argv[i] in ("--chud", "--chuds"):
            filterMonthly = False
            continue

        artistsID.append(sys.argv[i])

    if readCutoff:
        sys.exit("--cutoff requires a percentage")

else:
    artistsID.append(input("Artist ID: "))
    playlistName = input("Playlist Name: ")

sp = spotipy.Spotify(
    requests_timeout=20,
    auth_manager=SpotifyOAuth(
        client_id=CLIENTID,
        client_secret=CLIENTSECRET,
        redirect_uri="http://127.0.0.1:8888/callback",
        scope="user-library-read playlist-modify-public playlist-modify-private",
    ),
)

albums: list[Album] = []

for artist in artistsID:
    results = sp.artist_albums(
        artist, include_groups="album,single,appears_on,compilation"
    )
    albums.extend(results["items"])

    while results["next"]:
        nextResults = sp.next(results)
        if nextResults is None:
            break
        results = nextResults
        albums.extend(results["items"])

if len(extraAlbumID) > 0:
    result = sp.albums(extraAlbumID)
    albums.extend(result["albums"])

for i in range(len(albums)):
    albums[i]["release_date"] += "2020-06-15"[len(albums[i]["release_date"]) :]
albums.sort(
    key=lambda x: datetime.strptime(x["release_date"], "%Y-%m-%d"), reverse=chrisSorting
)

foundSongs: set[str] = set()
theArts: set[str] = set()
suppliedIDs: set[str] = set()

for artist in artistsID:
    artRes = sp.artist(artist)
    theArts.add(artRes["name"])
    suppliedIDs.add(artRes["id"])

minListeners = 0
if filterMonthly and cutoff:
    counts = [monthly_listeners(artist_id) for artist_id in suppliedIDs]
    known = [count for count in counts if count is not None]
    if len(known) == len(counts):
        minListeners = ceil(min(known) * cutoff / 100)
    else:
        print(
            "Missing a supplied artist's listener count. Filter disabled.",
            file=sys.stderr,
        )

user_id = sp.me()["id"]


playlist = ""
if targList == "":
    playlist = sp.user_playlist_create(
        user=user_id,
        name=playlistName,
        public=True,
        description=f"all songs from {", ".join(theArts)}",
    )["id"]
else:
    playlist = targList

for albumInfo in albums:
    if minListeners and albumInfo["artists"]:
        lead = albumInfo["artists"][0]
        if lead["id"] not in suppliedIDs:
            listeners = monthly_listeners(lead["id"])
            if listeners is not None and listeners < minListeners:
                print(
                    f"Skipping {albumInfo['name']} - {lead['name']}",
                    f"({listeners} monthly listeners)",
                )
                continue

    print(albumInfo["name"], "-", albumInfo["release_date"])
    songRes = sp.album_tracks(albumInfo["uri"])
    songs: list[str] = []
    for song in songRes["items"]:
        uri = song["uri"]
        artists = [artist["name"] for artist in song["artists"]]

        foundArtist = any(artist in theArts for artist in artists) or any(
            albumInfo["uri"].split(":")[2] in s for s in extraAlbumID
        )

        if uri not in foundSongs and foundArtist:
            foundSongs.add(uri)
            songs.append(uri)
            print("\t", song["name"], artists)
    if len(songs) != 0:
        if targList != "":
            _ = sp.playlist_replace_items(playlist, songs)
            targList = ""
        else:
            _ = sp.playlist_add_items(playlist, songs)
