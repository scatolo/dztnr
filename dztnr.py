with open("VERSION", "r") as file:
    __version__ = file.read().strip()

import argparse
import json
import logging
import os
import re
import sys
import time
import urllib.parse

from dotenv import load_dotenv
import requests
from colorama import init, Fore, Style
from tqdm import tqdm

# Load environment variables from .env file if it exists
if os.path.exists(".env"):
    load_dotenv()

# Record the start time
start_time = time.time()

# Config
NAV_BASE_URL = os.getenv("NAV_BASE_URL")
NAV_USER = os.getenv("NAV_USER")
NAV_PASS = os.getenv("NAV_PASS")

# Colors
LIGHT_PURPLE = Fore.MAGENTA + Style.BRIGHT
LIGHT_GREEN = Fore.GREEN + Style.BRIGHT
LIGHT_RED = Fore.RED + Style.BRIGHT
LIGHT_BLUE = Fore.BLUE + Style.BRIGHT
LIGHT_CYAN = Fore.CYAN + Style.BRIGHT
LIGHT_YELLOW = Fore.YELLOW + Style.BRIGHT
BOLD = Style.BRIGHT
RESET = Style.RESET_ALL

# Setup logs
LOG_DIR = "logs"
if not os.path.exists(LOG_DIR):
    os.makedirs(LOG_DIR)

LOGFILE = os.path.join(LOG_DIR, f"deezer-rank_{int(time.time())}.log")


class NoColorFormatter(logging.Formatter):
    ansi_escape = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")

    def format(self, record):
        record.msg = self.ansi_escape.sub("", record.msg)
        return super(NoColorFormatter, self).format(record)


# Set up the stream handler (console logging) without timestamp
logging.basicConfig(
    level=logging.INFO, format="%(message)s", handlers=[logging.StreamHandler()]
)

# Set up the file handler (file logging) with timestamp
file_handler = logging.FileHandler(LOGFILE, "a")
file_handler.setFormatter(NoColorFormatter("[%(asctime)s] %(message)s"))
logging.getLogger().addHandler(file_handler)

# Auth
HEX_ENCODED_PASS = NAV_PASS.encode().hex()

init(autoreset=True)

# Default flags
PREVIEW = 0
START = 0
LIMIT = 0
RECENT = 0
ARTIST_IDs = []
ALBUM_IDs = []

# Variables
ARTISTS_PROCESSED = 0
TOTAL_TRACKS = 0
FOUND_AND_UPDATED = 0
NOT_FOUND = 0
UNMATCHED_TRACKS = []
SKIPPED = 0

# Parse arguments
description_text = "process command-line flags for sync"
parser = argparse.ArgumentParser()

parser.add_argument(
    "-p",
    "--preview",
    action="store_true",
    help="execute script in preview mode (no changes made)",
)
parser.add_argument(
    "-a",
    "--artist",
    action="append",
    help="process the artist using the Navidrome artist ID (ignores START and LIMIT)",
    type=str,
)
parser.add_argument(
    "-b",
    "--album",
    action="append",
    help="process the album using the Navidrome album ID (ignores START and LIMIT)",
    type=str,
)
parser.add_argument(
    "-s",
    "--start",
    default=0,
    type=int,
    help="start processing from artist at index [NUM] (0-based index, so 0 is the first artist)",
)
parser.add_argument(
    "-l",
    "--limit",
    default=0,
    type=int,
    help="limit to processing [NUM] artists from the start index",
)
parser.add_argument(
    "--recent",
    default=0,
    type=int,
    help="process the [NUM] most recently added albums",
)
parser.add_argument(
    "--curve",
    choices=["album", "artist"],
    default=None,
    help="grade track popularity relative to the most popular track of the album or artist on Deezer, instead of the absolute rank",
)
parser.add_argument(
    "--skip-starred",
    action="store_true",
    help="skip tracks already starred/favorited in Navidrome",
)
parser.add_argument(
    "--skip-rated",
    action="store_true",
    help="skip tracks that already have a rating (>0) in Navidrome",
)
parser.add_argument(
    "-d",
    "--debug",
    action="store_true",
    help="show additional debugging information (Deezer URLs, ranks, etc.)",
)

parser.add_argument(
    "-v", "--version", action="version", version=f"%(prog)s {__version__}"
)


args = parser.parse_args()

ARTIST_IDs = args.artist if args.artist else []
ALBUM_IDs = args.album if args.album else []
START = args.start
LIMIT = args.limit
RECENT = args.recent
CURVE = args.curve
SKIP_STARRED = args.skip_starred
SKIP_RATED = args.skip_rated

if args.debug:
    logging.getLogger().setLevel(logging.DEBUG)

logging.info(f"{BOLD}Version:{RESET} {LIGHT_YELLOW}dztnr v{__version__}{RESET}")

if args.preview:
    logging.info(f"{LIGHT_YELLOW}Preview mode, no changes will be made.{RESET}")
    PREVIEW = 1

if CURVE:
    logging.info(
        f"{BOLD}Relative popularity grading:{RESET} {LIGHT_CYAN}--curve {CURVE}{RESET}"
    )

# Check if both ARTIST_ID and START/LIMIT are provided
if ARTIST_IDs and (START != 0 or LIMIT != 0):
    START = 0
    LIMIT = 0
    logging.info(
        f"{LIGHT_YELLOW}Warning: The --artist flag overrides --start and --limit. Ignoring these settings.{RESET}"
    )

if (ARTIST_IDs or ALBUM_IDs) and RECENT:
    RECENT = 0
    logging.info(
        f"{LIGHT_YELLOW}Warning: The --artist/--album flags override --recent. Ignoring these settings.{RESET}"
    )

if not args.preview:
    logging.info(
        f"{BOLD}Syncing Deezer {LIGHT_CYAN}rank{RESET}{BOLD} with Navidrome {LIGHT_BLUE}rating{RESET}...{RESET}"
    )


def validate_url(url):
    if not re.match(r"https?://", url):
        logging.error(
            f"{LIGHT_RED}Config Error: URL must start with 'http://' or 'https://'.{RESET}"
        )
        return False
    if url.endswith("/"):
        logging.error(
            f"{LIGHT_RED}Config Error: URL must not end with a trailing slash.{RESET}"
        )
        return False
    return True


def url_encode(string):
    return urllib.parse.quote_plus(string)


def fetch_deezer_json(url):
    try:
        response = requests.get(url)
    except requests.exceptions.ConnectionError:
        logging.error(f"{LIGHT_RED}Deezer Error: Unable to reach server.{RESET}")
        sys.exit(1)
    try:
        return response.json()
    except ValueError as e:
        logging.error(
            f"{LIGHT_RED}Deezer Error: Error decoding JSON from Deezer API: {e}{RESET}"
        )
        sys.exit(1)


def get_rating_from_rank(rank):
    rank = int(rank)
    if rank < 10000:
        return 0
    elif rank < 100000:
        return 1
    elif rank < 300000:
        return 2
    elif rank < 600000:
        return 3
    elif rank < 850000:
        return 4
    else:
        return 5


def get_rating_from_relative_rank(rank, max_rank):
    rank = int(rank)
    if rank <= 0 or max_rank is None or int(max_rank) <= 0:
        return 0
    ratio = rank / int(max_rank)
    if ratio >= 0.80:
        return 5
    elif ratio >= 0.60:
        return 4
    elif ratio >= 0.40:
        return 3
    elif ratio >= 0.20:
        return 2
    else:
        return 1


def get_deezer_artist_top_rank(artist_name):
    artist_url = f"https://api.deezer.com/search/artist?q={url_encode(artist_name)}"
    logging.debug(f"      [DEBUG] artist lookup url: {artist_url}")
    data = fetch_deezer_json(artist_url)
    time.sleep(0.2)
    if not data.get("data"):
        return None
    artist_id = data["data"][0].get("id")
    if artist_id is None:
        return None
    top_url = f"https://api.deezer.com/artist/{artist_id}/top?limit=100"
    logging.debug(f"      [DEBUG] artist top tracks url: {top_url}")
    data = fetch_deezer_json(top_url)
    time.sleep(0.2)
    ranks = [track.get("rank") for track in data.get("data", []) if track.get("rank") is not None]
    return max(ranks) if ranks else None


def get_deezer_album_top_rank(artist_name, album_name):
    search_url = (
        f"https://api.deezer.com/search/album?q={url_encode(f'{artist_name} {album_name}')}"
    )
    logging.debug(f"      [DEBUG] album lookup url: {search_url}")
    data = fetch_deezer_json(search_url)
    time.sleep(0.2)
    if not data.get("data"):
        return None
    album_id = data["data"][0].get("id")
    if album_id is None:
        return None
    tracks_url = f"https://api.deezer.com/album/{album_id}/tracks"
    logging.debug(f"      [DEBUG] album tracks url: {tracks_url}")
    data = fetch_deezer_json(tracks_url)
    time.sleep(0.2)
    ranks = [track.get("rank") for track in data.get("data", []) if track.get("rank") is not None]
    return max(ranks) if ranks else None


def process_track(track_id, artist_name, album, track_name, max_rank=None):
    def get_deezer_rank(artist, track):
        encoded_query = url_encode(f"{artist}+{track}")
        deezer_url = f"https://api.deezer.com/search?q={encoded_query}"
        try:
            response = requests.get(deezer_url)
        except requests.exceptions.ConnectionError:
            logging.error(f"{LIGHT_RED}Deezer Error: Unable to reach server.{RESET}")
            sys.exit(1)
        try:
            data = response.json()
        except ValueError as e:
            logging.error(
                f"{LIGHT_RED}Deezer Error: Error decoding JSON from Deezer API: {e}{RESET}"
            )
            sys.exit(1)
        if not data.get("data"):
            return None
        rank = data["data"][0].get("rank")
        if rank is None:
            return None
        logging.debug(f"      [DEBUG] url: {deezer_url}")
        logging.debug(f"      [DEBUG] rank: {rank}")
        return int(rank)

    rank = get_deezer_rank(artist_name, track_name)
    time.sleep(0.2)

    if rank is not None:
        if max_rank:
            rating = get_rating_from_relative_rank(rank, max_rank)
        else:
            rating = get_rating_from_rank(rank)
        rank_str = f"{rank} " if 0 <= rank <= 9 else str(rank)
        message = f"    r:{LIGHT_CYAN}{rank_str}{RESET} → ★:{LIGHT_BLUE}{rating}{RESET} | {LIGHT_GREEN}{track_name}{RESET}"
        logging.info(message)
        if PREVIEW != 1:
            nav_url = f"{NAV_BASE_URL}/rest/setRating?u={NAV_USER}&p=enc:{HEX_ENCODED_PASS}&v=1.12.0&c=deezer_sync&id={track_id}&rating={rating}"
            try:
                nav_response = requests.get(nav_url)
                if nav_response.status_code != 200:
                    logging.warning(
                        f"    {LIGHT_YELLOW}Navidrome setRating failed ({nav_response.status_code}): {track_name}{RESET}"
                    )
            except requests.exceptions.RequestException as e:
                logging.warning(
                    f"    {LIGHT_YELLOW}Navidrome setRating error: {e} | {track_name}{RESET}"
                )
        global FOUND_AND_UPDATED
        FOUND_AND_UPDATED += 1
    else:
        logging.info(
            f"    r:{LIGHT_RED}??{RESET} → ★:{LIGHT_BLUE}0{RESET} | {LIGHT_RED}(not found) {track_name}{RESET}"
        )
        global UNMATCHED_TRACKS
        UNMATCHED_TRACKS.append(f"{artist_name} - {album} - {track_name}")
        global NOT_FOUND
        NOT_FOUND += 1

    global TOTAL_TRACKS
    TOTAL_TRACKS += 1


def process_album(album_id, max_rank=None):
    nav_url = f"{NAV_BASE_URL}/rest/getAlbum?id={album_id}&u={NAV_USER}&p=enc:{HEX_ENCODED_PASS}&v=1.12.0&c=deezer_sync&f=json"
    response = requests.get(nav_url).json()

    album_info = response["subsonic-response"]["album"]
    album_artist = album_info["artist"]
    songs = album_info.get("song", [])

    if CURVE == "album":
        album_top_rank = get_deezer_album_top_rank(album_artist, album_info["name"])
        if album_top_rank is not None:
            max_rank = album_top_rank
            logging.info(
                f"      {LIGHT_CYAN}Relative grading:{RESET} album top track rank = {LIGHT_YELLOW}{max_rank}{RESET}"
            )
        else:
            logging.warning(
                f"      {LIGHT_YELLOW}Relative grading: could not resolve album reference on Deezer, falling back to absolute rank{RESET}"
            )
    elif CURVE == "artist" and max_rank is None:
        artist_top_rank = get_deezer_artist_top_rank(album_artist)
        if artist_top_rank is not None:
            max_rank = artist_top_rank
            logging.info(
                f"      {LIGHT_CYAN}Relative grading:{RESET} artist top track rank = {LIGHT_YELLOW}{max_rank}{RESET}"
            )
        else:
            logging.warning(
                f"      {LIGHT_YELLOW}Relative grading: could not resolve artist reference on Deezer, falling back to absolute rank{RESET}"
            )

    for song in songs:
        track_id = song["id"]
        track_title = song["title"]

        starred = song.get("starred")
        user_rating = song.get("userRating")

        skip_reasons = []
        if SKIP_STARRED and starred:
            skip_reasons.append("starred")
        if SKIP_RATED and user_rating and int(user_rating) > 0:
            skip_reasons.append(f"rated ★:{user_rating}")

        if skip_reasons:
            logging.info(
                f"    {LIGHT_YELLOW}skipping ({', '.join(skip_reasons)}):{RESET} {track_title}"
            )
            global SKIPPED
            SKIPPED += 1
            continue

        process_track(track_id, album_artist, song["album"], track_title, max_rank)


def process_artist(artist_id):
    nav_url = f"{NAV_BASE_URL}/rest/getArtist?id={artist_id}&u={NAV_USER}&p=enc:{HEX_ENCODED_PASS}&v=1.12.0&c=deezer_sync&f=json"
    response = requests.get(nav_url).json()

    artist_name = response["subsonic-response"]["artist"]["name"]
    albums = [
        (album["id"], album["name"])
        for album in response["subsonic-response"]["artist"].get("album", [])
    ]

    max_rank = None
    if CURVE == "artist":
        artist_top_rank = get_deezer_artist_top_rank(artist_name)
        if artist_top_rank is not None:
            max_rank = artist_top_rank
            logging.info(
                f"  {LIGHT_CYAN}Relative grading:{RESET} artist top track rank = {LIGHT_YELLOW}{max_rank}{RESET}"
            )
        else:
            logging.warning(
                f"  {LIGHT_YELLOW}Relative grading: could not resolve artist reference on Deezer, falling back to absolute rank{RESET}"
            )

    for album_id, album_name in albums:
        logging.info(f"  Album: {LIGHT_YELLOW}{album_name}{RESET} ({album_id})")
        process_album(album_id, max_rank)


def fetch_data(url):
    try:
        response = requests.get(url)
        response_data = json.loads(response.text)

        if "subsonic-response" not in response_data:
            logging.error(
                f"{LIGHT_RED}Unexpected response format from Navidrome.{RESET}"
            )
            sys.exit(1)

        nav_response = response_data["subsonic-response"]

        if "error" in nav_response:
            error_message = nav_response["error"].get("message", "Unknown error")
            logging.error(f"{LIGHT_RED}Navidrome Error: {error_message}{RESET}")
            sys.exit(1)

        return nav_response

    except requests.exceptions.ConnectionError:
        logging.error(
            f"{LIGHT_RED}Connection Error: Failed to connect to the provided URL. Please check if the URL is correct and the server is reachable.{RESET}"
        )
        sys.exit(1)
    except requests.exceptions.RequestException as e:
        logging.error(
            f"{LIGHT_RED}Connection Error: An error occurred while trying to connect to Navidrome: {e}{RESET}"
        )
        sys.exit(1)
    except json.JSONDecodeError:
        logging.error(
            f"{LIGHT_RED}JSON Parsing Error: Failed to parse JSON response from Navidrome. Please check if the provided URL is a valid Navidrome server.{RESET}"
        )
        sys.exit(1)


try:
    validate_url(NAV_BASE_URL)
except ValueError as e:
    logging.error(f"{LIGHT_RED}{e}{RESET}")
    sys.exit(1)

if ARTIST_IDs:
    for ARTIST_ID in ARTIST_IDs:
        url = f"{NAV_BASE_URL}/rest/getArtist?id={ARTIST_ID}&u={NAV_USER}&p=enc:{HEX_ENCODED_PASS}&v=1.12.0&c=deezer_sync&f=json"
        data = fetch_data(url)
        ARTIST_NAME = data["artist"]["name"]

        logging.info("")
        logging.info(f"Artist: {LIGHT_PURPLE}{ARTIST_NAME}{RESET} ({ARTIST_ID})")
        process_artist(ARTIST_ID)

elif ALBUM_IDs:
    for ALBUM_ID in ALBUM_IDs:
        url = f"{NAV_BASE_URL}/rest/getAlbum?id={ALBUM_ID}&u={NAV_USER}&p=enc:{HEX_ENCODED_PASS}&v=1.12.0&c=deezer_sync&f=json"
        data = fetch_data(url)
        ARTIST_NAME = data["album"]["artist"]
        ARTIST_ID = data["album"]["artistId"]
        ALBUM_NAME = data["album"]["name"]

        logging.info("")
        logging.info(f"Artist: {LIGHT_PURPLE}{ARTIST_NAME}{RESET} ({ARTIST_ID})")
        logging.info(f"  Album: {LIGHT_YELLOW}{ALBUM_NAME}{RESET} ({ALBUM_ID})")
        process_album(ALBUM_ID)

elif RECENT:
    url = f"{NAV_BASE_URL}/rest/getAlbumList?type=newest&size={RECENT}&offset=0&u={NAV_USER}&p=enc:{HEX_ENCODED_PASS}&v=1.12.0&c=deezer_sync&f=json"
    data = fetch_data(url)

    album_list = data.get("albumList", {}).get("album", [])
    if isinstance(album_list, dict):
        album_list = [album_list]

    total_count = len(album_list)
    if total_count == 0:
        logging.warning(
            f"{LIGHT_YELLOW}No recently added albums found to process.{RESET}"
        )

    logging.info(f"Total albums to process: {LIGHT_GREEN}{total_count}{RESET}")

    for ALBUM_ID, ALBUM_NAME in tqdm(
        ((album["id"], album["name"]) for album in album_list),
        total=total_count,
        leave=False,
    ):
        logging.info("")
        logging.info(f"  Album: {LIGHT_YELLOW}{ALBUM_NAME}{RESET} ({ALBUM_ID})")
        process_album(ALBUM_ID)

else:
    url = f"{NAV_BASE_URL}/rest/getArtists?u={NAV_USER}&p=enc:{HEX_ENCODED_PASS}&v=1.12.0&c=deezer_sync&f=json"
    data = fetch_data(url)
    ARTIST_DATA = [
        (artist["id"], artist["name"])
        for index_entry in data["artists"]["index"]
        for artist in index_entry["artist"]
    ]

    if START == 0 and LIMIT == 0:
        data_slice = ARTIST_DATA
        total_count = len(ARTIST_DATA)
    else:
        if LIMIT == 0:
            data_slice = ARTIST_DATA[START:]
        else:
            data_slice = ARTIST_DATA[START : START + LIMIT]
        total_count = len(data_slice)

    logging.info(f"Total artists to process: {LIGHT_GREEN}{total_count}{RESET}")

    for index, ARTIST_ENTRY in tqdm(
        enumerate(data_slice), total=total_count, leave=False
    ):
        ARTIST_ID, ARTIST_NAME = ARTIST_ENTRY

        logging.info("")
        logging.info(
            f"Artist: {LIGHT_PURPLE}{ARTIST_NAME}{RESET} ({ARTIST_ID})[{index}]"
        )
        process_artist(ARTIST_ID)

        ARTISTS_PROCESSED += 1


# Display the results
logging.info("")
MATCH_PERCENTAGE = (FOUND_AND_UPDATED / TOTAL_TRACKS) * 100 if TOTAL_TRACKS != 0 else 0
FORMATTED_MATCH_PERCENTAGE = round(MATCH_PERCENTAGE, 2)
TOTAL_BLOCKS = 20

color_found = LIGHT_GREEN if FOUND_AND_UPDATED == TOTAL_TRACKS else LIGHT_YELLOW
color_found_white = LIGHT_GREEN if FOUND_AND_UPDATED == TOTAL_TRACKS else BOLD
color_not_found = LIGHT_GREEN if NOT_FOUND == 0 else LIGHT_RED
if TOTAL_TRACKS > 0:
    blocks_found = "█" * round(FOUND_AND_UPDATED * TOTAL_BLOCKS / TOTAL_TRACKS)
else:
    blocks_found = ""
blocks_not_found = "█" * (TOTAL_BLOCKS - len(blocks_found))
full_blocks_found = f"{color_found_white}{blocks_found}{RESET}"
full_blocks_not_found = f"{color_not_found}{blocks_not_found}{RESET}"

elapsed_time = time.time() - start_time
hours, remainder = divmod(elapsed_time, 3600)
minutes, seconds = divmod(remainder, 60)

parts = []
if hours:
    parts.append(f"{int(hours)}h")
if minutes:
    parts.append(f"{int(minutes)}m")
if seconds or not parts:
    parts.append(f"{int(seconds)}s")

formatted_elapsed_time = " ".join(parts)

stat_line = (
    f"Tracks: {LIGHT_PURPLE}{TOTAL_TRACKS}{RESET}"
)
if SKIPPED > 0:
    stat_line += f" | Skipped: {LIGHT_YELLOW}{SKIPPED}{RESET}"
stat_line += (
    f" | Found: {color_found}{FOUND_AND_UPDATED}{RESET}"
    f" |{full_blocks_found}{full_blocks_not_found}"
    f"| Not Found: {color_not_found}{NOT_FOUND}{RESET}"
    f" | Match: {color_found}{FORMATTED_MATCH_PERCENTAGE}%{RESET}"
    f" | Time: {LIGHT_PURPLE}{formatted_elapsed_time}{RESET}"
)
logging.info(stat_line)
