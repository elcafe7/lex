#!/usr/bin/env python3
"""
Lex: The Elegant Bible Terminal
A source-aware, local-first CLI tool for Bible study, language inspection,
and traversal of the Christian tradition.

Supports multiple Bible versions, interlinear study, global FTS5 search,
historical creeds/confessions, and manifest-driven auto-updates.
"""
import sqlite3
import os
import sys
import re
import json
import zlib
import unicodedata
import argparse
import difflib
import io
from collections import Counter
import shlex
import time
import html
import subprocess
import tempfile
import secrets
import tarfile
import filecmp
import shutil
import plistlib
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text
from rich.table import Table
from rich import box
from rich.markdown import Markdown
from rich.theme import Theme
from rich.prompt import Prompt
from rich.rule import Rule
from rich.markup import escape as rich_escape

import urllib.request
from urllib.parse import urlparse
import hashlib


ANGLE_TAG_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def angle_tag_name(raw_tag):
    """Return the normalized name of an imported angle-bracket tag.

    Handles attributes glued on with "=", e.g. <ref='Mat.8.8'> -> "ref",
    </ref> -> "/ref", <BR /> -> "br". Returns "" for anything else.
    """
    # Strip whitespace with str methods instead of a "\s*/?\s*" regex
    # prefix, which backtracks polynomially on long runs of spaces.
    text = (raw_tag or "").lstrip()
    slash = ""
    if text.startswith("/"):
        slash, text = "/", text[1:].lstrip()
    match = ANGLE_TAG_NAME.match(text)
    if not match:
        return ""
    return slash + match.group(0).casefold()


def transform_angle_markup(value, replacements=None):
    """Transform simple imported angle-bracket markup in linear time."""
    text = str(value or "")
    replacements = replacements or {}
    parts, position = [], 0
    while position < len(text):
        start = text.find("<", position)
        if start < 0:
            parts.append(text[position:])
            break
        parts.append(text[position:start])
        end = text.find(">", start + 1)
        if end < 0:
            parts.append(text[start:])
            break
        parts.append(replacements.get(angle_tag_name(text[start + 1:end]), ""))
        position = end + 1
    return "".join(parts)


def plain_lexicon_text(value, break_replacement=" "):
    return transform_angle_markup(value, {"br": break_replacement})


RICH_LEXICON_STYLES = {"b": "bold", "i": "italic", "ref": "cyan"}


def rich_lexicon_text(value):
    """Convert imported lexicon markup to balanced, escaped Rich markup.

    Literal text is escaped with rich.markup.escape; a closing tag is only
    emitted when its opening tag is still open, and anything left open is
    closed at the end, so the result can never raise MarkupError.
    """
    text = str(value or "")
    parts, stack, position = [], [], 0
    while position < len(text):
        start = text.find("<", position)
        end = text.find(">", start + 1) if start >= 0 else -1
        if start < 0 or end < 0:
            parts.append(rich_escape(text[position:]))
            break
        parts.append(rich_escape(text[position:start]))
        name = angle_tag_name(text[start + 1:end])
        if name == "br":
            parts.append("\n")
        elif name in RICH_LEXICON_STYLES:
            stack.append(name)
            parts.append(f"[{RICH_LEXICON_STYLES[name]}]")
        elif name.startswith("/") and name[1:] in RICH_LEXICON_STYLES and name[1:] in stack:
            while stack:
                opened = stack.pop()
                parts.append(f"[/{RICH_LEXICON_STYLES[opened]}]")
                if opened == name[1:]:
                    break
        position = end + 1
    while stack:
        parts.append(f"[/{RICH_LEXICON_STYLES[stack.pop()]}]")
    return "".join(parts)


TRUSTED_FETCH_HOSTS = {"raw.githubusercontent.com", "poeta.icu", "api.github.com", "github.com"}


STRONGS_REF_GAP = re.compile(r"(?<=\S) (?= )|(?<=[A-Za-z]) (?=[),;.:])|^ (?=[),;])")
STRONGS_REF_PUNCT_GAP = re.compile(r"(?<=[A-Za-z]) (?=[),;.:])|^ (?=[),;])")

def clean_strongs_definition(raw):
    """Return (text, refs) for a strongs.db definition.

    About 200 Greek rows store the definition as an XML-to-JSON object such as
    {"_": " to breathe ... from , which ...", "strongsref": [{"$": {...}}]}.
    The cross-referenced words were lifted out of the text, leaving gaps like
    "from , which". Put the Strong's numbers (or Greek/Latin words) back into
    the gaps when the gap count matches exactly; otherwise append them as
    "(see G4154, G109)". Plain definitions are returned unchanged.
    """
    text = raw or ""
    stripped = text.strip()
    if not (stripped.startswith("{") and '"_"' in stripped):
        return text, []
    try:
        data = json.loads(stripped)
    except (ValueError, TypeError):
        return text, []
    if not isinstance(data, dict) or not isinstance(data.get("_"), str):
        return text, []
    body = data["_"].replace("\n ", " ").replace("\n", " ")
    fills, refs = [], []
    kinds = [kind for kind in ("strongsref", "greek", "latin") if data.get(kind)]
    for kind in kinds:
        items = data.get(kind)
        for item in items if isinstance(items, list) else [items]:
            attrs = item.get("$", {}) if isinstance(item, dict) else {}
            if kind == "strongsref":
                number = str(attrs.get("strongs", "")).lstrip("0")
                if not number.isdecimal():
                    continue
                prefix = "H" if str(attrs.get("language", "")).upper().startswith("HEB") else "G"
                label = f"{prefix}{int(number)}"
                refs.append(label)
            else:
                label = attrs.get("unicode") or attrs.get("translit") or ""
                if not label:
                    continue
            fills.append(label)
    filled = False
    if fills and len(kinds) == 1:
        for gap in (STRONGS_REF_GAP, STRONGS_REF_PUNCT_GAP):
            if len(gap.findall(body)) == len(fills):
                queue = iter(fills)
                body = gap.sub(lambda _match: " " + next(queue), body)
                filled = True
                break
    body = " ".join(body.split())
    # After split/join, leftover spaces before punctuation are a single
    # space. Strip them with replaces so we don't run a repeating regex
    # on lexicon text (CodeQL py/polynomial-redos).
    for punct in "),;.:":
        body = body.replace(f" {punct}", punct)
    if fills and not filled:
        body = f"{body} (see {', '.join(fills)})"
    return body.strip(), refs

# GitHub serves release downloads from these hosts after a redirect; they are
# accepted only as redirect targets, never as the first URL.
TRUSTED_REDIRECT_HOSTS = TRUSTED_FETCH_HOSTS | {"objects.githubusercontent.com", "release-assets.githubusercontent.com"}


def _require_trusted_url(url, allowed_hosts):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
        raise ValueError("Lex refused an untrusted update URL")


class _TrustedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-check every redirect hop: https only, and only an allowlisted host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require_trusted_url(newurl, TRUSTED_REDIRECT_HOSTS)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _trusted_opener(*extra_handlers):
    return urllib.request.build_opener(_TrustedRedirectHandler, *extra_handlers)


def open_trusted_https(url_or_request, *, timeout=15):
    """Open only the fixed HTTPS origins used by Lex update/data fetches.

    The first URL must be on TRUSTED_FETCH_HOSTS; every redirect hop is checked
    again (https, and a host in TRUSTED_REDIRECT_HOSTS).
    """
    url = url_or_request.full_url if isinstance(url_or_request, urllib.request.Request) else url_or_request
    _require_trusted_url(url, TRUSTED_FETCH_HOSTS)
    # Scheme is pinned to https and the host allowlisted just above, and the opener re-checks each redirect.
    return _trusted_opener().open(url_or_request, timeout=timeout)  # nosec B310  # reason: https-only, allowlisted hosts checked above and on every redirect

# ---------------------------------------------------------------------------
# Filesystem boundaries (CodeQL py/path-injection, issues #6/#8)
# ---------------------------------------------------------------------------
# Anything that comes from downloaded or updated data (the update manifest,
# manuscript manifests, fetched JSON, SQLite rows) or from the environment is
# untrusted. Paths built from it must stay inside a known Lex root.
# Inline formatting tags some Bible sources carry; clean_text removes only
# these, so bracketed words that are part of a translation stay.
VERSE_MARKUP_TAG = re.compile(r"\[/?(?:i|b|u|em|wj|add|nd|p|pb|sup|sub|br)\]")


class UnsafePathError(ValueError):
    """Raised when a path would leave its allowed base directory."""


_ENCODED_TRAVERSAL = re.compile(r"%(?:2e|2f|5c|00)", re.IGNORECASE)
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def check_relative_part(part):
    """Reject a relative path piece that is empty, absolute, or traverses."""
    if not isinstance(part, str) or not part:
        raise UnsafePathError("empty path")
    if "\x00" in part:
        raise UnsafePathError("NUL byte in path")
    if _ENCODED_TRAVERSAL.search(part):
        raise UnsafePathError("encoded dot, separator, or NUL in path")
    if part.startswith(("/", "\\")) or _WINDOWS_DRIVE.match(part) or os.path.isabs(part):
        raise UnsafePathError("absolute path")
    if any(segment == ".." for segment in re.split(r"[\\/]+", part)):
        raise UnsafePathError("parent-directory segment in path")
    return part


def confine_path(path, roots):
    """Resolve ``path`` (following symlinks) and return it if it is inside one
    of ``roots``; raise UnsafePathError otherwise.

    The comparison uses the real path of each root plus a trailing separator,
    so ``/data-evil`` never matches ``/data`` and a symlink inside a root that
    points outside it is rejected.
    """
    if not isinstance(path, str) or not path or "\x00" in path:
        raise UnsafePathError("invalid path")
    resolved = os.path.realpath(path)
    for root in roots:
        if not root:
            continue
        root_real = os.path.realpath(root)
        prefix = root_real if root_real.endswith(os.sep) else root_real + os.sep
        if resolved.startswith(prefix):
            return resolved
    raise UnsafePathError("path is outside the allowed directories")


def safe_join(base, *parts):
    """Join untrusted relative ``parts`` under ``base`` and return the real
    path, guaranteed to stay inside ``base``."""
    if not parts:
        raise UnsafePathError("no path given")
    for part in parts:
        check_relative_part(part)
    base_real = os.path.realpath(base)
    candidate = os.path.realpath(os.path.join(base_real, *parts))
    prefix = base_real if base_real.endswith(os.sep) else base_real + os.sep
    if not candidate.startswith(prefix):
        raise UnsafePathError("path escapes its base directory")
    return candidate


FONT_EXTENSIONS = (".ttf", ".otf", ".ttc")


def pdf_font_roots(bundled_fonts, win_fonts):
    """Directories PDF export may load fonts from (LEX_PDF_FONT included)."""
    home = os.path.expanduser("~")
    roots = [
        bundled_fonts,
        "/usr/share/fonts",
        "/usr/local/share/fonts",
        "/System/Library/Fonts",
        "/Library/Fonts",
        os.path.join(home, ".fonts"),
        os.path.join(home, ".local", "share", "fonts"),
        os.path.join(home, "Library", "Fonts"),
        win_fonts,
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        roots.append(os.path.join(local_app_data, "Microsoft", "Windows", "Fonts"))
    return tuple(roots)


def trusted_font_path(candidate, roots):
    """Return a real font file path inside a font directory, else None."""
    if not candidate or not candidate.lower().endswith(FONT_EXTENSIONS):
        return None
    try:
        resolved = confine_path(candidate, roots)
    except (UnsafePathError, OSError, ValueError):
        return None
    return resolved if os.path.isfile(resolved) else None


# ... (rest of imports)

# ---------------------------------------------------------------------------
# Update Manager
# ---------------------------------------------------------------------------
class LexUpdateManager:
    MANIFEST_URL = "https://raw.githubusercontent.com/elcafe7/lex/main/manifest.json"
    RAW_BASE_URL = "https://raw.githubusercontent.com/elcafe7/lex/main/"

    def __init__(self, console, data_dir=None):
        self.console = console
        self.data_dir = data_dir or RUNTIME_DATA_DIR
        # Set by perform_update(): the manifest's data version and whether
        # any files were downloaded this run.
        self.remote_version = None
        self.data_changed = False
        # The data version this install had before the update: remembered from
        # the last update, handed over by the re-run after a CLI update, or (for
        # data that ships inside the code folder) the code's own version.
        self.data_before = (os.environ.get("LEX_DATA_VERSION_BEFORE") or self.read_data_version()
                            or (VERSION if os.path.realpath(self.data_dir) == os.path.realpath(RUNTIME_DATA_DIR) else None))

    DATA_VERSION_FILE = ".lex-data-version"

    def read_data_version(self):
        try:
            with open(os.path.join(self.data_dir, self.DATA_VERSION_FILE), encoding="utf-8") as fh:
                value = fh.read().strip()
            return value if _version_tuple(value) else None
        except OSError:
            return None

    def write_data_version(self, version):
        try:
            with open(os.path.join(self.data_dir, self.DATA_VERSION_FILE), "w", encoding="utf-8") as fh:
                fh.write(f"{version}\n")
        except OSError:
            pass  # a read-only data folder just means no remembered version

    def get_local_hash(self, filepath):
        if not os.path.exists(filepath):
            return None
        sha256_hash = hashlib.sha256()
        with open(filepath, "rb") as f:
            for byte_block in iter(lambda: f.read(4096), b""):
                sha256_hash.update(byte_block)
        return sha256_hash.hexdigest()

    def fetch_remote_manifest(self):
        try:
            with open_trusted_https(self.MANIFEST_URL) as response:
                return json.loads(response.read().decode())
        except Exception as e:
            self.console.print(f"[warning]Failed to fetch update manifest: {e}[/]")
            return None

    def resolve_asset_path(self, rel_path):
        # Manifest keys come from the network: confine them to the data dir.
        if not isinstance(rel_path, str) or not rel_path.startswith("runtime-data/"):
            return None
        actual_rel = rel_path.replace("runtime-data/", "", 1)
        try:
            return safe_join(self.data_dir, actual_rel)
        except (UnsafePathError, OSError, ValueError):
            return None

    def check_for_updates(self):
        remote = self.fetch_remote_manifest()
        if not remote:
            return None, None, None

        remote_version = remote.get("version")
        assets = remote.get("assets")
        if not isinstance(remote_version, str) or not isinstance(assets, dict):
            self.console.print("[error]Update manifest is malformed.[/]")
            return None, None, None

        updates_needed = []
        for rel_path, info in assets.items():
            if not isinstance(info, dict) or not isinstance(info.get("hash"), str):
                self.console.print(f"[error]Update manifest has malformed asset metadata: {rel_path}[/]")  # nosec B608  # reason: console message, not SQL ("Update ... asset" matches the SQL pattern)
                return None, None, None
            local_path = self.resolve_asset_path(rel_path)
            if not local_path:
                continue

            local_hash = self.get_local_hash(local_path)
            if local_hash != info["hash"]:
                updates_needed.append(rel_path)

        return updates_needed, remote_version, remote

    def ensure_data(self):
        """Ensures that essential data files exist. If not, trigger a full update."""
        critical_file = os.path.join(self.data_dir, "lexicon.db")
        if not os.path.exists(critical_file):
            self.console.print("[info]First run detected: Downloading Bible databases (approx 280MB)...[/]")
            if not self.perform_update():
                self.console.print("[error]Lex data is not installed and the automatic download did not complete.[/]")
                self.console.print(f"[info]Expected data directory: {self.data_dir}[/]")
                self.console.print("[info]For the most reliable install, clone the full repository and run ./setup.sh.[/]")
                return False
        return os.path.exists(critical_file)

    def perform_update(self):
        updates, remote_version, remote = self.check_for_updates()
        if updates is None:
            return False
        self.remote_version = remote_version

        if not updates:
            self.console.print(f"[success]Lex data is already up to date ({remote_version}).[/]")
            self.write_data_version(remote_version)
            return True

        self.console.print(f"[info]Updating Lex data to {remote_version}... ({len(updates)} files)[/]")

        for rel_path in updates:
            self.console.print(f"  → Downloading {rel_path}...")
            url = self.RAW_BASE_URL + rel_path

            target_path = self.resolve_asset_path(rel_path)
            if not target_path:
                self.console.print(f"[error]Skipping unsafe manifest path: {rel_path}[/]")
                return False
            info = remote["assets"].get(rel_path, {})
            expected_hash = info.get("hash")
            expected_size = info.get("size")
            if not isinstance(expected_hash, str) or not isinstance(expected_size, int):
                self.console.print(f"[error]Skipping asset with malformed manifest metadata: {rel_path}[/]")
                return False

            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            tmp_path = target_path + ".tmp"

            try:
                with open_trusted_https(url) as response, open(tmp_path, "wb") as output:
                    shutil.copyfileobj(response, output)
                actual_hash = self.get_local_hash(tmp_path)
                actual_size = os.path.getsize(tmp_path)
                if actual_hash != expected_hash or actual_size != expected_size:
                    raise ValueError(
                        f"download verification failed for {rel_path}: "
                        f"expected {expected_hash}/{expected_size}, got {actual_hash}/{actual_size}"
                    )
                os.replace(tmp_path, target_path)
            except Exception as e:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                self.console.print(f"[error]Failed to download {rel_path}: {e}[/]")
                return False

        self.data_changed = True
        self.write_data_version(remote_version)
        self.console.print(f"[success]Lex data updated to {remote_version}.[/]")
        return True


def _version_tuple(version):
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", str(version or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


# ---------------------------------------------------------------------------
# One update path: `lex update`, `lex --update` and `lex -update`
# ---------------------------------------------------------------------------
# All three spellings reach run_update_command(), which updates the CLI and the
# data together and prints one summary:
#   * git clone      -> safe fast-forward `git pull`, setup.sh, then the new
#                       code refreshes the data (git_update)
#   * npm launcher   -> the launcher upgrades @n8te_/lex-cli first and hands
#                       the outcome to this process in LEX_CLI_* variables
#   * release folder -> the verified release tarball is unpacked over the
#                       folder (release_update), then the data is refreshed
RELEASE_LATEST_URL = "https://api.github.com/repos/elcafe7/lex/releases/latest"
RELEASE_DOWNLOAD_BASE = "https://github.com/elcafe7/lex/releases/download/"
RELEASE_TAG_PATTERN = re.compile(r"^v\d+\.\d+\.\d+$")
MAX_RELEASE_BYTES = 1024 * 1024 * 1024
# Limits on what a release archive may unpack to (the 2.6.9 release is far below both).
MAX_EXTRACTED_BYTES = 4 * 1024 * 1024 * 1024
MAX_EXTRACTED_MEMBERS = 20000
UPDATE_REEXEC_ENV = "LEX_CLI_UPDATE_STATUS"


def is_update_request(args):
    """True for `lex update`, `lex --update` and `lex -update` (the latter is
    rewritten to `--update` by normalize_argv before argparse runs)."""
    return bool(args.update or (args.query and args.query[0] == "update"))


def detect_install_kind(base_dir=None, env=None):
    """Return "npm", "git", "packaged" or "release" for this Lex install."""
    env = os.environ if env is None else env
    base_dir = base_dir or BASE_DIR
    if env.get("LEX_CLI_PACKAGE_VERSION"):
        return "npm"
    if getattr(sys, "frozen", False):
        return "packaged"
    if os.path.exists(os.path.join(base_dir, ".git")):
        return "git"
    return "release"


def update_backup_dir(now=None):
    """Create and return a new, unique folder for files the updater moves aside.

    It lives in ~/.lex_backups (mode 0700, never inside the work tree). The name
    carries the time, the process id and a random suffix, and is created
    exclusively, so one update can never write into another's backups.
    """
    root = os.path.expanduser("~/.lex_backups")
    os.makedirs(root, mode=0o700, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass  # not ours to change (for example a shared mount); the folder inside is still 0700
    stamp = time.strftime("update-%Y%m%d-%H%M%S", time.localtime(now))
    while True:
        path = os.path.join(root, f"{stamp}-{os.getpid()}-{secrets.token_hex(3)}")
        try:
            os.mkdir(path, 0o700)
            return path
        except FileExistsError:
            continue


def _drop_if_empty(path):
    try:
        os.rmdir(path)  # only succeeds when nothing was backed up
    except OSError:
        pass


class UpdateRefused(Exception):
    """The CLI update stopped before changing anything; the message says why."""


def _git(base_dir, *args, timeout=900):
    git = shutil.which("git")
    if not git:
        raise UpdateRefused("git is not installed, so Lex can't update this clone.")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        return subprocess.run(
            [git, "-C", base_dir, *args], capture_output=True, text=True, timeout=timeout, check=False, env=env,
        )
    except subprocess.TimeoutExpired:
        raise UpdateRefused(f"`git {args[0]}` took too long. Check your connection and try again.") from None


def _git_out(base_dir, *args, timeout=900):
    proc = _git(base_dir, *args, timeout=timeout)
    # NUL-separated listings (-z) keep their exact bytes; everything else is trimmed.
    out = proc.stdout if "-z" in args else proc.stdout.strip()
    return proc.returncode, out, proc.stderr.strip()


def _code_version_from_text(text):
    match = re.search(r'^VERSION\s*=\s*"([^"]+)"', text or "", re.MULTILINE)
    return match.group(1) if match else None


def _backup_slot(backup_root, rel):
    """Return ``backup_root/rel`` (confined to the backup folder), creating its parent."""
    destination = safe_join(backup_root, rel)
    os.makedirs(os.path.dirname(destination), mode=0o700, exist_ok=True)
    candidate, counter = destination, 0
    while os.path.lexists(candidate):  # never overwrite an existing backup file
        counter += 1
        candidate = f"{destination}.{counter}"
    return candidate


def _move_aside(path, backup_root, rel):
    """Move ``path`` to ``backup_root/rel`` and return the backup path."""
    destination = _backup_slot(backup_root, rel)
    shutil.move(path, destination)
    return destination


def git_update(console, base_dir=None, env=None, run_setup=None):
    """Fast-forward a git install to its upstream branch.

    Returns {"status": "current"|"updated", "old", "new", "moved", ...}. Raises
    UpdateRefused (nothing changed) for local edits, a detached HEAD, a branch
    that has diverged, and so on. Files that would block the pull (untracked
    copies of files the new version tracks, or data files an older updater
    rewrote) are moved to a backup folder first, so the pull can't abort the
    way it used to.
    """
    base_dir = base_dir or BASE_DIR
    code, branch, _ = _git_out(base_dir, "rev-parse", "--abbrev-ref", "HEAD")
    if code != 0:
        raise UpdateRefused("This folder looks like a git clone, but git can't read it.")
    if branch == "HEAD":
        raise UpdateRefused("This clone is on a detached commit. Run `git switch main`, then `lex update`.")
    code, upstream, _ = _git_out(base_dir, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if code != 0 or "/" not in upstream:
        raise UpdateRefused(
            f"Branch {branch} doesn't follow a remote branch. Run `git switch main`, then `lex update`."
        )
    remote = upstream.split("/", 1)[0]
    if remote.startswith("-"):
        raise UpdateRefused(f"The remote name {remote!r} is not usable. Run `git switch main`, then `lex update`.")

    # Local edits: data files are managed by the updater (an older version
    # rewrote them in place), everything else belongs to the user.
    code, status_out, _ = _git_out(base_dir, "status", "--porcelain", "-z", "--untracked-files=no")
    changed = []
    entries = status_out.split("\0") if status_out else []
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        changed.append(entry[3:])
        if entry[0] in "RC":
            index += 1  # the next field is the rename source
    mine = [p for p in changed if not p.startswith("runtime-data/")]
    if mine:
        shown = ", ".join(mine[:5]) + (f" and {len(mine) - 5} more" if len(mine) > 5 else "")
        raise UpdateRefused(
            f"You have local changes to Lex's own files ({shown}), so I did not update. "
            "Commit or stash them (`git stash`), or discard them (`git checkout -- <file>`), then run `lex update` again."
        )
    stale_data = [p for p in changed if p.startswith("runtime-data/")]

    code, _, err = _git_out(base_dir, "fetch", "--tags", "--quiet", "--", remote)
    if code != 0:
        raise UpdateRefused(f"Couldn't reach {remote} to check for a new version ({err or 'fetch failed'}).")
    _, head, _ = _git_out(base_dir, "rev-parse", "HEAD")
    _, tip, _ = _git_out(base_dir, "rev-parse", upstream)
    old_version = VERSION
    if head == tip or _git(base_dir, "merge-base", "--is-ancestor", tip, head).returncode == 0:
        return {"status": "current", "old": old_version, "new": old_version, "moved": [], "kind": "git"}
    if _git(base_dir, "merge-base", "--is-ancestor", head, tip).returncode != 0:
        raise UpdateRefused(
            f"Your copy of {branch} has commits that {upstream} doesn't, so it can't be fast-forwarded. "
            "Nothing was changed. Rebase or reset that branch yourself, then run `lex update` again."
        )
    _, new_lex, _ = _git_out(base_dir, "show", f"{tip}:lex.py")
    new_version = _code_version_from_text(new_lex) or old_version

    # Make room: move aside anything that would stop the fast-forward.
    backup_root = update_backup_dir()
    moved = []  # (original, backup) pairs, so a failed pull can put them back
    _, upstream_tree, _ = _git_out(base_dir, "ls-tree", "-r", "--name-only", "-z", tip)
    upstream_files = set(p for p in upstream_tree.split("\0") if p)
    _, untracked_out, _ = _git_out(base_dir, "ls-files", "--others", "--exclude-standard", "-z")
    blockers = [p for p in untracked_out.split("\0") if p in upstream_files]
    for rel in blockers + stale_data:
        path = safe_join(base_dir, rel)
        if not os.path.isfile(path):
            continue
        moved.append((path, _move_aside(path, backup_root, rel)))
        if rel in stale_data:
            _git(base_dir, "checkout", "HEAD", "--", rel)
    console.print(f"[info]Updating Lex CLI {old_version} → {new_version} (git, {upstream})…[/]")
    if moved:
        console.print(f"[info]Moved {len(moved)} file(s) out of the way to {rich_escape(backup_root)}.[/]")
    code, _, err = _git_out(base_dir, "merge", "--ff-only", "--quiet", tip)
    if code != 0:
        for original, backup in moved:
            original = confine_path(original, [base_dir])
            os.makedirs(os.path.dirname(original), exist_ok=True)
            shutil.move(backup, original)
        _drop_if_empty(backup_root)
        raise UpdateRefused(f"The fast-forward failed ({err or 'git merge error'}). Your files were put back as they were.")

    _drop_if_empty(backup_root)
    result = {"status": "updated", "old": old_version, "new": new_version, "moved": [b for _, b in moved],
              "backup_dir": backup_root if moved else None, "kind": "git"}
    setup_error = (run_setup or run_setup_script)(console, base_dir)
    if setup_error:
        result["warning"] = setup_error
    return result


def run_setup_script(console, base_dir):
    """Refresh the virtualenv and `lex` command with setup.sh (installs made by
    setup.sh only). Returns an error string, or None when fine or not needed."""
    script = os.path.join(base_dir, "setup.sh")
    if os.name == "nt" or not os.path.isfile(script) or not os.path.isdir(os.path.join(base_dir, ".venv")):
        return None
    bash = shutil.which("bash")
    if not bash:
        return "bash was not found, so setup.sh was not run. Run ./setup.sh yourself."
    console.print("[info]Refreshing dependencies (setup.sh)…[/]")
    try:
        proc = subprocess.run(
            [bash, script], cwd=base_dir, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=1800, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"setup.sh could not run ({exc}). Run ./setup.sh yourself."
    if proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-5:])
        return f"setup.sh failed ({tail}). Run ./setup.sh yourself to see why."
    return None


def _read_limited(response, limit):
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("download is larger than expected")
    return data


def latest_release_tag(opener=None):
    opener = opener or open_trusted_https
    request = urllib.request.Request(RELEASE_LATEST_URL, headers={"Accept": "application/vnd.github+json",
                                                                  "User-Agent": "lex-cli"})
    with opener(request) as response:
        tag = json.loads(_read_limited(response, 1024 * 1024).decode()).get("tag_name")
    if not isinstance(tag, str) or not RELEASE_TAG_PATTERN.match(tag):
        raise ValueError("the release list had no vX.Y.Z tag")
    return tag


def release_update(console, base_dir=None, env=None, opener=None, run_setup=None):
    """Update a folder unpacked from a release download (no git, no npm)."""
    base_dir = base_dir or BASE_DIR
    opener = opener or open_trusted_https
    old_version = VERSION
    try:
        tag = latest_release_tag(opener)
    except Exception as exc:
        raise UpdateRefused(f"Couldn't check GitHub for the latest release ({exc}).") from None
    new_version = tag[1:]
    current, newest = _version_tuple(old_version), _version_tuple(new_version)
    if not current or not newest or current >= newest:
        return {"status": "current", "old": old_version, "new": old_version, "moved": [], "kind": "release"}
    console.print(f"[info]Updating Lex CLI {old_version} → {new_version} (release download)…[/]")
    archive_name = f"lex-{tag}.tar.gz"
    work = tempfile.mkdtemp(prefix="lex-update-")
    try:
        archive = os.path.join(work, archive_name)
        try:
            with opener(RELEASE_DOWNLOAD_BASE + f"{tag}/{archive_name}.sha256") as response:
                expected = _read_limited(response, 4096).decode().split()[0].lower()
            digest = hashlib.sha256()
            size = 0
            with opener(RELEASE_DOWNLOAD_BASE + f"{tag}/{archive_name}", timeout=60) as response, \
                    open(archive, "wb") as output:
                for chunk in iter(lambda: response.read(1024 * 1024), b""):
                    size += len(chunk)
                    if size > MAX_RELEASE_BYTES:
                        raise ValueError("download is larger than expected")
                    digest.update(chunk)
                    output.write(chunk)
        except Exception as exc:
            raise UpdateRefused(f"Couldn't download {archive_name} ({exc}). Nothing was changed.") from None
        if digest.hexdigest() != expected:
            raise UpdateRefused(f"{archive_name} did not match its published checksum, so it was not installed.")
        extract = os.path.join(work, "x")
        os.makedirs(extract)
        try:
            with tarfile.open(archive, "r:gz") as tar:
                members = tar.getmembers()
                if len(members) > MAX_EXTRACTED_MEMBERS:
                    raise UpdateRefused(f"{archive_name} has too many files, so it was not installed.")
                if sum(m.size for m in members if m.isfile()) > MAX_EXTRACTED_BYTES:
                    raise UpdateRefused(f"{archive_name} would unpack to more than expected, so it was not installed.")
                tar.extractall(extract, members=members, filter="data")
        except (tarfile.TarError, OSError) as exc:
            raise UpdateRefused(f"{archive_name} could not be unpacked safely ({exc}). Nothing was changed.") from None
        root = os.path.join(extract, f"lex-{new_version}")
        try:
            with open(os.path.join(root, "lex.py"), encoding="utf-8") as fh:
                unpacked_version = _code_version_from_text(fh.read())
        except OSError:
            raise UpdateRefused(f"{archive_name} is not a Lex release. Nothing was changed.") from None
        if unpacked_version != new_version:
            raise UpdateRefused(
                f"{archive_name} contains Lex {unpacked_version or 'of unknown version'}, not {new_version}, "
                "so it was not installed."
            )
        backup_root = update_backup_dir()
        moved, replaced = [], []  # replaced: (target, backup or None for a new file)
        try:
            for folder, _dirs, files in os.walk(root):
                for name in files:
                    source = os.path.join(folder, name)
                    rel = os.path.relpath(source, root)
                    target = safe_join(base_dir, rel)
                    if os.path.isfile(target) and filecmp.cmp(source, target, shallow=False):
                        continue
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    backup = None
                    if os.path.isfile(target):
                        backup = shutil.copy2(target, _backup_slot(backup_root, rel))
                    replaced.append((target, backup))
                    staged = target + ".lex-new"
                    shutil.copy2(source, staged)
                    os.replace(staged, target)
        except OSError as exc:
            _roll_back(replaced)
            _drop_if_empty(backup_root)
            raise UpdateRefused(
                f"The update stopped part-way ({exc}). Your files were put back as they were."
            ) from None
        # Data files are bulky and re-downloadable; keep backups of code files only.
        for target, backup in replaced:
            if backup and os.path.relpath(target, os.path.realpath(base_dir)).startswith("runtime-data" + os.sep):
                os.remove(backup)
            elif backup:
                moved.append(backup)
        _prune_empty_dirs(backup_root)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    result = {"status": "updated", "old": old_version, "new": new_version, "moved": moved,
              "backup_dir": backup_root if moved else None, "kind": "release"}
    setup_error = (run_setup or run_setup_script)(console, base_dir)
    if setup_error:
        result["warning"] = setup_error
    return result


def _roll_back(replaced):
    """Undo a part-finished release update: put each backup back, delete new files."""
    for target, backup in reversed(replaced):
        try:
            if backup:
                shutil.copy2(backup, target)
            elif os.path.isfile(target):
                os.remove(target)
            if os.path.exists(target + ".lex-new"):
                os.remove(target + ".lex-new")
        except OSError:
            pass  # best effort: whatever could not be restored is still in the backup folder


def _prune_empty_dirs(root):
    for folder, _dirs, _files in os.walk(root, topdown=False):
        try:
            os.rmdir(folder)  # fails (and is skipped) while it still holds a backup
        except OSError:
            pass


def cli_update_status(latest_data_version, env=None, base_dir=None):
    """Describe the CLI side of an update from the LEX_CLI_* variables that the
    npm launcher (or the re-run after a git/release update) passes in."""
    env = os.environ if env is None else env
    cli_version = env.get("LEX_CLI_PACKAGE_VERSION") or VERSION
    status = env.get("LEX_CLI_UPDATE_STATUS")
    if status:
        return {
            "cli_version": cli_version,
            "latest": env.get("LEX_CLI_LATEST_VERSION") or None,
            "status": status,
            "updated_from": env.get("LEX_CLI_UPDATED_FROM") or None,
            "command": env.get("LEX_CLI_UPGRADE_COMMAND") or "npm install -g @n8te_/lex-cli@latest",
            "backup_dir": env.get("LEX_UPDATE_BACKUP_NOTE") or None,
            "warning": env.get("LEX_UPDATE_WARNING") or None,
        }
    return {"cli_version": cli_version, "latest": latest_data_version, "status": "unchecked", "updated_from": None,
            "command": None}


def update_cli_part(console, env=None, base_dir=None, git_runner=None, release_runner=None):
    """Update the CLI for this install type. Returns a status dict like
    cli_update_status(), or None when something else (the npm launcher, or the
    re-run after a successful update) already did it."""
    env = os.environ if env is None else env
    base_dir = base_dir or BASE_DIR
    if env.get(UPDATE_REEXEC_ENV):
        return None
    kind = detect_install_kind(base_dir, env)
    if kind == "npm":
        return None
    if kind == "packaged":
        return {"cli_version": VERSION, "latest": None, "status": "unchecked", "updated_from": None,
                "command": None, "note": "This is a packaged build. Download the newest one from "
                                         "https://github.com/elcafe7/lex/releases/latest."}
    runner = (git_runner or git_update) if kind == "git" else (release_runner or release_update)
    try:
        result = runner(console, base_dir=base_dir, env=env)
    except UpdateRefused as exc:
        return {"cli_version": VERSION, "latest": None, "status": "refused", "updated_from": None,
                "command": None, "reason": str(exc)}
    return {"cli_version": result["new"] if result["status"] == "updated" else result["old"],
            "latest": result["new"], "status": result["status"],
            "updated_from": result["old"] if result["status"] == "updated" else None, "command": None,
            "moved": result.get("moved") or [], "backup_dir": result.get("backup_dir"),
            "warning": result.get("warning"), "kind": result["kind"]}


def print_update_summary(console, manager, data_ok, env=None, base_dir=None, cli=None):
    """Print the CLI and data versions after `lex update`. Returns the exit code."""
    info = cli or cli_update_status(manager.remote_version, env=env, base_dir=base_dir)
    cli_version, latest, status = info["cli_version"], info["latest"], info["status"]
    console.print("")
    if status == "updated":
        if info["updated_from"] and info["updated_from"] != cli_version:
            console.print(f"[success]Lex CLI:  {info['updated_from']} → {cli_version} (updated)[/]")
        elif info["updated_from"]:
            console.print(f"[success]Lex CLI:  {cli_version} (updated to the newest code)[/]")
        else:
            console.print(f"[success]Lex CLI:  {cli_version} (updated)[/]")
    elif status == "current":
        console.print(f"[success]Lex CLI:  {cli_version} (latest)[/]")
    elif status in ("failed", "behind"):
        behind = f"behind the latest {latest}" if latest else "not the latest"
        console.print(f"[warning]Lex CLI:  {cli_version} ({behind}; NOT updated)[/]")
        console.print("[info]To upgrade the CLI, run:[/]")
        console.print(f"  {rich_escape(info['command'])}")
    else:
        console.print(f"[warning]Lex CLI:  {cli_version} (couldn't check for a newer version)[/]")
        if info.get("command"):
            console.print(f"[info]To upgrade the CLI yourself, run:[/] {rich_escape(info['command'])}")
    for note in (info.get("note"), info.get("warning")):
        if note:
            console.print(f"[warning]{rich_escape(note)}[/]")
    if info.get("backup_dir"):
        console.print(f"[info]Files moved aside during the update are in {rich_escape(info['backup_dir'])}.[/]")
    if data_ok and manager.remote_version:
        before = manager.data_before
        if before and before != manager.remote_version:
            console.print(f"[success]Lex data: {before} → {manager.remote_version} (updated)[/]")
        elif manager.data_changed:
            console.print(f"[success]Lex data: {manager.remote_version} (updated)[/]")
        else:
            console.print(f"[success]Lex data: {manager.remote_version} (up to date)[/]")
    else:
        console.print("[error]Lex data: update did not complete[/]")
    if not data_ok:
        return 1
    return 1 if status == "failed" or info.get("warning") else 0


def run_update_command(console, manager, env=None, base_dir=None, runner=None, git_runner=None, release_runner=None):
    """The one update path behind `lex update`, `lex --update` and `lex -update`.

    Updates the CLI for this install type, then the data, then prints one
    summary. After a git or release update it re-runs the freshly installed
    code for the data step and the summary, so they come from the new version.
    Returns the process exit code.
    """
    env = os.environ if env is None else env
    base_dir = base_dir or BASE_DIR
    cli = update_cli_part(console, env=env, base_dir=base_dir, git_runner=git_runner, release_runner=release_runner)
    if cli and cli["status"] == "refused":
        console.print(f"[error]Lex was not updated.[/] {rich_escape(cli['reason'])}")
        return 1
    if cli and cli["status"] == "updated":
        data_before = manager.data_before or ""
        child_env = {
            **env,
            UPDATE_REEXEC_ENV: "updated",
            "LEX_CLI_UPDATED_FROM": cli["updated_from"] or "",
            "LEX_CLI_LATEST_VERSION": cli["latest"] or "",
            "LEX_DATA_VERSION_BEFORE": data_before,
            "LEX_UPDATE_BACKUP_NOTE": cli.get("backup_dir") or "",
            "LEX_UPDATE_WARNING": cli.get("warning") or "",
        }
        venv_python = os.path.join(base_dir, ".venv", "Scripts" if os.name == "nt" else "bin", "python")
        python = venv_python if os.path.isfile(venv_python) else sys.executable
        run = runner or subprocess.run
        proc = run([python, os.path.join(base_dir, "lex.py"), "--update"], env=child_env, check=False)
        return proc.returncode if proc.returncode is not None else 1
    data_ok = manager.perform_update()
    return print_update_summary(console, manager, data_ok, env=env, base_dir=base_dir, cli=cli)

# ---------------------------------------------------------------------------
# Runtime paths and bundled-data adapters
# ---------------------------------------------------------------------------
# Lex is currently a single-file CLI that reads several local SQLite/JSON data
# stores. Keep these paths centralized so future packaging can replace them
# with config/env-driven paths without touching feature code.
VERSION = "2.6.9"
# Typographic dashes accepted in references, mapped to ASCII "-".
REFERENCE_DASH_TRANSLATION = str.maketrans({ch: "-" for ch in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})
HISTORY_FILE = os.path.expanduser("~/.lex_history")
QUERY_HISTORY_FILE = os.path.expanduser("~/.lex_query_history")
QUERY_HISTORY_LIMIT = 200
CONFIG_FILE = os.path.expanduser("~/.lex_config.json")
MANUSCRIPT_CACHE_DIR = os.path.expanduser("~/.cache/lex/manuscripts")
# The browser UI lives on apocalypse.press, while its generated data assets are
# served from Poeta's static /lex-web/ tree.
MANUSCRIPT_WEB_BASE = "https://poeta.icu/lex-web/"
# Shape of a manuscript asset path (bundled, cached, or listed in the fetched
# profiles manifest): slash-separated [A-Za-z0-9._-] segments that never start
# with a dot, ending in .json. Checked without a regex (no backtracking).
_MANUSCRIPT_SEGMENT_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


def is_manuscript_asset_path(value):
    if not isinstance(value, str) or not value.endswith(".json") or len(value) > 512:
        return False
    for segment in value.split("/"):
        if not segment or not segment[0].isascii() or not segment[0].isalnum():
            return False
        if not set(segment) <= _MANUSCRIPT_SEGMENT_CHARS:
            return False
    return True

# Local-first path resolution. Clones ship the compact runtime data bundle
# (SQLite DBs and JSON) under runtime-data/, while local developer worktrees
# may also have full upstream data checkouts beside lex.py.
BASE_DIR = os.path.dirname(os.path.realpath(__file__))
RUNTIME_DATA_DIR = os.path.join(BASE_DIR, "runtime-data")
HOME_FALLBACK = os.path.expanduser("~/bible-lexicon-data")

# Determine which data directory to use
if os.path.exists(RUNTIME_DATA_DIR) and os.path.exists(os.path.join(RUNTIME_DATA_DIR, "lexicon.db")):
    DATA_DIR = RUNTIME_DATA_DIR
else:
    DATA_DIR = HOME_FALLBACK

def get_lex_path(relative_path):
    return os.path.join(DATA_DIR, relative_path)

LEXICON_DB_PATH = get_lex_path("lexicon.db")

# Bible Versions Configuration
BIBLE_VERSIONS = {
    "esv": {"name": "English Standard Version", "file": "bible_versions/esv.db"},
    "kjv": {"name": "King James Version (Oxford 1769)", "file": "bible_versions/kjv.db"},
    "kj16": {"name": "King James Version (1611)", "file": "bible_versions/kj16.db"},
    "nasb": {"name": "New American Standard Bible (1995)", "file": "bible_versions/nasb.db"},
    "gen": {"name": "Geneva Bible (1599)", "file": "bible_versions/gen.db"},
    "dra": {"name": "Douay-Rheims (1899 American Edition)", "file": "bible_versions/dra.db"},
    "lxx": {"name": "Septuagint (Rahlfs 1935)", "file": "bible_versions/lxx.db"},
    "brenton": {"name": "Brenton English Septuagint (1851)", "file": "bible_versions/brenton.db"},
    "vulg": {"name": "Clementine Vulgate", "file": "bible_versions/vulg.db", "latin_db": "latin.db", "type": "latin"},
    "vulgate": {"name": "Clementine Vulgate", "file": "bible_versions/vulg.db", "latin_db": "latin.db", "type": "latin", "alias": "vulg"},
}

def get_bible_path(bible_id):
    if bible_id in BIBLE_VERSIONS:
        return get_lex_path(BIBLE_VERSIONS[bible_id]["file"])
    return get_lex_path("bible_versions/esv.db")

def bible_version_available(bible_id):
    return os.path.exists(get_bible_path(bible_id))

def print_missing_bible_version(bible_id):
    info = BIBLE_VERSIONS.get(bible_id, {"name": bible_id})
    console.print(
        f"[error]Bible version [bold cyan]{bible_id}[/] ({info['name']}) is not installed.[/]"
    )
    console.print("[info]Run `lex update`, choose another version with `lex -v`, or reinstall the runtime data.[/]")

ENCYCLOPEDIA_DB_PATH = get_lex_path("encyclopedia.db")
CROSS_REFS_DB_PATH = get_lex_path("cross_refs.db")
STRONGS_DB_PATH = get_lex_path("strongs.db")
STRONGS_REFS_DB_PATH = get_lex_path("strongs_refs.db")
DICTIONARY_DB_PATH = get_lex_path("dictionary.db")
CREEDS_DB_PATH = get_lex_path("creeds.db")
PLACES_DB_PATH = get_lex_path("places.db")
NAVES_DB_PATH = get_lex_path("naves.db")
LXX_DB_PATH = get_lex_path("lxx.db")
HENRY_DB_PATH = get_lex_path("commentaries/matthew_henry.db")
CALVIN_DB_PATH = get_lex_path("commentaries/john_calvin.db")
POOLE_DB_PATH = get_lex_path("commentaries/matthew_poole.db")
GILL_DB_PATH = get_lex_path("commentaries/john_gill.db")
# (commentator, LexAgent attribute, panel border colour) in display order.
# A commentary whose database is missing is skipped without an error.
COMMENTARY_SOURCES = (
    ("Matthew Henry", "henry_db", "blue"),
    ("John Calvin", "calvin_db", "magenta"),
    ("Matthew Poole", "poole_db", "green"),
    ("John Gill", "gill_db", "yellow"),
)
INTERLINEAR_PATH = get_lex_path("esv-data/data/esv/esv-interlinear.json")
INTERLINEAR_STRONGS_PATH = get_lex_path("esv-data/data/interlinear/strongs.json")
WORDTAGS_DB_PATH = get_lex_path("wordtags.db")
STEP_SOURCE_DB_PATH = get_lex_path("step-source.db")
WORD_TOKEN_RE = re.compile(r"[A-Za-zÆæ]+")
WORDTAG_EDITIONS = {"gen", "kj16", "kjv"}


def lookup_wordtags(edition, ref, text, path=None):
    """Return edition words and CrossWire Strong's tags for one verse.

    A tag row is only returned when the edition text still tokenizes to the
    same number of words as the reviewed build-time row.
    """
    path = path or WORDTAGS_DB_PATH
    if not os.path.isfile(path):
        return None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT tags, tiers FROM wordtags WHERE edition=? AND ref=?",
            (edition, ref),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    words = []
    for match in WORD_TOKEN_RE.finditer(text):
        word = match.group(0)
        if text[match.start() - 1:match.start()] == "&" and text[match.end():match.end() + 1] == ";":
            word = "þ" if word.lower() == "thorn" else word
        words.append(word)
    tags = row[0].split(" ") if row[0] else []
    tiers = row[1] or ""
    if len(tags) != len(words) or len(tiers) != len(words):
        return None
    return [(word, [] if tag == "-" else tag.split("+"), tier)
            for word, tag, tier in zip(words, tags, tiers)]


def read_step_source_verse(ref, path=None):
    """Read one pinned STEP Hebrew or TR Greek source verse."""
    path = path or STEP_SOURCE_DB_PATH
    if not os.path.isfile(path):
        return None
    parts = ref.split(":")
    if len(parts) != 4:
        return None
    book = TSK_TO_BOOK.get(parts[1], parts[1])
    key = f"il:src:{book}:{parts[2]}:{parts[3]}"
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT language, corpus, source_ref, tokens_zlib FROM source_verses WHERE key=?", (key,)
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "language": row[0], "corpus": row[1], "source_ref": row[2],
        "tokens": json.loads(zlib.decompress(row[3]).decode("utf-8")),
    }


def project_step_tokens(tagged, source):
    """Attach STEP surface forms to English Strong tags by lexical ID.

    CrossWire supplies the English-side association; STEP supplies the actual
    Greek/Hebrew form. These are displayed as projected lexical matches, never
    as an exact alignment to the selected English edition.
    """
    if not source:
        return [([word], tuple(numbers), tier, []) for word, numbers, tier in tagged]
    queues = {}
    for token in source["tokens"]:
        if token.get("strongs"):
            queues.setdefault(token["strongs"], []).append(token)
    groups = []
    for word, numbers, tier in tagged:
        signature = tuple(numbers)
        if groups and groups[-1][1] == signature and signature:
            groups[-1][0].append(word)
        else:
            groups.append(([word], signature, tier, []))
    projected = []
    for words, numbers, tier, _matched in groups:
        matched = []
        for number in numbers:
            queue = queues.get(number, [])
            if queue:
                matched.append(queue.pop(0))
        projected.append((words, numbers, tier, matched))
    return projected


STEP_GREEK_PATH = get_lex_path("theolog-ai/data/biblical-languages/stepbible-lexicons/tbesg-greek.json")
STEP_HEBREW_PATH = get_lex_path("theolog-ai/data/biblical-languages/stepbible-lexicons/tbesh-hebrew.json")
HISTORICAL_DOCS_DIR = get_lex_path("theolog-ai/data/historical-documents")

def missing_interlinear_files():
    """Return the interlinear data files study mode needs but cannot find."""
    return [path for path in (INTERLINEAR_PATH, INTERLINEAR_STRONGS_PATH) if not os.path.isfile(path)]


def missing_interlinear_message():
    """Explain why study mode has no interlinear row, with a concrete fix."""
    missing = missing_interlinear_files()
    if not missing:
        return "No local interlinear data found for this verse."
    lines = [
        "Interlinear study data is not installed, so study mode cannot show word-by-word Greek/Hebrew.",
        "",
        f"Data folder: {DATA_DIR}",
        "Missing:",
    ]
    lines.extend(f"  {os.path.relpath(path, DATA_DIR)}" for path in missing)
    lines.extend([
        "",
        "Fix: run `lex update` to download it (about 57 MB), or reinstall with",
        "`npm install -g @n8te_/lex-cli` or a full `git clone https://github.com/elcafe7/lex.git`.",
    ])
    return "\n".join(lines)


# The creeds table in lexicon.db has placeholder rows for some documents. This
# map lets the UI fall back to the complete local JSON document when needed.
HISTORICAL_DOC_FILES = {
    "The Apostles' Creed": "apostles-creed.json",
    "The Nicene Creed": "nicene-creed.json",
    "Athanasian Creed": "athanasian-creed.json",
    "Chalcedonian Definition": "chalcedonian-definition.json",
    "Augsburg Confession": "augsburg-confession.json",
    "Baltimore Catechism": "baltimore-catechism.json",
    "Belgic Confession": "belgic-confession.json",
    "Canons of Dort": "canons-of-dort.json",
    "Confession of Dositheus": "confession-of-dositheus.json",
    "Council of Trent": "council-of-trent.json",
    "Heidelberg Catechism": "heidelberg-catechism.json",
    "London Baptist Confession of Faith": "london-baptist-1689.json",
    "The Longer Catechism of the Orthodox Church": "philaret-catechism.json",
    "Thirty-Nine Articles": "39-articles.json",
    "Westminster Confession of Faith": "westminster-confession.json",
    "Westminster Larger Catechism": "westminster-larger-catechism.json",
    "Westminster Shorter Catechism": "westminster-shorter-catechism.json",
}

# TSK cross-reference data uses abbreviated references like "John.3.16", while
# the Bible DB uses "esv:John:3:16". These maps are the bridge between them.
TSK_BOOK_ABBR = {
    "Genesis": "Gen.", "Exodus": "Ex.", "Leviticus": "Lev.", "Numbers": "Num.",
    "Deuteronomy": "Deut.", "Joshua": "Josh.", "Judges": "Judg.", "Ruth": "Ruth",
    "1 Samuel": "1Sam.", "2 Samuel": "2Sam.", "1 Kings": "1Kgs.", "2 Kings": "2Kgs.",
    "1 Chronicles": "1Chr.", "2 Chronicles": "2Chr.", "Ezra": "Ezra", "Nehemiah": "Neh.",
    "Esther": "Est.", "Job": "Job", "Psalms": "Ps.", "Proverbs": "Prov.",
    "Ecclesiastes": "Eccl.", "Song of Solomon": "Song", "Isaiah": "Isa.", "Jeremiah": "Jer.",
    "Lamentations": "Lam.", "Ezekiel": "Ezek.", "Daniel": "Dan.", "Hosea": "Hos.",
    "Joel": "Joel", "Amos": "Amos", "Obadiah": "Obad.", "Jonah": "Jonah",
    "Micah": "Mic.", "Nahum": "Nah.", "Habakkuk": "Hab.", "Zephaniah": "Zeph.",
    "Haggai": "Hag.", "Zechariah": "Zech.", "Malachi": "Mal.", "Matthew": "Matt.",
    "Mark": "Mark", "Luke": "Luke", "John": "John", "Acts": "Acts", "Romans": "Rom.",
    "1 Corinthians": "1Cor.", "2 Corinthians": "2Cor.", "Galatians": "Gal.",
    "Ephesians": "Eph.", "Philippians": "Phil.", "Colossians": "Col.",
    "1 Thessalonians": "1Thess.", "2 Thessalonians": "2Thess.", "1 Timothy": "1Tim.",
    "2 Timothy": "2Tim.", "Titus": "Titus", "Philemon": "Phlm.", "Hebrews": "Heb.",
    "James": "Jas.", "1 Peter": "1Pet.", "2 Peter": "2Pet.", "1 John": "1John.",
    "2 John": "2John.", "3 John": "3John.", "Jude": "Jude", "Revelation": "Rev.",
}
NAVES_BOOK_ABBR = {
    "Genesis": "GEN", "Exodus": "EXO", "Leviticus": "LEV", "Numbers": "NUM",
    "Deuteronomy": "DEU", "Joshua": "JOS", "Judges": "JDG", "Ruth": "RUT",
    "1 Samuel": "1SA", "2 Samuel": "2SA", "1 Kings": "1KI", "2 Kings": "2KI",
    "1 Chronicles": "1CH", "2 Chronicles": "2CH", "Ezra": "EZR", "Nehemiah": "NEH",
    "Esther": "EST", "Job": "JOB", "Psalms": "PSA", "Proverbs": "PRO",
    "Ecclesiastes": "ECC", "Song of Solomon": "So", "Isaiah": "ISA", "Jeremiah": "JER",
    "Lamentations": "LAM", "Ezekiel": "EZK", "Daniel": "DAN", "Hosea": "HOS",
    "Joel": "JOL", "Amos": "AMO", "Obadiah": "OBA", "Jonah": "JON",
    "Micah": "MIC", "Nahum": "NAM", "Habakkuk": "HAB", "Zephaniah": "ZEP",
    "Haggai": "HAG", "Zechariah": "ZEC", "Malachi": "MAL", "Matthew": "MAT",
    "Mark": "MRK", "Luke": "LUK", "John": "JHN", "Acts": "ACT", "Romans": "ROM",
    "1 Corinthians": "1CO", "2 Corinthians": "2CO", "Galatians": "GAL",
    "Ephesians": "EPH", "Philippians": "PHP", "Colossians": "COL",
    "1 Thessalonians": "1TH", "2 Thessalonians": "2TH", "1 Timothy": "1TI",
    "2 Timothy": "2TI", "Titus": "TIT", "Philemon": "PHM", "Hebrews": "HEB",
    "James": "JAS", "1 Peter": "1PE", "2 Peter": "2PE", "1 John": "1JN",
    "2 John": "2JN", "3 John": "3JN", "Jude": "Jude", "Revelation": "REV",
}
LXX_BOOK_CODES = {
    "Genesis": "GEN",
    "Exodus": "EXO",
    "Leviticus": "LEV",
    "Numbers": "NUM",
    "Deuteronomy": "DEU",
    "Joshua": "JOS",
    "Judges": "JDG",
    "Ruth": "RUT",
    "1 Samuel": "1SA",
    "2 Samuel": "2SA",
    "1 Kings": "1KI",
    "2 Kings": "2KI",
    "1 Chronicles": "1CH",
    "2 Chronicles": "2CH",
    "Ezra": "EZR",
    "Nehemiah": "NEH",
    "Esther": "EST",
    "Job": "JOB",
    "Psalms": "PSA",
    "Proverbs": "PRO",
    "Ecclesiastes": "ECC",
    "Song of Solomon": "SNG",
    "Isaiah": "ISA",
    "Jeremiah": "JER",
    "Lamentations": "LAM",
    "Ezekiel": "EZK",
    "Daniel": "DAN",
    "Hosea": "HOS",
    "Joel": "JOL",
    "Amos": "AMO",
    "Obadiah": "OBA",
    "Jonah": "JON",
    "Micah": "MIC",
    "Nahum": "NAM",
    "Habakkuk": "HAB",
    "Zephaniah": "ZEP",
    "Haggai": "HAG",
    "Zechariah": "ZEC",
    "Malachi": "MAL",
    "Joshua A": "JOSA",
    "Joshua B": "JOS",
    "Judges A": "JDGA",
    "Judges B": "JDG",
    "1 Samuel (1 Kingdoms)": "1SA",
    "2 Samuel (2 Kingdoms)": "2SA",
    "1 Kings (3 Kingdoms)": "1KI",
    "2 Kings (4 Kingdoms)": "2KI",
    "Canticle (Song of Solomon)": "SNG",
    "Ecclesiastes (Preacher)": "ECC",
    "Lamentations (Threni)": "LAM",
    "Daniel LXX": "DAN",
    "Daniel TH": "DANTH",
    "Esther (with additions)": "EST",
    "Ezra (Esdras B/II: 1-10)": "2ES",
    "Nehemiah (Esdras B/II: 11-23)": "2ES",
    "Esdras B/II": "2ES",
    "Esdras A/I": "1ES",
    "Baruch": "BAR",
    "Epistle of Jeremiah": "EPJ",
    "Judith": "JDT",
    "Tobit BA": "TOB",
    "Tobit S": "TOBS",
    "Wisdom of Solomon": "WIS",
    "Wisdom of Sirach": "SIR",
    "I Maccabees": "1MA",
    "II Maccabees": "2MA",
    "III Maccabees": "3MA",
    "IV Maccabees": "4MA",
    "Bel LXX": "BEL",
    "Bel TH": "BELTH",
    "Susanna LXX": "SUS",
    "Susanna TH": "SUSTH",
    "Odes": "ODE",
    "Psalms of Solomon": "PSS",
}
LXX_REFERENCE_BOOK_ALIASES_RAW = {
    "1 Samuel (1 Kingdoms)": ["1 Samuel", "1 Kingdoms", "1 Kingdom", "I Kingdoms", "I Kingdom"],
    "2 Samuel (2 Kingdoms)": ["2 Samuel", "2 Kingdoms", "2 Kingdom", "II Kingdoms", "II Kingdom"],
    "1 Kings (3 Kingdoms)": ["1 Kings", "3 Kingdoms", "3 Kingdom", "III Kingdoms", "III Kingdom"],
    "2 Kings (4 Kingdoms)": ["2 Kings", "4 Kingdoms", "4 Kingdom", "IV Kingdoms", "IV Kingdom"],
    "Joshua B": ["Joshua", "Joshua B"],
    "Joshua A": ["Joshua A"],
    "Judges B": ["Judges", "Judges B"],
    "Judges A": ["Judges A"],
    "Canticle (Song of Solomon)": ["Song of Solomon", "Canticle", "Canticles", "Song", "Songs"],
    "Ecclesiastes (Preacher)": ["Ecclesiastes", "Preacher", "Qoheleth"],
    "Lamentations (Threni)": ["Lamentations", "Threni"],
    "Daniel LXX": ["Daniel", "Daniel LXX", "Daniel OG"],
    "Daniel TH": ["Daniel TH", "Daniel Theodotion", "Theodotion Daniel"],
    "Esther (with additions)": ["Esther", "Greek Esther", "Additions to Esther"],
    "Ezra (Esdras B/II: 1-10)": ["Ezra", "Esdras B", "Esdras II", "2 Esdras", "II Esdras"],
    "Nehemiah (Esdras B/II: 11-23)": ["Nehemiah", "Esdras B Nehemiah"],
    "Esdras A/I": ["Esdras A", "Esdras I", "1 Esdras", "I Esdras", "Greek Esdras"],
    "Baruch": ["Baruch"],
    "Epistle of Jeremiah": ["Epistle of Jeremiah", "Letter of Jeremiah", "Jeremiah Letter"],
    "Judith": ["Judith"],
    "Tobit BA": ["Tobit", "Tobit BA"],
    "Tobit S": ["Tobit S", "Tobit Sinaiticus"],
    "Wisdom of Solomon": ["Wisdom of Solomon", "Wisdom", "Wisdom Solomon"],
    "Wisdom of Sirach": ["Wisdom of Sirach", "Sirach", "Ecclesiasticus", "Ben Sira"],
    "I Maccabees": ["I Maccabees", "1 Maccabees", "1 Macc", "1 Mac", "First Maccabees"],
    "II Maccabees": ["II Maccabees", "2 Maccabees", "2 Macc", "2 Mac", "Second Maccabees"],
    "III Maccabees": ["III Maccabees", "3 Maccabees", "3 Macc", "3 Mac", "Third Maccabees"],
    "IV Maccabees": ["IV Maccabees", "4 Maccabees", "4 Macc", "4 Mac", "Fourth Maccabees"],
    "Bel LXX": ["Bel", "Bel LXX", "Bel OG", "Bel and the Dragon", "Bel Dragon"],
    "Bel TH": ["Bel TH", "Bel Theodotion", "Theodotion Bel"],
    "Susanna LXX": ["Susanna", "Susanna LXX", "Susanna OG"],
    "Susanna TH": ["Susanna TH", "Susanna Theodotion", "Theodotion Susanna"],
    "Odes": ["Odes"],
    "Psalms of Solomon": ["Psalms of Solomon", "Psalm of Solomon", "Pss Sol", "Psalms Solomon"],
}
TSK_TO_BOOK = {abbr.rstrip("."): book for book, abbr in TSK_BOOK_ABBR.items()}
BIBLE_BOOKS = list(TSK_BOOK_ABBR.keys())
BIBLE_BOOK_INDEX = {book: idx for idx, book in enumerate(BIBLE_BOOKS)}
MANUSCRIPT_NT_BOOKS = set(BIBLE_BOOKS[BIBLE_BOOK_INDEX["Matthew"]:])
PROTESTANT_OT_BOOKS = set(BIBLE_BOOKS[:39])
PROTESTANT_NT_BOOKS = set(BIBLE_BOOKS[39:])
SOURCE_VARIANT_RANGES = [
    ("Mark", 16, 9, "Mark", 16, 20, "Longer Ending of Mark"),
    ("John", 7, 53, "John", 8, 11, "Pericope Adulterae"),
    ("Acts", 8, 37, "Acts", 8, 37, "Ethiopian Eunuch Confession"),
    ("1 John", 5, 7, "1 John", 5, 8, "Comma Johanneum"),
]

# Pre-compile normalization pattern for performance
NORM_RE = re.compile(r"[^a-z0-9]+")

LXX_REFERENCE_BOOK_ALIASES = {}
for target, aliases in LXX_REFERENCE_BOOK_ALIASES_RAW.items():
    for alias in [target, *aliases]:
        LXX_REFERENCE_BOOK_ALIASES[NORM_RE.sub("-", alias.lower()).strip("-")] = target
        LXX_REFERENCE_BOOK_ALIASES[NORM_RE.sub("", alias.lower())] = target

BOOK_SCOPE_ALIASES = {}
for book in BIBLE_BOOKS:
    low = book.lower()
    book_key = NORM_RE.sub("-", low).strip("-")
    compact_key = NORM_RE.sub("", low)
    BOOK_SCOPE_ALIASES[book_key] = book
    BOOK_SCOPE_ALIASES[compact_key] = book
    abbr = TSK_BOOK_ABBR.get(book, "").rstrip(".").lower()
    if abbr:
        BOOK_SCOPE_ALIASES[NORM_RE.sub("-", abbr).strip("-")] = book
        BOOK_SCOPE_ALIASES[NORM_RE.sub("", abbr)] = book

BOOK_SCOPE_ALIASES.update({
    "ge": "Genesis",
    "gn": "Genesis",
    "gen": "Genesis",
    "ex": "Exodus",
    "exo": "Exodus",
    "exod": "Exodus",
    "le": "Leviticus",
    "lev": "Leviticus",
    "nu": "Numbers",
    "num": "Numbers",
    "de": "Deuteronomy",
    "dt": "Deuteronomy",
    "deut": "Deuteronomy",
    "jos": "Joshua",
    "josh": "Joshua",
    "jdg": "Judges",
    "judg": "Judges",
    "ru": "Ruth",
    "1sa": "1 Samuel",
    "1sam": "1 Samuel",
    "2sa": "2 Samuel",
    "2sam": "2 Samuel",
    "1ki": "1 Kings",
    "1kgs": "1 Kings",
    "2ki": "2 Kings",
    "2kgs": "2 Kings",
    "1ch": "1 Chronicles",
    "1chr": "1 Chronicles",
    "1chron": "1 Chronicles",
    "2ch": "2 Chronicles",
    "2chr": "2 Chronicles",
    "2chron": "2 Chronicles",
    "ezr": "Ezra",
    "neh": "Nehemiah",
    "est": "Esther",
    "psalm": "Psalms",
    "ps": "Psalms",
    "psa": "Psalms",
    "psm": "Psalms",
    "pss": "Psalms",
    "pr": "Proverbs",
    "pro": "Proverbs",
    "prov": "Proverbs",
    "ec": "Ecclesiastes",
    "ecc": "Ecclesiastes",
    "eccl": "Ecclesiastes",
    "song": "Song of Solomon",
    "sos": "Song of Solomon",
    "canticles": "Song of Solomon",
    "is": "Isaiah",
    "isa": "Isaiah",
    "jr": "Jeremiah",
    "jer": "Jeremiah",
    "lam": "Lamentations",
    "eze": "Ezekiel",
    "ezek": "Ezekiel",
    "ezk": "Ezekiel",
    "da": "Daniel",
    "dn": "Daniel",
    "dan": "Daniel",
    "hos": "Hosea",
    "jl": "Joel",
    "am": "Amos",
    "ob": "Obadiah",
    "obad": "Obadiah",
    "jon": "Jonah",
    "mi": "Micah",
    "mic": "Micah",
    "na": "Nahum",
    "nah": "Nahum",
    "hab": "Habakkuk",
    "zep": "Zephaniah",
    "zeph": "Zephaniah",
    "hag": "Haggai",
    "zec": "Zechariah",
    "zech": "Zechariah",
    "mal": "Malachi",
    "mt": "Matthew",
    "mat": "Matthew",
    "matt": "Matthew",
    "mk": "Mark",
    "mrk": "Mark",
    "lk": "Luke",
    "lu": "Luke",
    "jn": "John",
    "jhn": "John",
    "joh": "John",
    "ac": "Acts",
    "ro": "Romans",
    "rom": "Romans",
    "1co": "1 Corinthians",
    "1cor": "1 Corinthians",
    "2co": "2 Corinthians",
    "2cor": "2 Corinthians",
    "gal": "Galatians",
    "eph": "Ephesians",
    "php": "Philippians",
    "phil": "Philippians",
    "col": "Colossians",
    "1th": "1 Thessalonians",
    "1thess": "1 Thessalonians",
    "2th": "2 Thessalonians",
    "2thess": "2 Thessalonians",
    "1ti": "1 Timothy",
    "1tim": "1 Timothy",
    "2ti": "2 Timothy",
    "2tim": "2 Timothy",
    "tit": "Titus",
    "phm": "Philemon",
    "phlm": "Philemon",
    "heb": "Hebrews",
    "jas": "James",
    "jam": "James",
    "1pe": "1 Peter",
    "1pet": "1 Peter",
    "2pe": "2 Peter",
    "2pet": "2 Peter",
    "1jn": "1 John",
    "1jhn": "1 John",
    "2jn": "2 John",
    "2jhn": "2 John",
    "3jn": "3 John",
    "3jhn": "3 John",
    "rev": "Revelation",
    "rv": "Revelation",
    "re": "Revelation",
    "revelations": "Revelation",
    "apocalypse": "Revelation",
    "revelationofjohn": "Revelation",
    "revelation-of-john": "Revelation",
    "esth": "Esther",
    "isaias": "Isaiah",
    "jeremias": "Jeremiah",
    "ezechiel": "Ezekiel",
    "osee": "Hosea",
    "abdias": "Obadiah",
    "jonas": "Jonah",
    "micheas": "Micah",
    "habacuc": "Habakkuk",
    "sophonias": "Zephaniah",
    "aggeus": "Haggai",
    "zacharias": "Zechariah",
    "malachias": "Malachi",
    "1paralipomenon": "1 Chronicles",
    "2paralipomenon": "2 Chronicles",
    "3kings": "1 Kings",
    "4kings": "2 Kings",
    "3kgs": "1 Kings",
    "4kgs": "2 Kings",
})

# Deuterocanonical / apocryphal books, keyed by a canonical English name.
# Scopes (`lex search ... -tobit`) and references resolve these names to
# whatever identifier the active edition stores (KJV 1611 "Tobit", Geneva
# "Tob", Vulgate "I Maccabees", LXX "Tobit BA", ...). See
# build_scope_book_index(). Names a user may type go in the tuple; the first
# entry is the canonical name and scope label.
DEUTEROCANON_SCOPE_BOOKS = (
    ("Tobit", "Tobias", "Tob", "Tobit BA"),
    ("Judith", "Jdt", "Judeth"),
    ("Wisdom of Solomon", "Wisdom", "Wis", "Wisd", "Book of Wisdom", "Wisdom Solomon"),
    ("Sirach", "Ecclesiasticus", "Sir", "Ecclus", "Wisdom of Sirach", "Ben Sira"),
    ("Baruch", "Bar"),
    ("Letter of Jeremiah", "Epistle of Jeremiah", "Epistle of Jeremy", "EpJer", "Letter Jeremiah"),
    ("1 Maccabees", "I Maccabees", "1 Machabees", "I Machabees", "1 Macc", "1 Mac", "1Ma", "First Maccabees"),
    ("2 Maccabees", "II Maccabees", "2 Machabees", "II Machabees", "2 Macc", "2 Mac", "2Ma", "Second Maccabees"),
    ("3 Maccabees", "III Maccabees", "3 Macc", "3 Mac", "3Ma", "Third Maccabees"),
    ("4 Maccabees", "IV Maccabees", "4 Macc", "4 Mac", "4Ma", "Fourth Maccabees"),
    ("1 Esdras", "I Esdras", "Esdras A", "Esdras A/I", "3 Esdras", "1 Esd", "Greek Esdras"),
    ("2 Esdras", "II Esdras", "4 Esdras", "4 Ezra", "2 Esd"),
    ("Prayer of Manasseh", "Prayer of Manasses", "Manasseh Prayer", "PrMan"),
    ("Prayer of Azariah", "Song of the Three", "Song of the Three Children",
     "Song of the Three Young Men", "Song of Three", "PrAzar"),
    ("Susanna", "Susanna LXX", "Sus"),
    ("Bel and the Dragon", "Bel", "Bel LXX", "Bel Dragon"),
    ("Psalm 151", "Additional Psalm", "Ps151"),
    ("Laodiceans", "Epistle to the Laodiceans", "Laod"),
    ("Odes",),
    ("Psalms of Solomon", "Psalm of Solomon", "Pss Sol", "PsSol"),
)
DEUTEROCANON_BOOKS = [names[0] for names in DEUTEROCANON_SCOPE_BOOKS]
for _names in DEUTEROCANON_SCOPE_BOOKS:
    for _alias in _names:
        _low = _alias.lower()
        for _key in (NORM_RE.sub("-", _low).strip("-"), NORM_RE.sub("", _low)):
            # Never shadow a 66-book alias (e.g. "song", "est").
            if BOOK_SCOPE_ALIASES.get(_key, _names[0]) == _names[0]:
                BOOK_SCOPE_ALIASES[_key] = _names[0]

# Alternate labels that map onto whatever name the active edition stored.
# Used so Douay, LXX, and KJV 1611 deuterocanon names resolve to the DB row.
BOOK_NAME_ALIAS_GROUPS = (
    ("Tobit", "Tobias", "Tobit BA"),
    ("Judith",),
    ("Wisdom", "Wisdom of Solomon"),
    ("Sirach", "Ecclesiasticus", "Wisdom of Sirach", "Ben Sira"),
    ("Baruch",),
    ("1 Maccabees", "1 Machabees", "I Maccabees", "I Machabees", "1 Macc", "1 Mac"),
    ("2 Maccabees", "2 Machabees", "II Maccabees", "II Machabees", "2 Macc", "2 Mac"),
)

BOOK_SCOPE_GROUPS = {
    "ot": BIBLE_BOOKS[:39],
    "old-testament": BIBLE_BOOKS[:39],
    "nt": BIBLE_BOOKS[39:],
    "new-testament": BIBLE_BOOKS[39:],
    "law": BIBLE_BOOKS[:5],
    "pentateuch": BIBLE_BOOKS[:5],
    "torah": BIBLE_BOOKS[:5],
    "history": BIBLE_BOOKS[5:17],
    "wisdom": BIBLE_BOOKS[17:22],
    "poetry": BIBLE_BOOKS[17:22],
    "major": BIBLE_BOOKS[22:27],
    "major-prophets": BIBLE_BOOKS[22:27],
    "minor": BIBLE_BOOKS[27:39],
    "minor-prophets": BIBLE_BOOKS[27:39],
    "prophets": BIBLE_BOOKS[22:39],
    "gospels": BIBLE_BOOKS[39:43],
    "gospel": BIBLE_BOOKS[39:43],
    "epistles": BIBLE_BOOKS[44:66],
    "letters": BIBLE_BOOKS[44:66],
    "pauline": BIBLE_BOOKS[44:57],
    "general-epistles": BIBLE_BOOKS[57:66],
    "apocrypha": DEUTEROCANON_BOOKS,
    "deuterocanon": DEUTEROCANON_BOOKS,
    "deuterocanonical": DEUTEROCANON_BOOKS,
}

# A single-dash word token in a search query that is not a known scope.
UNKNOWN_SCOPE_TOKEN_RE = re.compile(r"^-(?!-)[A-Za-z][A-Za-z0-9-]*$")

_ROMAN_BOOK_PREFIX = re.compile(r"^(iv|iii|ii|i)\s+(?=\S)", re.IGNORECASE)
_ROMAN_VALUES = {"i": "1", "ii": "2", "iii": "3", "iv": "4"}


def glob_escape(text):
    """Escape SQLite GLOB metacharacters (`*`, `?`, `[`) in a literal."""
    return re.sub(r"([*?\[])", r"[\1]", str(text))


def book_compact_key(name):
    """`1 Samuel` -> `1samuel`; also folds a Roman prefix (`I Samuel`)."""
    text = str(name or "").strip()
    match = _ROMAN_BOOK_PREFIX.match(text)
    if match:
        text = _ROMAN_VALUES[match.group(1).lower()] + text[match.end():]
    return NORM_RE.sub("", text.lower())


def build_scope_book_index(stored_books):
    """Map scope book names to the identifiers an edition actually stores.

    ``stored_books`` are the book parts of the edition's references (``esv``
    stores ``Psalm``, Geneva ``Ps``, the Vulgate ``I Samuel``, the LXX
    ``1 Samuel (1 Kingdoms)``). Returns ``{"books": {name: [stored, ...]},
    "stored": {compact key: stored}}`` where ``name`` is a 66-book name from
    BIBLE_BOOKS or a DEUTEROCANON_BOOKS name present in this edition.

    Resolution order for each book: the edition's own identifier for the
    canonical name, then any known alias, then the LXX naming table. Exact
    stored names win, so `2 Esdras` is 4 Ezra where an edition stores it and
    Esdras B (Ezra) only in the LXX.
    """
    stored_books = list(dict.fromkeys(b for b in stored_books if b))
    stored = {}
    for book in stored_books:
        stored.setdefault(book_compact_key(book), book)
        stored.setdefault(NORM_RE.sub("", book.lower()), book)

    def lookup(names):
        for name in names:
            hit = stored.get(book_compact_key(name))
            if hit:
                return hit
        for name in names:
            low = str(name).lower()
            target = (LXX_REFERENCE_BOOK_ALIASES.get(NORM_RE.sub("", low))
                      or LXX_REFERENCE_BOOK_ALIASES.get(NORM_RE.sub("-", low).strip("-")))
            if target and target in stored_books:
                return target
        return None

    books = {}
    for book in BIBLE_BOOKS:
        aliases = [alias for alias, target in BOOK_SCOPE_ALIASES.items() if target == book]
        hit = lookup([book]) or lookup(aliases)
        if hit:
            books[book] = [hit]
    for names in DEUTEROCANON_SCOPE_BOOKS:
        hit = lookup(names)
        if hit:
            books[names[0]] = [hit]
    return {"books": books, "stored": stored}

# Original-language creed text is only stored for short documents where
# side-by-side display is useful. Longer confessions stay English-only for now.
#
# The aligned lines live in runtime-data/creeds-aligned.json so Lex Web can
# reuse the same data (issue #12). Each section is a list of {n, orig, eng}
# pairs: a clause or sentence each, split at the same point in both languages,
# with n continuous through the document. Joined with single spaces, the
# English lines are exactly the English section text from the creeds database
# and the original lines are the full original text, so the split adds line
# breaks and changes no words. Where word order does not allow a clean split,
# the clause stays one line in both columns.
CREED_ALIGNED_FILE = "creeds-aligned.json"
CREED_ALIGNED_MAX_BYTES = 1024 * 1024


def load_creed_originals(paths=None):
    """Load aligned creed lines as {topic: {"language", "sections": {title: [(orig, eng)]}}}.

    Looks in the active data folder first, so a copy fetched by `lex update`
    wins, then in the bundled runtime-data/. A missing or malformed file
    (including one nested deeply enough to exhaust the parser) yields {} so
    creeds fall back to English-only.
    """
    if paths is None:
        paths = [get_lex_path(CREED_ALIGNED_FILE)]
        bundled = os.path.join(RUNTIME_DATA_DIR, CREED_ALIGNED_FILE)
        if os.path.abspath(bundled) != os.path.abspath(paths[0]):
            paths.append(bundled)
    for path in paths:
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > CREED_ALIGNED_MAX_BYTES:
                continue
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            documents = {}
            for topic, doc in raw["documents"].items():
                sections = {}
                expected = 0
                for title, rows in doc["sections"].items():
                    pairs = []
                    for row in rows:
                        expected += 1
                        if row["n"] != expected or not isinstance(row["orig"], str) or not isinstance(row["eng"], str):
                            raise ValueError(f"bad aligned line in {topic}: {title}")
                        pairs.append((row["orig"], row["eng"]))
                    sections[str(title)] = pairs
                documents[str(topic)] = {"language": str(doc["language"]), "sections": sections}
            return documents
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, MemoryError):
            continue
    return {}


CREED_ORIGINALS = load_creed_originals()

CREED_ORIGINAL_MISSING = "[original not yet loaded]"


def creed_cell_text(text):
    """NFC-normalise creed text so combining marks (polytonic Greek accents,
    breathings) are precomposed and Rich measures each cell correctly."""
    return unicodedata.normalize("NFC", text or "")
# Below this terminal width the aligned creed view stacks each original line
# directly above its English line instead of using side-by-side columns.
CREED_ALIGNED_MIN_WIDTH = 80

# Topic-level notes for creed texts. These are intentionally separated from the
# creed body so we can explain textual/traditional variants without altering the
# source document text.
CREED_NOTES = {
    "The Nicene Creed": (
        "**Filioque note:** This local English text includes the Filioque clause "
        "('and the Son') in the line on the Holy Spirit: 'He proceeds from the "
        "Father and the Son.' The Greek text shown here preserves the older "
        "conciliar wording, 'from the Father,' without the later Latin addition.\n\n"
        "**Generally accept/use the Filioque:** Roman Catholic/Latin Western "
        "tradition and many Western Protestant traditions, including much "
        "Anglican, Lutheran, Reformed, Methodist, and Baptist usage.\n\n"
        "**Generally deny or omit the Filioque:** Eastern Orthodox churches, "
        "Oriental Orthodox churches, and the Church of the East. Some Eastern "
        "Catholic churches may omit it liturgically while remaining in communion "
        "with Rome."
    )
}

# Rich styles used across panels/tables. Keep style names stable; rendering
# methods reference these string keys directly.
def load_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}

def save_config(config):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=2, sort_keys=True)
            fh.write("\n")
    except OSError:
        pass

def save_theme_preference(theme_mode):
    config = load_config()
    config["theme"] = theme_mode
    save_config(config)

def clear_theme_preference():
    config = load_config()
    config.pop("theme", None)
    save_config(config)

def save_bible_preference(bible_id):
    config = load_config()
    config["bible"] = bible_id
    save_config(config)

def load_bible_preference():
    return load_config().get("bible", "esv")

def normalize_theme_value(value):
    value = (value or "").strip().lower()
    if not value:
        return None
    if value in {"light", "bright", "day"}:
        return "light"
    if value in {"dark", "black", "night"}:
        return "dark"
    if re.search(r"(^|[^a-z])(light|bright|day)([^a-z]|$)", value):
        return "light"
    if re.search(r"(^|[^a-z])(dark|black|night)([^a-z]|$)", value):
        return "dark"
    return None

def rgb_luminance(red, green, blue):
    def linearize(channel):
        return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4
    r, g, b = linearize(red), linearize(green), linearize(blue)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b

def theme_from_rgb(red, green, blue):
    return "light" if rgb_luminance(red, green, blue) >= 0.45 else "dark"

def rgb_from_archived_color(data):
    if not isinstance(data, (bytes, bytearray)):
        return None
    matches = re.findall(rb"([01](?:\.\d+)?) ([01](?:\.\d+)?) ([01](?:\.\d+)?) ([01](?:\.\d+)?)", data)
    if not matches:
        return None
    red, green, blue, _alpha = (float(part) for part in matches[-1])
    return red, green, blue

def theme_from_colorfgbg():
    colorfgbg = os.environ.get("COLORFGBG", "")
    if colorfgbg:
        try:
            background = int(colorfgbg.split(";")[-1])
            return "light" if background in range(7, 16) else "dark"
        except ValueError:
            pass
    return None

def theme_from_env_hints():
    for key in (
        "LEX_THEME",
        "TERMINAL_THEME",
        "COLOR_SCHEME",
        "THEME",
        "VSCODE_COLOR_THEME",
        "ITERM_PROFILE",
        "WT_PROFILE",
        "TERM_PROGRAM",
    ):
        theme = normalize_theme_value(os.environ.get(key))
        if theme:
            return theme
    return None

def theme_from_apple_terminal_profile():
    if sys.platform != "darwin" or os.environ.get("TERM_PROGRAM") != "Apple_Terminal":
        return None
    try:
        exported = subprocess.run(
            ["defaults", "export", "com.apple.Terminal", "-"],
            capture_output=True,
            timeout=0.75,
            check=False,
        )
        if exported.returncode != 0 or not exported.stdout:
            return None
        prefs = plistlib.loads(exported.stdout)
    except (OSError, plistlib.InvalidFileException, subprocess.SubprocessError):
        return None

    profile_name = (
        os.environ.get("TERM_PROFILE")
        or prefs.get("Startup Window Settings")
        or prefs.get("Default Window Settings")
    )
    profile = (prefs.get("Window Settings") or {}).get(profile_name or "")
    if not isinstance(profile, dict):
        return normalize_theme_value(profile_name)

    rgb = rgb_from_archived_color(profile.get("BackgroundColor"))
    if rgb:
        return theme_from_rgb(*rgb)

    return normalize_theme_value(profile_name) or "light"

def theme_from_iterm_profile():
    if sys.platform != "darwin" or os.environ.get("TERM_PROGRAM") != "iTerm.app":
        return None
    try:
        exported = subprocess.run(
            ["defaults", "export", "com.googlecode.iterm2", "-"],
            capture_output=True,
            timeout=0.75,
            check=False,
        )
        if exported.returncode != 0 or not exported.stdout:
            return None
        prefs = plistlib.loads(exported.stdout)
    except (OSError, plistlib.InvalidFileException, subprocess.SubprocessError):
        return None

    profiles = prefs.get("New Bookmarks") or []
    profile_hint = os.environ.get("ITERM_PROFILE")
    default_guid = prefs.get("Default Bookmark Guid")
    for profile in profiles:
        if not isinstance(profile, dict):
            continue
        name = profile.get("Name")
        guid = profile.get("Guid")
        if profile_hint and name != profile_hint:
            continue
        if not profile_hint and default_guid and guid != default_guid:
            continue
        red = profile.get("Background Color", {}).get("Red Component")
        green = profile.get("Background Color", {}).get("Green Component")
        blue = profile.get("Background Color", {}).get("Blue Component")
        if None not in (red, green, blue):
            return theme_from_rgb(float(red), float(green), float(blue))
        return normalize_theme_value(name)
    return normalize_theme_value(profile_hint)

def theme_from_linux_desktop():
    if not sys.platform.startswith("linux"):
        return None

    commands = (
        ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
        ["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"],
        ["kreadconfig6", "--group", "General", "--key", "ColorScheme"],
        ["kreadconfig5", "--group", "General", "--key", "ColorScheme"],
    )
    for command in commands:
        executable = shutil.which(command[0])
        if not executable:
            continue
        try:
            proc = subprocess.run(
                [executable, *command[1:]],
                capture_output=True,
                text=True,
                timeout=0.5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            theme = normalize_theme_value(proc.stdout.strip().strip("'\""))
            if theme:
                return theme

    return None

def theme_from_macos_appearance():
    if sys.platform != "darwin":
        return None
    try:
        proc = subprocess.run(
            ["defaults", "read", "-g", "AppleInterfaceStyle"],
            capture_output=True,
            text=True,
            timeout=0.5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip().lower() == "dark":
            return "dark"
        return "light"
    except (OSError, subprocess.SubprocessError):
        return None

def detect_terminal_theme():
    for detector in (
        theme_from_env_hints,
        theme_from_colorfgbg,
        theme_from_apple_terminal_profile,
        theme_from_iterm_profile,
        theme_from_linux_desktop,
        theme_from_macos_appearance,
    ):
        theme = detector()
        if theme in {"light", "dark"}:
            return theme

    return "dark"

def resolve_theme_mode(raw_argv):
    if "-light" in raw_argv:
        return "light"
    if "-dark" in raw_argv:
        return "dark"
    if "-auto" in raw_argv:
        return detect_terminal_theme()

    env_theme = os.environ.get("LEX_THEME", "").strip().lower()
    if env_theme in {"light", "dark"}:
        return env_theme

    saved_theme = load_config().get("theme")
    if saved_theme in {"light", "dark"}:
        return saved_theme

    return detect_terminal_theme()

def has_theme_override(raw_argv):
    if "-auto" in raw_argv:
        return False
    if "-light" in raw_argv or "-dark" in raw_argv:
        return True

    env_theme = os.environ.get("LEX_THEME", "").strip().lower()
    if env_theme in {"light", "dark"}:
        return True

    return load_config().get("theme") in {"light", "dark"}

def resolve_no_color(raw_argv):
    # LEX_NO_COLOR is Lex's own switch; NO_COLOR is the cross-tool convention
    # (https://no-color.org): any non-empty value disables colour.
    if os.environ.get("LEX_NO_COLOR") or os.environ.get("NO_COLOR"):
        return True
    return False

def build_theme(theme_mode):
    if theme_mode == "light":
        text_style = "rgb(31,31,31)"
        strong_text_style = "bold rgb(31,31,31)"
        muted_text_style = "rgb(100,100,100)"
        accent_style = "rgb(180,30,40)" # Crimson / Red
        accent_strong_style = "bold rgb(180,30,40)"
        success_style = "rgb(30,100,50)" # Deep Green
        warning_style = "rgb(160,100,0)" # Ochre
        border_style = "rgb(200,190,170)" # Warm divider
        verse_ref_style = accent_strong_style
        verse_ref_muted_style = "rgb(130,120,110)"
        highlight_style = "rgb(31,31,31) on rgb(240,220,150) underline"
        marker_style = "bold rgb(31,31,31) on rgb(240,220,150)"
        source_style = "rgb(47,92,160)" # Biblical blue
        translit_style = "italic rgb(100,90,80)"
    else:
        text_style = "grey93"
        strong_text_style = "bold white"
        muted_text_style = "grey50"
        accent_style = "dark_orange"
        accent_strong_style = "bold dark_orange"
        success_style = "bold spring_green3"
        warning_style = "bold sandy_brown"
        border_style = "grey27"
        verse_ref_style = "bold orange3"
        verse_ref_muted_style = "grey42"
        highlight_style = "bold grey93 on grey19"
        marker_style = "bold grey93 on grey19"
        source_style = "bold sky_blue3"
        translit_style = "italic grey62"

    return Theme({
        "text": text_style,
        "text.strong": strong_text_style,
        "text.muted": muted_text_style,
        "info": accent_style,
        "warning": warning_style,
        "success": success_style,
        "ui.action": accent_style,
        "ui.action.key": accent_strong_style,
        "ui.border": border_style,
        "ui.meta": muted_text_style,
        "search.hit": highlight_style,
        "verse.marker": marker_style,
        "verse.ref": verse_ref_style,
        "verse.ref.muted": verse_ref_muted_style,
        "verse.text": text_style,
        "verse.text.focus": strong_text_style,
        "verse.text.muted": muted_text_style,
        "verse.border": border_style,
        "source.text": source_style,
        "source.translit": translit_style,
        "source.border": border_style,
        "lexicon.num": accent_strong_style,
        "lexicon.word": success_style,
        "place.name": warning_style,
        "dict.topic": "rgb(110,60,160)" if theme_mode == "light" else "bold orchid",
        "interlinear.strongs": accent_style,
        "interlinear.translit": translit_style,
    })

ACTIVE_THEME_MODE = resolve_theme_mode(sys.argv[1:])
custom_theme = build_theme(ACTIVE_THEME_MODE)
console_base_style = "rgb(31,31,31) on rgb(249,247,242)" if ACTIVE_THEME_MODE == "light" else "grey93 on grey11"

def detect_console_width():
    for candidate in (os.environ.get("COLUMNS"),):
        try:
            width = int(candidate)
            if width >= 40:
                return width
        except (TypeError, ValueError):
            pass
    try:
        width = os.get_terminal_size(sys.stdout.fileno()).columns
        if width >= 40:
            return width
    except OSError:
        pass
    width = shutil.get_terminal_size((100, 24)).columns
    return max(40, width)


def detect_console_height():
    """Terminal height for the Rich console (LINES, then the tty, else 24).

    Rich only honours an explicit width when the height is explicit too: with
    TERM=dumb and no height it falls back to 80x25 and ignores COLUMNS.
    """
    lines = os.environ.get("LINES", "")
    if lines.isdigit() and int(lines) > 0:
        return int(lines)
    try:
        height = os.get_terminal_size(sys.stdout.fileno()).lines
        if height > 0:
            return height
    except (OSError, ValueError):
        pass
    return max(1, shutil.get_terminal_size((100, 24)).lines)

class BackgroundFillWriter:
    def __init__(self, stream, fill_sequence):
        self.stream = stream
        self.fill_sequence = fill_sequence

    def write(self, data):
        if self.fill_sequence:
            data = data.replace("\n", f"{self.fill_sequence}\n")
        return self.stream.write(data)

    def flush(self):
        return self.stream.flush()

    def isatty(self):
        return self.stream.isatty()

    def __getattr__(self, name):
        return getattr(self.stream, name)

def line_fill_sequence():
    if resolve_no_color(sys.argv[1:]) or not sys.stdout.isatty():
        return ""
    return "\033[48;5;231m\033[K" if ACTIVE_THEME_MODE == "light" else "\033[40m\033[K"

# Set by --json and --plain: never prompt, even on a TTY.
FORCE_NON_INTERACTIVE = False

def stdin_is_interactive():
    """True only when a person can answer prompts (stdin is an open TTY)."""
    if FORCE_NON_INTERACTIVE:
        return False
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def ask(label, default="q", **kwargs):
    """Prompt.ask for follow-up prompts that never crashes.

    With piped, redirected, or closed stdin there is nobody to answer, so the
    default (quit/back) is used without prompting. EOF (Ctrl-D) or Ctrl-C at a
    prompt ends Lex cleanly with exit 0 instead of a traceback.
    """
    if not stdin_is_interactive():
        return default
    try:
        return Prompt.ask(label, default=default, **kwargs)
    except (EOFError, KeyboardInterrupt):
        console.print()
        raise SystemExit(0)


console = Console(
    color_system="256",
    theme=custom_theme,
    style=console_base_style,
    no_color=resolve_no_color(sys.argv[1:]),
    width=detect_console_width(),
    height=detect_console_height(),
    file=BackgroundFillWriter(sys.stdout, line_fill_sequence()),
    emoji=True,
)

def fill_terminal_row(text, style="text"):
    rendered = Text(text, style=style)
    remaining = max(0, console.width - rendered.cell_len)
    if remaining:
        rendered.append(" " * remaining, style=style)
    return rendered

def study_note_excerpt(value, limit=520):
    text = re.sub(r"\s+", " ", str(value or "").replace("__", "")).strip()
    if len(text) <= limit:
        return text
    cut = text.rfind(" ", 0, limit)
    if cut < int(limit * 0.65):
        cut = limit
    return text[:cut].rstrip(" ,.;:") + "..."

def study_analysis_text(parsed):
    analysis = Text()
    source = f"{parsed['surface']} ({parsed['translit']})" if parsed["surface"] else "-"
    lemma = f"{parsed['lemma']} ({parsed['lemma_translit']})" if parsed["lemma"] else "-"
    code = parsed["strongs"] or parsed["morph"] or "-"
    gloss = parsed["gloss"] or parsed["english"] or "-"
    analysis.append("Src ", style="dim")
    analysis.append(source, style="source.text")
    analysis.append("\nLemma ", style="dim")
    analysis.append(lemma, style="lexicon.word")
    analysis.append("\nCode ", style="dim")
    analysis.append(code, style="interlinear.strongs")
    analysis.append(" · Gloss ", style="dim")
    analysis.append(gloss, style="text")
    return analysis

def study_lexicon_text(lemma, details):
    note = Text()
    note.append(lemma or "-", style="lexicon.word")
    if details:
        note.append("\n")
        note.append(details, style="text")
    return note

# ---------------------------------------------------------------------------
# Database and application coordinator
# ---------------------------------------------------------------------------
class LexDB:
    def __init__(self, db_path):
        self.db_path = db_path

    def query(self, sql, params=()):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            return cursor.fetchall()

    def word_frequencies(self):
        """Return surface-word frequencies from the active Bible text."""
        counts = Counter()
        with sqlite3.connect(self.db_path) as conn:
            for (text,) in conn.execute("SELECT text FROM bible"):
                counts.update(re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text.lower()))
        return counts

class LexAgent:
    # LexAgent owns all local data access and terminal rendering. The CLI parser
    # at the bottom should stay thin and dispatch into these feature methods.
    def __init__(self, bible_id=None):
        if bible_id is None:
            bible_id = load_bible_preference()

        self.bible_id = resolve_bible_id(bible_id) or bible_id
        self.db = LexDB(LEXICON_DB_PATH)
        bible_path = get_bible_path(bible_id)
        if not os.path.exists(bible_path):
            raise FileNotFoundError(f"Bible database is not installed: {bible_path}")
        self.bible_db = LexDB(bible_path)

        # Load Latin database for Vulgate semantic tagging
        self.latin_db = None
        if bible_id == "vulg" or (hasattr(self, 'bible_prefix') and self.bible_prefix == "vulg"):
            latin_path = get_lex_path("latin.db")
            if os.path.exists(latin_path):
                self.latin_db = LexDB(latin_path)

        # Determine reference prefix from bible metadata
        self.bible_prefix = "esv"
        prefix_res = self.bible_db.query("SELECT value FROM metadata WHERE key='reference_prefix'")
        if prefix_res:
            self.bible_prefix = prefix_res[0][0]

        # Build dynamic book mapping from the active database references
        self.canon_map = {}
        self.reverse_canon_map = {}
        # 1. First, index everything actually IN the database
        books_res = self.bible_db.query("SELECT DISTINCT reference FROM bible")
        for (ref,) in books_res:
            ref_body = ref.split(":", 1)[1] if ":" in ref else ref
            ref_parts = ref_body.rsplit(":", 2)
            if len(ref_parts) == 3:
                db_book = ref_parts[0]
                # Map the compact version of the DB string to itself
                self.canon_map[re.sub(r"[^a-z0-9]+", "", db_book.lower())] = db_book
                # Default reverse map to itself
                self.reverse_canon_map[db_book] = db_book

        # 2. Map all standard aliases and full names to the DB's preferred string
        # For each canonical book, find if any of its aliases are in the DB.
        # If so, map all other aliases to that same DB identifier.
        for book in BIBLE_BOOKS:
            # Gather all keys that refer to this book
            aliases = [a for a, f in BOOK_SCOPE_ALIASES.items() if f == book]
            aliases.append(re.sub(r"[^a-z0-9]+", "", book.lower()))

            # Find if any of these are in the DB
            db_target = None
            for a in aliases:
                if a in self.canon_map:
                    db_target = self.canon_map[a]
                    break

            if db_target:
                for a in aliases:
                    self.canon_map[a] = db_target
                # Also map reverse for study mode
                canon_target = "Psalm" if book == "Psalms" else book
                self.reverse_canon_map[db_target] = canon_target

        for group in BOOK_NAME_ALIAS_GROUPS:
            db_target = None
            for name in group:
                key = re.sub(r"[^a-z0-9]+", "", name.lower())
                if key in self.canon_map:
                    db_target = self.canon_map[key]
                    break
            if not db_target:
                continue
            for name in group:
                key = re.sub(r"[^a-z0-9]+", "", name.lower())
                slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
                self.canon_map[key] = db_target
                self.canon_map[slug] = db_target

        # Edition-aware scope index (issue #32): every scope book name and
        # alias resolves to the identifier this edition stores. It also fills
        # canon_map gaps (Vulgate `I Samuel`, Geneva `Tob`) without changing
        # any mapping that already resolved.
        self.scope_book_index = build_scope_book_index(self.reverse_canon_map.keys())
        for name, hits in self.scope_book_index["books"].items():
            keys = {book_compact_key(name), NORM_RE.sub("-", name.lower()).strip("-")}
            keys.update(alias for alias, target in BOOK_SCOPE_ALIASES.items() if target == name)
            for key in keys:
                self.canon_map.setdefault(key, hits[0])

        self.encyclopedia_db = LexDB(ENCYCLOPEDIA_DB_PATH) if os.path.exists(ENCYCLOPEDIA_DB_PATH) else None
        self.cross_refs_db = LexDB(CROSS_REFS_DB_PATH if os.path.exists(CROSS_REFS_DB_PATH) else LEXICON_DB_PATH)
        self.strongs_db = LexDB(STRONGS_DB_PATH if os.path.exists(STRONGS_DB_PATH) else LEXICON_DB_PATH)
        self.strongs_refs_db = LexDB(STRONGS_REFS_DB_PATH) if os.path.exists(STRONGS_REFS_DB_PATH) else None
        self.dictionary_db = LexDB(DICTIONARY_DB_PATH if os.path.exists(DICTIONARY_DB_PATH) else LEXICON_DB_PATH)
        self.creeds_db = LexDB(CREEDS_DB_PATH if os.path.exists(CREEDS_DB_PATH) else LEXICON_DB_PATH)
        self.places_db = LexDB(PLACES_DB_PATH if os.path.exists(PLACES_DB_PATH) else LEXICON_DB_PATH)
        self.henry_db = LexDB(HENRY_DB_PATH) if os.path.exists(HENRY_DB_PATH) else None
        self.calvin_db = LexDB(CALVIN_DB_PATH) if os.path.exists(CALVIN_DB_PATH) else None
        self.poole_db = LexDB(POOLE_DB_PATH) if os.path.exists(POOLE_DB_PATH) else None
        self.gill_db = LexDB(GILL_DB_PATH) if os.path.exists(GILL_DB_PATH) else None
        self.naves_db = LexDB(NAVES_DB_PATH) if os.path.exists(NAVES_DB_PATH) else None
        self.lxx_db = LexDB(LXX_DB_PATH) if os.path.exists(LXX_DB_PATH) else None
        self.last_ref = self.load_history()
        self._interlinear_index = None
        self._ordered_refs = None
        self._interlinear_strongs = None
        self._step_greek = None
        self._step_hebrew = None

    # -----------------------------------------------------------------------
    # Shared utilities and lazy data loading
    # -----------------------------------------------------------------------
    def load_history(self):
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, "r") as f:
                    return f.read().strip()
            except Exception:
                pass
        return None

    def save_history(self, ref):
        try:
            with open(HISTORY_FILE, "w") as f:
                f.write(ref)
        except Exception:
            pass

    def save_query_history(self, command):
        command = command.strip()
        if not command:
            return
        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "version": self.bible_prefix,
            "command": command,
        }
        try:
            existing = self.load_query_history(newest_first=False)
            existing.append(entry)
            with open(QUERY_HISTORY_FILE, "w", encoding="utf-8") as f:
                for row in existing[-QUERY_HISTORY_LIMIT:]:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def load_query_history(self, limit=None, newest_first=True):
        rows = []
        if not os.path.exists(QUERY_HISTORY_FILE):
            return rows
        try:
            with open(QUERY_HISTORY_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                        if isinstance(item, dict) and item.get("command"):
                            rows.append(item)
                    except json.JSONDecodeError:
                        rows.append({"ts": "", "version": "", "command": line})
        except Exception:
            return []
        if newest_first:
            rows = list(reversed(rows))
        if limit:
            rows = rows[:max(1, limit)]
        return rows

    def clear_query_history(self):
        try:
            if os.path.exists(QUERY_HISTORY_FILE):
                os.remove(QUERY_HISTORY_FILE)
            return True
        except Exception:
            return False

    def display_query_history(self, limit=25):
        rows = self.load_query_history(limit=limit)
        if not rows:
            empty = Text("No Lex query history yet.", style="text")
            console.print(
                Panel(
                    Group(empty, "", self.history_commands_table()),
                    title="History",
                    subtitle="~/.lex_query_history",
                    border_style="ui.border",
                    padding=(1, 2),
                    expand=False,
                )
            )
            return True

        table = Table(border_style="ui.border", box=box.SIMPLE_HEAVY)
        table.add_column("#", justify="right", style="ui.action.key", no_wrap=True)
        table.add_column("When", style="ui.meta", no_wrap=True)
        table.add_column("Bible", style="bold cyan", no_wrap=True)
        table.add_column("Command", style="text", overflow="fold")
        for idx, row in enumerate(rows, 1):
            table.add_row(
                str(idx),
                rich_escape(str(row.get("ts", ""))),
                rich_escape(str(row.get("version") or "-").upper()),
                rich_escape(str(row.get("command", ""))),
            )
        meta = Text()
        meta.append("Stored in ", style="ui.meta")
        meta.append("~/.lex_query_history", style="text")
        meta.append("  |  ", style="ui.meta")
        meta.append("lex history --clear", style="ui.action.key")
        console.print(
            Panel(
                Group(table, "", meta, "", self.history_commands_table()),
                title=f"Recent Lex Commands ({len(rows)})",
                border_style="ui.border",
                padding=(1, 2),
                expand=False,
            )
        )
        return True

    def history_commands_table(self):
        sheet = Table(title="History Commands", border_style="ui.border", box=box.SIMPLE_HEAVY)
        sheet.add_column("Command", style="bold gold3", no_wrap=True)
        sheet.add_column("Use", style="text", overflow="fold")
        sheet.add_row("lex history", "Show recent local Lex commands")
        sheet.add_row("lex history --limit 10", "Show fewer recent commands")
        sheet.add_row("lex history --clear", "Clear local Lex command history")
        sheet.add_row("lex history clear", "Alternate clear form")
        return sheet

    def clean_text(self, text):
        # Strip inline Strong's markers and similar annotation tokens from read text.
        text = re.sub(r'\\par\b', ' ', text)
        # Unwrap simple RTF colour groups without a backtracking expression.
        while True:
            start = text.find(r"{\cf")
            if start < 0:
                break
            space = text.find(" ", start)
            end = text.find("}", space + 1) if space >= 0 else -1
            if space < 0 or end < 0 or not text[start + 4:space].isdigit():
                break
            text = text[:start] + text[space + 1:end] + text[end + 1:]
        text = re.sub(r'\\[a-zA-Z]+\d*\s?', '', text)
        text = re.sub(r'[\[<][GH]\d+[>\]]', '', text)
        text = re.sub(r'\*[a-z]+', '', text)
        text = re.sub(r'\byourln\b', 'your', text, flags=re.IGNORECASE)
        text = re.sub(r'\bonld\b', 'on', text, flags=re.IGNORECASE)
        # Formatting tags only ([i]...[/i], [wj]); a bracketed English word is
        # text, e.g. Brenton's supplied words "This [is] the book".
        text = VERSE_MARKUP_TAG.sub('', text)
        text = re.sub(r'\s{2,}', ' ', text)
        return text.strip()

    def escape_fts_query(self, query):
        cleaned = re.sub(r"[^\w\s]", " ", query).strip()
        if not cleaned:
            return None
        return f"\"{' '.join(cleaned.split())}\""

    def fts_terms_query(self, query):
        terms = re.findall(r"\w+", query)
        if not terms:
            return None
        return " AND ".join(f'"{term}"' for term in terms)

    def fts_any_terms_query(self, query):
        terms = re.findall(r"\w+", query)
        if not terms:
            return None
        return " OR ".join(f'"{term}"' for term in terms)

    def edit_distance(self, source, target):
        """Damerau-Levenshtein distance, including adjacent transpositions."""
        if source == target:
            return 0
        if not source:
            return len(target)
        if not target:
            return len(source)
        previous_previous = None
        previous = list(range(len(target) + 1))
        for source_idx, source_char in enumerate(source, 1):
            current = [source_idx]
            for target_idx, target_char in enumerate(target, 1):
                value = min(
                    current[target_idx - 1] + 1,
                    previous[target_idx] + 1,
                    previous[target_idx - 1] + (source_char != target_char),
                )
                if (
                    previous_previous is not None
                    and source_idx > 1
                    and target_idx > 1
                    and source_char == target[target_idx - 2]
                    and source[source_idx - 2] == target_char
                ):
                    value = min(value, previous_previous[target_idx - 2] + 1)
                current.append(value)
            previous_previous, previous = previous, current
        return previous[-1]

    def fuzzy_search_query(self, query):
        """Correct missing search tokens against words in the selected Bible."""
        tokens = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?|\d+", query)
        if not tokens:
            return query, []
        if not hasattr(self, "_bible_word_frequencies"):
            self._bible_word_frequencies = self.bible_db.word_frequencies()
        frequencies = self._bible_word_frequencies
        vocabulary = list(frequencies)
        corrected = []
        changes = []
        for token in tokens:
            lowered = token.lower()
            if lowered in frequencies or len(lowered) < 4 or not lowered.isalpha():
                corrected.append(token)
                continue
            max_distance = 1 if len(lowered) <= 5 else 2 if len(lowered) <= 9 else 3
            candidates = (
                word for word in vocabulary
                if abs(len(word) - len(lowered)) <= max_distance
                and word[0] == lowered[0]
            )
            best = None
            for candidate in candidates:
                distance = self.edit_distance(lowered, candidate)
                if distance > max_distance:
                    continue
                score = (distance, -frequencies[candidate], candidate)
                if best is None or score < best[0]:
                    best = (score, candidate)
            replacement = best[1] if best else token
            corrected.append(replacement)
            if replacement != token:
                changes.append((token, replacement))
        return " ".join(corrected), changes

    def parse_book_scope(self, token):
        raw = token.strip()
        if not raw.startswith("-") or raw.startswith("--"):
            return None
        scope = raw.lstrip("-").lower().strip()
        if not scope:
            return None
        scope = re.sub(r"[^a-z0-9]+", "-", scope).strip("-")
        if scope in BOOK_SCOPE_GROUPS:
            return {
                "label": scope,
                "books": BOOK_SCOPE_GROUPS[scope],
            }
        if scope in BOOK_SCOPE_ALIASES:
            book = BOOK_SCOPE_ALIASES[scope]
            return {
                "label": book,
                "books": [book],
            }
        aliases = sorted(BOOK_SCOPE_ALIASES, key=len, reverse=True)
        for start_alias in aliases:
            prefix = f"{start_alias}-"
            if not scope.startswith(prefix):
                continue
            end_alias = scope[len(prefix):]
            if end_alias not in BOOK_SCOPE_ALIASES:
                continue
            start_book = BOOK_SCOPE_ALIASES[start_alias]
            end_book = BOOK_SCOPE_ALIASES[end_alias]
            if start_book not in BIBLE_BOOK_INDEX or end_book not in BIBLE_BOOK_INDEX:
                # Ranges follow the 66-book order; deuterocanonical books
                # have no single position across editions.
                continue
            start_idx = BIBLE_BOOK_INDEX[start_book]
            end_idx = BIBLE_BOOK_INDEX[end_book]
            if start_idx > end_idx:
                start_idx, end_idx = end_idx, start_idx
                start_book, end_book = end_book, start_book
            return {
                "label": f"{start_book}-{end_book}",
                "books": BIBLE_BOOKS[start_idx:end_idx + 1],
            }
        # Any other book the active edition stores (`-laodiceans`,
        # `-joshua-a`, `-psalms-of-solomon`, `-additional-psalm`).
        index = getattr(self, "scope_book_index", None)
        if index:
            stored = index["stored"].get(book_compact_key(scope.replace("-", " ")))
            if stored:
                return {
                    "label": stored,
                    "books": [stored],
                }
        # Septuagint names (`-3-kingdoms`, `-joshua-a`, `-esdras-a`). When the
        # active edition lacks the book, the scope still parses so search can
        # say so instead of treating the flag as a search word.
        target = (LXX_REFERENCE_BOOK_ALIASES.get(scope)
                  or LXX_REFERENCE_BOOK_ALIASES.get(scope.replace("-", "")))
        if target:
            return {
                "label": target,
                "books": [target],
            }
        return None

    def resolve_scope_books(self, scope):
        """Translate a parsed scope into the active edition's stored books.

        Returns a new scope dict whose ``books`` are reference identifiers
        that exist in this edition (possibly empty) and whose ``requested``
        keeps the parsed names. A scope never silently matches a book name
        the edition does not store.
        """
        if not scope:
            return scope
        index = getattr(self, "scope_book_index", None) or {"books": {}, "stored": {}}
        resolved = []
        for name in scope["books"]:
            hits = index["books"].get(name)
            if hits is None:
                stored = index["stored"].get(book_compact_key(name))
                hits = [stored] if stored else []
            for hit in hits:
                if hit not in resolved:
                    resolved.append(hit)
        return {"label": scope["label"], "books": resolved, "requested": list(scope["books"])}

    def parse_search_query_and_scope(self, query):
        try:
            tokens = shlex.split(query)
        except ValueError:
            tokens = query.split()
        kept = []
        scope = None
        self.last_search_scope_unknown = None
        for token in tokens:
            parsed_scope = self.parse_book_scope(token)
            if parsed_scope:
                scope = parsed_scope
            elif UNKNOWN_SCOPE_TOKEN_RE.match(token):
                # `-foobar`: looks like a scope flag but names no book or
                # group; never search it as a word or silently drop it.
                self.last_search_scope_unknown = token
            else:
                kept.append(token)
        return " ".join(kept).strip(), scope

    def highlight_search_terms(self, text, query):
        result = Text()
        terms = sorted(set(re.findall(r"\w+", query)), key=len, reverse=True)
        if not terms:
            result.append(text, style="verse.text")
            return result
        pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(term) for term in terms) + r")(?!\w)", re.IGNORECASE)
        pos = 0
        for match in pattern.finditer(text):
            if match.start() > pos:
                result.append(text[pos:match.start()], style="verse.text")
            result.append(match.group(0), style="search.hit")
            pos = match.end()
        if pos < len(text):
            result.append(text[pos:], style="verse.text")
        return result

    def normalize_term(self, text):
        return re.sub(r"[^a-z0-9]+", "", text.lower())

    def normalize_strongs_key(self, key):
        key = str(key or "").lower()
        if len(key) < 2 or key[0] not in {"g", "h"} or not key[1:].isdecimal():
            return None, None, None
        prefix, num = key[0], key[1:].lstrip("0") or "0"
        return f"{prefix}{int(num)}", f"{prefix.upper()}{int(num)}", f"{prefix.upper()}{int(num):04d}"

    def load_json_file(self, path):
        # DATA_DIR is runtime-data/ for clones and npm installs, or the
        # ~/bible-lexicon-data fallback when lex.py runs without a bundle.
        allowed_roots = (DATA_DIR, RUNTIME_DATA_DIR, MANUSCRIPT_CACHE_DIR, HISTORICAL_DOCS_DIR)
        try:
            resolved = confine_path(path, allowed_roots)
        except (UnsafePathError, OSError, ValueError):
            return None
        if not os.path.isfile(resolved):
            return None
        with open(resolved, "r", encoding="utf-8") as f:
            return json.load(f)

    def load_manuscript_asset(self, relative_path):
        """Load a bundled/cached manuscript shard, fetching it only if absent."""
        # Profile paths come from a fetched manifest: allowlist their shape,
        # then confine both the bundled and the cache location.
        if not is_manuscript_asset_path(relative_path):
            return None
        try:
            local_path = safe_join(DATA_DIR, *relative_path.split('/'))
            cache_path = safe_join(MANUSCRIPT_CACHE_DIR, *relative_path.split('/'))
        except (UnsafePathError, OSError, ValueError):
            return None
        for path in (local_path, cache_path):
            try:
                payload = self.load_json_file(path)
                if payload is not None:
                    return payload
            except (OSError, ValueError, json.JSONDecodeError):
                continue

        request = urllib.request.Request(
            MANUSCRIPT_WEB_BASE + relative_path,
            headers={"User-Agent": f"Lex/{VERSION}"},
        )
        try:
            with open_trusted_https(request) as response:
                payload = json.loads(response.read().decode("utf-8"))
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            temp_path = f"{cache_path}.{os.getpid()}.tmp"
            with open(temp_path, "w", encoding="utf-8") as cache_file:
                json.dump(payload, cache_file, ensure_ascii=False, separators=(",", ":"))
            os.replace(temp_path, cache_path)
            return payload
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._manuscript_error = str(exc)
            return None

    def get_interlinear_index(self):
        if self._interlinear_index is None:
            data = self.load_json_file(INTERLINEAR_PATH) or []
            self._interlinear_index = {}
            for row in data:
                ref = row.get("r")
                if not ref:
                    continue
                existing = self._interlinear_index.get(ref)
                # Some source rows are heading/context rows with the same ref.
                # Prefer rows with phrase data so study mode gets real tokens.
                if existing is None or (row.get("p") and not existing.get("p")):
                    self._interlinear_index[ref] = row
            self._ordered_refs = [
                row["r"] for row in data
                if row.get("r", "").startswith(f"{self.bible_prefix}:") and row.get("r", "").count(":") == 3 and not row.get("h")
            ]
        return self._interlinear_index

    def get_ordered_refs(self):
        if self._ordered_refs is None:
            # If interlinear data isn't available for this version, load refs from the DB
            if not os.path.exists(INTERLINEAR_PATH) or self.bible_prefix != "esv":
                res = self.bible_db.query("SELECT reference FROM bible WHERE reference NOT LIKE '%:0' ORDER BY id")
                self._ordered_refs = [row[0] for row in res]
            else:
                self.get_interlinear_index()
        return self._ordered_refs or []

    def get_reverse_naves(self, db_ref):
        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return []

        book = self.reverse_canon_map.get(parts["book"], parts["book"])
        abbr = NAVES_BOOK_ABBR.get(book)
        if not abbr:
            return []

        # Format: "JHN 3:16" or "JHN 3:16-18"
        # We search for the specific verse in the entry text
        pattern = f"%{abbr} {parts['chapter']}:{parts['verse']}%"

        if not hasattr(self, "naves_db") or not self.naves_db:
            return []

        res = self.naves_db.query(
            "SELECT subject FROM topics WHERE entry LIKE ? ORDER BY subject",
            (pattern,)
        )
        return [row[0] for row in res]

    def get_interlinear_strongs(self):
        if self._interlinear_strongs is None:
            self._interlinear_strongs = self.load_json_file(INTERLINEAR_STRONGS_PATH) or {}
        return self._interlinear_strongs

    def get_step_greek(self):
        if self._step_greek is None:
            self._step_greek = self.load_json_file(STEP_GREEK_PATH) or {}
        return self._step_greek

    def get_step_hebrew(self):
        if self._step_hebrew is None:
            self._step_hebrew = self.load_json_file(STEP_HEBREW_PATH) or {}
        return self._step_hebrew

    def parse_history_ref(self, ref):
        if not ref:
            return None
        verse_match = re.match(r"^(?:[a-z0-9]+:)?(.+?):(\d+):(\d+)$", ref, re.IGNORECASE)
        if verse_match:
            book, chap, verse = verse_match.groups()
            return {"kind": "verse", "book": book, "chapter": int(chap), "verse": int(verse), "reference": ref}
        chapter_parts = ref.rsplit(None, 1)
        if len(chapter_parts) == 2 and chapter_parts[1].isdecimal():
            book, chap = chapter_parts
            return {"kind": "chapter", "book": book, "chapter": int(chap), "reference": ref}
        return None

    def parse_reference_parts(self, db_ref):
        if ":" not in db_ref:
            return None
        version, ref_body = db_ref.split(":", 1)
        parts = ref_body.rsplit(":", 2)
        if len(parts) != 3:
            return None
        book, chapter, verse = parts
        return {
            "version": version,
            "book": book,
            "chapter": int(chapter),
            "verse": int(verse),
            "reference": db_ref,
        }

    def project_ref_to_active_bible(self, db_ref):
        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return None
        canon_book = self.reverse_canon_map.get(parts["book"], parts["book"])
        db_book = self.canon_map.get(re.sub(r"[^a-z0-9]+", "", canon_book.lower()), canon_book)
        return f"{self.bible_prefix}:{db_book}:{parts['chapter']}:{parts['verse']}"

    def resolve_interlinear_row(self, db_ref):
        index = self.get_interlinear_index()
        row = index.get(db_ref)
        if row and row.get("p"):
            return row

        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return None
        canon_book = self.reverse_canon_map.get(parts["book"], parts["book"])
        generic_suffix = f":{canon_book}:{parts['chapter']}:{parts['verse']}"
        for key, candidate in index.items():
            if key.endswith(generic_suffix) and candidate.get("p"):
                return candidate
        return None

    def convert_to_tsk_ref(self, book, chapter, verse=None):
        prefix = TSK_BOOK_ABBR.get(book, book)
        if not prefix.endswith("."):
            prefix += "."
        return f"{prefix}{chapter}.{verse}" if verse else f"{prefix}{chapter}."

    def parse_tsk_ref_parts(self, tsk_ref):
        match = re.match(r"^([1-3]?[A-Za-z]+)\.(\d+)\.(\d+)$", tsk_ref)
        if not match:
            return None
        book_abbr, chapter, verse = match.groups()
        book = TSK_TO_BOOK.get(book_abbr)
        if not book:
            return None
        db_book = self.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)
        return db_book, int(chapter), int(verse)

    def parse_tsk_ref(self, tsk_ref):
        first_ref = tsk_ref.split("-", 1)[0]
        parts = self.parse_tsk_ref_parts(first_ref)
        if not parts:
            return None
        book, chapter, verse = parts
        return f"{self.bible_prefix}:{book}:{int(chapter)}:{int(verse)}"

    def tsk_ref_to_range(self, tsk_ref):
        start_raw, end_raw = (tsk_ref.split("-", 1) + [None])[:2]
        start = self.parse_tsk_ref_parts(start_raw)
        if not start:
            return None
        end = self.parse_tsk_ref_parts(end_raw) if end_raw else start
        if not end:
            return start, start
        return start, end

    def format_tsk_display_ref(self, tsk_ref):
        ref_range = self.tsk_ref_to_range(tsk_ref)
        if not ref_range:
            return tsk_ref
        start, end = ref_range
        start_label = f"{self.reverse_canon_map.get(start[0], start[0])} {start[1]}:{start[2]}"
        end_book = self.reverse_canon_map.get(end[0], end[0])
        if start == end:
            return start_label
        if start[0] == end[0] and start[1] == end[1]:
            return f"{start_label}-{end[2]}"
        return f"{start_label}-{end_book} {end[1]}:{end[2]}"

    def get_tsk_crossrefs(self, db_ref):
        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return []
        tsk_ref = self.convert_to_tsk_ref(parts["book"], parts["chapter"], parts["verse"])
        return self.cross_refs_db.query(
            "SELECT to_ref, votes FROM cross_refs WHERE from_ref = ? ORDER BY votes DESC, to_ref",
            (tsk_ref,)
        )

    def get_crossref_text(self, tsk_ref):
        ref_range = self.tsk_ref_to_range(tsk_ref)
        if not ref_range:
            return None
        start, end = ref_range
        start_ref = f"{self.bible_prefix}:{start[0]}:{start[1]}:{start[2]}"
        end_ref = f"{self.bible_prefix}:{end[0]}:{end[1]}:{end[2]}"
        rows = self.bible_db.query(
            """
            SELECT reference, text FROM bible
            WHERE id >= (SELECT id FROM bible WHERE reference = ? LIMIT 1)
              AND id <= (SELECT id FROM bible WHERE reference = ? LIMIT 1)
            ORDER BY id
            """,
            (start_ref, end_ref),
        )
        if not rows:
            return None
        verses = []
        for ref, text in rows:
            parts = self.parse_reference_parts(ref)
            verse_text = self.clean_text(text)
            if parts and len(rows) > 1:
                verses.append(f"{parts['verse']}. {verse_text}")
            else:
                verses.append(verse_text)
        return " ".join(verses)

    def get_crossref_preview(self, tsk_ref):
        return self.get_crossref_text(tsk_ref)

    def get_strongs_usage(self, strongs_id, page=1, limit=12, show_all=False):
        if not self.strongs_refs_db:
            return [], 0
        _, _, index_key = self.normalize_strongs_key(strongs_id)
        if not index_key:
            return [], 0

        total_row = self.strongs_refs_db.query(
            "SELECT COUNT(*) FROM strongs_refs WHERE strongs = ?",
            (index_key,),
        )
        total = total_row[0][0] if total_row else 0
        if show_all:
            rows = self.strongs_refs_db.query(
                """
                SELECT reference, token_count
                FROM strongs_refs
                WHERE strongs = ?
                ORDER BY verse_order, reference
                """,
                (index_key,),
            )
        else:
            page = max(1, int(page or 1))
            limit = max(1, min(int(limit or 12), 250))
            offset = (page - 1) * limit
            rows = self.strongs_refs_db.query(
                """
                SELECT reference, token_count
                FROM strongs_refs
                WHERE strongs = ?
                ORDER BY verse_order, reference
                LIMIT ? OFFSET ?
                """,
                (index_key, limit, offset),
            )
        usage = []
        for source_ref, token_count in rows:
            target_ref = self.project_ref_to_active_bible(source_ref) or source_ref
            verse_row = self.bible_db.query(
                "SELECT text FROM bible WHERE reference = ? ORDER BY id LIMIT 1",
                (target_ref,),
            )
            if not verse_row and target_ref != source_ref:
                verse_row = self.bible_db.query(
                    "SELECT text FROM bible WHERE reference = ? ORDER BY id LIMIT 1",
                    (source_ref,),
                )
                target_ref = source_ref
            usage.append({
                "source_ref": source_ref,
                "target_ref": target_ref,
                "token_count": token_count,
                "text": self.clean_text(verse_row[0][0]) if verse_row else "",
            })
        return usage, total

    def get_navigation_reference(self, current_ref, direction):
        refs = self.get_ordered_refs()
        try:
            idx = refs.index(current_ref)
        except ValueError:
            return None
        target_idx = idx + (1 if direction == "next" else -1)
        if target_idx < 0 or target_idx >= len(refs):
            return None
        return refs[target_idx]

    def get_adjacent_chapter_reference(self, book, chapter, direction):
        chapters = []
        seen = set()
        for ref in self.get_ordered_refs():
            parts = self.parse_reference_parts(ref)
            if not parts:
                continue
            key = (parts["book"], parts["chapter"])
            if key not in seen:
                seen.add(key)
                chapters.append(key)
        try:
            idx = chapters.index((book, chapter))
        except ValueError:
            return None
        target_idx = idx + (1 if direction == "next" else -1)
        if target_idx < 0 or target_idx >= len(chapters):
            return None
        target_book, target_chapter = chapters[target_idx]
        for ref in self.get_ordered_refs():
            parts = self.parse_reference_parts(ref)
            if parts and parts["book"] == target_book and parts["chapter"] == target_chapter:
                return ref
        return None

    def resolve_navigation_query(self, direction):
        parsed = self.parse_history_ref(self.last_ref)
        if not parsed:
            return None
        if parsed["kind"] == "verse":
            ref = self.get_navigation_reference(parsed["reference"], direction)
            if not ref:
                return None
            parts = self.parse_reference_parts(ref)
            return f"{parts['book']} {parts['chapter']}:{parts['verse']}" if parts else None
        ref = self.get_adjacent_chapter_reference(parsed["book"], parsed["chapter"], direction)
        if not ref:
            return None
        parts = self.parse_reference_parts(ref)
        return f"{parts['book']} {parts['chapter']}" if parts else None

    def normalize_ref(self, q):
        # User-facing references are intentionally forgiving here. The DB still
        # uses canonical "version:Book:Chapter:Verse" strings internally.
        # Accept the typographic dashes commonly produced when references are
        # copied from books, notes, or chat (for example, "24:17\u201319").
        q_clean = q.lower().strip().translate(REFERENCE_DASH_TRANSLATION)
        if len(q_clean) > 128:
            return None, None, None, None, None
        if not q_clean or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789 .:-" for char in q_clean):
            return None, None, None, None, None

        # Parse common spaced and compact references without a backtracking
        # regex. This input comes from the command surface, so parsing must
        # remain predictably linear even for malformed input.
        chapter_start = next(
            (index for index, char in enumerate(q_clean)
             if char.isdecimal() and not (index == 0 and char in "1234")),
            None,
        )
        b = q_clean[:chapter_start].strip() if chapter_start is not None else ""
        remainder = q_clean[chapter_start:] if chapter_start is not None else ""
        chapter_digits = ""
        while remainder and remainder[0].isdecimal():
            chapter_digits += remainder[0]
            remainder = remainder[1:]

        v = None
        v_end = None
        if remainder:
            if remainder[0] not in " .:":
                return None, None, None, None, None
            remainder = remainder[1:]
            if not remainder or not remainder[0].isdecimal():
                return None, None, None, None, None
            verse_digits = ""
            while remainder and remainder[0].isdecimal():
                verse_digits += remainder[0]
                remainder = remainder[1:]
            v = verse_digits
            if remainder:
                # Allow optional spaces around the range dash: "3:16 - 18".
                remainder = remainder.lstrip(" ")
                if not remainder or remainder[0] != "-":
                    return None, None, None, None, None
                remainder = remainder[1:].lstrip(" ")
                if not remainder or not remainder.isdecimal():
                    return None, None, None, None, None
                v_end = remainder

        valid_book = b and all(
            char.isalpha() or char in " .-" or (index == 0 and char in "1234")
            for index, char in enumerate(b)
        )
        if chapter_digits and valid_book:
            c = chapter_digits

            # For slugs and compact keys, we want to normalize the book part
            b_slug = re.sub(r"[^a-z0-9]+", "-", b.lower()).strip("-")
            b_compact = re.sub(r"[^a-z0-9]+", "", b.lower())

            # 1. Try dynamic canon map from active DB
            b_name = self.canon_map.get(b_compact) or self.canon_map.get(b_slug)

            # 2. Try static aliases
            if not b_name:
                b_name = BOOK_SCOPE_ALIASES.get(b_compact) or BOOK_SCOPE_ALIASES.get(b_slug)

            # 2b. Try LXX/deuterocanonical labels.
            lxx_name = LXX_REFERENCE_BOOK_ALIASES.get(b_compact) or LXX_REFERENCE_BOOK_ALIASES.get(b_slug)
            if lxx_name and self.bible_prefix == "lxx":
                b_name = lxx_name
            elif not b_name:
                b_name = lxx_name

            # 3. Handle cases where the number might be separate in our mapping: '1-john' vs '1john'
            if not b_name and b_slug.startswith(("1-", "2-", "3-")):
                alt_compact = b_slug.replace("-", "", 1)
                b_name = self.canon_map.get(alt_compact) or BOOK_SCOPE_ALIASES.get(alt_compact)

            # 4. Fallback to title case
            if not b_name:
                b_name = b.title()

            # Final resolution to ensure we use the exact DB book name
            b_name_key = re.sub(r"[^a-z0-9]+", "", b_name.lower())
            b_name = self.canon_map.get(b_name_key, b_name)

            ref_norm = f"{b_name}:{c}"
            if v:
                ref_norm += f":{v}"

            return ref_norm, b_name, c, v, v_end

        return None, None, None, None, None

    # -----------------------------------------------------------------------
    # Landing pages, help, and credits
    # -----------------------------------------------------------------------
    def display_intro(self):
        logo = Text(
            r"""
██╗     ███████╗██╗  ██╗
██║     ██╔════╝╚██╗██╔╝
██║     █████╗   ╚███╔╝
██║     ██╔══╝   ██╔██╗
███████╗███████╗██╔╝ ██╗
╚══════╝╚══════╝╚═╝  ╚═╝
""",
            style="bold gold3",
        )
        title = Text("Lex: The Elegant Bible Terminal", style="text.strong")
        tagline = Text("Master Admin Study Tool for the Source Code of the Universe", style="bold cyan")
        positioning = Text(
            "Read the canon. Inspect the languages. Traverse the tradition.",
            style="dim",
        )

        metrics = Table.grid(padding=(0, 2))
        metrics.add_column(justify="center", style="bold gold3")
        metrics.add_column(justify="center", style="bold green")
        metrics.add_column(justify="center", style="bold cyan")
        metrics.add_column(justify="center", style="bold magenta")
        metrics.add_row("66 books", "TSK graph", "Strong's + STEPBible", "Creeds + ISBE")

        primary = Table.grid(padding=(0, 2))
        primary.add_column(style="bold green", no_wrap=True)
        primary.add_column(style="text")
        primary.add_row("Read:", "lex read John 3:16  (Context with navigation)")
        primary.add_row("Study:", "lex study John 3:16  (Interlinear + lexicon)")
        primary.add_row("Search:", 'lex search "mustard seed"  (Ranked search results)')
        primary.add_row("Manuscript Map:", "lex manuscript <verse|name>  (Readings, witnesses, profile)")
        primary.add_row("Strong's Lookup:", "lex strongs love  or  lex G3056")

        also = Table.grid(padding=(0, 2))
        also.add_column(style="bold gold3", no_wrap=True)
        also.add_column(style="text")
        also.add_row("Quick Read:", "lex John 3:16")
        also.add_row("Quick Study:", "lex John 3:16 -i")
        also.add_row("Verse Web:", "lex web John 3:16")
        also.add_row("Commentary:", "lex commentary John 3:16")
        also.add_row("Export:", "lex export John 3:16  (Asks for a format)")
        also.add_row("Nave's Topics:", "lex naves grace  or  lex naves John 3:16")
        also.add_row("Lexicon:", "lex G3056  or  lex logos")
        also.add_row("Creeds:", "lex creed")
        also.add_row("Define:", "lex define grace")
        also.add_row("Versions:", "lex -v  (Explains -v and lists versions)")
        also.add_row("Switch Bible:", "lex version kjv  or  lex -v nasb")
        also.add_row("Select Once:", "lex -B lxx John 1:1")

        config = Table.grid(padding=(0, 2))
        config.add_column(style="ui.action.key", no_wrap=True)
        config.add_column(style="text")
        config.add_row("lex -light", "Use and remember the light terminal theme")
        config.add_row("lex -dark", "Use and remember the dark terminal theme")
        config.add_row("lex -auto", "Clear the saved theme and auto-detect again")
        config.add_row("lex history", "Show recent local Lex commands with a compact cheat sheet")
        config.add_row("LEX_THEME=light lex", "Use a theme for one shell command")
        config.add_row("LEX_NO_COLOR=1 lex", "Print plain output without Lex colors")
        config.add_row("NO_COLOR=1 lex", "Same: honour the standard NO_COLOR convention")
        config.add_row("lex --json John 3:16", "One JSON document for scripts and agents")
        config.add_row("lex --plain John 3:16", "Plain text: no colour, borders, or prompts")
        config.add_row("lex --help", "Full help; also -help, -h, and --h")

        launch = Table.grid(padding=(0, 1))
        launch.add_column(style="dim")
        launch.add_column(style="bold gold3")
        launch.add_column(style="dim")
        launch.add_row("MODE", "LOCAL-FIRST", "No browser tabs. No drift. Just the sources.")

        nav = Text()
        nav.append("Quick Navigation: ", style="bold cyan")
        nav.append("lex --next", style="gold3")
        nav.append(" | ")
        nav.append("lex --prev", style="gold3")
        nav.append("  (Relative to your last read reference)", style="dim")

        credits = Table.grid(padding=(0, 2))
        credits.add_column(style="bold cyan", no_wrap=True)
        credits.add_column(style="dim")
        credits.add_row("Credits:", "ESV text, CrossWire KJV word tags, TSK/OpenBible, Strong's, STEPBible, UBS, Easton, ISBE, TheologAI historical docs")
        credits.add_row("License:", "Lex code MIT; data remains under source terms. Run lex --credits")

        footer = Text("Start with a verb, or type a reference directly.", style="italic dim")
        console.print(
            Panel(
                Group(
                    Align.center(logo),
                    Align.center(title),
                    Align.center(tagline),
                    Align.center(positioning),
                    "",
                    Align.center(metrics),
                    "",
                    Text("Start with a verb.", style="text.strong"),
                    "",
                    Text("Primary", style="bold cyan"),
                    primary,
                    "",
                    Text("Also Available", style="bold cyan"),
                    also,
                    "",
                    Text("Config", style="bold cyan"),
                    config,
                    "",
                    nav,
                    "",
                    Align.center(launch),
                    "",
                    credits,
                    Align.center(footer),
                ),
                title=f"Lex {VERSION}",
                subtitle="source-aware bible study, shipped as a command",
                border_style="bold cyan",
                padding=(1, 3),
                expand=False,
            )
        )

    def display_command_map(self):
        md = """
# Lex Command Map

## Scripture

*   `lex John 3:16` - read a verse or chapter directly
*   `lex read John 3:16` - explicit read mode
*   `lex --next` / `lex --prev` - move from the last read reference
*   `lex study John 3:16` - interlinear/source-language packet
*   `lex -B kjv words John 1:1` - selected-edition word-to-Strong's tags
*   `lex web John 3:16` - verse plus cross-reference web
*   `lex read all` - read top cross-references for the last verse

## Search

*   `lex search "mustard seed"` - phrase search in verse text
*   `lex search kingdom heaven` - phrase first, then all-terms fallback
*   `lex search covenant -jeremiah` - search within Jeremiah
*   `lex search covenant --page 2 --limit 20` - browse more results

Search scopes: `-ot`, `-nt`, `-law`, `-history`, `-wisdom`, `-prophets`,
`-major`, `-minor`, `-gospels`, `-epistles`, `-pauline`, `-1-john`,
`-jeremiah-revelation`.

## References

*   `lex John 3`
*   `lex John 3:16-18`
*   `lex 1 John 4:7`
*   `lex jn3:16`

## Strong's

*   `lex strongs G3056` - lexicon entry plus reverse verse usage
*   `lex strongs G3056 --page 2 --limit 25`
*   `lex strongs love` - English/gloss lookup
*   `lex G3056` - direct Strong's shortcut

## Study Aids

*   `lex define grace`
*   `lex topic covenant` / `lex naves covenant`
*   `lex commentary John 3:16`
*   `lex creed` / `lex creed nicene`

## Export

*   `lex export "John 3:16"` - export, asking which format to save
*   `lex export "John 3:16" --mode read --format png --ratio 1:1`
*   `lex export "Ephesians 1" --mode study --format pdf`
*   `lex export "John 3:16" --mode web --format docx`

## Versions And Settings

*   `lex -v` - explain `-v` and list the 9 versions (current default marked)
*   `lex -v kjv` / `lex version kjv` / `lex bible kjv` - set the default Bible (sticky)
*   `lex -B nasb John 3:16` - use a Bible version for one command only (never saved)
*   `lex -B dra John 3:16` - read Douay-Rheims 1899 once (deuterocanon included)
*   `lex -B brenton Genesis 1:1` - read Brenton's English Septuagint once (with Apocrypha)
*   `lex -B` - explain `-B` and list the versions

Versions: `esv`, `kjv`, `kj16`, `nasb`, `gen`, `dra`, `lxx`, `brenton`, `vulg` (alias `vulgate`).
Douay names such as Tobias, Ecclesiasticus, 3 Kings, Isaias, and Apocalypse also
work with `-B dra`. Psalm numbers follow DRA/Vulgate numbering.
`brenton` is the English translation of the Septuagint (Old Testament and
Apocrypha, no New Testament); `lxx` stays the Greek text. Its Psalm and verse
numbers follow the Septuagint, like `lxx`.

Any command or flag that needs an argument, run without one (for example
`lex study`, `lex -B`, `lex --page`), prints a short explainer for it.
*   `lex -light` / `lex -dark` / `lex -auto` - terminal theme preference
*   `LEX_THEME=light lex John 3:16` - one-command theme override
*   `LEX_NO_COLOR=1 lex search covenant` - plain terminal output

## Output

*   `lex --json John 3:16` - one JSON document (schema: `docs/json-output.md`)
*   `lex --plain study John 1:1` - plain text: no colour, borders, or prompts
*   `NO_COLOR=1 lex John 3:16` / `LEX_NO_COLOR=1 lex John 3:16` - colour off
*   `lex --animate` / `lex --no-animate` - study/read transition animation

`--help`, `-help`, `-h`, and `--h` all show the same full help (also after a
subcommand, e.g. `lex study --help`). Long options also accept one dash
(`-json`, `-plain`, `-update`) and single-letter flags also accept two
(`--h`, `--B kjv`). Theme flags: `-light` / `--light`, `-dark`, `-auto`.
Attached short values (`-Bkjv`), negative numbers, and search scopes (`-nt`)
are not rewritten. `-v` sets the default Bible; `--version` prints the Lex
version.

## Maintenance

*   `lex history` / `lex history --limit 10` / `lex history --clear`
*   `lex update` / `lex --update` / `lex -update` - update the CLI and the data together (one command for git clones, npm installs and release downloads)
*   `lex --credits`
*   `lex --version`
"""
        console.print(Panel(Markdown(md), title="🧭 Commands", border_style="ui.border", expand=False))

    def display_credits(self):
        table = Table(title="Lex Credits and Data Licenses", box=None, show_lines=True)
        table.add_column("Component", style="bold cyan", no_wrap=True)
        table.add_column("Source / Repo", style="text", overflow="fold")
        table.add_column("License / Terms", style="gold3", overflow="fold")
        table.add_row(
            "Lex CLI code",
            "Local project code: /home/n8te/lex_v3.py",
            "Recommended: MIT for application code only",
        )
        table.add_row(
            "Bible text",
            "Local bible-data / ESV-derived SQLite: bible_versions/esv.db; source package notes: bible-data",
            "Permission/copyright-controlled translation text; do not relicense as MIT",
        )
        table.add_row(
            "Douay-Rheims 1899",
            "eBible.org engDRA (Douay-Rheims American Edition, 1899): bible_versions/dra.db",
            "Public domain",
        )
        table.add_row(
            "Brenton Septuagint 1851",
            "eBible.org eng-Brenton (Sir L. C. L. Brenton, English Septuagint, 1851): bible_versions/brenton.db",
            "Public domain",
        )
        table.add_row(
            "TSK cross refs",
            "Treasury of Scripture Knowledge / OpenBible-style cross-reference data",
            "Verify upstream terms before redistribution",
        )
        table.add_row(
            "Strong's lexicon",
            "OpenScriptures Strong's Hebrew and Greek Dictionaries: github.com/openscriptures/strongs",
            "Local XHTML says GPL-3.0; another local source note says Public Domain. Verify source chain before distribution",
        )
        table.add_row(
            "STEPBible language data",
            "STEPBible Data: github.com/STEPBible/STEPBible-Data; www.STEPBible.org",
            "CC BY 4.0; credit STEP Bible",
        )
        table.add_row(
            "Strong's word tags",
            "CrossWire Bible Society SWORD KJV module; tags projected onto Geneva 1599, KJV 1611 and KJV 1769",
            "Credit CrossWire Bible Society / KJV2003 Project; these tags are not a full original-language interlinear",
        )
        table.add_row(
            "UBS resources",
            "UBS Open License resources: local ubs-open-license dataset",
            "CC BY-SA 4.0; preserve attribution and ShareAlike obligations",
        )
        table.add_row(
            "Bible geography",
            "OpenBible Bible Geocoding Data: openbible.info/geo",
            "CC BY 4.0; some map/image data may carry ODbL or separate CC terms",
        )
        table.add_row(
            "Dictionary",
            "Easton's Bible Dictionary entries in lexicon.db",
            "Public domain",
        )
        table.add_row(
            "Encyclopedia",
            "International Standard Bible Encyclopedia OCR import; currently local Volume II Clement-Heresh",
            "Public domain source; OCR/import quality and volume coverage still in progress",
        )
        table.add_row(
            "Creeds/confessions",
            "TheologAI historical documents dataset: local theolog-ai/data/historical-documents",
            "Public domain per local TheologAI README; preserve source attribution",
        )
        table.add_row(
            "Commentaries",
            "Matthew Henry (lyteword/mhenry-complete); John Calvin (CCEL); Matthew Poole, English Annotations "
            "(1683-85) and John Gill, Exposition (1746-63), from the MySword/theWord modules: commentaries/*.db",
            "Henry: CC0 per source repo; Calvin, Poole, Gill: public domain",
        )
        table.add_row(
            "Interlinear data",
            "Local esv-data interlinear + STEPBible/Strong's-backed resources",
            "Mixed source terms; preserve Bible text, STEPBible, and Strong's source obligations",
        )

        note = Markdown(
            """
**Recommended licensing model:** MIT for Lex application code; source-specific terms for all data.

For redistribution, include upstream license files and a `NOTICE`/`DATA_LICENSES.md`.
Do not represent the ESV text, UBS resources, STEPBible data, or generated databases as MIT-licensed.

See: `~/bible-lexicon-data/docs/LICENSING.md`
"""
        )
        console.print(Panel(Group(table, "", note), border_style="ui.border", padding=(1, 2)))

    def display_vulgate_study(self, db_ref, animate=None):
        """Display Vulgate text with Latin semantic tagging from latin.db"""
        if not self.latin_db:
            return False

        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return False

        # Get Vulgate text
        text_row = self.bible_db.query("SELECT text FROM bible WHERE reference = ?", (db_ref,))
        if not text_row:
            return False
        vulgate_text = text_row[0][0]

        self.pause_study_section(animate)
        console.print(
            Panel(
                Text(vulgate_text, style="source.text"),
                title=f"Vulgate (Clementine) • {db_ref}",
                border_style="source.border",
                padding=(1, 2),
            )
        )

        # Simple word lookup from latin.db
        words = re.findall(r'\b\w+\b', vulgate_text.lower())
        table = Table(title="Latin Semantic Tags", box=None, expand=True)
        table.add_column("Latin", style="source.text", no_wrap=True)
        table.add_column("POS", style="dim", width=8)
        table.add_column("Definition", style="text", overflow="fold")

        seen = set()
        for word in words[:12]:  # limit for display
            if word in seen:
                continue
            seen.add(word)
            entry = self.latin_db.query(
                "SELECT headword, part_of_speech, definition FROM latin WHERE normalized = ? LIMIT 1",
                (word,)
            )
            if entry:
                headword, pos, definition = entry[0]
                definition = definition[:80] + "..." if len(definition) > 80 else definition
                table.add_row(headword, pos or "-", definition)

        if table.rows:
            console.print(table)
        else:
            console.print(Panel("No Latin dictionary entries found for these words.", border_style="dim"))

        return True

    def display_study_landing(self):
        md = """
# Lex Study
*Interlinear reading without leaving the terminal*

Study mode aligns the English verse with the source text, transliteration, lemma,
morphology, and Strong's-backed lexicon notes.

**What It Shows**

*   **Verse Context:** a compact read panel around the target verse
*   **Source Alignment:** English phrase, source token, lemma, and code
*   **Lexicon Notes:** Strong's and STEPBible definitions for Greek, Hebrew, and Aramaic
*   **Navigation:** read a verse, then move with `lex --prev` and `lex --next`

**Try These**

*   `lex study John 1:1`
*   `lex study Genesis 1:1`
*   `lex study Daniel 2:4`
*   `lex John 3:16 -i`

---
*Read the text. Inspect the words. Stay in one tool.*
"""
        console.print(Panel(Markdown(md), title="🔤 Study Mode", border_style="ui.border", expand=False))

    def display_read_landing(self):
        md = """
# Lex Read
*Scripture reading with fast terminal navigation*

Read mode centers a passage in context and keeps your place for `lex --prev`
and `lex --next`.

**What It Does**

*   **Verse View:** shows the target verse with nearby context
*   **Chapter View:** prints the full chapter in order
*   **History:** saves your last reading position for navigation
*   **Bridge to Study:** jump from reading into analysis with `lex study ...`

**Try These**

*   `lex read John 3:16`
*   `lex jn 1:1`
*   `lex study rev 1:2`
*   `lex 2 jn 1:2`
*   `lex read Genesis 1`
*   `lex John 1:1`
*   `lex --next`

---
*Open the text fast. Move without friction. Study when needed.*
"""
        console.print(Panel(Markdown(md), title="📖 Read Mode", border_style="ui.border", expand=False))

    def display_search_howto(self):
        md = """
# Search Help

Use explicit search mode:

*   `lex search "mustard seed"`
*   `lex search kingdom heaven`

Search ranks an exact phrase first, then includes verses containing all words.
If nothing matches, Lex corrects likely misspellings and, as a final fallback,
shows verses containing any of the words. Corrections are always shown.

Search only matches verse text, not book names stored in reference metadata.
Use a scope when you mean a book: `lex search light -john`.

## Page Controls

*   `lex search covenant --page 2`
*   `lex search covenant --limit 20`
*   `lex search covenant --page 3 --limit 20`

Result pages also print the next-page command at the bottom. `--limit` accepts
1-50 results per page.

In an interactive terminal, search opens a compact action bar:

*   `1`, `2`, `3` - study that numbered result
*   `r 1`, `r 2` - read that numbered result
*   `n` / `p` - next or previous page
*   `e` - export menu
*   `q` - quit

Export menu:

*   `d` - DOCX
*   `f` - PDF
*   `p` - PowerPoint
*   `o` - open exports folder
*   `q` - back

Exports are saved under `~/Documents/lex_exports` and Lex tries to open them after saving.

## Book Scopes

Add a single-dash scope after the search term:

*   `lex search covenant -jeremiah`
*   `lex search beast -daniel-revelation`
*   `lex search covenant -major`
*   `lex search resurrection -nt`

Book ranges follow canonical order, so `-jeremiah-revelation` searches from
Jeremiah through Revelation. Book names use lowercase words joined by hyphens:

*   `-song-of-solomon`
*   `-1-john`
*   `-1-corinthians-2-corinthians`

## Group Scopes

*   `-ot` / `-old-testament`
*   `-nt` / `-new-testament`
*   `-law` / `-pentateuch` / `-torah`
*   `-history`
*   `-wisdom` / `-poetry`
*   `-major` / `-major-prophets`
*   `-minor` / `-minor-prophets`
*   `-prophets`
*   `-gospels`
*   `-epistles` / `-letters`
*   `-pauline`
*   `-general-epistles`
*   `-apocrypha` / `-deuterocanon` - books outside the 66 that the edition has

## Editions and Deuterocanonical Books

Scopes follow the active edition's own book names, so `-psalms` finds the
ESV's "Psalm" and Geneva's "Ps". Deuterocanonical books work in editions
that include them (KJV 1611, Douay-Rheims, Vulgate, Geneva, Greek LXX):

*   `lex -B kj16 search love -tobit`
*   `lex -B dra search temple -1-maccabees`
*   `lex -B lxx search κύριος -psalms-of-solomon`

Any book the edition stores also works by its own name, such as
`-laodiceans` (Vulgate) or `-joshua-a` (LXX). Use `-wisdom-of-solomon` or
`-wis` for the book of Wisdom; `-wisdom` is the wisdom-literature group.
A scope the edition doesn't have says so instead of returning nothing.

Free-text search no longer runs from bare input.

## Terminal Theme Config

Lex tries to detect whether your terminal background is light or dark. You can
override it when the automatic choice is wrong:

*   `lex -light` - switch to light mode and remember it
*   `lex -dark` - switch to dark mode and remember it
*   `lex -auto` - remove the saved manual setting and detect again

The saved setting lives in `~/.lex_config.json`. If you choose `-light` or
`-dark`, Lex will keep using that theme on future launches until you run
`lex -auto` or choose the other theme.

For one command only, use an environment variable:

*   `LEX_THEME=light lex John 3:16`
*   `LEX_THEME=dark lex search covenant`

If you need plain text with no Lex colors:

*   `LEX_NO_COLOR=1 lex John 3:16`
"""
        console.print(Panel(Markdown(md), title="🔎 Search", border_style="ui.border", expand=False))

    def display_topic_howto(self):
        md = """
# Nave's Topical Bible

Browse over 20,000 topics and 100,000 scripture references. This is a
re-implementation of the classic Nave's index using a high-signal
blueprint layout.

## Basic Usage

*   `lex topic church`
*   `lex topic "second coming"` (Quotes required for multiple words)
*   `lex naves grace` (Alias for the same command)

## Deep Search

If a topic title isn't found exactly, Lex will automatically perform a
semantic full-text search across the content of all entries to find
relevant thematic clusters.
"""
        console.print(Markdown(md))

    def display_commentary_howto(self):
        md = """
# Biblical Commentaries

Traverse the Christian tradition with Matthew Henry, John Calvin,
Matthew Poole and John Gill.
Commentary lookups provide historical context and theological depth
alongside your scripture study.

## Basic Usage

*   `lex commentary John 3:16`
*   `lex commentary Romans 1` (Fetches entire chapter notes)
*   `lex commentary gen 1:1` (Supports standard abbreviations)

## High-Signal View

Notes from multiple traditions are displayed in sequential themed blocks
(Henry in Blue, Calvin in Magenta, Poole in Green, Gill in Yellow) for
immediate visual comparison. A commentary that is not installed is skipped.
"""
        console.print(Markdown(md))

    def display_manuscript_howto(self):
        md = """
# Manuscript Map

Look up a Bible verse to compare its available manuscript readings, or look up
a manuscript by semantic name / Gregory-Aland number:

*   `lex manuscript John 1:1`
*   `lex manuscript Isaiah 53:11`
*   `lex manuscript P66`
*   `lex manuscript 1Qisaa`

Use `--limit 25` to show more readings and witnesses. Shards are read from the
local data pack or cache first; missing shards are fetched from Lex Web and
cached for later offline use.
"""
        console.print(Panel(Markdown(md), title="Manuscripts", border_style="ui.border", expand=False))

    def manuscript_verse_path(self, query):
        ref_norm, book, chapter, verse, _ = self.normalize_ref(query)
        if not ref_norm or not verse:
            return None, None
        canonical_book = self.reverse_canon_map.get(book, book)
        if canonical_book == "Psalms":
            canonical_book = "Psalm"
        slug = re.sub(r"[^a-z0-9]+", "-", canonical_book.lower()).strip("-")
        collection = "verses" if canonical_book in MANUSCRIPT_NT_BOOKS else "ot-verses"
        reference = f"{canonical_book} {int(chapter)}:{int(verse)}"
        return f"witnesses/{collection}/{slug}/{slug}-{int(chapter)}-{int(verse)}.json", reference

    def render_manuscript_verse(self, payload, limit=10):
        coverage = payload.get("coverage") or {}
        reference = payload.get("reference") or "Manuscript readings"
        summary = Table.grid(padding=(0, 2))
        summary.add_column(style="ui.meta", no_wrap=True)
        summary.add_column(style="text", overflow="fold")
        summary.add_row("Reference", rich_escape(str(reference)))
        summary.add_row(
            "Coverage",
            f"{coverage.get('unique_witnesses', 0)} unique witnesses · "
            f"{coverage.get('reading_groups', 0)} reading groups · "
            f"{coverage.get('rendered_instances', 0)} rendered instances",
        )
        source_rows = payload.get("sources") or ([payload.get("source")] if payload.get("source") else [])
        source_label = " · ".join(
            f"{source.get('name', 'Unknown source')} ({source.get('license') or source.get('license_note') or 'license noted upstream'})"
            for source in source_rows
        )
        if source_label:
            summary.add_row("Source", rich_escape(source_label))
        console.print(Panel(summary, title=f"Manuscripts · {rich_escape(str(reference))}", border_style="source.border"))

        base_text = payload.get("base_text") or {}
        if base_text.get("text"):
            console.print(Panel(
                Text(base_text["text"], style="source.text"),
                title=rich_escape(str(base_text.get("label") or "Collation base")),
                subtitle=rich_escape(str(base_text["note"])) if base_text.get("note") else None,
                border_style="source.border",
            ))

        readings = payload.get("readings") or []
        if readings:
            table = Table(title="Reading groups", border_style="ui.border", expand=True)
            table.add_column("#", justify="right", style="ui.meta", width=3)
            table.add_column("Reading", style="source.text", overflow="fold")
            table.add_column("Witnesses", style="text", overflow="fold")
            table.add_column("Flags", style="warning", overflow="fold")
            for reading in readings[:limit]:
                witnesses = []
                for witness in reading.get("witnesses") or []:
                    label = witness.get("label") or witness.get("id") or "?"
                    instance = witness.get("instance")
                    witnesses.append(f"{label}({instance})" if instance and instance != "1" else label)
                table.add_row(
                    str(reading.get("count") or 0),
                    rich_escape(str(reading.get("reading") or reading.get("display") or "-")),
                    rich_escape(", ".join(witnesses) or "-"),
                    rich_escape(", ".join(reading.get("flags") or []) or "-"),
                )
            console.print(table)
            if len(readings) > limit:
                console.print(f"[ui.meta]Showing {limit} of {len(readings)} reading groups; rerun with --limit {min(50, len(readings))}.[/]")

        witnesses = payload.get("witnesses") or []
        if witnesses:
            table = Table(title="Witness map", border_style="ui.border", expand=True)
            table.add_column("Witness", style="verse.ref", no_wrap=True)
            table.add_column("Tradition", style="ui.meta", no_wrap=True)
            table.add_column("Reading", style="source.text", overflow="fold")
            table.add_column("Flags", style="warning", overflow="fold")
            for witness in witnesses[:limit]:
                label = witness.get("label") or witness.get("id") or "?"
                instance = witness.get("instance")
                if instance and instance != "1":
                    label += f" ({instance})"
                table.add_row(
                    rich_escape(str(label)),
                    rich_escape(str(witness.get("tradition") or "-")),
                    rich_escape(str(witness.get("plain") or witness.get("display") or "-")),
                    rich_escape(", ".join(witness.get("flags") or []) or "-"),
                )
            console.print(table)
            if len(witnesses) > limit:
                console.print(f"[ui.meta]Showing {limit} of {len(witnesses)} witnesses.[/]")
        for note in payload.get("notes") or []:
            console.print(f"[ui.meta]{rich_escape(str(note))}[/]")
        return True

    def render_manuscript_profile(self, payload, limit=10):
        profile = payload.get("profile") or {}
        name = profile.get("primaryName") or profile.get("gaNum") or profile.get("id") or "Manuscript"
        details = Table.grid(padding=(0, 2))
        details.add_column(style="ui.meta", no_wrap=True)
        details.add_column(style="text", overflow="fold")
        details.add_row("Semantic name", rich_escape(str(name)))
        details.add_row("Internal ID", str(profile.get("id") or "-"))
        date = " – ".join(str(value) for value in (profile.get("origEarly"), profile.get("origLate")) if value)
        details.add_row("Date", date or "-")
        details.add_row("Language", rich_escape(str(profile.get("language") or "-")))
        if profile.get("tradition"):
            details.add_row("Tradition", rich_escape(str(profile["tradition"])))
        external = profile.get("external") or {}
        if external.get("intfWorkspace"):
            details.add_row("INTF", external["intfWorkspace"])
        if external.get("sourceRepository"):
            details.add_row("Source", rich_escape(str(external["sourceRepository"])))
        console.print(Panel(details, title=f"Manuscript · {rich_escape(str(name))}", border_style="source.border"))

        shelves = profile.get("shelfInstances") or []
        if shelves:
            table = Table(title="Shelf instances", border_style="ui.border", expand=True)
            table.add_column("Institution", style="text")
            table.add_column("Shelf", style="verse.ref")
            table.add_column("Place", style="ui.meta")
            table.add_column("Contents", style="text", overflow="fold")
            for shelf in shelves[:limit]:
                table.add_row(
                    rich_escape(str(shelf.get("institution") or "-")),
                    rich_escape(str(shelf.get("shelfNumber") or "-")),
                    rich_escape(", ".join(str(value) for value in (shelf.get("place"), shelf.get("country")) if value) or "-"),
                    rich_escape(str(shelf.get("contentOverview") or shelf.get("leaves") or "-")),
                )
            console.print(table)

        coverage = payload.get("coverage") or {}
        refs = coverage.get("poc_references") or []
        if refs:
            console.print(Panel(
                rich_escape("  ·  ".join(str(ref) for ref in refs[:limit])),
                title=f"Mapped references · {coverage.get('poc_reference_count', len(refs))}",
                border_style="ui.border",
            ))
        samples = payload.get("samples") or []
        if samples:
            table = Table(title="Sample readings", border_style="ui.border", expand=True)
            table.add_column("Reference", style="verse.ref", no_wrap=True)
            table.add_column("Reading", style="source.text", overflow="fold")
            table.add_column("Flags", style="warning", overflow="fold")
            for sample in samples[:limit]:
                table.add_row(
                    rich_escape(str(sample.get("reference") or "-")),
                    rich_escape(str(sample.get("plain") or sample.get("display") or "-")),
                    rich_escape(", ".join(sample.get("flags") or []) or "-"),
                )
            console.print(table)
        for link in external.get("links") or []:
            console.print(f"[ui.meta]{rich_escape(str(link.get('label', 'External resource')))}: {rich_escape(str(link.get('url', '')))}[/]")
        for note in payload.get("notes") or []:
            console.print(f"[ui.meta]{rich_escape(str(note))}[/]")
        return True

    def display_manuscript(self, query, limit=10):
        if limit is None:
            limit = 10
        path, reference = self.manuscript_verse_path(query)
        if path:
            payload = self.load_manuscript_asset(path)
            if payload:
                return self.render_manuscript_verse(payload, limit=min(max(limit, 1), 50))
            console.print(f"[warning]No manuscript shard is available for {reference}.[/]")
            if getattr(self, "_manuscript_error", None):
                console.print("[ui.meta]The local cache was empty and Lex Web could not be reached.[/]")
            return False

        manifest = self.load_manuscript_asset("witnesses-profiles-manifest.json")
        key = re.sub(r"^ga\s*", "", query.strip(), flags=re.IGNORECASE).lower()
        profile_path = (manifest or {}).get("manuscripts", {}).get(key)
        if not profile_path:
            console.print(f"[warning]No manuscript profile matches {rich_escape(query)}. Try P66, 1Qisaa, WLC, or a Bible reference.[/]")
            return False
        payload = self.load_manuscript_asset(profile_path)
        if not payload:
            console.print(f"[warning]The manuscript profile for {rich_escape(query)} could not be loaded.[/]")
            return False
        if limit is None:
            limit = 10
        return self.render_manuscript_profile(payload, limit=min(max(limit, 1), 50))

    def display_strongs_howto(self):
        md = """
# Strong's Lookup

Find Strong's entries by number, transliteration, or English gloss. Number
lookups also show reverse verse usage from the local ESV interlinear index.

*   `lex strongs love`
*   `lex strongs word`
*   `lex strongs God`
*   `lex G3056`

## Reverse Strong's

*   `lex strongs G3056`
*   `lex strongs H0430`
*   `lex -B esv strongs G3056`
*   `lex -B nasb strongs G3056`

Reverse Strong's is indexed by ESV interlinear tags. Other English Bible
versions display the same verse locations with that version's verse text.

## More Results

*   `lex strongs G3056 --page 2`
*   `lex strongs G3056 --limit 25`
*   `lex strongs G3056 --page 3 --limit 25`
*   `lex strongs G3056 --all`

The default view keeps the lexicon entry readable and shows the first page of
verse usage. Use paging for normal browsing; use `--all` only when you want the
full concordance list in the terminal.
"""
        console.print(Panel(Markdown(md), title="🔤 Strong's Lookup", border_style="ui.border", expand=False))

    def display_web_howto(self):
        md = """
# Verse Web

Build a compact verse-centered cross-reference view.

## Usage

*   `lex web John 3:16`
*   `lex web Romans 8:28`
*   `lex -B nasb web John 3:16`
*   `lex web John 3:16 --limit 20`

Verse web uses local Treasury of Scripture Knowledge links and displays verse
text from the active Bible version when available.

## Export

*   `lex export "John 3:16" --mode web --format pdf`
*   `lex export "John 3:16" --mode web --format docx`
"""
        console.print(Panel(Markdown(md), title="🕸️ Verse Web", border_style="ui.border", expand=False))

    # -----------------------------------------------------------------------
    # Bible reading and navigation rendering
    # -----------------------------------------------------------------------
    def format_display_ref(self, db_ref):
        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return db_ref
        return f"{parts['book']} {parts['chapter']}:{parts['verse']}"

    def display_read_nav(self, book, chap, verse=None):
        ref = f"{book} {chap}:{verse}" if verse else f"{book} {chap}"
        study_ref = f"{book} {chap}:{verse or 1}"
        console.print(fill_terminal_row(f"lex --prev  |  lex --next  |  lex study {study_ref}  |  lex export {ref}", "ui.meta"))

    def should_animate(self, animate):
        if animate is not None:
            return animate
        return console.is_terminal and not os.environ.get("NO_COLOR")

    def render_verse_context(self, rows, target_ref, book, chap, verse):
        body = Text()
        for _, ref, text in rows:
            parts = self.parse_reference_parts(ref)
            verse_no = str(parts["verse"]) if parts else self.format_display_ref(ref)
            is_target = ref == target_ref
            marker = ">" if is_target else " "
            label_style = "verse.marker" if is_target else "verse.ref.muted"
            text_style = "verse.text.focus" if is_target else "verse.text.muted"
            body.append(f"{marker} {verse_no.rjust(3)} ", style=label_style)
            body.append(f"{self.clean_text(text)}\n", style=text_style)
        console.print(
            Panel(
                body,
                title=f"📖 {book} {chap}:{verse}",
                subtitle="context",
                border_style="verse.border",
                padding=(1, 2),
            )
        )
        self.display_read_nav(book, chap, verse)

    def render_chapter(self, rows, book, chap):
        body = Text()
        for ref, text in rows:
            parts = self.parse_reference_parts(ref)
            verse_no = str(parts["verse"]) if parts else self.format_display_ref(ref)
            body.append(f"{verse_no.rjust(3)} ", style="verse.ref")
            body.append(f"{self.clean_text(text)}\n\n", style="verse.text")
        console.print(
            Panel(
                body,
                title=f"📖 {book} {chap}",
                subtitle=f"{len(rows)} verses",
                border_style="verse.border",
                padding=(1, 2),
            )
        )
        self.display_read_nav(book, chap)

    def display_verse(self, query, interlinear=False, animate=None):
        ref_norm, book, chap, verse, v_end = self.normalize_ref(query)
        if not ref_norm:
            return False

        # Ensure we use the DB-specific book name in the LIKE query
        db_book = self.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)

        if v_end:
            # Handle range
            start_ref = f"{self.bible_prefix}:{db_book}:{chap}:{verse}"
            end_ref = f"{self.bible_prefix}:{db_book}:{chap}:{v_end}"
            res = self.bible_db.query(
                """
                SELECT reference, text
                FROM bible
                WHERE id >= (SELECT id FROM bible WHERE reference = ? LIMIT 1)
                  AND id <= (SELECT id FROM bible WHERE reference = ? LIMIT 1)
                ORDER BY id
                """,
                (start_ref, end_ref)
            )
            if res:
                self.render_chapter(res, book, f"{chap}:{verse}-{v_end}")
                return True

        if verse:
            res = self.bible_db.query(
                "SELECT MIN(id), reference, text FROM bible WHERE reference LIKE ? GROUP BY reference LIMIT 1",
                (f"%:{db_book}:{chap}:{verse}",)
            )
        else:
            res = self.bible_db.query(
                """
                SELECT reference, text
                FROM bible
                WHERE id IN (
                    SELECT MIN(id)
                    FROM bible
                    WHERE reference LIKE ? AND reference NOT LIKE '%:0'
                    GROUP BY reference
                )
                ORDER BY id
                """,
                (f"%:{db_book}:{chap}:%",)
            )
        if res:
            if verse:
                target_id, ref, text = res[0]
                target_parts = self.parse_reference_parts(ref)
                context_ids = []
                current = ref
                prev2 = self.get_navigation_reference(current, "prev")
                prev1 = self.get_navigation_reference(prev2, "prev") if prev2 else None
                next1 = self.get_navigation_reference(current, "next")
                next2 = self.get_navigation_reference(next1, "next") if next1 else None
                for candidate in [prev1, prev2, current, next1, next2]:
                    if candidate:
                        candidate_parts = self.parse_reference_parts(candidate)
                        if target_parts and candidate_parts and candidate_parts["book"] != target_parts["book"]:
                            continue
                        row = self.bible_db.query(
                            "SELECT MIN(id), reference, text FROM bible WHERE reference = ? GROUP BY reference",
                            (candidate,)
                        )
                        if row:
                            context_ids.append(row[0])
                self.render_verse_context(context_ids, ref, book, chap, verse)
                if interlinear:
                    self.display_study(ref, animate=animate, context=False)
                self.save_history(ref)
            else:
                self.render_chapter(res, book, chap)
                self.save_history(f"{book} {chap}")
            return True
        return False
    def display_verse_web(self, query, limit=12):
        ref_norm, book, chap, verse, v_end = self.normalize_ref(query)
        if not ref_norm:
            return False
        if not verse:
            console.print("[warning]Verse web needs a single verse, e.g. lex web John 3:16[/]")
            return False
        rows = self.bible_db.query(
            "SELECT MIN(id), reference, text FROM bible WHERE reference LIKE ? GROUP BY reference LIMIT 1",
            (f"%:{book}:{chap}:{verse}",)
        )
        if not rows:
            return False
        _, db_ref, verse_text = rows[0]
        clean_verse = self.clean_text(verse_text)
        refs = self.get_tsk_crossrefs(db_ref)[:max(1, min(limit, 24))]

        center = Text()
        center.append(f"{book} {chap}:{verse}\n", style="verse.ref")
        center.append(clean_verse, style="text.strong")

        console.print(
            Panel(
                Align.center(center),
                title="✦ Scripture Web ✦",
                subtitle="ranked local TSK connections",
                border_style="verse.border",
                padding=(1, 2),
            )
        )

        if not refs:
            console.print("[warning]No local cross-reference links found for this verse.[/]")
            return True

        table = Table(title="Major Connections", box=None, expand=True)
        table.add_column("Rank", style="dim", justify="right", no_wrap=True)
        table.add_column("Link", style="verse.ref", no_wrap=True)
        table.add_column("Weight", style="bold cyan", justify="right", no_wrap=True)
        table.add_column("Text", style="verse.text", overflow="fold")
        for idx, (to_ref, votes) in enumerate(refs, 1):
            text = self.get_crossref_text(to_ref)
            table.add_row(str(idx), self.format_tsk_display_ref(to_ref), str(votes), text or "")
        console.print(table)

        spark = Text()
        for idx, (to_ref, votes) in enumerate(refs[:8], 1):
            if idx > 1:
                spark.append("  ", style="dim")
            spark.append("●", style="gold3" if idx == 1 else "cyan")
            spark.append(f" {self.format_tsk_display_ref(to_ref)}", style="dim")
        console.print(Panel(spark, title="Connection Trail", border_style="ui.border"))
        console.print(f"[dim]Open a link: lex read <ref>  |  Read top 10 refs: lex read all  |  Study center: lex study {book} {chap}:{verse}[/]")
        self.save_history(db_ref)
        return True

    # -----------------------------------------------------------------------
    # Study mode: source text, interlinear rows, lexicons, and TSK links
    # -----------------------------------------------------------------------
    def lookup_lexicon_entry(self, strongs_id):
        short_key, strongs_db_key, step_key = self.normalize_strongs_key(strongs_id)
        interlinear = self.get_interlinear_strongs().get(short_key) if short_key else None
        step = self.get_step_greek().get(step_key) if strongs_id.lower().startswith("g") else self.get_step_hebrew().get(step_key)
        db = self.strongs_db.query("SELECT number, word, pronunciation, definition FROM strongs WHERE number = ?", (strongs_db_key,)) if strongs_db_key else []
        return {
            "interlinear": interlinear,
            "step": step,
            "db": db[0] if db else None,
        }

    def extract_english_glosses(self, entry):
        if not entry:
            return []
        raw = entry.get("r", "")
        if "|English:" not in raw:
            return []
        english = raw.split("|English:", 1)[1]
        glosses = []
        for part in english.split(","):
            gloss = part.strip().lower()
            if gloss and gloss != "misc":
                glosses.append(gloss)
        return glosses

    def parse_interlinear_token(self, token):
        parts = token.split("|")
        while len(parts) < 10:
            parts.append("")
        strongs = parts[3].upper() if parts[3] else ""
        try:
            source_order = int(parts[0])
        except ValueError:
            source_order = None
        surface = parts[6]
        if surface in {"→", "←"}:
            surface = ""
        return {
            "source_order": source_order,
            "strongs": strongs,
            "morph": parts[4],
            "english": parts[5],
            "surface": surface,
            "translit": parts[7],
            "lemma": parts[8],
            "lemma_translit": parts[9],
            "gloss": parts[10] if len(parts) > 10 else "",
        }

    def detect_source_language(self, parsed_tokens):
        codes = [token["strongs"] for token in parsed_tokens if token["strongs"]]
        if any(code.startswith("G") for code in codes):
            return "Greek"
        if any(code.startswith("H") for code in codes):
            return "Hebrew / Aramaic"
        if any(re.search(r"[\u0590-\u05ff]", token["surface"]) for token in parsed_tokens):
            return "Hebrew / Aramaic"
        return "Source Text"

    def display_source_text(self, parsed_tokens):
        source_tokens = sorted(
            [token for token in parsed_tokens if token["surface"]],
            key=lambda token: token["source_order"] if token["source_order"] is not None else 9999,
        )
        source_words = [token["surface"] for token in source_tokens]
        if not source_words:
            return
        translit_words = [token["translit"] for token in source_tokens if token["translit"]]
        body = Text()
        body.append(" ".join(source_words), style="source.text")
        if translit_words:
            body.append("\n\n", style="ui.meta")
            body.append(" ".join(translit_words), style="source.translit")
        console.print(
            Panel(
                body,
                title=f"🔡 {self.detect_source_language(parsed_tokens)}",
                border_style="source.border",
                padding=(1, 2),
            )
        )

    def get_lxx_book_code(self, book):
        canon_book = self.reverse_canon_map.get(book, book)
        if canon_book == "Psalm":
            canon_book = "Psalms"
        return LXX_BOOK_CODES.get(canon_book)

    def get_lxx_tokens(self, db_ref):
        if not self.lxx_db:
            return []
        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return []
        book_code = self.get_lxx_book_code(parts["book"])
        if not book_code:
            return []
        try:
            rows = self.lxx_db.query(
                """
                SELECT
                    t.word_num,
                    t.text,
                    t.lemma,
                    t.strong,
                    t.morph,
                    t.pos,
                    t.gloss,
                    t.head,
                    t.dependency,
                    m.strong AS candidate_strong,
                    m.confidence AS candidate_confidence,
                    m.occurrence_count AS candidate_count,
                    m.lemma_token_count AS candidate_total,
                    m.lexicon_source AS candidate_source
                FROM lxx_text t
                LEFT JOIN lxx_lemma_strong_map m
                  ON m.book = t.book
                 AND m.lemma = t.lemma
                 AND m.confidence = (
                    SELECT MAX(m2.confidence)
                    FROM lxx_lemma_strong_map m2
                    WHERE m2.book = t.book
                      AND m2.lemma = t.lemma
                 )
                WHERE t.book = ? AND t.chapter = ? AND t.verse = ?
                ORDER BY t.word_num
                """,
                (book_code, parts["chapter"], parts["verse"]),
            )
        except sqlite3.Error:
            return []
        tokens = []
        for (
            word_num, text, lemma, strong, morph, pos, gloss, head, dependency,
            candidate_strong, candidate_confidence, candidate_count,
            candidate_total, candidate_source,
        ) in rows:
            tokens.append({
                "source_order": word_num,
                "surface": text or "",
                "lemma": lemma or "",
                "strongs": strong or "",
                "candidate_strongs": candidate_strong or "",
                "candidate_confidence": candidate_confidence or 0,
                "candidate_count": candidate_count or 0,
                "candidate_total": candidate_total or 0,
                "candidate_source": candidate_source or "",
                "morph": morph or "",
                "pos": pos or "",
                "gloss": gloss or "",
                "head": head,
                "dependency": dependency or "",
            })
        return tokens

    def describe_lxx_coverage(self, tokens):
        if not tokens:
            return "no parsed LXX rows"
        total = len(tokens)
        strongs_count = sum(1 for token in tokens if token["strongs"])
        candidate_count = sum(1 for token in tokens if not token["strongs"] and token.get("candidate_strongs"))
        morph_count = sum(1 for token in tokens if token["morph"])
        labels = []
        if strongs_count == 0:
            labels.append("Strong's unavailable")
        elif strongs_count < total:
            labels.append(f"Strong's partial {strongs_count}/{total}")
        if candidate_count:
            labels.append(f"candidate Strong's {candidate_count}/{total}")
        if morph_count == 0:
            labels.append("morphology unavailable")
        elif morph_count < total:
            labels.append(f"morphology partial {morph_count}/{total}")
        return "; ".join(labels) if labels else "parsed tokens complete"

    def display_lxx_study(self, db_ref, animate=None):
        tokens = self.get_lxx_tokens(db_ref)
        if not tokens:
            return False

        self.pause_study_section(animate)
        source_words = [token["surface"] for token in tokens if token["surface"]]
        if source_words:
            console.print(
                Panel(
                    Text(" ".join(source_words), style="source.text"),
                    title="LXX Greek",
                    subtitle=f"parsed Septuagint layer | {self.describe_lxx_coverage(tokens)}",
                    border_style="source.border",
                    padding=(1, 2),
                )
            )

        table = Table(
            title=f"LXX Interlinear: {self.format_display_ref(db_ref)}",
            box=None,
            expand=True,
            pad_edge=False,
        )
        table.add_column("#", style="dim", justify="right", no_wrap=True, width=3)
        table.add_column("Greek", style="source.text", overflow="fold", ratio=3)
        table.add_column("Lemma", style="lexicon.word", overflow="fold", ratio=3)
        table.add_column("Gloss", style="text", overflow="fold", ratio=3)
        table.add_column("Morph", style="interlinear.strongs", overflow="fold", ratio=2)
        table.add_column("Syntax", style="dim", overflow="fold", ratio=2)
        for token in tokens[:30]:
            strongs = token["strongs"]
            if not strongs and token.get("candidate_strongs"):
                strongs = f"{token['candidate_strongs']}?"

            morph_info = token["morph"] or (f"POS:{token['pos']}" if token["pos"] else "")
            display_morph = strongs or morph_info or "-"
            if strongs and morph_info:
                display_morph = f"{strongs} ({morph_info})"

            syntax = token["dependency"] or "-"
            if token["head"] is not None:
                syntax = f"{syntax} -> {token['head']}"

            table.add_row(
                str(token["source_order"]),
                token["surface"] or "-",
                token["lemma"] or "-",
                token["gloss"] or "-",
                display_morph,
                syntax,
            )
        console.print(table)

        strong_tokens = [token for token in tokens if token["strongs"]]
        if strong_tokens:
            narrow_notes = console.width < 88
            lex_table = Table(
                title="LXX Greek Lexicon Notes",
                box=None,
                expand=True,
                pad_edge=False,
            )
            lex_table.add_column("Strongs", style="lexicon.num", no_wrap=True, width=7)
            if narrow_notes:
                lex_table.add_column("Notes", overflow="fold", ratio=1)
            else:
                lex_table.add_column("Lemma", style="lexicon.word", overflow="fold", ratio=2)
                lex_table.add_column("Details", overflow="fold", ratio=8)
            seen = set()
            for token in strong_tokens:
                strongs = token["strongs"]
                if strongs in seen:
                    continue
                seen.add(strongs)
                entry = self.lookup_lexicon_entry(strongs)
                lemma = token["lemma"] or (entry["db"][1] if entry["db"] else "")
                pieces = []
                if token["morph"]:
                    pieces.append(token["morph"])
                if entry["step"]:
                    step_def = entry["step"].get("definition", "")
                    step_def = plain_lexicon_text(step_def)
                    pieces.append(study_note_excerpt(step_def))
                elif entry["interlinear"]:
                    pieces.append(study_note_excerpt(entry["interlinear"].get("d", "")))
                elif entry["db"]:
                    pieces.append(study_note_excerpt(entry["db"][3]))
                details = " | ".join(piece for piece in pieces if piece) or "-"
                if narrow_notes:
                    lex_table.add_row(strongs, study_lexicon_text(lemma or "-", details))
                else:
                    lex_table.add_row(strongs, rich_escape(lemma or "-"), rich_escape(details))
                if len(seen) >= 12:
                    break
            console.print(lex_table)
        candidate_tokens = [token for token in tokens if not token["strongs"] and token.get("candidate_strongs")]
        if candidate_tokens:
            lex_table = Table(
                title="LXX Candidate Strong's Notes",
                box=None,
                expand=True,
                pad_edge=False,
            )
            lex_table.add_column("Candidate", style="lexicon.num", no_wrap=True, width=9)
            lex_table.add_column("Lemma", style="lexicon.word", overflow="fold", ratio=2)
            lex_table.add_column("Evidence", overflow="fold", ratio=8)
            seen = set()
            for token in candidate_tokens:
                strongs = token["candidate_strongs"]
                key = (token["lemma"], strongs)
                if key in seen:
                    continue
                seen.add(key)
                entry = self.lookup_lexicon_entry(strongs)
                details = []
                if entry["step"]:
                    step_def = entry["step"].get("definition", "")
                    step_def = plain_lexicon_text(step_def)
                    details.append(step_def[:300])
                elif entry["interlinear"]:
                    details.append(entry["interlinear"].get("d", "")[:300])
                elif entry["db"]:
                    details.append(entry["db"][3][:300])
                if token["candidate_total"]:
                    details.append(
                        f"{token['candidate_count']}/{token['candidate_total']} lemma-token bridge matches"
                    )
                lex_table.add_row(
                    f"{strongs}?",
                    rich_escape(token["lemma"] or "-"),
                    rich_escape(" | ".join(detail for detail in details if detail) or "-"),
                )
                if len(seen) >= 12:
                    break
            console.print(lex_table)
        return True

    def display_study_tsk(self, db_ref, parsed_tokens):
        refs = self.get_tsk_crossrefs(db_ref)
        if not refs:
            return
        anchor_words = []
        seen_words = set()
        for token in parsed_tokens:
            word = token["english"] or token["gloss"] or token["lemma"] or token["surface"]
            word = word.strip(" ,.;:!?").lower()
            if len(word) < 3 or word in seen_words:
                continue
            seen_words.add(word)
            anchor_words.append(word)
            if len(anchor_words) >= 10:
                break
        table = Table(
            title="🔗 Treasury of Scripture Knowledge",
            box=None,
            expand=True,
            pad_edge=False,
        )
        table.add_column("Ref", style="verse.ref", no_wrap=True, ratio=2, min_width=10)
        table.add_column("Votes", style="dim", justify="right", no_wrap=True, width=5)
        table.add_column("Preview", overflow="fold", ratio=7)
        for to_ref, votes in refs:
            preview = self.get_crossref_preview(to_ref)
            table.add_row(self.format_tsk_display_ref(to_ref), str(votes), preview[:140] if preview else "")
        console.print(table)
        if anchor_words:
            console.print("[dim]Verse-level TSK links; local data has no per-word anchor. Key terms: {}[/]".format(", ".join(anchor_words)))

    def pause_study_section(self, animate):
        if self.should_animate(animate):
            time.sleep(0.16)

    def study_export_dir(self):
        path = os.path.expanduser("~/Documents/lex_exports/studies")
        os.makedirs(path, exist_ok=True)
        return path

    def study_export_filename(self, db_ref, ext):
        parts = self.parse_reference_parts(db_ref)
        label = self.format_display_ref(db_ref) if parts else db_ref
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", f"lex_study_{label}.{ext}").strip("_")
        return os.path.join(self.study_export_dir(), safe)

    def build_study_export_data(self, db_ref):
        row = self.resolve_interlinear_row(db_ref)
        if not row or not row.get("p"):
            return None
        parsed_tokens = [self.parse_interlinear_token(token) for token in row["p"]]
        parts = self.parse_reference_parts(db_ref)
        display_ref = self.format_display_ref(db_ref) if parts else db_ref
        verse_row = self.bible_db.query(
            "SELECT text FROM bible WHERE reference = ? ORDER BY id LIMIT 1",
            (db_ref,)
        )
        source_tokens = sorted(
            [token for token in parsed_tokens if token["surface"]],
            key=lambda token: token["source_order"] if token["source_order"] is not None else 9999,
        )
        lex_notes = []
        seen = set()
        for parsed in parsed_tokens:
            strongs = parsed["strongs"]
            if not strongs or strongs in seen:
                continue
            seen.add(strongs)
            entry = self.lookup_lexicon_entry(strongs)
            lemma = parsed["lemma"] or (entry["db"][1] if entry["db"] else "")
            pieces = []
            if parsed["morph"]:
                pieces.append(parsed["morph"])
            if entry["step"]:
                step_def = entry["step"].get("definition", "")
                step_def = plain_lexicon_text(step_def)
                pieces.append(step_def[:1000])
            elif entry["interlinear"]:
                pieces.append(entry["interlinear"].get("d", "")[:1000])
            elif entry["db"]:
                pieces.append(entry["db"][3][:1000])
            if entry["step"] and entry["step"].get("translit"):
                lemma = f"{lemma} ({entry['step']['translit']})"
            elif entry["db"]:
                lemma = f"{lemma} ({entry['db'][2]})"
            lex_notes.append({"strongs": strongs, "lemma": lemma or "-", "details": " | ".join(piece for piece in pieces if piece) or "-"})
            if len(lex_notes) >= 18:
                break
        tsk_refs = []
        for to_ref, votes in self.get_tsk_crossrefs(db_ref)[:24]:
            preview = self.get_crossref_preview(to_ref)
            tsk_refs.append({"reference": to_ref, "votes": votes, "preview": preview or ""})
        return {
            "db_ref": db_ref,
            "display_ref": display_ref,
            "verse": self.clean_text(verse_row[0][0]) if verse_row else "",
            "language": self.detect_source_language(parsed_tokens),
            "source": " ".join(token["surface"] for token in source_tokens),
            "transliteration": " ".join(token["translit"] for token in source_tokens if token["translit"]),
            "interlinear": parsed_tokens[:30],
            "lex_notes": lex_notes,
            "topical_refs": self.get_reverse_naves(db_ref),
            "tsk_refs": tsk_refs,
        }

    def export_study_docx(self, db_ref):
        try:
            from docx import Document
        except ImportError:
            console.print("[warning]DOCX export needs python-docx installed.[/]")
            return None
        data = self.build_study_export_data(db_ref)
        if not data:
            return None
        path = self.study_export_filename(db_ref, "docx")
        doc = Document()
        doc.add_heading(f"Lex Study: {data['display_ref']}", level=1)
        if data["verse"]:
            doc.add_paragraph(data["verse"])
        doc.add_heading(data["language"], level=2)
        if data["source"]:
            doc.add_paragraph(data["source"])
        if data["transliteration"]:
            doc.add_paragraph(data["transliteration"])
        doc.add_heading("Interlinear", level=2)
        table = doc.add_table(rows=1, cols=5)
        for cell, title in zip(table.rows[0].cells, ["English", "Source", "Lemma", "Code", "Gloss"]):
            cell.text = title
        for parsed in data["interlinear"]:
            row = table.add_row().cells
            row[0].text = parsed["english"] or "-"
            row[1].text = f"{parsed['surface']} ({parsed['translit']})" if parsed["surface"] else "-"
            row[2].text = f"{parsed['lemma']} ({parsed['lemma_translit']})" if parsed["lemma"] else "-"
            row[3].text = parsed["strongs"] or parsed["morph"] or "-"
            row[4].text = parsed["gloss"] or parsed["english"] or "-"
        doc.add_heading("Lexicon Notes", level=2)
        for note in data["lex_notes"]:
            doc.add_paragraph(f"{note['strongs']} - {note['lemma']}: {note['details']}")

        if data["topical_refs"]:
            doc.add_heading("Topical Associations (Nave's)", level=2)
            doc.add_paragraph(" • ".join(data["topical_refs"]))

        doc.add_heading("Treasury of Scripture Knowledge", level=2)
        for ref in data["tsk_refs"]:
            doc.add_paragraph(f"{ref['reference']} ({ref['votes']}): {ref['preview']}")
        doc.save(path)
        return path

    def export_study_pdf(self, db_ref):
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import SimpleDocTemplate, Spacer, Table as PdfTable
        except ImportError:
            console.print("[warning]PDF export needs reportlab installed.[/]")
            return None
        data = self.build_study_export_data(db_ref)
        if not data:
            return None
        path = self.study_export_filename(db_ref, "pdf")
        doc = SimpleDocTemplate(path, pagesize=letter, rightMargin=42, leftMargin=42, topMargin=42, bottomMargin=42)
        styles = getSampleStyleSheet()
        self.setup_pdf_styles(styles)
        story = [self.pdf_paragraph(f"Lex Study: {data['display_ref']}", styles["Title"])]
        if data["verse"]:
            story.extend([self.pdf_paragraph(data["verse"], styles["BodyText"]), Spacer(1, 10)])
        story.append(self.pdf_paragraph(data["language"], styles["Heading2"]))
        if data["source"]:
            source_style = styles["Hebrew"] if re.search(r"[\u0590-\u05ff]", data["source"]) and "Hebrew" in styles else styles["BodyText"]
            story.append(self.pdf_paragraph(data["source"], source_style))
        if data["transliteration"]:
            story.append(self.pdf_paragraph(data["transliteration"], styles["Italic"]))
        story.extend([Spacer(1, 10), self.pdf_paragraph("Interlinear", styles["Heading2"])])
        table_rows = [["English", "Source", "Lemma", "Code", "Gloss"]]
        for parsed in data["interlinear"]:
            table_rows.append([
                self.pdf_paragraph(parsed["english"] or "-", styles["BodyText"]),
                self.pdf_paragraph(f"{parsed['surface']} ({parsed['translit']})" if parsed["surface"] else "-", styles["Hebrew"] if parsed["surface"] and re.search(r"[\u0590-\u05ff]", parsed["surface"]) and "Hebrew" in styles else styles["BodyText"]),
                self.pdf_paragraph(f"{parsed['lemma']} ({parsed['lemma_translit']})" if parsed["lemma"] else "-", styles["Hebrew"] if parsed["lemma"] and re.search(r"[\u0590-\u05ff]", parsed["lemma"]) and "Hebrew" in styles else styles["BodyText"]),
                self.pdf_paragraph(parsed["strongs"] or parsed["morph"] or "-", styles["BodyText"]),
                self.pdf_paragraph(parsed["gloss"] or parsed["english"] or "-", styles["BodyText"]),
            ])
        story.append(PdfTable(table_rows, repeatRows=1))
        story.append(self.pdf_paragraph("Lexicon Notes", styles["Heading2"]))
        for note in data["lex_notes"]:
            story.append(self.pdf_paragraph(f"{note['strongs']} - {note['lemma']}: {note['details']}", styles["BodyText"]))

        if data["topical_refs"]:
            story.append(self.pdf_paragraph("Topical Associations (Nave's)", styles["Heading2"]))
            story.append(self.pdf_paragraph(" • ".join(data["topical_refs"]), styles["BodyText"]))

        story.append(self.pdf_paragraph("Treasury of Scripture Knowledge", styles["Heading2"]))
        for ref in data["tsk_refs"]:
            story.append(self.pdf_paragraph(f"{ref['reference']} ({ref['votes']}): {ref['preview']}", styles["BodyText"]))
        doc.build(story)
        return path

    def prompt_study_export(self, db_ref):
        while True:
            self.render_action_bar(
                "Export",
                [
                    ("d", "DOCX study packet"),
                    ("f", "PDF study packet"),
                    ("p", "PPTX verse slide"),
                    ("o", "open studies folder"),
                    ("q", "back"),
                ],
            )
            action = ask("Export action", choices=["d", "f", "p", "o", "q"], default="q").lower()
            if action == "q":
                return
            if action == "o":
                self.open_exports_folder(self.study_export_dir())
                continue

            if action == "d":
                path = self.export_study_docx(db_ref)
            elif action == "f":
                path = self.export_study_pdf(db_ref)
            else:
                path = self.export_study_pptx(db_ref)
            if path:
                self.open_export(path)
                return

    def prompt_bulk_export(self, refs_str, mode):
        # Define supported formats per mode
        mode_formats = {
            "read": {"i": ("png", "PNG"), "p": ("pptx", "PPTX")},
            "study": {"f": ("pdf", "PDF"), "d": ("docx", "DOCX")},
            "web": {"f": ("pdf", "PDF"), "d": ("docx", "DOCX")},
        }
        supported = mode_formats.get(mode, {})

        # Build menu content
        menu_items = [Text("Select export format:"), Text("")]
        for key, (_, label) in supported.items():
            menu_items.append(Text(f"{key} - {label}"))
        menu_items.extend([Text(""), Text("q - Quit")])

        console.print(Panel(
            Group(*menu_items),
            title=f"Export Format ({mode.capitalize()})",
            border_style="cyan",
            expand=False
        ))

        choices = list(supported.keys()) + ["q"]
        action = ask("Format", choices=choices, default="q").lower()

        if action == "q":
            return

        fmt = supported[action][0]

        ratio = "16:9"
        if fmt == "png":
            console.print(Panel(
                Group(
                    Text("Select PNG aspect ratio:"),
                    Text(""),
                    Text("1 - 16:9 (Letterboxed)"),
                    Text("2 - 1:1 (Square)"),
                ),
                title="PNG Ratio",
                border_style="cyan",
                expand=False
            ))
            ratio_action = ask("Ratio", choices=["1", "2"], default="1")
            ratio = "16:9" if ratio_action == "1" else "1:1"

        theme = "auto"
        if fmt in ["png", "pptx"]:
            console.print(Panel(
                Group(
                    Text("Select export theme:"),
                    Text(""),
                    Text("1 - Light"),
                    Text("2 - Dark"),
                ),
                title="Export Theme",
                border_style="cyan",
                expand=False
            ))
            theme_action = ask("Theme", choices=["1", "2"], default="1")
            theme = "light" if theme_action == "1" else "dark"

        self.handle_bulk_export(refs_str, mode=mode, format=fmt, ratio=ratio, theme=theme)

    def prompt_study_actions(self, db_ref):
        current_ref = db_ref
        while True:
            self.render_action_bar(
                "Study Actions",
                [
                    ("n / p", "next or previous verse"),
                    ("r", "read context"),
                    ("w", "verse web"),
                    ("e", "export"),
                    ("q", "done"),
                ],
            )
            action = ask("Study action", choices=["n", "p", "r", "w", "e", "q"], default="q").lower()
            if action == "q":
                return
            if action == "e":
                self.prompt_study_export(current_ref)
                continue
            if action == "r":
                self.display_verse(self.format_display_ref(current_ref))
                continue
            if action == "w":
                self.display_verse_web(self.format_display_ref(current_ref))
                continue
            next_ref = self.get_navigation_reference(current_ref, "next" if action == "n" else "prev")
            if next_ref:
                current_ref = next_ref
                self.display_study(current_ref, actions=False)

    def display_study_query(self, query, animate=None):
        ref_norm, book, chap, verse, v_end = self.normalize_ref(query)
        if not ref_norm:
            return False

        # Ensure we use the DB-specific book name in the LIKE query
        db_book = self.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)

        # Default to verse 1 if not specified
        v_num = verse or "1"

        res = self.bible_db.query(
            "SELECT MIN(id), reference, text FROM bible WHERE reference LIKE ? GROUP BY reference LIMIT 1",
            (f"%:{db_book}:{chap}:{v_num}",)
        )
        if res:
            target_id, ref, text = res[0]
            self.display_study(ref, animate=animate)
            self.save_history(ref)
            return True
        return False

    def display_study_context(self, db_ref):
        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return

        prev2 = None
        prev1 = self.get_navigation_reference(db_ref, "prev")
        if prev1:
            prev2 = self.get_navigation_reference(prev1, "prev")
        next1 = self.get_navigation_reference(db_ref, "next")
        next2 = self.get_navigation_reference(next1, "next") if next1 else None

        rows = []
        for candidate in [prev2, prev1, db_ref, next1, next2]:
            if not candidate:
                continue
            candidate_parts = self.parse_reference_parts(candidate)
            if candidate_parts and candidate_parts["book"] != parts["book"]:
                continue
            row = self.bible_db.query(
                "SELECT MIN(id), reference, text FROM bible WHERE reference = ? GROUP BY reference",
                (candidate,)
            )
            if row:
                rows.append(row[0])

        if rows:
            self.render_verse_context(
                rows,
                db_ref,
                parts["book"],
                parts["chapter"],
                parts["verse"],
            )

    def find_source_variant_label(self, book, chapter, verse):
        for start_book, start_ch, start_v, end_book, end_ch, end_v, label in SOURCE_VARIANT_RANGES:
            if book not in {start_book, end_book}:
                continue
            if start_book == end_book:
                if book == start_book and (start_ch, start_v) <= (chapter, verse) <= (end_ch, end_v):
                    return label
                continue
            if book == start_book and chapter == start_ch and verse >= start_v:
                return label
            if book == end_book and chapter == end_ch and verse <= end_v:
                return label
        return None

    def resolve_study_source_route(self, db_ref):
        parts = self.parse_reference_parts(db_ref)
        if not parts:
            return None
        if parts["version"] == "esv":
            return {
                "source_ref": db_ref,
                "target_base": "ESV interlinear",
                "confidence": "direct",
                "status": "direct",
                "label": None,
                "warning": None,
            }
        if parts["version"] != "gen":
            return None

        canon_book = self.reverse_canon_map.get(parts["book"], parts["book"])
        book_for_group = "Psalms" if canon_book == "Psalm" else canon_book
        if book_for_group in PROTESTANT_OT_BOOKS:
            target_base = "Masoretic Hebrew / Aramaic tradition"
        elif book_for_group in PROTESTANT_NT_BOOKS:
            target_base = "Textus Receptus / Reformation Greek tradition"
        else:
            return {
                "source_ref": None,
                "target_base": "unmapped",
                "confidence": "unmapped",
                "status": "unmapped",
                "label": "Geneva source layer: unmapped",
                "warning": "This Geneva book is readable here, but Lex does not yet have a selected source-language study layer for it.",
            }

        source_ref = f"esv:{canon_book}:{parts['chapter']}:{parts['verse']}"
        variant_label = self.find_source_variant_label(canon_book, parts["chapter"], parts["verse"])
        if variant_label:
            return {
                "source_ref": source_ref,
                "target_base": target_base,
                "confidence": "variant/proxy",
                "status": "variant",
                "label": f"Geneva source target: {target_base}",
                "warning": (
                    f"{variant_label}: Geneva/TR tradition includes this unit, while many modern critical editions "
                    "omit or bracket it. Any local interlinear row shown below is a labeled proxy, not Geneva's textual authority."
                ),
            }
        return {
            "source_ref": source_ref,
            "target_base": target_base,
            "confidence": "proxy",
            "status": "proxy",
            "label": f"Geneva source target: {target_base}",
            "warning": "Local interlinear data is used as a proxy for now; it is not being treated as Geneva's textual authority.",
        }

    def display_source_route_notice(self, route):
        if not route or not route.get("label"):
            return
        body = Text()
        body.append(f"{route['label']}\n", style="text.strong")
        body.append(f"Confidence: {route['confidence']}", style="ui.meta")
        warning = route.get("warning")
        if warning:
            body.append("\n\n", style="ui.meta")
            body.append(warning, style="warning")
        console.print(Panel(body, title="Source Path", border_style="warning", padding=(1, 2)))

    def display_study(self, db_ref, animate=None, actions=None, context=True):
        parts = self.parse_reference_parts(db_ref)
        if parts and parts["version"] in WORDTAG_EDITIONS:
            return self.display_wordtag_study(db_ref, parts, actions=actions, context=context)
        if parts and parts["version"] == "lxx":
            if self.display_lxx_study(db_ref, animate=animate):
                return True
            console.print(Panel("No local LXX study data found for this verse.", border_style="warning"))
            return False

        if parts and parts["version"] == "vulg":
            if self.latin_db and self.display_vulgate_study(db_ref, animate=animate):
                return True
            console.print(Panel("Vulgate text loaded. Latin semantic tagging available from latin.db.", border_style="info"))
            # Fall through to basic read view with Latin support

        route = self.resolve_study_source_route(db_ref)
        if parts and parts["version"] not in ("esv", "vulg") and not route:
            console.print(Panel(
                f"Interlinear study data is only available for ESV and Vulgate right now.\n\n"
                f"Read view is using {parts['version'].upper()}; run `lex study {parts['book']} {parts['chapter']}:{parts['verse']}` without `-v {parts['version']}` for the ESV interlinear packet.",
                border_style="warning"
            ))
            return False
        study_ref = route["source_ref"] if route and route.get("source_ref") else db_ref
        if route and not route.get("source_ref"):
            if context:
                self.display_study_context(db_ref)
            self.display_source_route_notice(route)
            return False

        row = self.resolve_interlinear_row(study_ref)

        if not row or not row.get("p"):
            console.print(Panel(missing_interlinear_message(), border_style="warning"))
            return False
        parsed_tokens = [self.parse_interlinear_token(token) for token in row["p"]]
        if context:
            self.display_study_context(db_ref)
        self.display_source_route_notice(route)
        self.pause_study_section(animate)
        self.display_source_text(parsed_tokens)
        self.pause_study_section(animate)
        table_title = f"🔤 Study: {db_ref}"
        if study_ref != db_ref:
            table_title = f"🔤 Study: {db_ref} via {study_ref}"
        if console.width < 88:
            verse_table = Table(
                title=table_title,
                box=None,
                expand=True,
                pad_edge=False,
            )
            verse_table.add_column("#", style="dim", justify="right", no_wrap=True, width=3)
            verse_table.add_column("Token", style="text.strong", overflow="fold", ratio=2, min_width=10)
            verse_table.add_column("Analysis", overflow="fold", ratio=6, min_width=28)
            for idx, parsed in enumerate(parsed_tokens[:30], start=1):
                verse_table.add_row(
                    str(idx),
                    parsed["english"] or "•",
                    study_analysis_text(parsed),
                )
        else:
            verse_table = Table(
                title=table_title,
                box=None,
                expand=True,
                pad_edge=False,
            )
            verse_table.add_column("Eng", style="text.strong", overflow="fold", ratio=2)
            verse_table.add_column("Src", style="source.text", overflow="fold", ratio=3)
            verse_table.add_column("Lemma", style="lexicon.word", overflow="fold", ratio=3)
            verse_table.add_column("Code", style="interlinear.strongs", no_wrap=True, width=6)
            verse_table.add_column("Gloss", style="text", overflow="fold", ratio=2)
            for parsed in parsed_tokens[:30]:
                code = parsed["strongs"] or parsed["morph"] or "-"
                gloss = parsed["gloss"] or parsed["english"] or "-"
                verse_table.add_row(
                    parsed["english"] or "•",
                    f"{parsed['surface']} ({parsed['translit']})" if parsed["surface"] else "•",
                    f"{parsed['lemma']} ({parsed['lemma_translit']})" if parsed["lemma"] else "•",
                    code,
                    gloss,
                )
        console.print(verse_table)

        self.pause_study_section(animate)
        narrow_notes = console.width < 88
        lex_table = Table(
            title="📚 Lexicon Notes",
            box=None,
            expand=True,
            pad_edge=False,
        )
        lex_table.add_column("Strongs", style="lexicon.num", no_wrap=True, width=7)
        if narrow_notes:
            lex_table.add_column("Notes", overflow="fold", ratio=1)
        else:
            lex_table.add_column("Lemma", style="lexicon.word", overflow="fold", ratio=2)
            lex_table.add_column("Details", overflow="fold", ratio=8)
        seen = set()
        for parsed in parsed_tokens:
            strongs = parsed["strongs"]
            if not strongs or strongs in seen:
                continue
            seen.add(strongs)
            entry = self.lookup_lexicon_entry(strongs)
            lemma = parsed["lemma"] or (entry["db"][1] if entry["db"] else "")
            pieces = []
            if parsed["morph"]:
                pieces.append(parsed["morph"])
            if entry["step"]:
                step_def = entry["step"].get("definition", "")
                step_def = plain_lexicon_text(step_def)
                pieces.append(study_note_excerpt(step_def))
            elif entry["interlinear"]:
                pieces.append(study_note_excerpt(entry["interlinear"].get("d", "")))
            elif entry["db"]:
                pieces.append(study_note_excerpt(entry["db"][3]))
            if entry["step"] and entry["step"].get("translit"):
                lemma = f"{lemma} ({entry['step']['translit']})"
            elif entry["db"]:
                lemma = f"{lemma} ({entry['db'][2]})"
            details = " | ".join(piece for piece in pieces if piece) or "-"
            if narrow_notes:
                lex_table.add_row(strongs, study_lexicon_text(lemma or "-", details))
            else:
                lex_table.add_row(strongs, rich_escape(lemma or "-"), rich_escape(details))
            if len(seen) >= 12:
                break
        console.print(lex_table)

        topical_refs = self.get_reverse_naves(db_ref)
        if topical_refs:
            self.pause_study_section(animate)
            topics_text = Text()
            for idx, topic in enumerate(topical_refs):
                if idx > 0:
                    topics_text.append("  •  ", style="dim")
                topics_text.append(topic, style="dict.topic")
            console.print(Panel(topics_text, title="🏷️ Topical Associations (Nave's)", border_style="ui.border"))

        self.pause_study_section(animate)
        self.display_study_tsk(study_ref, parsed_tokens)
        use_actions = (console.is_terminal and stdin_is_interactive()) if actions is None else actions
        if use_actions:
            self.prompt_study_actions(db_ref)
        return True

    def wordtag_rows_for_ref(self, db_ref):
        parts = self.parse_reference_parts(db_ref)
        if not parts or parts["version"] not in WORDTAG_EDITIONS:
            return None
        rows = self.bible_db.query("SELECT text FROM bible WHERE reference = ? LIMIT 1", (db_ref,))
        return lookup_wordtags(parts["version"], db_ref, rows[0][0]) if rows else None

    def render_wordtag_table(self, db_ref, tagged, title=None):
        source = read_step_source_verse(db_ref)
        projected = project_step_tokens(tagged, source)
        table = Table(box=box.SIMPLE, show_header=True, header_style="bold", expand=True)
        table.add_column("Word", style="text", overflow="fold", ratio=2)
        table.add_column("Greek / Hebrew · STEP", style="interlinear.translit", overflow="fold", ratio=2)
        table.add_column("Strong's", style="interlinear.strongs", overflow="fold", ratio=2)
        narrow = console.width < 88
        if not narrow:
            table.add_column("Lemma", style="lexicon.word", overflow="fold", ratio=2)
        table.add_column("Gloss", style="text", overflow="fold", ratio=3)
        if not narrow:
            table.add_column("Translit", style="interlinear.translit", overflow="fold", ratio=2)
        lexicon_cache = {}
        for words, numbers, _tier, source_tokens in projected:
            word = " ".join(words)
            lemmas, glosses, translits = [], [], []
            for number in numbers:
                if number not in lexicon_cache:
                    lexicon_cache[number] = self.lookup_lexicon_entry(number)
                entry = lexicon_cache[number]
                step = entry.get("step") or {}
                lemma = step.get("lemma") or (entry["db"][1] if entry.get("db") else "")
                gloss = step.get("gloss") or ""
                translit = step.get("translit") or ""
                if not gloss and entry.get("db"):
                    gloss = re.sub(r"<[^>]+>", "", entry["db"][3] or "").split(";")[0][:60]
                if lemma:
                    lemmas.append(lemma)
                if gloss:
                    glosses.append(gloss)
                if translit:
                    translits.append(translit)
            source_lines = []
            for token in source_tokens or []:
                surface = token.get("surface") or ""
                translit = token.get("translit") or ""
                source_lines.append(surface + (f"\n{translit}" if translit else ""))
            cells = [word, " · ".join(source_lines), " ".join(numbers)]
            if not narrow:
                cells.append("; ".join(lemmas))
            cells.append("; ".join(glosses))
            if not narrow:
                cells.append("; ".join(translits))
            table.add_row(*cells)
        name = BIBLE_VERSIONS.get(self.bible_prefix, {}).get("name", self.bible_prefix.upper())
        title = title or f"🔤 Word Study: {self.format_display_ref(db_ref)} ({name})"
        if source:
            note = Text(
                f"Source forms and transliteration: STEPBible {source['corpus']} (CC BY 4.0). "
                "Strong's links are projected from CrossWire's KJV tags onto this edition; "
                "they do not establish exact word order or translation alignment.", style="dim",
            )
        else:
            note = Text(
                "STEP source forms are not installed for this verse. Strong's tags are projected "
                "from CrossWire's KJV module onto this edition.", style="dim",
            )
        console.print(Panel(Group(table, note), title=title, border_style="ui.border"))

    def display_wordtag_study(self, db_ref, parts, actions=None, context=True):
        if not os.path.isfile(WORDTAGS_DB_PATH):
            console.print(Panel("Word-tag data is not installed. Run `lex update` to install it.", border_style="warning"))
            return False
        tagged = self.wordtag_rows_for_ref(db_ref)
        if tagged is None:
            console.print(Panel(
                f"No aligned Strong's word tags are available for {self.format_display_ref(db_ref)}.",
                border_style="warning",
            ))
            return False
        if context:
            self.display_study_context(db_ref)
        self.render_wordtag_table(db_ref, tagged)
        tsk_tokens = [
            {"english": word, "gloss": "", "lemma": "", "surface": ""}
            for word, _numbers, _tier in tagged
        ]
        self.display_study_tsk(db_ref, tsk_tokens)
        topical_refs = self.get_reverse_naves(db_ref)
        if topical_refs:
            topics_text = Text("  •  ".join(topical_refs), style="dict.topic")
            console.print(Panel(topics_text, title="🏷️ Topical Associations (Nave's)", border_style="ui.border"))
        self.save_history(db_ref)
        use_actions = (console.is_terminal and stdin_is_interactive()) if actions is None else actions
        if use_actions:
            self.prompt_study_actions(db_ref)
        return True

    def display_words(self, query):
        """Show the selected edition's reviewed word-to-Strong's alignment."""
        if self.bible_prefix not in WORDTAG_EDITIONS:
            name = BIBLE_VERSIONS.get(self.bible_prefix, {}).get("name", self.bible_prefix)
            console.print(Panel(
                f"Word tags are not available for {name}. They are available for Geneva 1599, KJV 1611, and KJV 1769.",
                border_style="warning",
            ))
            return False
        if not os.path.isfile(WORDTAGS_DB_PATH):
            console.print(Panel("wordtags.db is not installed. Run `lex update`.", border_style="warning"))
            return False
        ref_norm, book, chapter, verse, _verse_end = self.normalize_ref(query)
        if not ref_norm or not verse:
            console.print(Panel("Word tags need one verse reference, for example `lex words John 1:1`.", border_style="warning"))
            return False
        db_book = self.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)
        db_ref = f"{self.bible_prefix}:{db_book}:{chapter}:{verse}"
        tagged = self.wordtag_rows_for_ref(db_ref)
        if tagged is None:
            console.print(Panel(f"No aligned Strong's word tags are available for {self.format_display_ref(db_ref)}.", border_style="warning"))
            return False
        self.render_wordtag_table(db_ref, tagged, title=(
            f"{self.format_display_ref(db_ref)} — words "
            f"({BIBLE_VERSIONS.get(self.bible_prefix, {}).get('name', self.bible_prefix)})"
        ))
        self.save_history(db_ref)
        return True

    def display_dictionary_howto(self):
        md = "# 📖 Bible Dictionary Help\n\n- `lex define \"Grace\"`"
        console.print(Panel(Markdown(md), border_style="violet"))

    def display_words_howto(self):
        md = (
            "# Strong's Word Tags\n\n"
            "Show selected-edition English words with their Strong's links and lexicon glosses.\n\n"
            "* `lex -B gen words Genesis 1:2`\n"
            "* `lex -B kj16 words Isaiah 53:5`\n"
            "* `lex -B kjv words John 1:1`\n\n"
            "Available for Geneva 1599, KJV 1611 and KJV 1769. These are CrossWire KJV-derived "
            "word tags, not a complete original-language text or morphology layer."
        )
        console.print(Panel(Markdown(md), border_style="ui.border"))

    # -----------------------------------------------------------------------
    # Creeds and historical documents
    # -----------------------------------------------------------------------
    def format_creed_source(self, topic, source):
        source_map = {
            "Athanasian Creed": "5th c. | trinitarian creed",
            "Augsburg Confession": "1530 | Lutheran confession",
            "Baltimore Catechism": "1885 | Roman Catholic catechism",
            "Belgic Confession": "1561 | Reformed confession",
            "Canons of Dort": "1619 | Reformed canons",
            "Chalcedonian Definition": "451 | Christological definition",
            "Confession of Dositheus": "1672 | Eastern Orthodox confession",
            "Council of Trent": "1545-1563 | Catholic council decrees",
            "Heidelberg Catechism": "1563 | Reformed catechism",
            "London Baptist Confession of Faith": "1689 | Baptist confession",
            "The Apostles' Creed": "early | baptismal creed",
            "The Longer Catechism of the Orthodox Church": "1830s | Orthodox catechism",
            "The Nicene Creed": "325/381 | ecumenical creed",
            "Thirty-Nine Articles": "1571 | Anglican articles",
            "Westminster Confession of Faith": "1646 | Presbyterian confession",
            "Westminster Larger Catechism": "1648 | Presbyterian catechism",
            "Westminster Shorter Catechism": "1647 | Presbyterian catechism",
        }
        return source_map.get(topic, source or "undated | creed text")

    def creed_sort_key(self, topic):
        order = {
            "The Apostles' Creed": 200,
            "The Nicene Creed": 325,
            "Chalcedonian Definition": 451,
            "Athanasian Creed": 500,
            "Council of Trent": 1545,
            "Augsburg Confession": 1530,
            "Belgic Confession": 1561,
            "Heidelberg Catechism": 1563,
            "Thirty-Nine Articles": 1571,
            "Canons of Dort": 1619,
            "Westminster Confession of Faith": 1646,
            "Westminster Shorter Catechism": 1647,
            "Westminster Larger Catechism": 1648,
            "London Baptist Confession of Faith": 1689,
            "Confession of Dositheus": 1672,
            "Baltimore Catechism": 1885,
            "The Longer Catechism of the Orthodox Church": 1830,
        }
        return order.get(topic, 9999), topic

    def creed_tradition(self, topic):
        groups = {
            "The Apostles' Creed": "Ecumenical Creeds",
            "The Nicene Creed": "Ecumenical Creeds",
            "Chalcedonian Definition": "Ecumenical Creeds",
            "Athanasian Creed": "Ecumenical Creeds",
            "Augsburg Confession": "Lutheran",
            "Belgic Confession": "Reformed",
            "Canons of Dort": "Reformed",
            "Heidelberg Catechism": "Reformed",
            "Westminster Confession of Faith": "Reformed",
            "Westminster Shorter Catechism": "Reformed",
            "Westminster Larger Catechism": "Reformed",
            "London Baptist Confession of Faith": "Baptist",
            "Thirty-Nine Articles": "Anglican",
            "Council of Trent": "Roman Catholic",
            "Baltimore Catechism": "Roman Catholic",
            "Confession of Dositheus": "Eastern Orthodox",
            "The Longer Catechism of the Orthodox Church": "Eastern Orthodox",
        }
        return groups.get(topic, "Other")

    def creed_tradition_sort_key(self, topic):
        tradition_order = {
            "Ecumenical Creeds": 0,
            "Lutheran": 1,
            "Reformed": 2,
            "Anglican": 3,
            "Baptist": 4,
            "Roman Catholic": 5,
            "Eastern Orthodox": 6,
            "Other": 99,
        }
        tradition = self.creed_tradition(topic)
        year, title = self.creed_sort_key(topic)
        return tradition_order.get(tradition, 99), year, title

    def creed_year_label(self, topic, source):
        return self.format_creed_source(topic, source).split("|", 1)[0].strip()

    def extract_creed_title(self, content):
        match = re.match(r'^\[(.*?)\]\s*', content, re.DOTALL)
        return match.group(1).strip() if match else None

    def strip_creed_title(self, content):
        return re.sub(r'^\[.*?\]\s*', '', content, count=1, flags=re.DOTALL).strip()

    def is_empty_creed_content(self, content):
        return not self.strip_creed_title(content or "")

    def load_historical_document(self, topic):
        filename = HISTORICAL_DOC_FILES.get(topic)
        if not filename:
            return None
        return self.load_json_file(os.path.join(HISTORICAL_DOCS_DIR, filename))

    def build_creed_sections_from_file(self, topic):
        data = self.load_historical_document(topic)
        if not data:
            return []
        sections = []
        source = data.get("title", topic)
        for item in data.get("sections", []):
            title = item.get("title") or item.get("chapter") or item.get("question") or topic
            if item.get("q") or item.get("a"):
                body = "\n\n".join(
                    part for part in [
                        f"**Q.** {item.get('q')}" if item.get("q") else "",
                        f"**A.** {item.get('a')}" if item.get("a") else "",
                    ]
                    if part
                )
                if item.get("question"):
                    title = f"Q{item['question']}: {item.get('q', '').strip()}"
            else:
                body = item.get("content", "")
            proofs = self.extract_scripture_refs(body)
            sections.append({"title": str(title), "source": source, "body_parts": [body] if body else [], "proofs": proofs})
        return sections

    def extract_scripture_refs(self, text):
        patterns = [
            r'\b(?:[1-3]\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s+\d+[:;]\d+(?:-\d+)?(?:,\s*\d+(?:-\d+)?)*',
            r'\b(?:[1-3]\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s+\d+\b',
        ]
        refs = []
        for pattern in patterns:
            refs.extend(re.findall(pattern, text))
        cleaned = []
        seen = set()
        for ref in refs:
            normalized = ref.replace(";", ":").strip(" .")
            if normalized not in seen:
                seen.add(normalized)
                cleaned.append(normalized)
        filtered = []
        for ref in cleaned:
            if ":" not in ref and any(full.startswith(f"{ref}:") for full in cleaned):
                continue
            filtered.append(ref)
        return filtered

    def is_proof_only_row(self, content):
        body = self.strip_creed_title(content)
        refs = self.extract_scripture_refs(body)
        if not refs:
            return False
        stripped = body
        for ref in refs:
            stripped = stripped.replace(ref.replace(":", ";"), " ")
            stripped = stripped.replace(ref, " ")
        stripped = re.sub(r'[\d\W_]+', ' ', stripped)
        return len(stripped.strip()) <= 18

    def build_creed_sections(self, topic):
        rows = self.creeds_db.query("SELECT rowid, content, source FROM creeds WHERE topic = ? ORDER BY rowid", (topic,))
        if not rows:
            return self.build_creed_sections_from_file(topic)
        sections = []
        current = None
        for _, content, source in rows:
            title = self.extract_creed_title(content) or topic
            body = self.strip_creed_title(content)
            proof_refs = self.extract_scripture_refs(body)
            proof_only = self.is_proof_only_row(content)
            if current is None or current["title"] != title:
                current = {"title": title, "source": source, "body_parts": [], "proofs": []}
                sections.append(current)
            if not proof_only and body:
                current["body_parts"].append(body)
            for ref in proof_refs:
                if ref not in current["proofs"]:
                    current["proofs"].append(ref)
        if not any(section["body_parts"] or section["proofs"] for section in sections):
            file_sections = self.build_creed_sections_from_file(topic)
            if file_sections:
                return file_sections
        return sections

    def should_render_creed_as_document(self, topic, sections):
        short_topics = {
            "The Apostles' Creed",
            "The Nicene Creed",
            "Athanasian Creed",
            "Chalcedonian Definition",
        }
        total_body = sum(len("\n\n".join(section["body_parts"])) for section in sections)
        return topic in short_topics or (len(sections) <= 4 and total_body <= 5000)

    def get_creed_original(self, topic, section_title):
        doc = CREED_ORIGINALS.get(topic)
        if not doc:
            return None, None
        pairs = doc["sections"].get(section_title)
        if not pairs:
            return None, doc["language"]
        return " ".join(original for original, _english in pairs), doc["language"]

    def creed_aligned_sections(self, topic, sections):
        """Number a bilingual creed's aligned lines continuously through the document.

        Returns [{"title", "lines": [{"n", "original", "english"}]}], or None
        when the document has no stored original. A section whose English text
        no longer matches the stored alignment is kept whole under one number,
        so the reader never sees an original line paired with the wrong English.
        """
        doc = CREED_ORIGINALS.get(topic)
        if not doc:
            return None
        aligned = []
        number = 0
        for section in sections:
            body = "\n\n".join(section["body_parts"]).strip()
            pairs = doc["sections"].get(section["title"]) or []
            if not body and not pairs:
                continue
            lines = []
            english_joined = " ".join(english for _original, english in pairs)
            if pairs and (not body or " ".join(body.split()) == english_joined):
                for original, english in pairs:
                    number += 1
                    lines.append({"n": number, "original": original, "english": english})
            else:
                number += 1
                original = " ".join(original for original, _english in pairs) or None
                lines.append({"n": number, "original": original, "english": body})
            aligned.append({"title": section["title"], "lines": lines})
        return aligned

    def render_creed_aligned(self, language, aligned, title=None):
        """Numbered original/English line pairs: columns, or stacked when narrow.

        The line number is printed on both sides (before the original and
        before the English) in the wide and the stacked layout.
        """
        if console.width >= CREED_ALIGNED_MIN_WIDTH:
            # One table, no outer box and no vertical rules: columns are
            # separated by padding only, so polytonic Greek can never push a
            # border out of line. The number heads both the original and the
            # English column, so each side is self-labelled; section titles
            # sit in both text columns, with a blank row between sections.
            number_width = max((len(str(line["n"])) for section in aligned for line in section["lines"]), default=1)
            table = Table(
                title=title, box=box.SIMPLE_HEAD, show_edge=False, expand=True,
                padding=(0, 1), header_style="bold",
            )
            table.add_column("#", style="verse.ref", justify="right", no_wrap=True, width=number_width)
            table.add_column(language, style="cyan", overflow="fold", ratio=1)
            table.add_column("#", style="verse.ref", justify="right", no_wrap=True, width=number_width)
            table.add_column("English", style="text", overflow="fold", ratio=1)
            for index, section in enumerate(aligned):
                if index:
                    table.add_row("", "", "", "")
                heading = creed_cell_text(section["title"])
                table.add_row("", Text(heading, style="bold green"), "", Text(heading, style="bold green"))
                for line in section["lines"]:
                    table.add_row(
                        str(line["n"]),
                        Text(creed_cell_text(line["original"] or CREED_ORIGINAL_MISSING)),
                        str(line["n"]),
                        Text(creed_cell_text(line["english"])),
                    )
            console.print(table)
            console.print()
            return
        if title:
            console.print(Text(title, style="bold"))
        number_width = max((len(str(line["n"])) for section in aligned for line in section["lines"]), default=1)
        for section in aligned:
            console.print(Rule(Text(section["title"], style="bold green"), style="ui.border"))
            grid = Table.grid(padding=(0, 1))
            grid.add_column(style="verse.ref", justify="right", no_wrap=True, min_width=number_width)
            grid.add_column(overflow="fold")
            for index, line in enumerate(section["lines"]):
                if index:
                    grid.add_row("", "")
                grid.add_row(str(line["n"]), Text(creed_cell_text(line["original"] or CREED_ORIGINAL_MISSING), style="cyan"))
                grid.add_row(str(line["n"]), Text(creed_cell_text(line["english"]), style="text"))
            console.print(grid)

    def display_creed_note(self, topic):
        note = CREED_NOTES.get(topic)
        if note:
            console.print(Panel(Markdown(note), title="Textual / Tradition Note", border_style="yellow"))

    def display_creed_original_document(self, topic, sections):
        doc = CREED_ORIGINALS.get(topic)
        if not doc:
            return False
        console.print(Panel(f"{topic}\nSource: {self.format_creed_source(topic, sections[0]['source'])}\nOriginal: {doc['language']}", border_style="bold green"))
        aligned = self.creed_aligned_sections(topic, sections)
        self.render_creed_aligned(doc["language"], aligned, title=f"{topic}: {doc['language']} / English")
        self.display_creed_note(topic)
        return True

    def display_creed_document(self, topic, sections):
        if not sections:
            return False
        if topic in CREED_ORIGINALS:
            return self.display_creed_original_document(topic, sections)
        parts = []
        proof_set = []
        seen = set()
        for section in sections:
            body = "\n\n".join(section["body_parts"]).strip()
            if body:
                parts.append(f"## {section['title']}\n\n{body}")
            for ref in section["proofs"]:
                if ref not in seen:
                    seen.add(ref)
                    proof_set.append(ref)
        proofs = ""
        if proof_set:
            proofs = "\n\n---\n\n**Scripture Proofs**\n\n" + "\n".join(f"- {ref}" for ref in proof_set[:40])
        console.print(
            Panel(
                Markdown(
                    f"# {topic}\n\n"
                    f"**Source:** {self.format_creed_source(topic, sections[0]['source'])}\n\n---\n\n"
                    + "\n\n".join(parts)
                    + proofs
                ),
                border_style="bold green"
            )
        )
        self.display_creed_note(topic)
        return True

    def display_creed_sections(self, topic):
        sections = self.build_creed_sections(topic)
        if not sections:
            return False
        if self.should_render_creed_as_document(topic, sections):
            return self.display_creed_document(topic, sections)
        while True:
            table = Table(title=f"📜 {topic}", box=None)
            table.add_column("ID", style="verse.ref")
            table.add_column("Section", style="bold green")
            table.add_column("Proofs", style="dim cyan")
            for i, section in enumerate(sections, 1):
                proof_count = str(len(section["proofs"])) if section["proofs"] else "-"
                table.add_row(str(i), section["title"], proof_count)
            console.print(table)
            if not stdin_is_interactive():
                console.print(f"[dim]Use an interactive terminal to browse sections for: lex creed {topic}[/]")
                return True
            try:
                choice = ask("Select section, or q to quit", default="1").strip().lower()
            except EOFError:
                console.print(f"[dim]Use an interactive terminal to browse sections for: lex creed {topic}[/]")
                return True
            if choice == "q":
                return True
            if not choice.isdigit():
                console.print("[warning]Enter a section number or q.[/]")
                continue
            section_idx = int(choice) - 1
            if 0 <= section_idx < len(sections):
                self.display_creed_reader(topic, sections, start_idx=section_idx)
            else:
                console.print("[warning]Section number out of range.[/]")
        return True

    def display_creed_navigator(self, query=None):
        if query:
            matches = self.find_creed_topics(query)
            if len(matches) == 1:
                return self.display_creed_sections(matches[0][0])
            if len(matches) > 1:
                table = Table(title=f"📜 Matching Creeds: {rich_escape(query)}", box=None)
                table.add_column("Document", style="bold green")
                table.add_column("Sections", style="dim cyan")
                table.add_column("Source", style="dim")
                for topic, source in matches:
                    table.add_row(topic, str(len(self.build_creed_sections(topic))), self.format_creed_source(topic, source))
                console.print(table)
                console.print("[dim]Use: lex creed <document name>[/]")
                return True
            res = self.creeds_db.query(
                """
                SELECT topic, content, source
                FROM creeds
                WHERE content LIKE ? AND content NOT LIKE '[]%'
                LIMIT 8
                """,
                (f'%{query}%',)
            )
            for t, c, s in res:
                title = self.extract_creed_title(c) or t
                refs = self.extract_scripture_refs(c)
                snippet = self.strip_creed_title(c)[:700]
                if refs:
                    snippet += "\n\n**Scripture Proofs:** " + "; ".join(refs[:8])
                display_source = self.format_creed_source(t, s)
                console.print(Panel(Markdown(f"# {t}: {title}\n\n**Source:** {display_source}\n\n{snippet}"), border_style="green"))
            return bool(res)

        creeds_list = self.creeds_db.query(
            """
            SELECT topic, source
            FROM creeds
            GROUP BY topic, source
            """
        )
        creeds_list = sorted(creeds_list, key=lambda row: self.creed_tradition_sort_key(row[0]))
        table = Table(title="📜 Creeds Navigator", box=None)
        table.add_column("ID", style="verse.ref")
        table.add_column("Tradition", style="bold cyan")
        table.add_column("Year", style="dim")
        table.add_column("Document", style="bold green")
        table.add_column("Sections", style="dim cyan")
        section_counts = {topic: len(self.build_creed_sections(topic)) for topic, _ in creeds_list}
        last_tradition = None
        for i, (t, s) in enumerate(creeds_list):
            tradition = self.creed_tradition(t)
            tradition_label = tradition if tradition != last_tradition else ""
            table.add_row(
                str(i+1),
                tradition_label,
                self.creed_year_label(t, s),
                t,
                str(section_counts.get(t, 0)),
            )
            last_tradition = tradition
        console.print(table)
        if not stdin_is_interactive():
            console.print("[dim]Use: lex creed <document name>[/]")
            return True
        try:
            choice = ask("Select ID, or q to quit", default="1").strip().lower()
        except EOFError:
            console.print("[dim]Use: lex creed <document name>[/]")
            return True
        if choice == "q":
            return True
        if not choice.isdigit():
            console.print("[warning]Enter a document ID or q.[/]")
            return True
        doc_idx = int(choice) - 1
        if 0 <= doc_idx < len(creeds_list):
            self.display_creed_sections(creeds_list[doc_idx][0])
        else:
            console.print("[warning]Document ID out of range.[/]")
        return True

    def find_creed_topics(self, query):
        normalized_query = self.normalize_term(query)
        if not normalized_query:
            return []
        rows = self.creeds_db.query(
            """
            SELECT topic, source
            FROM creeds
            GROUP BY topic, source
            """
        )
        exact = []
        partial = []
        for topic, source in rows:
            normalized_topic = self.normalize_term(topic)
            if normalized_topic == normalized_query:
                exact.append((topic, source))
            elif normalized_query in normalized_topic:
                partial.append((topic, source))
        return sorted(exact or partial, key=lambda row: self.creed_sort_key(row[0]))

    def display_creed_reader(self, topic, sections, start_idx=0):
        if not sections:
            return
        art_idx = start_idx
        while True:
            section = sections[art_idx]
            body = "\n\n".join(section["body_parts"]).strip() or "_No article body stored for this section._"
            proofs = ""
            if section["proofs"]:
                proofs = "\n\n---\n\n**Scripture Proofs**\n\n" + "\n".join(f"- {ref}" for ref in section["proofs"][:24])
            console.clear()
            original, original_language = self.get_creed_original(topic, section["title"])
            if original:
                aligned = [
                    entry for entry in (self.creed_aligned_sections(topic, sections) or [])
                    if entry["title"] == section["title"]
                ]
                self.render_creed_aligned(original_language, aligned, title=f"{topic}: {section['title']}")
                if proofs:
                    console.print(Panel(Markdown(proofs), border_style="green"))
            else:
                console.print(
                    Panel(
                        Markdown(
                            f"# {topic}: {section['title']}\n\n"
                            f"**Source:** {self.format_creed_source(topic, section['source'])}\n\n---\n\n{body}{proofs}"
                        ),
                        border_style="bold green"
                    )
                )
            console.print(f"[dim]Section {art_idx+1}/{len(sections)} of '{topic}'[/]")
            console.print("[dim][n] Next | [p] Prev | [m] Sections | [q] Quit[/]")

            nav = ask("Navigate", choices=["n", "p", "m", "q"], default="q").lower()
            if nav == "n" and art_idx < len(sections)-1:
                art_idx += 1
            elif nav == "p" and art_idx > 0:
                art_idx -= 1
            elif nav == "m":
                break
            elif nav == "q":
                sys.exit(0)

    # -----------------------------------------------------------------------
    # Scripture search, Strong's lookup, dictionary, and encyclopedia
    # -----------------------------------------------------------------------
    def search_scope_clause(self, scope):
        if not scope:
            return "", ()
        books = scope["books"]
        if not books:
            # The scope names no book this edition has: match nothing.
            return " AND 0", ()
        clauses = " OR ".join(["reference GLOB ?"] * len(books))
        params = tuple(f"*:{glob_escape(book)}:*" for book in books)
        return f" AND ({clauses})", params

    def text_fts_query(self, fts_query):
        # The FTS table also indexes `reference`; column qualification prevents
        # `lex search john` from returning every verse whose reference is John.
        return f"text : ({fts_query})"

    def query_search_results(self, fts_query, limit, offset, scope=None):
        scope_clause, scope_params = self.search_scope_clause(scope)
        return self.bible_db.query(
            f"""
            SELECT reference, text
            FROM bible_fts
            WHERE bible_fts MATCH ?
            AND reference NOT GLOB '*:0'
            {scope_clause}
            ORDER BY rank
            LIMIT ? OFFSET ?
            """,  # nosec B608  # reason: scope_clause is only literal "reference GLOB ?" terms; every value is a bound parameter
            (self.text_fts_query(fts_query), *scope_params, limit, offset)
        )

    def query_ranked_search_results(self, phrase_query, terms_query, limit, offset, scope=None):
        """Return phrase hits first, followed by remaining all-term hits."""
        scope_clause, scope_params = self.search_scope_clause(scope)
        return self.bible_db.query(
            f"""
            WITH candidates AS (
                SELECT rowid, reference, text, 0 AS tier, bm25(bible_fts) AS score
                FROM bible_fts
                WHERE bible_fts MATCH ? AND reference NOT GLOB '*:0'{scope_clause}
                UNION ALL
                SELECT rowid, reference, text, 1 AS tier, bm25(bible_fts) AS score
                FROM bible_fts
                WHERE bible_fts MATCH ? AND reference NOT GLOB '*:0'{scope_clause}
            ), ranked AS (
                SELECT rowid, reference, text, MIN(tier) AS tier, MIN(score) AS score
                FROM candidates
                GROUP BY rowid, reference, text
            )
            SELECT reference, text
            FROM ranked
            ORDER BY tier, score
            LIMIT ? OFFSET ?
            """,  # nosec B608  # reason: scope_clause is only literal "reference GLOB ?" terms; every value is a bound parameter
            (
                self.text_fts_query(phrase_query), *scope_params,
                self.text_fts_query(terms_query), *scope_params,
                limit, offset,
            )
        )

    def count_search_results(self, fts_query, scope=None):
        scope_clause, scope_params = self.search_scope_clause(scope)
        rows = self.bible_db.query(
            f"SELECT COUNT(*) FROM bible_fts WHERE bible_fts MATCH ? AND reference NOT GLOB '*:0'{scope_clause}",  # nosec B608  # reason: scope_clause is only literal "reference GLOB ?" terms; every value is a bound parameter
            (self.text_fts_query(fts_query), *scope_params)
        )
        return rows[0][0] if rows else 0

    def resolve_search(self, query, page=1, limit=10):
        search_query, scope = self.parse_search_query_and_scope(query)
        scope = self.resolve_scope_books(scope)
        self.last_search_scope_missing = None
        if getattr(self, "last_search_scope_unknown", None):
            return None
        if scope and not scope["books"]:
            # e.g. `-tobit` in the KJV, `-romans` in the Greek LXX.
            self.last_search_scope_missing = scope["label"]
            return None
        effective_query = search_query
        phrase_query = self.escape_fts_query(effective_query)
        terms_query = self.fts_terms_query(effective_query)
        if not phrase_query or not terms_query:
            return None
        corrections = []
        page = max(1, page)
        limit = min(max(1, limit), 50)

        total = self.count_search_results(terms_query, scope=scope)
        if not total:
            corrected_query, corrections = self.fuzzy_search_query(search_query)
            if corrections:
                corrected_phrase = self.escape_fts_query(corrected_query)
                corrected_terms = self.fts_terms_query(corrected_query)
                corrected_total = self.count_search_results(corrected_terms, scope=scope)
                if corrected_total:
                    effective_query = corrected_query
                    phrase_query = corrected_phrase
                    terms_query = corrected_terms
                    total = corrected_total

        mode = "term"
        active_query = terms_query
        phrase_total = 0
        if total:
            phrase_total = self.count_search_results(phrase_query, scope=scope)
            if phrase_query != terms_query and phrase_total:
                mode = "phrase first" if phrase_total < total else "phrase"
                active_query = phrase_query if mode == "phrase" else terms_query
            elif phrase_query != terms_query:
                mode = "all terms"
        else:
            active_query = self.fts_any_terms_query(effective_query)
            total = self.count_search_results(active_query, scope=scope) if active_query else 0
            mode = "any terms"

        if total:
            page = min(page, ((total - 1) // limit) + 1)
        offset = (page - 1) * limit
        if mode == "phrase first":
            res = self.query_ranked_search_results(
                phrase_query, terms_query, limit, offset, scope=scope
            )
        else:
            res = self.query_search_results(active_query, limit, offset, scope=scope) if total else []
        if not res:
            return None
        return {
            "query": search_query,
            "effective_query": effective_query,
            "corrections": corrections,
            "active_query": active_query,
            "mode": mode,
            "scope": scope,
            "page": page,
            "limit": limit,
            "total": total,
            "offset": offset,
            "results": res,
            "page_count": ((total - 1) // limit) + 1 if total else 1,
        }

    def render_search_page(self, state, interactive=False):
        body = Text()
        query = state["query"]
        effective_query = state.get("effective_query", query)
        page = state["page"]
        limit = state["limit"]
        offset = state["offset"]
        total = state["total"]
        res = state["results"]
        scope = state.get("scope")
        for idx, (ref, text) in enumerate(res, 1):
            parts = self.parse_reference_parts(ref)
            display_ref = self.format_display_ref(ref) if parts else ref
            body.append(f"{offset + idx:>3}. {display_ref}\n", style="verse.ref")
            body.append_text(self.highlight_search_terms(self.clean_text(text), effective_query))
            body.append("\n\n", style="dim")
        shown_end = offset + len(res)
        scope_label = f"  |  Scope: {scope['label']}" if scope else ""
        footer = ""
        if state.get("corrections"):
            changes = ", ".join(f"{old} → {new}" for old, new in state["corrections"])
            footer += f"Corrected: {changes}\n"
        footer += f"Mode: {state['mode']}{scope_label}  |  Showing {offset + 1}-{shown_end} of {total}"
        query_arg = shlex.quote(query)
        if scope:
            query_arg = f"{query_arg} -{NORM_RE.sub('-', scope['label'].lower()).strip('-')}"
        if interactive:
            footer += "  |  Choose an action below"
        elif shown_end < total:
            footer += f"\nNext page: lex search {query_arg} --page {page + 1}"
            if limit != 10:
                footer += f" --limit {limit}"
        if not interactive and page > 1:
            footer += f"\nPrevious page: lex search {query_arg} --page {page - 1}"
            if limit != 10:
                footer += f" --limit {limit}"
        if not interactive:
            footer += f"\nMore per page: lex search {query_arg} --limit 20"
        body.append(footer, style="ui.meta")
        console.print(
            Panel(
                body,
                title=f"🔍 Search: {rich_escape(query)}",
                subtitle=f"page {page}/{state['page_count']}",
                border_style="ui.border",
                padding=(1, 2),
            )
        )
        if interactive:
            self.render_action_bar(
                "Actions",
                [
                    ("1-10", "study result"),
                    ("r #", "read result"),
                    ("n / p", "page"),
                    ("e", "export"),
                    ("q", "quit"),
                ],
            )

    def search_export_dir(self):
        path = os.path.expanduser("~/Documents/lex_exports")
        os.makedirs(path, exist_ok=True)
        return path

    def render_action_bar(self, title, actions):
        grid = Table.grid(padding=(0, 2))
        grid.add_column(no_wrap=True)
        grid.add_column(style="ui.meta")
        for key, label in actions:
            grid.add_row(f"[ui.action.key]{key}[/]", label)
        console.print(Panel(grid, title=title, border_style="ui.action", padding=(0, 1), expand=True))

    def open_export(self, path):
        if not path:
            return
        exports_root = os.path.realpath(self.search_export_dir())
        try:
            if isinstance(path, str) and "\x00" not in path and os.path.realpath(path) == exports_root:
                path = exports_root
            else:
                path = confine_path(path, (exports_root,))
        except (UnsafePathError, OSError, ValueError):
            console.print("[error]Refusing to open a path outside Lex exports.[/]")
            return
        if sys.platform.startswith("win"):
            try:
                os.startfile(path)
                console.print(f"[success]Saved and opened:[/] {path}")
            except Exception:
                console.print(f"[success]Saved:[/] {path}")
            return
        opener = None
        candidates = ("open", "xdg-open", "gio", "kde-open") if sys.platform == "darwin" else ("xdg-open", "gio", "kde-open", "open")
        for candidate in candidates:
            candidate_path = shutil.which(candidate)
            if candidate_path:
                opener = [candidate_path]
                if candidate == "gio":
                    opener.append("open")
                break
        if not opener:
            console.print(f"[dim]Saved file:[/] {path}")
            return
        try:
            subprocess.Popen([*opener, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            console.print(f"[success]Saved and opened:[/] {path}")
        except Exception:
            console.print(f"[success]Saved:[/] {path}")

    def open_exports_folder(self, path=None):
        folder = path or self.search_export_dir()
        self.open_export(folder)

    def pdf_safe_text(self, value):
        text = "" if value is None else str(value)
        replacements = {
            "•": "-",
            "→": "->",
            "←": "<-",
            "\u00a0": " ",
        }
        for old, new in replacements.items():
            text = text.replace(old, new)
        return html.escape(text)

    def setup_pdf_styles(self, styles):
        paragraph_style_cls = None
        try:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            from reportlab.lib.styles import ParagraphStyle
            paragraph_style_cls = ParagraphStyle
            win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
            bundled_fonts = os.path.join(RUNTIME_DATA_DIR, "fonts")
            common_unicode_fonts = [
                os.environ.get("LEX_PDF_FONT"),
                os.path.join(bundled_fonts, "NotoSans-Regular.ttf"),
                os.path.join(bundled_fonts, "DejaVuSans.ttf"),
                "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
                "/Library/Fonts/Arial Unicode.ttf",
                "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
                "/usr/share/fonts/opentype/noto/NotoSans-Regular.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
                os.path.join(win_fonts, "arialuni.ttf"),
                os.path.join(win_fonts, "arial.ttf"),
                os.path.join(win_fonts, "segoeui.ttf"),
            ]
            font_paths = {
                "LexSans": common_unicode_fonts,
                "LexSansHebrew": [
                    os.environ.get("LEX_PDF_HEBREW_FONT"),
                    os.path.join(bundled_fonts, "NotoSansHebrew-Regular.ttf"),
                    "/usr/share/fonts/truetype/noto/NotoSansHebrew-Regular.ttf",
                    "/usr/share/fonts/opentype/noto/NotoSansHebrew-Regular.ttf",
                    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
                    "/Library/Fonts/Arial Unicode.ttf",
                    os.path.join(win_fonts, "arialuni.ttf"),
                    os.path.join(win_fonts, "arial.ttf"),
                    *common_unicode_fonts,
                ],
            }
            font_roots = pdf_font_roots(bundled_fonts, win_fonts)
            for font_name, candidates in font_paths.items():
                for candidate in candidates:
                    font_path = trusted_font_path(candidate, font_roots)
                    if font_path and font_name not in pdfmetrics.getRegisteredFontNames():
                        pdfmetrics.registerFont(TTFont(font_name, font_path))
                        break
            base_font = "LexSans" if "LexSans" in pdfmetrics.getRegisteredFontNames() else "Helvetica"
            hebrew_font = "LexSansHebrew" if "LexSansHebrew" in pdfmetrics.getRegisteredFontNames() else base_font
        except Exception:
            base_font = "Helvetica"
            hebrew_font = base_font
        for style_name in ["Title", "Heading1", "Heading2", "Heading3", "Normal", "BodyText", "Italic"]:
            if style_name in styles:
                styles[style_name].fontName = base_font
        if "Hebrew" not in styles and paragraph_style_cls:
            styles.add(paragraph_style_cls(name="Hebrew", parent=styles["BodyText"]))
        if "Hebrew" in styles:
            styles["Hebrew"].fontName = hebrew_font
        return base_font, hebrew_font

    def pdf_paragraph(self, text, style):
        from reportlab.platypus import Paragraph
        return Paragraph(self.pdf_safe_text(text), style)

    def search_export_filename(self, state, ext):
        scope = state.get("scope")
        scope_part = f"_{scope['label']}" if scope else ""
        raw = f"lex_search_{state['query']}{scope_part}_p{state['page']}.{ext}"
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_")
        return os.path.join(self.search_export_dir(), safe)

    def search_export_rows(self, state):
        rows = []
        for idx, (ref, text) in enumerate(state["results"], 1):
            parts = self.parse_reference_parts(ref)
            display_ref = self.format_display_ref(ref) if parts else ref
            rows.append({
                "number": state["offset"] + idx,
                "reference": display_ref,
                "text": self.clean_text(text),
            })
        return rows

    def export_search_docx(self, state):
        try:
            from docx import Document
        except ImportError:
            console.print("[warning]DOCX export needs python-docx installed.[/]")
            return None
        path = self.search_export_filename(state, "docx")
        doc = Document()
        doc.add_heading(f"Lex Search: {state['query']}", level=1)
        scope = state.get("scope")
        meta = f"Mode: {state['mode']} | Page: {state['page']}/{state['page_count']} | Showing {state['offset'] + 1}-{state['offset'] + len(state['results'])} of {state['total']}"
        if scope:
            meta += f" | Scope: {scope['label']}"
        doc.add_paragraph(meta)
        for row in self.search_export_rows(state):
            doc.add_heading(f"{row['number']}. {row['reference']}", level=2)
            doc.add_paragraph(row["text"])
        doc.save(path)
        return path

    def export_search_pdf(self, state):
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import SimpleDocTemplate, Spacer
        except ImportError:
            console.print("[warning]PDF export needs reportlab installed.[/]")
            return None
        path = self.search_export_filename(state, "pdf")
        doc = SimpleDocTemplate(path, pagesize=letter, rightMargin=54, leftMargin=54, topMargin=54, bottomMargin=54)
        styles = getSampleStyleSheet()
        self.setup_pdf_styles(styles)
        story = [self.pdf_paragraph(f"Lex Search: {state['query']}", styles["Title"])]
        scope = state.get("scope")
        meta = f"Mode: {state['mode']} | Page: {state['page']}/{state['page_count']} | Showing {state['offset'] + 1}-{state['offset'] + len(state['results'])} of {state['total']}"
        if scope:
            meta += f" | Scope: {scope['label']}"
        story.extend([self.pdf_paragraph(meta, styles["Normal"]), Spacer(1, 12)])
        for row in self.search_export_rows(state):
            story.append(self.pdf_paragraph(f"{row['number']}. {row['reference']}", styles["Heading2"]))
            story.append(self.pdf_paragraph(row["text"], styles["BodyText"]))
            story.append(Spacer(1, 10))
        doc.build(story)
        return path

    def export_search_pptx(self, state):
        path = self.search_export_filename(state, "pptx")
        verses = []
        for row in self.search_export_rows(state):
            verses.append((row["reference"], row["text"]))
        return self.export_verses_pptx(verses, path, f"Lex Search: {state['query']}")

    def export_study_pptx(self, db_ref):
        path = self.study_export_filename(db_ref, "pptx")
        res = self.bible_db.query("SELECT reference, text FROM bible WHERE reference = ? LIMIT 1", (db_ref,))
        if not res:
            return None
        ref, text = res[0]
        display_ref = self.format_display_ref(ref)
        return self.export_verses_pptx([(display_ref, self.clean_text(text))], path, f"Lex Study: {display_ref}")

    def export_verses_pptx(self, verses, path, title):
        try:
            from pptx import Presentation
            from pptx.util import Inches, Pt
            from pptx.enum.text import PP_ALIGN, MSO_VERTICAL_ANCHOR
            from pptx.enum.shapes import MSO_SHAPE
            from pptx.dml.color import RGBColor
        except ImportError:
            console.print("[warning]PowerPoint export needs python-pptx installed.[/]")
            return None

        prs = Presentation()
        # Set to 16:9 Widescreen
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)

        # Dynamic Theme Colors
        if ACTIVE_THEME_MODE == "light":
            bg_color = RGBColor(249, 247, 242)
            box_color = RGBColor(240, 235, 225)
            text_color = RGBColor(31, 31, 31)
            footer_bg = RGBColor(220, 210, 190)
            footer_text = RGBColor(100, 100, 100)
        else:
            bg_color = RGBColor(28, 28, 28) # grey11 roughly
            box_color = bg_color # Bucket effect: match background
            text_color = RGBColor(235, 235, 235)
            footer_bg = bg_color # Bucket effect: match background
            footer_text = RGBColor(120, 120, 120) # Muted for floating look

        # layout 6 is usually blank in standard templates
        try:
            blank_slide_layout = prs.slide_layouts[6]
        except IndexError:
            blank_slide_layout = prs.slide_layouts[0]

        for ref, text in verses:
            parts = self.parse_reference_parts(ref)
            verse_no = str(parts["verse"]) if parts else ""
            display_ref = self.format_display_ref(ref) if parts else ref

            slide = prs.slides.add_slide(blank_slide_layout)

            # Set background
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = bg_color

            # Add Box for text
            box_width = Inches(11)
            box_height = Inches(4.5)
            box_left = (prs.slide_width - box_width) / 2
            box_top = Inches(1.2)

            shape = slide.shapes.add_shape(
                MSO_SHAPE.RECTANGLE, box_left, box_top, box_width, box_height
            )
            shape.fill.solid()
            shape.fill.fore_color.rgb = box_color
            shape.line.fill.background() # No border

            # Add text to box
            tf = shape.text_frame
            tf.word_wrap = True
            tf.vertical_anchor = MSO_VERTICAL_ANCHOR.MIDDLE

            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT

            # Marker and Verse Number
            marker_text = f">  {verse_no.rjust(3)} " if verse_no else ">  "
            p.text = f"{marker_text}{text}"
            p.font.name = "Courier New"
            p.font.size = Pt(32)
            p.font.color.rgb = text_color

            # Footer / Reference Box
            footer_width = Inches(5)
            footer_height = Inches(0.8)
            footer_left = (prs.slide_width - footer_width) / 2
            footer_top = box_top + box_height + Inches(0.4)

            footer_shape = slide.shapes.add_shape(
                MSO_SHAPE.RECTANGLE, footer_left, footer_top, footer_width, footer_height
            )
            footer_shape.fill.solid()
            footer_shape.fill.fore_color.rgb = footer_bg
            footer_shape.line.fill.background()

            ftf = footer_shape.text_frame
            ftf.vertical_anchor = MSO_VERTICAL_ANCHOR.MIDDLE
            fp = ftf.paragraphs[0]
            fp.alignment = PP_ALIGN.CENTER
            fp.text = f"- {display_ref}"
            fp.font.name = "Courier New"
            fp.font.size = Pt(28)
            fp.font.color.rgb = footer_text

        prs.save(path)
        return path

    def display_export_howto(self):
        md = """
# Lex Export
*Bulk Scripture processing for presentations and study*

The `export` command allows you to process multiple verses into high-quality
images, presentations, or study documents.

## Usage

```bash
lex export "John 3:16"            # Asks which format to save
lex -dark export "John 3:16" --mode read --format png --ratio 1:1
lex export "Romans 8:28-39" --mode read --format pptx
lex export "Ephesians 1" --mode study --format pdf
```

## Modes & Formats

| Mode | Target Content | Formats |
| :--- | :--- | :--- |
| **read** | Verse text only (CLI aesthetic) | `png`, `pptx` |
| **study**| Interlinear, notes, TSK | `pdf`, `docx` |
| **web**  | Verse + cross-references | `pdf`, `docx` |

## Reference Strings

You can provide a single reference, a range, or a comma-separated list of both.
Chapter-only references (e.g., `John 1`) will export every verse in that chapter.

*   `"John 3:16, John 1:1-5"`
*   `"Genesis 1; Psalm 23"`
*   `"Romans 8:28-39"`

---
*Created for the Church and the Terminal.*
"""
        console.print(Panel(Markdown(md), title="📤 Bulk Export", border_style="ui.border", expand=False))

    def handle_bulk_export(self, refs_str, mode="read", format="pptx", ratio="16:9", theme="auto"):
        # Temporarily override theme for export if not 'auto'
        global ACTIVE_THEME_MODE
        original_theme = ACTIVE_THEME_MODE
        if theme != "auto":
            ACTIVE_THEME_MODE = theme

        try:
            # Split by comma or semicolon
            import re
            ref_list = re.split(r'[,;]', refs_str)
            ref_list = [r.strip() for r in ref_list if r.strip()]

            if not ref_list:
                console.print("[error]No valid references found to export.[/]")
                return

            all_verses = []
            for raw_ref in ref_list:
                ref_norm, book, chap, verse, v_end = self.normalize_ref(raw_ref)
                if not ref_norm:
                    console.print(f"[warning]Skipping invalid reference: {raw_ref}[/]")
                    continue

                db_book = self.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)
                if v_end:
                    start_ref = f"{self.bible_prefix}:{db_book}:{chap}:{verse}"
                    end_ref = f"{self.bible_prefix}:{db_book}:{chap}:{v_end}"
                    res = self.bible_db.query(
                        """
                        SELECT reference, text FROM bible
                        WHERE id >= (SELECT id FROM bible WHERE reference = ? LIMIT 1)
                          AND id <= (SELECT id FROM bible WHERE reference = ? LIMIT 1)
                        ORDER BY id
                        """,
                        (start_ref, end_ref)
                    )
                    for r, t in res:
                        all_verses.append((r, t))
                elif verse:
                    res = self.bible_db.query(
                        "SELECT reference, text FROM bible WHERE reference LIKE ? GROUP BY reference LIMIT 1",
                        (f"%:{db_book}:{chap}:{verse}",)
                    )
                    if res:
                        all_verses.append(res[0])
                else:
                    # Chapter
                    res = self.bible_db.query(
                        "SELECT reference, text FROM bible WHERE reference LIKE ? AND reference NOT LIKE '%:0' ORDER BY id",
                        (f"%:{db_book}:{chap}:%",)
                    )
                    for r, t in res:
                        all_verses.append((r, t))

            if not all_verses:
                console.print("[error]No verses found for the given references.[/]")
                return

            if mode == "read":
                if format == "pptx":
                    path = self.search_export_filename({"query": "bulk_read", "page": 1}, "pptx")
                    display_verses = [(self.format_display_ref(r), self.clean_text(t)) for r, t in all_verses]
                    final_path = self.export_verses_pptx(display_verses, path, "Lex Bulk Read")
                    if final_path:
                        self.open_export(final_path)
                elif format == "png":
                    exported_files = []
                    for r, t in all_verses:
                        display_ref = self.format_display_ref(r)
                        path = self.study_export_filename(r, "png")
                        final_path = self.export_read_png(display_ref, self.clean_text(t), path, ratio=ratio)
                        if final_path:
                            console.print(f"[success]Exported: {final_path}[/]")
                            exported_files.append(final_path)
                    if exported_files:
                        self.open_exports_folder(self.study_export_dir())
                else:
                    console.print(f"[error]Format {format} not supported for read mode. Use png or pptx.[/]")

            elif mode == "study":
                if format == "pdf":
                    path = self.search_export_filename({"query": "bulk_study", "page": 1}, "pdf")
                    final_path = self.export_bulk_study_pdf(all_verses, path)
                    if final_path:
                        self.open_export(final_path)
                elif format == "docx":
                    path = self.search_export_filename({"query": "bulk_study", "page": 1}, "docx")
                    final_path = self.export_bulk_study_docx(all_verses, path)
                    if final_path:
                        self.open_export(final_path)
                else:
                    console.print(f"[error]Format {format} not supported for study mode. Use pdf or docx.[/]")

            elif mode == "web":
                if format == "pdf":
                    path = self.search_export_filename({"query": "bulk_web", "page": 1}, "pdf")
                    final_path = self.export_bulk_web_pdf(all_verses, path)
                    if final_path:
                        self.open_export(final_path)
                elif format == "docx":
                    path = self.search_export_filename({"query": "bulk_web", "page": 1}, "docx")
                    final_path = self.export_bulk_web_docx(all_verses, path)
                    if final_path:
                        self.open_export(final_path)
                else:
                    console.print(f"[error]Format {format} not supported for web mode. Use pdf or docx.[/]")
        finally:
            ACTIVE_THEME_MODE = original_theme
    def export_read_png(self, ref, text, path, ratio="16:9"):
        try:
            from PIL import Image, ImageDraw, ImageFont
        except ImportError:
            console.print("[warning]PNG export needs Pillow installed.[/]")
            return None

        # Dimensions based on ratio
        if ratio == "1:1":
            width = 1080
            height = 1080
            box_h = 700
            box_y = 100
        else: # 16:9
            width = 1920
            height = 1080
            box_h = 600
            box_y = 150

        # Dynamic Theme Colors
        if ACTIVE_THEME_MODE == "light":
            bg_color = (249, 247, 242)
            box_color = (240, 235, 225)
            text_color = (31, 31, 31)
            footer_bg = (220, 210, 190)
            footer_text = (100, 100, 100)
        else:
            bg_color = (28, 28, 28)
            box_color = bg_color
            text_color = (235, 235, 235)
            footer_bg = bg_color
            footer_text = (120, 120, 120)

        img = Image.new('RGB', (width, height), color=bg_color)
        draw = ImageDraw.Draw(img)

        # Fonts
        try:
            # Common Darwin paths for Courier New
            font_path = "/System/Library/Fonts/Supplemental/Courier New.ttf"
            if not os.path.exists(font_path):
                font_path = "/Library/Fonts/Courier New.ttf"

            main_font = ImageFont.truetype(font_path, 48)
            footer_font = ImageFont.truetype(font_path, 40)

            # Attempt to use emoji-capable font if available for text drawing
            emoji_font_path = "/System/Library/Fonts/Apple Color Emoji.ttc"
            if os.path.exists(emoji_font_path):
                # We need a font that supports both text and emojis.
                # As a fallback, we use the main font, but this is a complex limitation.
                pass
        except Exception:
            main_font = ImageFont.load_default()
            footer_font = ImageFont.load_default()

        # Draw Verse Box
        box_padding = 100
        box_w = width - (box_padding * 2)
        box_x = box_padding

        draw.rectangle([box_x, box_y, box_x + box_w, box_y + box_h], fill=box_color)

        # Handle word wrap
        parts = self.parse_reference_parts(ref)
        verse_no = str(parts["verse"]) if parts else ""
        marker_text = f">  {verse_no.rjust(3)} " if verse_no else ">  "
        full_text = f"{marker_text}{text}"

        words = full_text.split(' ')
        lines = []
        current_line = []
        for word in words:
            test_line = ' '.join(current_line + [word])
            # getbbox returns (left, top, right, bottom)
            w = draw.textbbox((0, 0), test_line, font=main_font)[2]
            if w < box_w - 100:
                current_line.append(word)
            else:
                lines.append(' '.join(current_line))
                current_line = [word]
        lines.append(' '.join(current_line))

        # Draw lines centered vertically in box
        line_height = draw.textbbox((0, 0), "Ay", font=main_font)[3] + 20
        total_text_h = len(lines) * line_height
        start_y = box_y + (box_h - total_text_h) / 2

        for i, line in enumerate(lines):
            draw.text((box_x + 50, start_y + (i * line_height)), line, font=main_font, fill=text_color)

        # Draw Footer Box
        footer_w = 600 if ratio == "1:1" else 700
        footer_h = 100
        footer_x = (width - footer_w) / 2
        footer_y = box_y + box_h + (20 if ratio == "1:1" else 50)

        draw.rectangle([footer_x, footer_y, footer_x + footer_w, footer_y + footer_h], fill=footer_bg)

        display_ref = f"- {ref}"
        rw = draw.textbbox((0, 0), display_ref, font=footer_font)[2]
        rh = draw.textbbox((0, 0), display_ref, font=footer_font)[3]
        draw.text((footer_x + (footer_w - rw) / 2, footer_y + (footer_h - rh) / 2 - 5), display_ref, font=footer_font, fill=footer_text)

        img.save(path)
        return path

    def export_bulk_study_docx(self, verses, path):
        try:
            from docx import Document
        except ImportError:
            console.print("[warning]DOCX export needs python-docx installed.[/]")
            return None
        doc = Document()
        for ref, text in verses:
            data = self.build_study_export_data(ref)
            if data:
                self.add_study_to_docx(doc, data)
                doc.add_page_break()
        doc.save(path)
        return path

    def export_bulk_study_pdf(self, verses, path):
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.platypus import SimpleDocTemplate, PageBreak
        except ImportError:
            console.print("[warning]PDF export needs reportlab installed.[/]")
            return None
        doc = SimpleDocTemplate(path, pagesize=letter)
        story = []
        for ref, text in verses:
            data = self.build_study_export_data(ref)
            if data:
                story.extend(self.build_study_pdf_story(data))
                story.append(PageBreak())
        doc.build(story)
        return path

    def export_bulk_web_docx(self, verses, path):
        try:
            from docx import Document
        except ImportError:
            console.print("[warning]DOCX export needs python-docx installed.[/]")
            return None
        doc = Document()
        for ref, text in verses:
            data = self.build_web_export_data(ref)
            if data:
                self.add_web_to_docx(doc, data)
                doc.add_page_break()
        doc.save(path)
        return path

    def export_bulk_web_pdf(self, verses, path):
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.platypus import SimpleDocTemplate, PageBreak
        except ImportError:
            console.print("[warning]PDF export needs reportlab installed.[/]")
            return None
        doc = SimpleDocTemplate(path, pagesize=letter)
        story = []
        for ref, text in verses:
            data = self.build_web_export_data(ref)
            if data:
                story.extend(self.build_web_pdf_story(data))
                story.append(PageBreak())
        doc.build(story)
        return path

    def build_web_export_data(self, db_ref):
        # Resolve DB ref if needed
        if ":" not in db_ref:
            ref_norm, book, chap, verse, v_end = self.normalize_ref(db_ref)
            if not ref_norm:
                return None
            db_ref = f"{self.bible_prefix}:{ref_norm}"

        parts = self.parse_reference_parts(db_ref)
        if not parts or not parts["verse"]:
            return None

        verse_row = self.bible_db.query("SELECT text FROM bible WHERE reference = ? LIMIT 1", (db_ref,))
        if not verse_row:
            return None

        display_ref = self.format_display_ref(db_ref)

        connections = []
        for target, votes in self.get_tsk_crossrefs(db_ref)[:15]:
            text = self.get_crossref_text(target)
            if text:
                connections.append({
                    "reference": self.format_tsk_display_ref(target),
                    "votes": votes,
                    "text": text,
                })

        return {
            "display_ref": display_ref,
            "verse": self.clean_text(verse_row[0][0]),
            "connections": connections
        }

    def add_study_to_docx(self, doc, data):
        doc.add_heading(f"Lex Study: {data['display_ref']}", level=1)
        if data["verse"]:
            doc.add_paragraph(data["verse"])
        doc.add_heading(data["language"], level=2)
        if data["source"]:
            doc.add_paragraph(data["source"])
        if data["transliteration"]:
            doc.add_paragraph(data["transliteration"])
        doc.add_heading("Interlinear", level=2)
        table = doc.add_table(rows=1, cols=5)
        for cell, title in zip(table.rows[0].cells, ["English", "Source", "Lemma", "Code", "Gloss"]):
            cell.text = title
        for parsed in data["interlinear"]:
            row = table.add_row().cells
            row[0].text = parsed["english"] or "-"
            row[1].text = f"{parsed['surface']} ({parsed['translit']})" if parsed["surface"] else "-"
            row[2].text = f"{parsed['lemma']} ({parsed['lemma_translit']})" if parsed["lemma"] else "-"
            row[3].text = parsed["strongs"] or parsed["morph"] or "-"
            row[4].text = parsed["gloss"] or parsed["english"] or "-"
        doc.add_heading("Lexicon Notes", level=2)
        for note in data["lex_notes"]:
            doc.add_paragraph(f"{note['strongs']} - {note['lemma']}: {note['details']}")
        if data["topical_refs"]:
            doc.add_heading("Topical Associations (Nave's)", level=2)
            doc.add_paragraph(" • ".join(data["topical_refs"]))
        doc.add_heading("Treasury of Scripture Knowledge", level=2)
        for ref in data["tsk_refs"]:
            doc.add_paragraph(f"{ref['reference']} ({ref['votes']}): {ref['preview']}")

    def build_study_pdf_story(self, data):
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Spacer, Table as PdfTable
        styles = getSampleStyleSheet()
        self.setup_pdf_styles(styles)
        story = [self.pdf_paragraph(f"Lex Study: {data['display_ref']}", styles["Title"])]
        if data["verse"]:
            story.extend([self.pdf_paragraph(data["verse"], styles["BodyText"]), Spacer(1, 10)])
        story.append(self.pdf_paragraph(data["language"], styles["Heading2"]))
        if data["source"]:
            story.append(self.pdf_paragraph(data["source"], styles["BodyText"]))
        if data["transliteration"]:
            story.append(self.pdf_paragraph(data["transliteration"], styles["Italic"]))
        story.extend([Spacer(1, 10), self.pdf_paragraph("Interlinear", styles["Heading2"])])
        table_rows = [["English", "Source", "Lemma", "Code", "Gloss"]]
        for parsed in data["interlinear"]:
            table_rows.append([
                self.pdf_paragraph(parsed["english"] or "-", styles["BodyText"]),
                self.pdf_paragraph(f"{parsed['surface']} ({parsed['translit']})" if parsed["surface"] else "-", styles["BodyText"]),
                self.pdf_paragraph(f"{parsed['lemma']} ({parsed['lemma_translit']})" if parsed["lemma"] else "-", styles["BodyText"]),
                self.pdf_paragraph(parsed["strongs"] or parsed["morph"] or "-", styles["BodyText"]),
                self.pdf_paragraph(parsed["gloss"] or parsed["english"] or "-", styles["BodyText"]),
            ])
        story.append(PdfTable(table_rows, repeatRows=1))
        story.append(self.pdf_paragraph("Lexicon Notes", styles["Heading2"]))
        for note in data["lex_notes"]:
            story.append(self.pdf_paragraph(f"{note['strongs']} - {note['lemma']}: {note['details']}", styles["BodyText"]))
        if data["topical_refs"]:
            story.append(self.pdf_paragraph("Topical Associations (Nave's)", styles["Heading2"]))
            story.append(self.pdf_paragraph(" • ".join(data["topical_refs"]), styles["BodyText"]))
        story.append(self.pdf_paragraph("Treasury of Scripture Knowledge", styles["Heading2"]))
        for ref in data["tsk_refs"]:
            story.append(self.pdf_paragraph(f"{ref['reference']} ({ref['votes']}): {ref['preview']}", styles["BodyText"]))
        return story

    def add_web_to_docx(self, doc, data):
        doc.add_heading(f"Lex Verse Web: {data['display_ref']}", level=1)
        doc.add_paragraph(data["verse"])
        doc.add_heading("Cross-Reference Connections", level=2)
        for conn in data["connections"]:
            doc.add_heading(f"{conn['reference']} (Relevance: {conn['votes']})", level=3)
            doc.add_paragraph(conn["text"])

    def build_web_pdf_story(self, data):
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Spacer
        styles = getSampleStyleSheet()
        self.setup_pdf_styles(styles)
        story = [self.pdf_paragraph(f"Lex Verse Web: {data['display_ref']}", styles["Title"])]
        story.extend([self.pdf_paragraph(data["verse"], styles["BodyText"]), Spacer(1, 12)])
        story.append(self.pdf_paragraph("Cross-Reference Connections", styles["Heading2"]))
        for conn in data["connections"]:
            story.append(self.pdf_paragraph(f"{conn['reference']} (Relevance: {conn['votes']})", styles["Heading3"]))
            story.append(self.pdf_paragraph(conn["text"], styles["BodyText"]))
            story.append(Spacer(1, 8))
        return story

    def prompt_search_export(self, state):
        while True:
            self.render_action_bar(
                "Export",
                [
                    ("d", "DOCX current page"),
                    ("f", "PDF current page"),
                    ("p", "PPTX current page"),
                    ("o", "open exports folder"),
                    ("q", "back"),
                ],
            )
            action = ask("Export action", choices=["d", "f", "p", "o", "q"], default="q").lower()
            if action == "q":
                return
            if action == "o":
                self.open_exports_folder()
                continue

            if action == "d":
                path = self.export_search_docx(state)
            elif action == "f":
                path = self.export_search_pdf(state)
            else:
                path = self.export_search_pptx(state)
            if path:
                self.open_export(path)
                return

    def search_result_ref(self, state, user_number):
        if not user_number.isdigit():
            return None
        idx = int(user_number) - state["offset"] - 1
        if idx < 0 or idx >= len(state["results"]):
            return None
        return state["results"][idx][0]

    def display_search(self, query, page=1, limit=10, interactive=None):
        state = self.resolve_search(query, page=page, limit=limit)
        if not state:
            return False
        use_interactive = (console.is_terminal and stdin_is_interactive()) if interactive is None else interactive
        use_interactive = use_interactive and page == 1 and state["page_count"] > 1
        if not use_interactive:
            self.render_search_page(state)
            return True
        while True:
            console.clear()
            self.render_search_page(state, interactive=True)
            nav = ask("Search action", default="q").strip().lower()
            if nav == "q":
                return True
            if nav == "e":
                self.prompt_search_export(state)
                ask("Press Enter to continue", default="")
                continue
            if nav.isdigit():
                ref = self.search_result_ref(state, nav)
                if ref:
                    self.display_study(ref, actions=True)
                continue
            read_match = re.match(r"^r\s+(\d+)$", nav)
            if read_match:
                ref = self.search_result_ref(state, read_match.group(1))
                if ref:
                    self.display_verse(self.format_display_ref(ref))
                    ask("Press Enter to return to search", default="")
                continue
            if nav not in {"n", "p"}:
                continue
            next_page = state["page"] + 1 if nav == "n" else state["page"] - 1
            if next_page < 1 or next_page > state["page_count"]:
                continue
            next_state = self.resolve_search(query, page=next_page, limit=limit)
            if next_state:
                state = next_state
        return True

    def strongs_usage_footer(self, strongs_id, page, limit, total, shown, show_all=False):
        if not total:
            return ""
        if show_all:
            return f"\n\n[dim]Showing all {total} verses. Compact view: lex strongs {strongs_id}[/]"

        page = max(1, int(page or 1))
        limit = max(1, int(limit or 8))
        start = ((page - 1) * limit) + 1 if shown else 0
        end = start + shown - 1 if shown else 0
        page_count = max(1, (total + limit - 1) // limit)
        page_label = f"Page {page}/{page_count}" if page <= page_count else f"Page {page} requested; last page is {page_count}"
        pieces = [f"Showing {start}-{end} of {total} verses", page_label]
        if page < page_count:
            pieces.append(f"Next: lex strongs {strongs_id} --page {page + 1} --limit {limit}")
        if limit != 25:
            pieces.append(f"More per page: lex strongs {strongs_id} --limit 25")
        pieces.append(f"All: lex strongs {strongs_id} --all")
        return "\n\n[dim]" + "  |  ".join(pieces) + "[/]"

    def find_strongs_rows(self, query):
        """Return [(number, word, pronunciation, definition)] for a Strong's number,
        a pronunciation, or a lexicon full-text match (at most 5 rows)."""
        if re.match(r'^[GH]\d+$', query.upper()):
            _, strongs_db_key, _ = self.normalize_strongs_key(query)
            res = self.strongs_db.query(
                "SELECT number, word, pronunciation, definition FROM strongs WHERE number = ?",
                (strongs_db_key or query.upper(),),
            )
        else:
            normalized = self.normalize_term(query)
            res = self.strongs_db.query(
                """
                SELECT number, word, pronunciation, definition
                FROM strongs
                WHERE lower(replace(replace(replace(pronunciation, '''', ''), '-', ''), ' ', '')) = ?
                LIMIT 5
                """,
                (normalized,)
            )
            if not res:
                safe_query = self.escape_fts_query(query)
                if not safe_query:
                    return []
                res = self.strongs_db.query(
                    """
                    SELECT s.number, s.word, s.pronunciation, s.definition
                    FROM strongs_fts f
                    JOIN strongs s ON s.number = f.number
                    WHERE strongs_fts MATCH ?
                    LIMIT 5
                    """,
                    (safe_query,)
                )
        return res

    def display_strongs(self, query, page=1, limit=8, show_all=False):
        res = self.find_strongs_rows(query)
        for n, w, p, d in res:
            lang = "Greek" if n.startswith('G') else "Hebrew"
            extended_entry = self.lookup_lexicon_entry(n)
            d, _brief_refs = clean_strongs_definition(d)

            definition_text = rich_escape(d or "")
            if extended_entry["step"] and extended_entry["step"].get("definition"):
                step_def = extended_entry["step"]["definition"]
                step_def = rich_lexicon_text(step_def)
                source = rich_escape(str(extended_entry["step"].get("source", "Extended Lexicon")))
                definition_text = f"{step_def}\n\n[dim]---\nSource: {source}\nBrief: {rich_escape(d or '')}[/]"

            usage, total = self.get_strongs_usage(n, page=page, limit=limit, show_all=show_all)
            if usage:
                source_label = "ESV interlinear"
                if self.bible_prefix != "esv":
                    source_label += f" projected to {self.bible_prefix.upper()}"
                usage_text = f"\n\n[bold underline]Verse Usage ({source_label}):[/]"
                for item in usage:
                    disp_ref = self.format_display_ref(item["target_ref"])
                    count_note = f" x{item['token_count']}" if item["token_count"] > 1 else ""
                    preview = rich_escape(item["text"][:240])
                    usage_text += f"\n[cyan]{rich_escape(disp_ref)}[/][dim]{count_note}[/] {preview}"
                if not show_all:
                    remaining = total - (max(1, int(page or 1)) * max(1, int(limit or 8)))
                    if remaining > 0:
                        usage_text += f"\n[dim]... and {remaining} more verses.[/]"
                usage_text += self.strongs_usage_footer(n, page, limit, total, len(usage), show_all=show_all)
                definition_text += usage_text
            elif total:
                definition_text += (
                    "\n\n[bold underline]Verse Usage (ESV interlinear):[/]"
                    f"\n[dim]No verses on page {max(1, int(page or 1))}.[/]"
                    + self.strongs_usage_footer(n, page, limit, total, 0, show_all=show_all)
                )
            elif self.strongs_refs_db:
                definition_text += "\n\n[dim]No verse usage found in the ESV interlinear index.[/]"
            console.print(Panel(f"[lexicon.word]{rich_escape(w or '')}[/] ({rich_escape(p or '')})\n\n{definition_text}", title=f"📚 {lang} Lexicon: {n}", border_style="blue"))
        return bool(res)

    def find_english_strongs(self, query):
        """Return [(number, word, pronunciation, definition, matched_gloss)] for an
        English word: interlinear gloss matches first, then lexicon full text."""
        normalized = self.normalize_term(query)
        if not normalized:
            return []
        exact_results = []
        fuzzy_results = []
        seen = set()
        for strongs_id, entry in self.get_interlinear_strongs().items():
            glosses = self.extract_english_glosses(entry)
            exact_matches = [gloss for gloss in glosses if self.normalize_term(gloss) == normalized]
            fuzzy_matches = [gloss for gloss in glosses if normalized in self.normalize_term(gloss)]
            if not exact_matches and not fuzzy_matches:
                continue
            _, db_key, _ = self.normalize_strongs_key(strongs_id)
            db_rows = self.strongs_db.query(
                "SELECT number, word, pronunciation, definition FROM strongs WHERE number = ?",
                (db_key,)
            ) if db_key else []
            if not db_rows or db_key in seen:
                continue
            seen.add(db_key)
            number, word, pronunciation, definition = db_rows[0]
            item = (number, word, pronunciation, definition, ", ".join((exact_matches or fuzzy_matches)[:3]))
            if exact_matches:
                exact_results.append(item)
            else:
                fuzzy_results.append(item)
        results = exact_results[:8] if exact_results else fuzzy_results[:8]
        safe_query = self.escape_fts_query(query)
        if safe_query:
            db_rows = self.strongs_db.query(
                """
                SELECT strongs.number, strongs.word, strongs.pronunciation, strongs.definition
                FROM strongs_fts
                JOIN strongs USING(number)
                WHERE strongs_fts MATCH ?
                LIMIT 12
                """,
                (safe_query,)
            )
            for n, w, p, d in db_rows:
                if n in seen:
                    continue
                results.append((n, w, p, d, query))
                seen.add(n)
                if len(results) >= 12:
                    break
        return results

    def display_english_strongs(self, query):
        results = self.find_english_strongs(query)
        if not results:
            return False
        table = Table(title=f"🔤 Strong's Lookup: '{rich_escape(query)}'", box=None)
        table.add_column("No.", style="lexicon.num")
        table.add_column("Lemma", style="lexicon.word")
        table.add_column("Pronunciation")
        table.add_column("English", style="text")
        table.add_column("Definition", overflow="fold")
        for number, word, pronunciation, definition, gloss in results:
            definition = clean_strongs_definition(definition)[0]
            table.add_row(*(rich_escape(str(value or "")) for value in (number, word, pronunciation, gloss, definition)))
        console.print(table)
        return True

    def display_dictionary(self, query):
        normalized = query.strip()
        if not normalized:
            return False
        res = self.dictionary_db.query(
            """
            SELECT topic, content, source
            FROM dictionary
            WHERE lower(topic) = lower(?)
            LIMIT 3
            """,
            (normalized,)
        )
        if not res:
            res = self.dictionary_db.query(
                """
                SELECT topic, content, source
                FROM dictionary
                WHERE lower(topic) LIKE lower(?)
                ORDER BY CASE WHEN lower(topic) LIKE lower(?) THEN 0 ELSE 1 END, topic
                LIMIT 3
                """,
                (f"{normalized}%", f"%{normalized}%")
            )
        if not res:
            safe_query = self.escape_fts_query(query)
            if not safe_query:
                return False
            res = self.dictionary_db.query(
                "SELECT topic, content, source FROM dictionary_fts WHERE dictionary_fts MATCH ? LIMIT 3",
                (safe_query,)
            )
        for t, c, s in res:
            console.print(Panel(Markdown(c), title=f"📖 {t} ({s})", border_style="violet"))
        return bool(res)

    def display_encyclopedia(self, query):
        if not self.encyclopedia_db:
            return False
        normalized = query.strip()
        if not normalized:
            return False
        tables = {row[0] for row in self.encyclopedia_db.query("SELECT name FROM sqlite_master WHERE type='table'")}
        if "encyclopedia" not in tables:
            return False
        res = self.encyclopedia_db.query(
            """
            SELECT topic, content, source
            FROM encyclopedia
            WHERE lower(topic) = lower(?)
            LIMIT 3
            """,
            (normalized,)
        )
        if not res:
            res = self.encyclopedia_db.query(
                """
                SELECT topic, content, source
                FROM encyclopedia
                WHERE lower(topic) LIKE lower(?)
                ORDER BY CASE WHEN lower(topic) LIKE lower(?) THEN 0 ELSE 1 END, topic
                LIMIT 3
                """,
                (f"{normalized}%", f"%{normalized}%")
            )
        if not res and "encyclopedia_fts" in tables:
            safe_query = self.escape_fts_query(query)
            if not safe_query:
                return False
            res = self.encyclopedia_db.query(
                """
                SELECT topic, content, source
                FROM encyclopedia_fts
                WHERE encyclopedia_fts MATCH ?
                LIMIT 3
                """,
                (safe_query,)
            )
        for t, c, s in res:
            console.print(Panel(Markdown(c), title=f"📚 {t} ({s})", border_style="cyan"))
        return bool(res)

    def format_naves_entry(self, entry_text):
        # Precise Regex for Verse References: handles "1 Cor 1:1", "Jhn 3:16", etc.
        pattern = r'(\b(?:[1-3]\s?)?[A-Z][a-z]{0,3}\s\d+:\d+[0-9:,\-]*|\b(?:[1-3]\s?)?[A-Z]{2,4}\s\d+:\d+[0-9:,\-]*)'

        formatted_content = Text()
        lines = entry_text.splitlines()

        for line in lines:
            if not line.strip():
                formatted_content.append("\n")
                continue

            stripped = line.lstrip()
            indent_size = len(line) - len(stripped)

            # Determine style based on indentation depth
            if indent_size == 0:
                style = "category" if ACTIVE_THEME_MODE == "dark" else "text"
            elif indent_size <= 5:
                style = "ui.cyan"
            else:
                style = "ui.meta"

            formatted_content.append(" " * indent_size)

            # Handle Bullets
            current_content = stripped
            if stripped.startswith('-'):
                formatted_content.append("-", style="ui.meta")
                current_content = stripped[1:]

            # Highlight Verses without duplication
            last_pos = 0
            for match in re.finditer(pattern, current_content):
                formatted_content.append(current_content[last_pos:match.start()], style=style)
                formatted_content.append(match.group(0), style="verse.ref")
                last_pos = match.end()

            formatted_content.append(current_content[last_pos:], style=style)
            formatted_content.append("\n")

        return formatted_content

    def display_reverse_naves(self, reference):
        ref_norm, book, chap, verse, v_end = self.normalize_ref(reference)
        if not ref_norm or not verse:
            return False

        db_ref = f"{self.bible_prefix}:{ref_norm}"
        topics = self.get_reverse_naves(db_ref)
        if not topics:
            return False

        console.print(Rule(style="ui.border"))
        console.print(f" [dict.topic]Nave's Topics for {reference}[/dict.topic]")
        console.print(Rule(style="ui.border"))
        console.print("")

        topics_text = Text()
        for idx, topic in enumerate(topics):
            if idx > 0:
                topics_text.append("  •  ", style="dim")
            topics_text.append(topic, style="dict.topic")
        console.print(topics_text)
        console.print("")
        console.print(Rule(style="ui.meta"))
        return True

    def display_naves(self, query):
        if not self.naves_db:
            return False
        normalized = query.strip()
        if not normalized:
            return False

        # 1. Try Exact Match first (Fastest)
        res = self.naves_db.query(
            "SELECT subject, entry FROM topics WHERE subject_upper = ?",
            (normalized.upper(),)
        )

        # 2. If no exact match, try Substring Match or FTS
        if not res:
            res = self.naves_db.query(
                "SELECT subject, entry FROM topics WHERE subject_upper LIKE ? ORDER BY subject LIMIT 50",
                (f"%{normalized.upper()}%",)
            )

        if not res:
            try:
                res = self.naves_db.query(
                    "SELECT subject, entry FROM topics_fts WHERE entry MATCH ? LIMIT 20",
                    (normalized,)
                )
            except Exception:
                pass

        if not res:
            # 3. Try Reverse lookup (maybe the query is a verse)
            if self.display_reverse_naves(query):
                return True
            return False

        if len(res) == 1:
            subject, entry = res[0]
            console.print(Panel(
                self.format_naves_entry(entry),
                title=subject,
                title_align="left",
                border_style="ui.border",
                padding=(1, 2),
                expand=True,
            ))
            return True
        else:
            # Multiple results - show picker
            table = Table(title=f"Nave's Results for '{rich_escape(query)}'", border_style="ui.border", box=box.SIMPLE_HEAVY, expand=True)
            table.add_column("ID", justify="right", style="ui.action.key")
            table.add_column("Subject", style="dict.topic")
            for i, row in enumerate(res, 1):
                table.add_row(str(i), row[0])
            console.print(table)
            if not stdin_is_interactive():
                console.print("[dim]Use: lex topic <subject>[/]")
                return True

            try:
                choice = console.input(f"\n [ui.action]Select ID [1-{len(res)}]: [/]").strip()
                idx = int(choice) - 1
                if 0 <= idx < len(res):
                    self.display_naves(res[idx][0]) # Recursive call to show the single entry
                    return True
            except BaseException:  # as before: Ctrl-C, EOF or a bad choice just returns
                pass
            return True

    @staticmethod
    def commentary_sections(db, books, chap, verse=None):
        """Sections of one commentary for a chapter, or those covering one verse.

        ``books`` lists the spellings to try (the edition's book name first,
        then Lex's canonical name), since the commentary databases were built
        from different sources. Returns (title, markdown, source, verse_start,
        verse_end) rows in reading order, or [] when the database is missing.
        """
        if not db:
            return []
        names = list(dict.fromkeys(b for b in books if b))
        # Some editions spell the book "Psalm" (or abbreviate it "Ps"); every
        # commentary database stores it as "Psalms". Try that spelling too.
        if any(b in ("Psalm", "Ps") for b in names) and "Psalms" not in names:
            names.append("Psalms")
        for name in names:
            if verse:
                rows = db.query(
                    "SELECT section_title, markdown, source, verse_start, verse_end FROM commentary "
                    "WHERE book = ? AND chapter = ? AND verse_start <= ? AND verse_end >= ? ORDER BY section_order",
                    (name, chap, verse, verse),
                )
            else:
                rows = db.query(
                    "SELECT section_title, markdown, source, verse_start, verse_end FROM commentary "
                    "WHERE book = ? AND chapter = ? ORDER BY section_order",
                    (name, chap),
                )
            if rows:
                return rows
        return []

    def display_commentary(self, query):
        ref_norm, book, chap, verse, v_end = self.normalize_ref(query)
        if not ref_norm:
            return False

        ref_label = f"{book} {chap}"
        if verse:
            ref_label += f":{verse}"

        console.print(Rule(style="ui.border"))
        console.print(f" [dict.topic]Commentary: {ref_label}[/dict.topic]")
        console.print(Rule(style="ui.border"))
        console.print("")

        # Ensure we use the DB-specific book name
        db_book = self.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)

        found = False
        for _commentator, attr, colour in COMMENTARY_SOURCES:
            for title, md, src, _v_start, _v_end in self.commentary_sections(getattr(self, attr, None), (db_book, book), chap, verse):
                found = True
                console.print(Panel(Markdown(md), title=f"📜 {src}: {title}", border_style=colour))

        if not found:
            console.print(f"[warning]No commentary notes found for {ref_label}.[/]")
            return False

        return True

# ---------------------------------------------------------------------------
# Friendly errors: work out what the user meant
# ---------------------------------------------------------------------------
# When a command fails, Lex tries to say why in plain words and to suggest a
# corrected command (difflib close matches over the real flags, subcommands,
# book names and Bible ids; no new data and no network). Messages go to stderr,
# exit codes stay nonzero, colour follows NO_COLOR / LEX_NO_COLOR / TERM=dumb,
# and --json reports {"error": {code, message, reason, suggestions, ...}}.
HELP_FLAG_ALIASES = ("--help", "-help", "-h", "--h")
COMMAND_WORDS = (
    "read", "study", "search", "strongs", "web", "manuscript", "export", "topic", "naves",
    "commentary", "define", "creed", "history", "update", "bible", "version", "help", "commands", "options",
)
_BOOK_PREFIX_WORDS = {"chapter", "chap", "chp", "ch", "book"}


def close_matches(word, choices, n=3, cutoff=0.6):
    """Up to n close matches for word among choices, best first (case-insensitive)."""
    pool = {}
    for choice in choices:
        pool.setdefault(str(choice).lower(), choice)
    hits = difflib.get_close_matches(str(word or "").lower(), list(pool), n=n, cutoff=cutoff)
    return [pool[hit] for hit in hits]


def _compact(text):
    return NORM_RE.sub("", str(text or "").lower())


_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def strip_control(text):
    """Remove terminal control characters (C0, DEL, C1) so echoed input can't inject escapes."""
    text = re.sub(r"[\t\n\r]+", " ", str(text))
    return _CONTROL_CHARS_RE.sub("", text)


def command_line(args, json_mode=False):
    """A suggested command, shell-quoted so it is safe to paste.

    ``args`` is a list of argv tokens, or a string split on whitespace. Every
    token goes through shlex.quote, so user text such as ``$(touch x)`` comes out
    inert. In --json mode it keeps --json unless the tokens already have it.
    """
    tokens = args.split() if isinstance(args, str) else list(args)
    tokens = [strip_control(t) for t in tokens]
    has_json = any(_option_name(t) == "json" for t in tokens)
    prefix = ["lex", "--json"] if json_mode and not has_json else ["lex"]
    return shlex.join(prefix + [t for t in tokens if t])


def stderr_color_enabled():
    return bool(
        sys.stderr.isatty() and not PLAIN_MODE and not os.environ.get("NO_COLOR")
        and not os.environ.get("LEX_NO_COLOR") and os.environ.get("TERM", "") not in {"dumb", ""}
    )


def emit_friendly_error(message, reason=None, suggestions=(), json_mode=False):
    """Print a plain-words error to stderr (text mode). Never prints to stdout."""
    color = stderr_color_enabled()
    red, bold, dim, off = ("\x1b[1;31m", "\x1b[1m", "\x1b[2m", "\x1b[0m") if color else ("", "", "", "")
    message = strip_control(message)
    reason = strip_control(reason) if reason else reason
    lines = [f"{red}lex:{off} {message}"]
    if reason and reason != message:
        lines.append(f"  {reason}")
    suggestions = list(suggestions)
    if suggestions:
        lines.append(f"  {dim}Did you mean:{off}" if len(suggestions) > 1 else f"  {dim}Did you mean{off}:")
        for s in suggestions:
            lines.append(f"    {bold}{command_line(s, json_mode)}{off}")
    sys.stderr.write("\n".join(lines) + "\n")
    sys.stderr.flush()


def option_names(parser=None):
    """Map option name (no dashes) -> registered option string, plus the help aliases."""
    parser = parser or build_arg_parser()
    names = {}
    for action in parser._actions:
        for opt in action.option_strings:
            names.setdefault(opt.lstrip("-"), opt)
    names.setdefault("help", "--help")
    names.setdefault("h", "-h")
    return names


def scope_names():
    return set(BOOK_SCOPE_GROUPS) | set(BOOK_SCOPE_ALIASES)


def interpret_unknown_option(token, parser=None):
    """Return (reason, corrected option strings, extra suggestions) for an unrecognised option token."""
    body = token[2:] if token.startswith("--") else token[1:]
    name, eq, value = body.partition("=")
    names = option_names(parser)
    hits = [names[m] for m in close_matches(name, [n for n in names if len(n) > 1], n=3, cutoff=0.6)]
    fixes = [hit + (eq + value if eq else "") for hit in hits]
    if token.startswith("-") and not token.startswith("--") and name.lower() in scope_names():
        return (
            f"`{token}` is a search scope, not an option. Scopes go after the search words.",
            [],
            [f"search <words> {token}"],
        )
    if fixes:
        reason = f"`{token}` is not an option Lex knows. Options take one or two dashes (`--json` and `-json` both work)."
    else:
        reason = f"`{token}` is not an option Lex knows. Run `lex --help` to see them all."
    return reason, fixes, []


def interpret_usage_error(parser, message):
    """Turn an argparse error string into (message, reason, suggestions)."""
    match = re.match(r"unrecognized arguments: (.*)$", message)
    if match:
        tokens = match.group(1).split()
        reasons, fix_for, extras = [], {}, []
        for token in tokens:
            if token.startswith("-") and len(token) > 1:
                reason, hits, more = interpret_unknown_option(token, parser)
                reasons.append(reason)
                extras.extend(more)
                if hits:
                    fix_for[token] = hits
            else:
                reasons.append(f"`{token}` was not expected here.")
        argv = [t for t in sys.argv[1:] if _option_name(t) != "json"]
        suggestions = []
        first = next(iter(fix_for), None)
        for alt in (fix_for[first] if first else [])[:3]:
            suggestions.append([alt if t == first else (fix_for[t][0] if t in fix_for else t) for t in argv])
        return message, " ".join(dict.fromkeys(reasons)), suggestions + extras
    match = re.match(r"argument ([^:]+): invalid choice: '([^']*)' \(choose from (.*)\)$", message)
    if match:
        flag, bad = match.group(1), match.group(2)
        choices = [c.strip().strip("'") for c in match.group(3).split(",")]
        hits = close_matches(bad, choices, n=3, cutoff=0.5)
        flag = flag.split("/")[0]
        return message, f"`{bad}` is not a valid value for {flag}. Choose one of: {', '.join(choices)}.", [f"{flag} {h}" for h in hits]
    match = re.match(r"argument ([^:]+): invalid int value: '([^']*)'", message)
    if match:
        flag = match.group(1).split("/")[0]
        return message, f"{flag} needs a whole number, for example `{flag} 2`.", []
    return message, "Run `lex --help` to see the options.", []


class FriendlyArgumentParser(argparse.ArgumentParser):
    """argparse with did-you-mean errors on stderr (exit code 2)."""

    def error(self, message):
        message, reason, suggestions = interpret_usage_error(self, message)
        emit_friendly_error(message, reason, suggestions)
        sys.exit(2)


def fail_lookup(agent, part, args, skipped=False):
    """Print the plain-words reason a lookup failed (stderr) with corrected commands."""
    prefix = f"-B {args.bible}" if getattr(args, "bible", None) else ""
    reason, suggestions = diagnose_lookup(agent, part, prefix=prefix)
    verb = "Skipped" if skipped else "Couldn't find"
    emit_friendly_error(f'{verb} "{part}" in {agent.bible_id.upper()}.', reason, suggestions)


def installed_bible_ids():
    return [b for b in CANONICAL_BIBLE_IDS if bible_version_available(b)]


def interpret_unknown_bible(value, rest=""):
    """(reason, suggestions) for an unknown Bible id given to -B / -v / `lex bible`."""
    aliases = [b for b in BIBLE_VERSIONS]
    hits = []
    for hit in close_matches(value, aliases, n=3, cutoff=0.5):
        hit = resolve_bible_id(hit) or hit
        if hit not in hits:
            hits.append(hit)
    reason = f"`{value}` is not a Bible id Lex knows. Available: {', '.join(CANONICAL_BIBLE_IDS)} (see `lex -B`)."
    return reason, [f"-B {hit} {rest}".strip() for hit in hits]


def _edition_label(bible_id):
    return f"the {bible_id.upper()}"


def book_chapter_verses(agent, db_book):
    """{chapter: highest verse} for a book as stored in this edition (empty if absent)."""
    stats = {}
    rows = agent.bible_db.query("SELECT DISTINCT reference FROM bible WHERE reference LIKE ?", (f"%:{db_book}:%",))
    for (ref,) in rows:
        parts = ref.split(":", 1)[1].rsplit(":", 2) if ":" in ref else []
        if len(parts) != 3 or parts[0] != db_book or not parts[1].isdigit() or not parts[2].isdigit():
            continue
        chapter, verse = int(parts[1]), int(parts[2])
        if verse > 0:
            stats[chapter] = max(stats.get(chapter, 0), verse)
    return stats


def _book_alias_choices(agent):
    """compact alias -> display book name for every book Lex can recognise."""
    choices = {}
    for book in BIBLE_BOOKS:
        choices.setdefault(_compact(book), book)
    for names in DEUTEROCANON_SCOPE_BOOKS:
        for alias in names:
            choices.setdefault(_compact(alias), names[0])
    for alias, book in BOOK_SCOPE_ALIASES.items():
        choices.setdefault(_compact(alias), book)
    for key, db_book in agent.canon_map.items():
        choices.setdefault(key, agent.reverse_canon_map.get(db_book, db_book))
    return {k: v for k, v in choices.items() if k}


def book_is_known(agent, name):
    key = _compact(name)
    return key in _book_alias_choices(agent) or key in LXX_REFERENCE_BOOK_ALIASES


def fuzzy_books(agent, text, n=3, cutoff=0.6):
    """Nearest real book names for a misspelt book, best first, no duplicates."""
    choices = _book_alias_choices(agent)
    want = _compact(text)
    scored = {}
    for key in close_matches(want, [k for k in choices if len(k) >= 3], n=12, cutoff=cutoff):
        name = choices[key]
        if name[0].isdigit() and not want[:1].isdigit():
            continue  # "Jhon" means John, not 3 John
        full = difflib.SequenceMatcher(None, want, _compact(name)).ratio()
        score = max(full, 0.8 * difflib.SequenceMatcher(None, want, key).ratio())
        scored[name] = max(score, scored.get(name, 0))
    return sorted(scored, key=lambda name: -scored[name])[:n]


def _split_reference(text):
    """(book words, chapter/verse numbers, tail text) from loosely typed reference text."""
    low = text.lower().strip().translate(REFERENCE_DASH_TRANSLATION)[:128]
    start = next((i for i, ch in enumerate(low) if ch.isdecimal() and not (i == 0 and ch in "1234")), None)
    book = low[:start] if start is not None else low
    tail = low[start:] if start is not None else ""
    words = [w for w in re.split(r"[^a-z0-9]+", book) if w]
    while words and words[-1] in _BOOK_PREFIX_WORDS:
        words.pop()
    return " ".join(words), re.findall(r"\d+", tail), tail


def repaired_reference_forms(book, numbers, tail):
    """Likely intended chapter/verse text for a malformed numeric tail."""
    if not numbers:
        return []
    forms = []
    ranged = bool(re.search(r"-|\bto\b|through|thru", tail))
    if len(numbers) == 1:
        forms.append(numbers[0])
    else:
        forms.append(f"{numbers[0]}:{numbers[1]}")
        if len(numbers) >= 3 and ranged and int(numbers[2]) > int(numbers[1]):
            forms.append(f"{numbers[0]}:{numbers[1]}-{numbers[2]}")
        elif len(numbers) == 2 and ranged and int(numbers[1]) > int(numbers[0]):
            forms.append(f"{numbers[0]}:1-{numbers[1]}")
    return forms


def _other_editions_with(agent, edition, query):
    """Installed editions (other than edition) that contain the book of query."""
    found = []
    for other in installed_bible_ids():
        if other == edition:
            continue
        try:
            other_agent = LexAgent(bible_id=other)
            _ref, book, chap, _verse, _end = other_agent.normalize_ref(query)
            stats = book_chapter_verses(other_agent, book) if book else {}
        except Exception:
            continue
        if stats:
            found.append((other, book, int(chap) in stats if chap else True))
    found.sort(key=lambda item: not item[2])
    return found


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def diagnose_lookup(agent, query, edition=None, prefix="", json_mode=False):
    """Explain a failed lookup. Returns (reason, suggestions); never raises."""
    try:
        return _diagnose_lookup(agent, query, edition or getattr(agent, "bible_id", None) or agent.bible_prefix, prefix)
    except Exception:  # an error path must not hide the original failure
        return f"Lex did not recognise `{query}`.", [f"{prefix} search {query}".strip()]


def _diagnose_lookup(agent, query, edition, prefix):
    pre = (prefix + " ") if prefix else ""
    text = " ".join(str(query).split())
    edition_label = _edition_label(edition) if edition in BIBLE_VERSIONS else "this edition"
    book_text, numbers, tail = _split_reference(text)
    words = text.split()

    # A mistyped subcommand ("serch grace", "strong G3056", "reed John 3:16").
    first = words[0].lower() if words else ""
    if first and first not in COMMAND_WORDS and not book_is_known(agent, first) and not book_is_known(agent, text):
        cmd_hits = close_matches(first, COMMAND_WORDS, n=2, cutoff=0.75)
        if cmd_hits:
            rest = " ".join(words[1:])
            return f"`{words[0]}` is not a Lex command.", [f"{pre}{hit} {rest}".strip() for hit in cmd_hits]

    # No digits: a bare book name or plain words.
    if not numbers:
        if book_text and book_is_known(agent, book_text):
            _ref, db_book, _c, _v, _e = agent.normalize_ref(f"{book_text} 1")
            if book_chapter_verses(agent, db_book):
                return (
                    f"`{text}` is a book name. Add a chapter, and a verse if you want one.",
                    [f"{pre}{db_book} 1", f"{pre}{db_book} 1:1"],
                )
            return _missing_book_reason(agent, edition, edition_label, f"{db_book} 1", db_book, pre)
        near = fuzzy_books(agent, text, cutoff=0.75) if len(words) <= 3 else []
        suggestions = [f"{pre}{b} 1" for b in near]
        suggestions.append(f"{pre}search {text}".strip())
        if near:
            return f"`{text}` is not a Bible book, Strong's number or command Lex knows.", suggestions
        return (
            f"`{text}` is not a Bible reference, Strong's number or command. To look for those words in the text, use search.",
            suggestions[-1:],
        )

    ref_norm, book, chap, verse, v_end = agent.normalize_ref(text)
    if ref_norm:
        return _diagnose_valid_syntax(agent, edition, edition_label, text, book, chap, verse, v_end, pre)

    # The numbers could not be read as chapter[:verse]; offer the likely intended form.
    if book_text and book_is_known(agent, book_text):
        _r, db_book, _c, _v, _e = agent.normalize_ref(f"{book_text} 1")
        forms = [f"{db_book} {f}" for f in repaired_reference_forms(book_text, numbers, tail)]
        forms = [f for f in forms if agent.normalize_ref(f)[0]]
        reason = (
            f"`{text}` is not a reference Lex can read. "
            "A reference is a book, a chapter, and optionally a verse or range, like John 3:16 or John 3:16-18."
        )
        return reason, [pre + f for f in forms[:3]]
    near = fuzzy_books(agent, book_text) if book_text else []
    forms = repaired_reference_forms(book_text, numbers, tail) or [numbers[0]]
    out = []
    for name in near:
        for form in forms[:1]:
            out.append(f"{pre}{name} {form}")
    if book_text:
        reason = f"`{book_text}` is not a book name Lex knows."
        if not out:
            reason += " Book names and common abbreviations work, like John, Jn, 1 Cor or Song of Solomon."
    else:
        reason = f"`{text}` has no book name. A reference needs one, like John 3:16."
    return reason, out


def _missing_book_reason(agent, edition, edition_label, probe, db_book, pre):
    """The book is real but this edition doesn't carry it: say so and point at editions that do."""
    short = edition.upper() if edition in BIBLE_VERSIONS else "this edition"
    apocrypha_keys = {_compact(a) for names in DEUTEROCANON_SCOPE_BOOKS for a in names}
    others = _other_editions_with(agent, edition, probe)
    if edition == "lxx" and db_book in PROTESTANT_NT_BOOKS:
        reason = f"{db_book} isn't in the {short}; the Septuagint is a Greek Old Testament, so it has no New Testament books."
    elif _compact(db_book) in apocrypha_keys:
        reason = f"{db_book} isn't in {edition_label}; it's one of the Apocrypha books."
    else:
        reason = f"{db_book} isn't in {edition_label}."
    if others:
        reason += f" Editions that have it: {', '.join(o[0] for o in others)}."
    else:
        reason += " No other installed edition has it."
    return reason, [f"-B {other} {probe}" for other, _book, _has in others[:3]]


def _diagnose_valid_syntax(agent, edition, edition_label, text, book, chap, verse, v_end, pre):
    stats = book_chapter_verses(agent, book)
    c = int(chap)
    tail = f"{chap}" + (f":{verse}" if verse else "")
    if not stats:
        if not book_is_known(agent, book):
            return f"`{book}` is not a book name Lex knows.", [f"{pre}{name} {tail}" for name in fuzzy_books(agent, book)]
        return _missing_book_reason(agent, edition, edition_label, f"{book} {tail}", book, pre)
    name = agent.reverse_canon_map.get(book, book)
    chapters = max(stats)
    if c < 1:
        return f"Chapters start at 1, so {name} chapter {c} doesn't exist.", [f"{pre}{name} 1"]
    if c > chapters:
        reason = f"{name} has {_plural(chapters, 'chapter')} in {edition_label}; chapter {c} doesn't exist."
        return reason, [f"{pre}{name} {chapters}" if chapters > 1 else f"{pre}{name} 1"]
    max_verse = stats[c]
    if verse and int(verse) < 1:
        return f"Verses start at 1, so {name} {c}:{int(verse)} doesn't exist.", [f"{pre}{name} {c}:1", f"{pre}{name} {c}"]
    if verse and int(verse) > max_verse:
        reason = f"{name} {c} has {_plural(max_verse, 'verse')} in {edition_label}; verse {int(verse)} doesn't exist."
        return reason, [f"{pre}{name} {c}:{max_verse}", f"{pre}{name} {c}"]
    return f"{text} exists in {edition_label}, but Lex has no data to show for it with this command.", []


# ---------------------------------------------------------------------------
# Machine-readable output (--json)
# ---------------------------------------------------------------------------
# `lex --json ...` prints exactly one JSON document on stdout (schema in
# docs/json-output.md), never prompts, never animates, and never writes the
# sticky default Bible, theme, or history. Errors are one JSON object on
# stderr with a nonzero exit code. Bump JSON_SCHEMA_VERSION only for
# breaking changes; adding fields is not breaking.
JSON_SCHEMA_VERSION = 1
JSON_EXIT_INTERNAL = 1
JSON_EXIT_USAGE = 2
JSON_EXIT_NOT_FOUND = 3
JSON_EXIT_DATA = 4
JSON_COMMANDS = ["read", "study", "strongs", "web", "search", "define", "commentary", "naves", "topic", "creed", "history"]
JSON_UNSUPPORTED_COMMANDS = {"manuscript", "export", "help", "commands", "options", "all", "update", "words"}

class JsonExit(Exception):
    """A JSON-mode error: becomes {"error": {...}} on stderr and an exit code."""

    def __init__(self, code, message, exit_code=JSON_EXIT_USAGE, hint=None, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.hint = hint
        self.extra = extra

def _option_name(token):
    """Option name without leading dashes or an attached =value, or None."""
    if token == "-" or not token.startswith("-"):
        return None
    body = token[2:] if token.startswith("--") else token[1:]
    return body.split("=", 1)[0]


def json_mode_requested(argv):
    """True when --json or -json appears before any `--` end-of-options marker."""
    for token in argv:
        if token == "--":
            return False
        if _option_name(token) == "json":
            return True
    return False

def json_envelope(command, edition=None, **fields):
    payload = {"schema_version": JSON_SCHEMA_VERSION, "lex_version": VERSION, "command": command}
    if edition:
        payload["edition"] = edition
        payload["edition_name"] = BIBLE_VERSIONS.get(edition, {}).get("name", edition)
    payload.update(fields)
    return payload

def json_error_payload(code, message, hint=None, **extra):
    error = {"code": code, "message": message}
    if hint:
        error["hint"] = hint
    error.update(extra)
    error.setdefault("reason", message)
    error.setdefault("suggestions", [])
    for key in ("message", "hint", "reason"):
        if isinstance(error.get(key), str):
            error[key] = strip_control(error[key])
    error["suggestions"] = [strip_control(s) for s in error["suggestions"]]
    return {"schema_version": JSON_SCHEMA_VERSION, "lex_version": VERSION, "error": error}

def json_dumps(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

def json_strongs_codes(raw):
    """Normalise "g3056", "H0430", "h3651+h5921" to ["G3056"], ["H430"], ["H3651", "H5921"]."""
    codes = []
    for match in re.findall(r"[GH]\d+", str(raw or "").upper()):
        code = f"{match[0]}{int(match[1:])}"
        if code not in codes:
            codes.append(code)
    return codes

def json_ref_fields(agent, db_ref):
    parts = agent.parse_reference_parts(db_ref)
    if not parts:
        return {"ref": db_ref, "key": db_ref}
    book = agent.reverse_canon_map.get(parts["book"], parts["book"])
    return {
        "ref": f"{book} {parts['chapter']}:{parts['verse']}",
        "key": db_ref,
        "book": book,
        "chapter": parts["chapter"],
        "verse": parts["verse"],
    }

def json_verse(agent, db_ref, text):
    verse = json_ref_fields(agent, db_ref)
    verse["text"] = agent.clean_text(text or "")
    return verse

def json_passage(agent, query):
    """Return a passage dict for a verse, verse range, or chapter, or None."""
    ref_norm, book, chap, verse, v_end = agent.normalize_ref(query)
    if not ref_norm:
        return None
    db_book = agent.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)
    rows = []
    if verse and v_end:
        rows = agent.bible_db.query(
            """
            SELECT reference, text
            FROM bible
            WHERE id >= (SELECT id FROM bible WHERE reference = ? LIMIT 1)
              AND id <= (SELECT id FROM bible WHERE reference = ? LIMIT 1)
            ORDER BY id
            """,
            (f"{agent.bible_prefix}:{db_book}:{chap}:{verse}", f"{agent.bible_prefix}:{db_book}:{chap}:{v_end}"),
        )
        if not rows:
            v_end = None
    if verse and not rows:
        rows = [
            (ref, text) for _, ref, text in agent.bible_db.query(
                "SELECT MIN(id), reference, text FROM bible WHERE reference LIKE ? GROUP BY reference LIMIT 1",
                (f"%:{db_book}:{chap}:{verse}",),
            )
        ]
    elif not verse:
        rows = agent.bible_db.query(
            """
            SELECT reference, text
            FROM bible
            WHERE id IN (
                SELECT MIN(id) FROM bible
                WHERE reference LIKE ? AND reference NOT LIKE '%:0'
                GROUP BY reference
            )
            ORDER BY id
            """,
            (f"%:{db_book}:{chap}:%",),
        )
    verses, seen = [], set()
    for ref, text in rows:
        if ref in seen or ref.endswith(":0"):
            continue
        seen.add(ref)
        verses.append(json_verse(agent, ref, text))
    if not verses:
        return None
    first, last = verses[0], verses[-1]
    label = first.get("book", book)
    if not verse:
        label = f"{label} {first.get('chapter', chap)}"
    elif len(verses) == 1:
        label = first["ref"]
    else:
        label = f"{label} {first.get('chapter')}:{first.get('verse')}-{last.get('verse')}"
    return {
        "query": query,
        "ref": label,
        "book": first.get("book", book),
        "chapter": first.get("chapter"),
        "verse_start": first.get("verse") if verse else None,
        "verse_end": last.get("verse") if verse else None,
        "verses": verses,
    }

def json_read(agent, edition, query):
    parts = [p.strip() for p in re.split(r"[,;]+", query) if p.strip()]
    passages, missing = [], []
    for part in parts:
        passage = json_passage(agent, part)
        if passage:
            passages.append(passage)
        else:
            missing.append(part)
    if not passages:
        reason, suggestions = diagnose_lookup(agent, missing[0] if missing else query, edition)
        raise JsonExit(
            "not_found", f"No verse or chapter found for: {query}", JSON_EXIT_NOT_FOUND,
            hint="Check the reference, or use `lex --json search <terms>` for words and `lex --json strongs <number>` for Strong's.",
            reason=reason, suggestions=[command_line(s, True) for s in suggestions],
        )
    return json_envelope("read", edition, query=query, passages=passages, not_found=missing)

def json_study_verse(agent, query):
    ref_norm, book, chap, verse, _v_end = agent.normalize_ref(query)
    if not ref_norm:
        return None, f"Not a Bible reference: {query}"
    db_book = agent.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)
    res = agent.bible_db.query(
        "SELECT MIN(id), reference, text FROM bible WHERE reference LIKE ? GROUP BY reference LIMIT 1",
        (f"%:{db_book}:{chap}:{verse or '1'}",),
    )
    if not res:
        return None, f"No verse found for: {query}"
    _, db_ref, text = res[0]
    item = json_verse(agent, db_ref, text)
    version = (agent.parse_reference_parts(db_ref) or {}).get("version")
    if version == "lxx":
        found = json_lxx_study_item(agent, item, db_ref)
        return (found, None) if found else (None, f"No parsed LXX data for {item['ref']}.")
    if version == "vulg":
        return json_vulgate_study_item(agent, item), None
    if version in WORDTAG_EDITIONS:
        if not os.path.isfile(WORDTAGS_DB_PATH):
            raise JsonExit(
                "data_missing", "Selected-edition Strong's word-tag data is not installed.", JSON_EXIT_DATA,
                hint="Run `lex update` to install the local word-tag data.",
            )
        tagged = agent.wordtag_rows_for_ref(db_ref)
        if tagged is None:
            return None, f"No selected-edition Strong's word tags found for {item['ref']}."
        language = "Greek" if any(
            number.startswith("G") for _word, numbers, _tier in tagged for number in numbers
        ) else "Hebrew / Aramaic"
        source = read_step_source_verse(db_ref)
        source_tokens = project_step_tokens(tagged, source)
        item["source"] = {
            "base": "CrossWire KJV Strong's word tags",
            "original_language_corpus": source["corpus"] if source else None,
            "source_key": source["source_ref"] if source else db_ref,
            "confidence": "proxy",
            "warning": (
                "Greek/Hebrew forms come from STEPBible; English Strong's links are projected from "
                "CrossWire's KJV tagging onto the selected edition. This is not an exact translation alignment."
            ),
            "language": (source["language"].title() if source else language),
        }
        # Keep the established proxy-mode `source_text` null contract; expose
        # the newly available STEP verse in additive, provenance-specific keys.
        item["source_text"] = None
        item["source_translit"] = None
        item["original_language_text"] = (
            " ".join(token["surface"] for token in source["tokens"]) if source else None
        )
        item["original_language_translit"] = (
            " ".join(token["translit"] or "" for token in source["tokens"]).strip() if source else None
        )
        tokens = []
        lexicon_cache = {}
        source_by_position = {}
        position = 1
        for words, _numbers, _tier, matched in source_tokens:
            source_by_position[position] = matched
            position += len(words)
        for position, (word, numbers, _tier) in enumerate(tagged, start=1):
            source_match = source_by_position.get(position, [])
            codes = json_strongs_codes(" ".join(numbers))
            glosses, lemmas, translits = [], [], []
            for number in codes:
                if number not in lexicon_cache:
                    lexicon_cache[number] = agent.lookup_lexicon_entry(number)
                entry = lexicon_cache[number]
                step = entry.get("step") or {}
                lemma = step.get("lemma") or (entry["db"][1] if entry.get("db") else "")
                gloss = step.get("gloss") or ""
                lemma_translit = step.get("translit") or ""
                if not gloss and entry.get("db"):
                    gloss = re.sub(r"<[^>]+>", "", entry["db"][3] or "").split(";")[0][:60]
                if lemma:
                    lemmas.append(lemma)
                if gloss:
                    glosses.append(gloss)
                if lemma_translit:
                    translits.append(lemma_translit)
            tokens.append({
                "position": position,
                "word": word,
                "strongs": codes,
                "gloss": "; ".join(glosses) or None,
                "lemma": "; ".join(lemmas) or None,
                "lemma_translit": "; ".join(translits) or None,
                "surface": " ".join(token["surface"] for token in source_match) or None if source_match else None,
                "translit": " ".join(token["translit"] or "" for token in source_match).strip() or None if source_match else None,
                "morph": "; ".join(token["morph"] or "" for token in source_match).strip() or None if source_match else None,
                "source_order": [token["source_order"] for token in source_match] if source_match else None,
                "confidence": "proxy" if codes else "untagged",
            })
        item["tokens"] = tokens
        return item, None
    route = agent.resolve_study_source_route(db_ref)
    if not route:
        raise JsonExit(
            "unsupported_edition", f"--json study does not support {(version or '').upper()} yet.", JSON_EXIT_USAGE,
            hint="Use -B esv for direct ESV interlinear data or -B gen, kj16, or kjv for selected-edition Strong's word tags.",
        )
    source = {
        "base": route["target_base"],
        "source_key": route.get("source_ref"),
        "confidence": route["confidence"],
        "warning": route.get("warning"),
    }
    item["source"] = source
    if not route.get("source_ref"):
        item["tokens"] = []
        item["source_text"] = None
        item["source_translit"] = None
        return item, None
    row = agent.resolve_interlinear_row(route["source_ref"])
    if not row or not row.get("p"):
        return None, f"No local interlinear data found for {item['ref']}."
    parsed = [agent.parse_interlinear_token(token) for token in row["p"]]
    source["language"] = agent.detect_source_language(parsed)
    ordered = sorted(
        [token for token in parsed if token["surface"]],
        key=lambda token: token["source_order"] if token["source_order"] is not None else 9999,
    )
    item["source_text"] = " ".join(token["surface"] for token in ordered) or None
    item["source_translit"] = " ".join(token["translit"] for token in ordered if token["translit"]) or None
    tokens = []
    for position, token in enumerate(parsed, start=1):
        codes = json_strongs_codes(token["strongs"])
        tokens.append({
            "position": position,
            "word": token["english"] or None,
            "strongs": codes,
            "gloss": token["gloss"] or None,
            "lemma": token["lemma"] or None,
            "lemma_translit": token["lemma_translit"] or None,
            "surface": token["surface"] or None,
            "translit": token["translit"] or None,
            "morph": token["morph"] or None,
            "source_order": token["source_order"],
            "confidence": route["confidence"] if codes else "untagged",
        })
    item["tokens"] = tokens
    return item, None

def json_study(agent, edition, query):
    parts = [p.strip() for p in re.split(r"[,;]+", query) if p.strip()]
    verses, missing = [], []
    for part in parts:
        item, problem = json_study_verse(agent, part)
        if item:
            verses.append(item)
        else:
            missing.append({"query": part, "message": problem})
    if not verses:
        raise JsonExit(
            "not_found", missing[0]["message"] if missing else f"No study data for: {query}", JSON_EXIT_NOT_FOUND,
            hint="Run `lex update` if interlinear data is missing.",
        )
    return json_envelope("study", edition, query=query, verses=verses, not_found=missing)

def json_strongs_entry(agent, number, word, pronunciation, definition, page, limit, show_all):
    brief, brief_refs = clean_strongs_definition(definition)
    extended = agent.lookup_lexicon_entry(number)
    long_definition = None
    if extended["step"] and extended["step"].get("definition"):
        long_definition = {
            "text": " ".join(plain_lexicon_text(extended["step"]["definition"]).split()),
            "source": str(extended["step"].get("source") or "Extended Lexicon"),
        }
    page = max(1, int(page or 1))
    limit = max(1, min(int(limit or 8), 250))
    usage, total = agent.get_strongs_usage(number, page=page, limit=limit, show_all=show_all)
    verses = []
    for item in usage:
        verse = json_ref_fields(agent, item["target_ref"])
        verse["source_key"] = item["source_ref"]
        verse["token_count"] = item["token_count"]
        verse["text"] = item["text"]
        verses.append(verse)
    projected_to = agent.bible_prefix if agent.bible_prefix != "esv" else None
    return {
        "number": number,
        "language": "greek" if number.upper().startswith("G") else "hebrew",
        "lemma": word or None,
        "pronunciation": pronunciation or None,
        "brief": " ".join((brief or "").split()) or None,
        "brief_refs": brief_refs,
        "definition": long_definition,
        "usage": {
            "index": "esv-interlinear",
            "indexed": bool(total),
            "projected_to": projected_to,
            "total": total,
            "page": None if show_all else page,
            "limit": None if show_all else limit,
            "page_count": 1 if show_all else max(1, (total + limit - 1) // limit),
            "all": bool(show_all),
            "verses": verses,
            "note": None if total else (
                "Not in the ESV interlinear index. This is not proof the word never occurs: "
                "Textus Receptus-only words and some Hebrew tags are missing from the ESV-keyed index."
            ),
        },
    }

def json_strongs(agent, edition, query, page, limit, show_all):
    query = query.strip()
    if re.fullmatch(r"[GHgh]\d+", query):
        rows = agent.find_strongs_rows(query)
        if not rows:
            raise JsonExit("not_found", f"No Strong's entry for {query.upper()}.", JSON_EXIT_NOT_FOUND)
        entries = [json_strongs_entry(agent, *row, page, limit, show_all) for row in rows]
        return json_envelope("strongs", edition, query=query, match="number", entries=entries)
    english = agent.find_english_strongs(query)
    if english:
        results = []
        for number, word, pronunciation, definition, matched in english:
            brief, brief_refs = clean_strongs_definition(definition)
            results.append({
                "number": number,
                "language": "greek" if str(number).upper().startswith("G") else "hebrew",
                "lemma": word or None,
                "pronunciation": pronunciation or None,
                "matched": matched or None,
                "brief": " ".join((brief or "").split()) or None,
                "brief_refs": brief_refs,
            })
        return json_envelope("strongs_search", edition, query=query, match="english", results=results)
    rows = agent.find_strongs_rows(query)
    if not rows:
        raise JsonExit("not_found", f"No Strong's entries found for: {query}", JSON_EXIT_NOT_FOUND)
    entries = [json_strongs_entry(agent, *row, page, limit, show_all) for row in rows]
    return json_envelope("strongs", edition, query=query, match="lexicon", entries=entries)

def json_web(agent, edition, query, limit):
    ref_norm, book, chap, verse, _v_end = agent.normalize_ref(query)
    if not ref_norm or not verse:
        raise JsonExit("usage", "Cross-references need a single verse, e.g. `lex --json web John 3:16`.", JSON_EXIT_USAGE)
    db_book = agent.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)
    rows = agent.bible_db.query(
        "SELECT MIN(id), reference, text FROM bible WHERE reference LIKE ? GROUP BY reference LIMIT 1",
        (f"%:{db_book}:{chap}:{verse}",),
    )
    if not rows:
        raise JsonExit("not_found", f"No verse found for: {query}", JSON_EXIT_NOT_FOUND)
    _, db_ref, text = rows[0]
    limit = max(1, min(int(limit or 12), 100))
    links = []
    for rank, (to_ref, votes) in enumerate(agent.get_tsk_crossrefs(db_ref)[:limit], start=1):
        target = agent.parse_tsk_ref(to_ref)
        links.append({
            "rank": rank,
            "ref": agent.format_tsk_display_ref(to_ref),
            "key": target,
            "tsk_ref": to_ref,
            "votes": votes,
            "text": agent.get_crossref_text(to_ref),
        })
    return json_envelope(
        "web", edition, query=query, verse=json_verse(agent, db_ref, text),
        source="openbible-tsk", limit=limit, cross_references=links,
    )

def json_search(agent, edition, query, page, limit):
    state = agent.resolve_search(query, page=page or 1, limit=limit or 10)
    if not state:
        unknown_scope = getattr(agent, "last_search_scope_unknown", None)
        if unknown_scope:
            raise JsonExit(
                "usage",
                f"Unknown book scope {unknown_scope}",
                JSON_EXIT_USAGE,
                hint="Use a book or group such as -psalms, -nt, -gospels, -apocrypha; see `lex search`.",
            )
        missing_scope = getattr(agent, "last_search_scope_missing", None)
        if missing_scope:
            raise JsonExit(
                "not_found",
                f"Book scope {missing_scope} is not in edition {edition}",
                JSON_EXIT_NOT_FOUND,
            )
        raise JsonExit("not_found", f"No scripture search results for: {query}", JSON_EXIT_NOT_FOUND)
    results = []
    for idx, (ref, text) in enumerate(state["results"], start=1):
        item = {"rank": state["offset"] + idx}
        item.update(json_verse(agent, ref, text))
        results.append(item)
    scope = state.get("scope")
    return json_envelope(
        "search", edition,
        query=state["query"],
        effective_query=state["effective_query"],
        corrections=[{"from": old, "to": new} for old, new in state.get("corrections") or []],
        mode=state["mode"],
        scope={"label": scope["label"], "books": list(scope["books"])} if scope else None,
        page=state["page"], limit=state["limit"], page_count=state["page_count"], total=state["total"],
        results=results,
    )

def json_markdown_text(markdown):
    """Markdown source as plain text: drop emphasis/heading markers, keep line breaks."""
    text = re.sub(r"^#{1,6}\s*", "", markdown or "", flags=re.M)
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"\1", text)
    return text.strip()

# Table names are keys only; every statement is a fixed literal so Bandit B608
# does not see string-built SQL. Values are always bound parameters.
_JSON_DEFINE_SQL = {
    "dictionary": {
        "exact": "SELECT topic, content, source FROM dictionary WHERE lower(topic) = lower(?) LIMIT 3",
        "prefix": (
            "SELECT topic, content, source FROM dictionary WHERE lower(topic) LIKE lower(?) "
            "ORDER BY CASE WHEN lower(topic) LIKE lower(?) THEN 0 ELSE 1 END, topic LIMIT 3"
        ),
        "fulltext": "SELECT topic, content, source FROM dictionary_fts WHERE dictionary_fts MATCH ? LIMIT 3",
        "fts": "dictionary_fts",
    },
    "encyclopedia": {
        "exact": "SELECT topic, content, source FROM encyclopedia WHERE lower(topic) = lower(?) LIMIT 3",
        "prefix": (
            "SELECT topic, content, source FROM encyclopedia WHERE lower(topic) LIKE lower(?) "
            "ORDER BY CASE WHEN lower(topic) LIKE lower(?) THEN 0 ELSE 1 END, topic LIMIT 3"
        ),
        "fulltext": "SELECT topic, content, source FROM encyclopedia_fts WHERE encyclopedia_fts MATCH ? LIMIT 3",
        "fts": "encyclopedia_fts",
    },
}


def json_define(agent, edition, query):
    def rows_for(db, table):
        sql = _JSON_DEFINE_SQL.get(table)
        if not db or not sql:
            return []
        tables = {row[0] for row in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
        if table not in tables:
            return []
        res = db.query(sql["exact"], (query,))
        match = "exact"
        if not res:
            match = "prefix"
            res = db.query(sql["prefix"], (f"{query}%", f"%{query}%"))
        if not res and sql["fts"] in tables:
            safe = agent.escape_fts_query(query)
            if safe:
                match = "fulltext"
                res = db.query(sql["fulltext"], (safe,))
        return [{"topic": t, "source": s, "match": match, "text": json_markdown_text(c), "markdown": c} for t, c, s in res]

    dictionary = rows_for(agent.dictionary_db, "dictionary")
    encyclopedia = rows_for(agent.encyclopedia_db, "encyclopedia")
    if not dictionary and not encyclopedia:
        raise JsonExit("not_found", f"No dictionary or encyclopedia entry found for: {query}", JSON_EXIT_NOT_FOUND)
    return json_envelope("define", edition, query=query, dictionary=dictionary, encyclopedia=encyclopedia)

def json_commentary(agent, edition, query):
    ref_norm, book, chap, verse, _v_end = agent.normalize_ref(query)
    if not ref_norm:
        raise JsonExit("not_found", f"Not a Bible reference: {query}", JSON_EXIT_NOT_FOUND)
    db_book = agent.canon_map.get(re.sub(r"[^a-z0-9]+", "", book.lower()), book)
    notes = []
    for commentator, attr, _colour in COMMENTARY_SOURCES:
        rows = agent.commentary_sections(getattr(agent, attr, None), (db_book, book), chap, verse)
        for title, markdown, source, v_start, v_end in rows:
            notes.append({
                "commentator": commentator, "source": source, "title": title,
                "verse_start": v_start, "verse_end": v_end,
                "text": json_markdown_text(markdown), "markdown": markdown,
            })
    ref_label = f"{book} {chap}" + (f":{verse}" if verse else "")
    if not notes:
        raise JsonExit("not_found", f"No commentary notes found for {ref_label}.", JSON_EXIT_NOT_FOUND)
    return json_envelope(
        "commentary", edition, query=query, ref=ref_label, book=book, chapter=int(chap),
        verse=int(verse) if verse else None, sections=notes,
    )

NAVES_REF_PATTERN = re.compile(r"\b(?:[1-3]\s?)?[A-Z][a-z]{0,3}\s\d+:\d+[0-9:,\-]*|\b(?:[1-3]\s?)?[A-Z]{2,4}\s\d+:\d+[0-9:,\-]*")

def json_naves(agent, edition, query):
    if not agent.naves_db:
        raise JsonExit("data_missing", "Nave's Topical Bible data is not installed.", JSON_EXIT_DATA, hint="Run `lex update`.")
    rows = agent.naves_db.query("SELECT subject, entry FROM topics WHERE subject_upper = ?", (query.upper(),))
    match = "exact"
    if not rows:
        match = "substring"
        rows = agent.naves_db.query(
            "SELECT subject, entry FROM topics WHERE subject_upper LIKE ? ORDER BY subject LIMIT 50", (f"%{query.upper()}%",)
        )
    if not rows:
        match = "fulltext"
        try:
            rows = agent.naves_db.query("SELECT subject, entry FROM topics_fts WHERE entry MATCH ? LIMIT 20", (query,))
        except sqlite3.Error:
            rows = []
    if rows:
        topics = [
            {"subject": subject, "entry": entry.strip("\n"), "refs": [m.strip() for m in NAVES_REF_PATTERN.findall(entry)]}
            for subject, entry in rows
        ]
        return json_envelope("naves", edition, query=query, match=match, topics=topics)
    ref_norm, _book, _chap, verse, _v_end = agent.normalize_ref(query)
    if ref_norm and verse:
        db_ref = f"{agent.bible_prefix}:{ref_norm}"
        subjects = agent.get_reverse_naves(db_ref)
        if subjects:
            return json_envelope(
                "naves", edition, query=query, match="verse", verse=json_ref_fields(agent, db_ref), subjects=list(subjects),
            )
    raise JsonExit("not_found", f"No Nave's Topical Bible entry found for: {query}", JSON_EXIT_NOT_FOUND)

def json_creed_document(agent, topic, source):
    sections = agent.build_creed_sections(topic)
    aligned = {entry["title"]: entry["lines"] for entry in (agent.creed_aligned_sections(topic, sections) or [])}
    out = []
    for section in sections:
        original, language = agent.get_creed_original(topic, section["title"])
        body = "\n\n".join(section["body_parts"])
        entry = {
            "title": section["title"],
            "text": json_markdown_text(body),
            "markdown": body,
            "proofs": list(section["proofs"]),
            "original": {"language": language, "text": original} if original else None,
        }
        # Only the bilingual creeds carry aligned lines; other documents keep
        # their JSON exactly as before.
        if section["title"] in aligned:
            entry["lines"] = aligned[section["title"]]
        out.append(entry)
    return {
        "topic": topic,
        "source": source,
        "tradition": agent.creed_tradition(topic),
        "date": agent.format_creed_source(topic, source).split(" | ")[0],
        "description": agent.format_creed_source(topic, source),
        "note": CREED_NOTES.get(topic),
        "section_count": len(out),
        "sections": out,
    }

def json_creed(agent, edition, query):
    if not query:
        rows = sorted(
            agent.creeds_db.query("SELECT topic, source FROM creeds GROUP BY topic, source"),
            key=lambda row: agent.creed_tradition_sort_key(row[0]),
        )
        documents = [{
            "id": i, "topic": t, "source": s, "tradition": agent.creed_tradition(t),
            "date": agent.format_creed_source(t, s).split(" | ")[0],
            "section_count": len(agent.build_creed_sections(t)),
        } for i, (t, s) in enumerate(rows, start=1)]
        return json_envelope("creed_list", edition, documents=documents)
    matches = agent.find_creed_topics(query)
    if len(matches) == 1:
        return json_envelope("creed", edition, query=query, document=json_creed_document(agent, *matches[0]))
    if matches:
        return json_envelope("creed_matches", edition, query=query, matches=[
            {"topic": t, "source": s, "tradition": agent.creed_tradition(t), "section_count": len(agent.build_creed_sections(t))}
            for t, s in matches
        ])
    rows = agent.creeds_db.query(
        "SELECT topic, content, source FROM creeds WHERE content LIKE ? AND content NOT LIKE '[]%' LIMIT 8", (f"%{query}%",)
    )
    if not rows:
        raise JsonExit("not_found", f"No creed or confession entry found for: {query}", JSON_EXIT_NOT_FOUND)
    hits = [{
        "topic": t, "title": agent.extract_creed_title(c) or t, "source": s,
        "text": json_markdown_text(agent.strip_creed_title(c)), "proofs": agent.extract_scripture_refs(c),
    } for t, c, s in rows]
    return json_envelope("creed_search", edition, query=query, results=hits)

def json_history(agent, edition, limit):
    rows = agent.load_query_history(limit=limit or 10)
    items = [{"ts": row.get("ts") or None, "edition": row.get("version") or None, "command": row.get("command")} for row in rows]
    return json_envelope("history", edition, limit=limit or 10, items=items)

def json_lxx_study_item(agent, item, db_ref):
    if not agent.lxx_db:
        raise JsonExit(
            "data_missing", "Parsed LXX study data (lxx.db) is not installed.", JSON_EXIT_DATA,
            hint="`lex -B lxx` reading works; study needs the parsed LXX dataset.",
        )
    rows = agent.get_lxx_tokens(db_ref)
    if not rows:
        return None
    tokens = []
    for position, token in enumerate(rows, start=1):
        codes = json_strongs_codes(token["strongs"])
        candidates = json_strongs_codes(token.get("candidate_strongs"))
        tokens.append({
            "position": position, "word": None, "strongs": codes, "gloss": token["gloss"] or None,
            "lemma": token["lemma"] or None, "lemma_translit": None, "surface": token["surface"] or None,
            "translit": None, "morph": token["morph"] or None, "source_order": token["source_order"],
            "confidence": "direct" if codes else ("candidate" if candidates else "untagged"),
            "candidate_strongs": candidates,
            "candidate_confidence": token.get("candidate_confidence") or None,
            "pos": token["pos"] or None,
            "dependency": token["dependency"] or None,
            "head": token["head"],
        })
    item["source"] = {
        "base": "LXX (Rahlfs parsed)", "source_key": db_ref, "confidence": "direct",
        "warning": agent.describe_lxx_coverage(rows), "language": "Greek",
    }
    item["source_text"] = " ".join(t["surface"] for t in rows if t["surface"]) or None
    item["source_translit"] = None
    item["tokens"] = tokens
    return item

def json_vulgate_study_item(agent, item):
    if not agent.latin_db:
        raise JsonExit(
            "data_missing", "Latin dictionary data (latin.db) is not installed.", JSON_EXIT_DATA,
            hint="`lex -B vulg` reading works; study needs latin.db.",
        )
    tokens = []
    for position, word in enumerate(re.findall(r"\b\w+\b", item["text"]), start=1):
        entry = agent.latin_db.query(
            "SELECT headword, part_of_speech, definition FROM latin WHERE normalized = ? LIMIT 1", (word.lower(),)
        )
        headword, pos, definition = entry[0] if entry else (None, None, None)
        tokens.append({
            "position": position, "word": None, "strongs": [], "gloss": definition or None, "lemma": headword,
            "lemma_translit": None, "surface": word, "translit": None, "morph": None, "source_order": position - 1,
            "confidence": "lexicon" if entry else "untagged", "pos": pos or None,
        })
    item["source"] = {
        "base": "Clementine Vulgate + latin.db", "source_key": item["key"], "confidence": "lexicon",
        "warning": "Latin words are matched to dictionary headwords by spelling only; no Strong's tagging.",
        "language": "Latin",
    }
    item["source_text"] = item["text"]
    item["source_translit"] = None
    item["tokens"] = tokens
    return item

def json_dispatch(raw_argv):
    parser = build_arg_parser()

    def usage_error(message):
        message, reason, suggestions = interpret_usage_error(parser, message)
        raise JsonExit(
            "usage", message, JSON_EXIT_USAGE, hint="Run `lex help`; JSON schema: docs/json-output.md",
            reason=reason, suggestions=[command_line(s, True) for s in suggestions],
        )

    parser.error = usage_error
    argv = protect_search_scope_flags(raw_argv)
    bare_flag = find_bare_value_flag(argv)
    if bare_flag:
        raise JsonExit("usage", f"`{bare_flag}` needs a value.", JSON_EXIT_USAGE, hint=f"Run `lex {bare_flag}` for an explainer.")
    args, unknown = parser.parse_known_args(argv)
    args.query = [f"-{q[len('__lexscope__'):]}" if q.startswith("__lexscope__") else q for q in args.query]
    query = " ".join(args.query).strip()
    words = query.split()
    first = words[0].lower() if words else ""

    if args.bible_version or (first in {"version", "bible"}):
        requested = args.bible_version or (words[1] if len(words) > 1 else "<version>")
        raise JsonExit(
            "sticky_default_in_json", "`-v`, `lex version` and `lex bible` change the saved default Bible, so --json does not allow them.",
            JSON_EXIT_USAGE, hint=f"Use `-B {requested}` to pick a Bible for one command.",
        )
    if args.clear or (first == "history" and len(words) > 1):
        raise JsonExit(
            "unsupported_in_json", "Clearing history changes saved state, so --json does not allow it.", JSON_EXIT_USAGE,
            hint="Run `lex history clear` without --json.",
        )
    if args.update or args.credits or args.next or args.prev or first in JSON_UNSUPPORTED_COMMANDS:
        raise JsonExit(
            "unsupported_in_json", f"`{first or 'that option'}` does not have JSON output yet.", JSON_EXIT_USAGE,
            supported=JSON_COMMANDS,
        )

    edition = None
    if args.bible:
        edition = resolve_bible_id(args.bible)
        if not edition:
            reason, suggestions = interpret_unknown_bible(args.bible, query)
            raise JsonExit(
                "unknown_edition", f"Unknown Bible version: {args.bible}", JSON_EXIT_USAGE, available=CANONICAL_BIBLE_IDS,
                reason=reason, suggestions=[command_line(s, True) for s in suggestions],
            )

    if unknown:
        if first in {"search", "serch", "read"} and all(u.startswith("-") and not u.startswith("--") for u in unknown):
            args.query.extend(unknown)
            query = " ".join(args.query).strip()
            words = query.split()
        else:
            usage_error(f"unrecognized arguments: {' '.join(unknown)}")

    if (args.creed and not query) or first in {"creed", "creeds", "history"}:
        pass
    elif not query or (first in {"search", "serch"} and all(w.startswith("-") for w in words[1:])) or (
        first in {"read", "study", "strongs", "web", "define", "commentary", "naves", "topic"} and len(words) == 1
    ):
        raise JsonExit(
            "usage", f"`{first or 'lex --json'}` needs something to look up.", JSON_EXIT_USAGE,
            hint="Examples: lex --json John 3:16 | lex --json strongs G3056 | lex --json search grace", supported=JSON_COMMANDS,
        )

    manager = LexUpdateManager(console, data_dir=DATA_DIR)
    if not manager.ensure_data():
        raise JsonExit("data_missing", "Lex data is not installed and could not be downloaded.", JSON_EXIT_DATA, hint="Run `lex update`.")
    edition = edition or resolve_bible_id(load_bible_preference()) or load_bible_preference()
    if not bible_version_available(edition):
        raise JsonExit("edition_not_installed", f"Bible version {edition} is not installed.", JSON_EXIT_DATA, hint="Run `lex update`.")
    agent = LexAgent(bible_id=edition)
    rest = query.split(" ", 1)[1].strip() if " " in query else ""

    if first == "history":
        return json_history(agent, edition, args.limit)
    if args.creed or first in {"creed", "creeds"}:
        return json_creed(agent, edition, rest if first in {"creed", "creeds"} else query)
    if args.define or first == "define":
        return json_define(agent, edition, rest if first == "define" else query)
    if first == "commentary":
        return json_commentary(agent, edition, rest)
    if first in {"naves", "topic"}:
        return json_naves(agent, edition, rest)
    if first in {"search", "serch"}:
        return json_search(agent, edition, rest, args.page, args.limit)
    if first == "web":
        return json_web(agent, edition, rest, args.limit)
    if first == "study":
        return json_study(agent, edition, rest)
    if first == "strongs":
        return json_strongs(agent, edition, rest, args.page, args.limit, args.all)
    if args.strongs or re.fullmatch(r"[GHgh]\d+", query):
        return json_strongs(agent, edition, query, args.page, args.limit, args.all)
    if first == "read":
        query = rest
    if args.interlinear:
        return json_study(agent, edition, query)
    return json_read(agent, edition, query)

def run_json_cli(raw_argv):
    """Entry point for `lex --json ...`. Never returns; exits with a JSON-mode code."""
    global console, FORCE_NON_INTERACTIVE
    FORCE_NON_INTERACTIVE = True
    # Swallow any Rich output from shared code paths (downloads, warnings) so
    # stdout carries only the JSON document.
    console = Console(file=io.StringIO(), theme=custom_theme, no_color=True, width=120, emoji=False)
    try:
        payload = json_dispatch(raw_argv)
    except JsonExit as exc:
        sys.stderr.write(json_dumps(json_error_payload(exc.code, exc.message, exc.hint, **exc.extra)) + "\n")
        sys.exit(exc.exit_code)
    except SystemExit:
        raise
    except Exception as exc:  # report, don't print a traceback into an agent's parser
        sys.stderr.write(json_dumps(json_error_payload("internal", f"{type(exc).__name__}: {exc}"[:500])) + "\n")
        sys.exit(JSON_EXIT_INTERNAL)
    sys.stdout.write(json_dumps(payload) + "\n")
    sys.stdout.flush()
    sys.exit(0)

# ---------------------------------------------------------------------------
# Plain text output (--plain)
# ---------------------------------------------------------------------------
# `lex --plain ...` runs the normal command but renders it as plain text for
# pipes, logs, and screen readers: no colour or ANSI codes, no panel/table
# borders, no prompts, pagers, or animation. Settings behave exactly as without
# --plain (-v stays sticky, -B stays one-command). --json wins if both are given.
PLAIN_BOX_RE = re.compile(r"[\u2500-\u257f]")
PLAIN_MODE = False

def plain_mode_requested(argv):
    """True when --plain or -plain appears before any `--` end-of-options marker."""
    for token in argv:
        if token == "--":
            return False
        if _option_name(token) == "plain":
            return True
    return False

def strip_plain_flags(argv):
    out, seen_end = [], False
    for token in argv:
        if not seen_end and _option_name(token) in {"plain", "animate"}:
            continue
        if token == "--":
            seen_end = True
        out.append(token)
    return out

def plain_text(rendered):
    """Remove Rich borders from already colour-free console output."""
    lines = []
    for line in rendered.splitlines():
        stripped = line.strip()
        if stripped and not PLAIN_BOX_RE.sub("", stripped).strip():
            line = ""  # a border or rule with no text
        elif stripped and PLAIN_BOX_RE.match(stripped[0]) and PLAIN_BOX_RE.match(stripped[-1]) and len(stripped) > 1 and (
            stripped[1] == PLAIN_BOX_RE.match(stripped[0]).group(0) or stripped[0] in "╭╰┏┗┌└╔╚"
        ):
            line = PLAIN_BOX_RE.sub(" ", stripped).strip()  # a titled top/bottom border or rule
        else:
            body = line.lstrip()
            if body[:1] and PLAIN_BOX_RE.match(body[0]):
                body = body[1:]
                body = body[1:] if body.startswith(" ") else body
                body = re.sub(r"\s*[\u2500-\u257f]\s*$", "", body)
                line = body
            line = PLAIN_BOX_RE.sub(" ", line)
        lines.append(line.rstrip())
    out, blank = [], 0
    for line in lines:
        blank = blank + 1 if not line else 0
        if blank <= 1:
            out.append(line)
    text = "\n".join(out).strip("\n")
    return text + "\n" if text else ""

def run_plain_cli(raw_argv):
    """Entry point for `lex --plain ...`: run main() into a buffer, print plain text."""
    global console, FORCE_NON_INTERACTIVE, PLAIN_MODE
    PLAIN_MODE = True
    FORCE_NON_INTERACTIVE = True
    buffer = io.StringIO()
    try:
        width = int(os.environ.get("COLUMNS", "")) if os.environ.get("COLUMNS", "").isdigit() else 100
    except ValueError:
        width = 100
    console = Console(
        file=buffer, theme=custom_theme, no_color=True, color_system=None, width=max(40, width),
        emoji=False, highlight=False, force_terminal=False, force_interactive=False,
    )
    sys.argv = [sys.argv[0]] + strip_plain_flags(raw_argv)
    code = 0
    try:
        main()
    except SystemExit as exc:
        code = exc.code
    finally:
        sys.stdout.write(plain_text(buffer.getvalue()))
        sys.stdout.flush()
    sys.exit(code)

# ---------------------------------------------------------------------------
# Command-specific explainers for bare flags
# ---------------------------------------------------------------------------
# Any flag that needs a value (`-v`, `-B`, `--page`, ...) prints a short,
# flag-specific explainer when it is given without one. Explainers exit 0,
# never raise argparse errors, and never write config or history.
VALUE_FLAGS = {"-v", "-B", "--bible", "--page", "--limit", "--mode", "--format", "--ratio"}
FLAG_ALIASES = {"--bible": "-B"}
CANONICAL_BIBLE_IDS = [key for key, info in BIBLE_VERSIONS.items() if not info.get("alias")]

def resolve_bible_id(value):
    """Return the canonical Bible id for a user-supplied value, or None."""
    target = (value or "").strip().lower()
    if target in BIBLE_VERSIONS and BIBLE_VERSIONS[target].get("alias"):
        target = BIBLE_VERSIONS[target]["alias"]
    return target if target in BIBLE_VERSIONS else None

def find_bare_value_flag(argv):
    """Return the first value-taking flag in argv that has no value after it."""
    for idx, token in enumerate(argv):
        if token == "--":
            break
        if token not in VALUE_FLAGS:
            continue
        nxt = argv[idx + 1] if idx + 1 < len(argv) else None
        if nxt is None or (nxt.startswith("-") and not re.fullmatch(r"-\d+", nxt)):
            return FLAG_ALIASES.get(token, token)
    return None

def bible_versions_table():
    default_id = load_bible_preference()
    default_id = resolve_bible_id(default_id) or default_id
    table = Table(box=None, padding=(0, 2))
    table.add_column("Id", style="bold cyan", no_wrap=True)
    table.add_column("Bible", style="text")
    table.add_column("", style="bold green", no_wrap=True)
    for bible_id in CANONICAL_BIBLE_IDS:
        info = BIBLE_VERSIONS[bible_id]
        name = info["name"]
        if bible_id == "vulg":
            name += " (alias: vulgate)"
        marks = []
        if bible_id == default_id:
            marks.append("* current default")
        if not bible_version_available(bible_id):
            marks.append("not installed")
        table.add_row(bible_id, name, ", ".join(marks))
    return table

FLAG_EXPLAINERS = {
    "-v": ("Set Default Bible", """
**`-v` sets your default Bible version.** It is sticky: Lex saves it and uses it
for every command until you change it again.

**Usage:** `lex -v <version>`

*   `lex -v kjv` - make the KJV your default
*   `lex -v nasb John 3:16` - switch the default to NASB, then read John 3:16
*   `lex version esv` / `lex bible esv` - same as `lex -v esv`

For a single command without changing your default, use `-B` instead.
"""),
    "-B": ("Bible For One Command", """
**`-B` picks a Bible version for one command only.** It never changes your saved
default; the next command goes back to your `-v` default.

**Usage:** `lex -B <version> <reference or command>`

*   `lex -B kjv John 3:16` - read John 3:16 in the KJV once
*   `lex -B lxx study Genesis 1:1` - study in the Septuagint once
*   `lex -B nasb strongs G3056` - reverse Strong's with NASB verse text

To change your default instead, use `lex -v <version>`.
"""),
    "--page": ("Result Page", """
**`--page` picks which page of results to show** for `search` and reverse Strong's.
Pages start at 1 (the default).

**Usage:** `lex search <terms> --page <number>`

*   `lex search covenant --page 2`
*   `lex strongs G3056 --page 3 --limit 25`

**Valid values:** a whole number, 1 or higher.
"""),
    "--limit": ("Results Per Page", """
**`--limit` sets how many results to show per page** for `search`, `web`,
`history`, `manuscript`, and reverse Strong's.

**Usage:** `lex <command> ... --limit <number>`

*   `lex search covenant --limit 20`
*   `lex strongs G3056 --limit 25`
*   `lex history --limit 5`

**Valid values:** a whole number, 1 or higher.
"""),
    "--mode": ("Export Mode", """
**`--mode` chooses what `lex export` puts in the file.**

**Usage:** `lex export "<reference>" --mode <mode> --format <format>`

*   `lex export "John 3:16" --mode read --format png`
*   `lex export "Ephesians 1" --mode study --format pdf`
*   `lex export "John 3:16" --mode web --format docx`

**Valid values:** `read` (verse text; png, pptx), `study` (interlinear, notes,
TSK; pdf, docx), `web` (verse plus cross-references; pdf, docx). Default: `read`.
"""),
    "--format": ("Export Format", """
**`--format` chooses the file type for `lex export`.** Without it, export asks
which format you want.

**Usage:** `lex export "<reference>" --format <format>`

*   `lex export "John 3:16" --format png --ratio 1:1`
*   `lex export "Romans 8:28-39" --format pptx`
*   `lex export "Ephesians 1" --mode study --format pdf`

**Valid values:** `png`, `pptx` (read mode); `pdf`, `docx` (study and web modes).
"""),
    "--ratio": ("PNG Aspect Ratio", """
**`--ratio` sets the shape of PNG exports.**

**Usage:** `lex export "<reference>" --format png --ratio <ratio>`

*   `lex export "John 3:16" --format png --ratio 1:1`
*   `lex export "Psalm 23" --format png --ratio 16:9`

**Valid values:** `16:9` (default, slides and screens), `1:1` (square, social posts).
"""),
    "-i": ("Interlinear Study Flag", """
**`-i` shows interlinear study data for a reference** (same as `lex study`).

**Usage:** `lex <reference> -i`

*   `lex John 3:16 -i`
*   `lex Genesis 1:1 -i`
*   `lex -B lxx Genesis 1:1 -i`
"""),
}

def display_flag_explainer(flag, note=None):
    """Print the explainer for a value-taking flag. Never writes state."""
    title, md = FLAG_EXPLAINERS[flag]
    parts = [Markdown(md.strip())]
    if note:
        parts.insert(0, Markdown(f"**Note:** {note}"))
        parts.insert(1, Text(""))
    if flag in {"-v", "-B"}:
        parts.extend([Text(""), Text("Valid versions:", style="bold"), bible_versions_table()])
    console.print(Panel(Group(*parts), title=f"🧭 lex {flag}: {title}", border_style="ui.border", expand=False))

# ---------------------------------------------------------------------------
# CLI dispatch
# ---------------------------------------------------------------------------
# Keep parsing and routing here thin. Feature behavior should live on LexAgent
# so commands can eventually be tested without shelling out.
def protect_search_scope_flags(raw_argv):
    """Hide `lex search grace -nt` style scope flags from argparse."""
    if "search" in raw_argv or "serch" in raw_argv:
        command_idx = raw_argv.index("search") if "search" in raw_argv else raw_argv.index("serch")
        protected_argv = []
        for idx, token in enumerate(raw_argv):
            if (
                idx > command_idx
                and token.startswith("-")
                and not token.startswith("--")
                and token not in {"-i", "-d", "-c", "-s", "-v", "-light", "-dark", "-auto", "-B", "--bible"}
            ):
                protected_argv.append(f"__lexscope__{token[1:]}")
            else:
                protected_argv.append(token)
        raw_argv = protected_argv
    return raw_argv

def build_arg_parser():
    parser = FriendlyArgumentParser(
        prog="lex",
        description="Lex: local-first Bible reading, study, search, Strong's, manuscript tools, and export.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""commands:
  lex help                           show the full command map
  lex John 3:16                      read a verse in context
  lex study John 1:1                 open interlinear and lexicon study
  lex -B kjv words John 1:1          show selected-edition Strong's word tags
  lex search "holy spirit" -nt       ranked, scoped scripture search
  lex search covenant --page 2       browse more search results
  lex manuscript John 1:1            map readings and manuscript witnesses
  lex manuscript P66                 open a manuscript profile
  lex web John 3:16                  map connected verses
  lex strongs G3056                  Strong's entry plus reverse verse usage
  lex strongs love                   search Strong's entries by English/gloss
  lex naves grace                    browse Nave's topical index
  lex commentary John 3:16           read available commentary
  lex -v esv                         set the default Bible version
  lex -B kjv John 3:16               use a Bible version for one command
  lex -B dra John 3:16               read Douay-Rheims 1899 for one command

output:
  lex --json John 3:16               one JSON document (docs/json-output.md)
  lex --plain study John 1:1         plain text: no colour, borders, or prompts
  NO_COLOR=1 lex John 3:16           colour off (also LEX_NO_COLOR=1)

flags:
  `--help`, `-help`, `-h`, and `--h` all show this help, including after a
  subcommand (`lex study --help`). Long options also accept one dash
  (`-json`, `-plain`, `-update`) and single-letter flags also accept two
  (`--h`, `--B kjv`). `lex update`, `lex --update` and `lex -update` are the
  same command: they update the CLI and the data together. Theme flags stay `-light` / `--light`, `-dark`, `-auto`.
  Known option names only are rewritten; these are left alone:
  attached short values (`-Bkjv`, `-vkjv`), negative numbers (`-1`),
  numeric-looking tokens (`-3:16`), and search scopes (`-nt`, `-ot`).
  `-v` sets the default Bible; `--version` prints the Lex version.

Run `lex <command>` or a flag such as `lex -v` without an argument for
command-specific help.
""",
    )
    parser.add_argument("query", nargs="*")
    parser.add_argument("-i", "--interlinear", action="store_true", help="Show interlinear study data for a reference")
    parser.add_argument("-d", "--define", action="store_true", help="Treat the query as a dictionary/encyclopedia lookup")
    parser.add_argument("-c", "--creed", action="store_true", help="Open the creed/confession navigator or lookup")
    parser.add_argument("-s", "--strongs", action="store_true", help="Treat the query as a Strong's lookup")
    parser.add_argument("-v", dest="bible_version", type=str, default=None, help="Set the sticky default Bible version (e.g. -v kjv). Bare `lex -v` explains it and lists versions")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("-B", "--bible", type=str, default=None, metavar="{" + ",".join(CANONICAL_BIBLE_IDS) + "}", help="Use a Bible version for this one command only; never changes the default")
    parser.add_argument("--update", action="store_true", help="Update the Lex CLI and its data together, then report both versions (same as `lex update` and `lex -update`)")
    theme_group = parser.add_mutually_exclusive_group()
    theme_group.add_argument("-light", dest="theme_mode", action="store_const", const="light", help="Use and remember the light terminal theme")
    theme_group.add_argument("-dark", dest="theme_mode", action="store_const", const="dark", help="Use and remember the dark terminal theme")
    theme_group.add_argument("-auto", dest="theme_mode", action="store_const", const="auto", help="Clear saved theme preference and auto-detect")
    parser.add_argument("--credits", action="store_true", help="Show data/source credits")
    parser.add_argument("--next", action="store_true", help="Read the next verse/chapter from history")
    parser.add_argument("--prev", action="store_true", help="Read the previous verse/chapter from history")
    parser.add_argument("--page", type=int, default=1, help="Search or reverse Strong's result page")
    parser.add_argument("--limit", type=int, default=None, help="Results per page for search, web, history, or reverse Strong's")
    parser.add_argument("--all", action="store_true", help="Show all reverse Strong's verse usage results")
    parser.add_argument("--mode", type=str, choices=["read", "study", "web"], default="read", help="Export mode")
    parser.add_argument("--format", type=str, choices=["png", "pptx", "pdf", "docx"], default=None, help="Export format")
    parser.add_argument("--ratio", type=str, choices=["16:9", "1:1"], default="16:9", help="Aspect ratio for PNG exports")
    parser.add_argument("--animate", dest="animate", action="store_true", default=None, help="Animate study/read transitions where supported")
    parser.add_argument("--no-animate", dest="animate", action="store_false", help="Disable study/read transition animation")
    parser.add_argument("--json", action="store_true", help="Print one JSON document (schema: docs/json-output.md); never prompts or changes settings")
    parser.add_argument("--plain", action="store_true", help="Plain text output: no colour, borders, prompts, or animation")
    parser.add_argument("--clear", action="store_true", help="Clear command history when used with `lex history`; `lex history clear` also works")
    return parser


# Tokens that look like negative numbers or numeric references, e.g. -1, -16, -3:16, -1-2.
_NUMERIC_DASH_TOKEN = re.compile(r"^-\d+(?::\d+)?(?:-\d+)?$")


def option_alias_maps(parser=None):
    """Map option names (no dashes) to the form registered with argparse."""
    parser = parser or build_arg_parser()
    long_map = {}
    short_map = {}
    for action in parser._actions:
        for opt in action.option_strings:
            if opt.startswith("--"):
                long_map[opt[2:]] = opt
            elif opt.startswith("-") and len(opt) > 2:
                long_map[opt[1:]] = opt
            elif opt.startswith("-") and len(opt) == 2:
                short_map[opt[1:]] = opt
    return long_map, short_map


def normalize_argv(argv, parser=None):
    """Rewrite known options so one dash or two both work.

    Long options registered as ``--json`` also accept ``-json``; single-letter
    flags registered as ``-h`` also accept ``--h``. Theme flags registered as
    ``-light`` also accept ``--light``. Only exact known names are rewritten.

    Left unchanged (and why):
    - attached short values such as ``-Bkjv`` or ``-vkjv`` (the short flag
      already carries its value)
    - negative numbers and numeric-looking tokens (``-1``, ``-3:16``, ``-1-2``)
    - unknown single-dash words, including search scopes (``-nt``, ``-ot``,
      ``-jeremiah``) and combined shorts (``-id``)
    - everything after a ``--`` end-of-options marker
    """
    long_map, short_map = option_alias_maps(parser)
    out = []
    for idx, token in enumerate(argv):
        if token == "--":
            out.extend(argv[idx:])
            break
        if token == "-" or not token.startswith("-") or _NUMERIC_DASH_TOKEN.fullmatch(token):
            out.append(token)
            continue
        body = token[2:] if token.startswith("--") else token[1:]
        name, eq, value = body.partition("=")
        if name in long_map:
            out.append(long_map[name] + (eq + value if eq else ""))
        elif len(name) == 1 and name in short_map:
            out.append(short_map[name] + (eq + value if eq else ""))
        else:
            out.append(token)
    return out


def help_requested(argv):
    """True when a help flag appears before any ``--`` marker."""
    for token in argv:
        if token == "--":
            return False
        if token in {"-h", "--help"}:
            return True
    return False


def main():
    raw_argv = normalize_argv(sys.argv[1:])
    if help_requested(raw_argv):
        build_arg_parser().print_help()
        sys.exit(0)
    if json_mode_requested(raw_argv):
        run_json_cli(raw_argv)
    if plain_mode_requested(raw_argv) and not PLAIN_MODE:
        run_plain_cli(raw_argv)
    raw_argv = protect_search_scope_flags(raw_argv)
    parser = build_arg_parser()
    # Bare value flags (`lex -v`, `lex -B`, `lex --page`, ...) get a
    # flag-specific explainer instead of an argparse error. This runs before
    # any state is touched (theme, config, history, data downloads).
    bare_flag = find_bare_value_flag(raw_argv)
    if bare_flag:
        display_flag_explainer(bare_flag)
        sys.exit(0)
    args, unknown = parser.parse_known_args(raw_argv)
    args.query = [f"-{q[len('__lexscope__'):]}" if q.startswith("__lexscope__") else q for q in args.query]

    # -B is always a one-command override. Validate it, and when there is no
    # command for it to apply to, explain -B instead of saving anything.
    if args.bible:
        requested_bible = args.bible
        args.bible = resolve_bible_id(requested_bible)
        if not args.bible:
            reason, suggestions = interpret_unknown_bible(requested_bible, " ".join(args.query))
            emit_friendly_error(f"Unknown Bible version: {requested_bible}", reason, suggestions)
            sys.exit(1)
        if not args.query and not unknown and not (args.next or args.prev or args.credits or args.update):
            display_flag_explainer(
                "-B",
                note=(
                    f"`-B {args.bible}` applies {args.bible.upper()} ({BIBLE_VERSIONS[args.bible]['name']}) "
                    f"to one command only, and there is no command here, so nothing was changed. "
                    f"Try `lex -B {args.bible} John 3:16`, or `lex -v {args.bible}` to make it your default."
                ),
            )
            sys.exit(0)

    # Bare `-i` needs a reference to study.
    if args.interlinear and not args.query and not unknown and not (args.next or args.prev):
        display_flag_explainer("-i")
        sys.exit(0)

    # `lex version` / `lex bible` with no id behave like bare `lex -v`.
    if [q.lower() for q in args.query] in (["version"], ["bible"]) and not args.bible_version:
        display_flag_explainer("-v")
        sys.exit(0)

    if args.theme_mode == "auto":
        clear_theme_preference()
    elif args.theme_mode:
        save_theme_preference(args.theme_mode)

    # Initialize Update Manager and ensure data exists
    manager = LexUpdateManager(console, data_dir=DATA_DIR)

    # If the user is running an update, we handle it and exit
    if is_update_request(args):
        sys.exit(run_update_command(console, manager))

    # Ensure critical data exists (downloads if missing)
    if not manager.ensure_data():
        sys.exit(1)

    if unknown:
        if args.query and args.query[0] in {"search", "serch", "read"} and all(u.startswith("-") and not u.startswith("--") for u in unknown):
            args.query.extend(unknown)
        else:
            parser.error(f"unrecognized arguments: {' '.join(unknown)}")
    query = " ".join(args.query)

    # Alias "bible" or "version" to persistent switch
    if query.startswith("bible ") or query.startswith("version "):
        requested = query.split(" ", 1)[1].strip()
        target = resolve_bible_id(requested)
        if target:
            if not bible_version_available(target):
                print_missing_bible_version(target)
                sys.exit(1)
            save_bible_preference(target)
            console.print(f"[success]Default Bible version set to [bold cyan]{target}[/] ({BIBLE_VERSIONS[target]['name']})[/]")
            sys.exit(0)
        else:
            reason, suggestions = interpret_unknown_bible(requested)
            emit_friendly_error(f"Unknown Bible version: {requested}", reason, [s.replace("-B ", "bible ", 1) for s in suggestions])
            sys.exit(1)

    # Handle -v Bible-version selection cleanly
    if args.bible_version:
        # -v is the sticky default. Resolve aliases (vulgate -> vulg).
        target = resolve_bible_id(args.bible_version)
        if target:
            if not bible_version_available(target):
                print_missing_bible_version(target)
                sys.exit(1)
            save_bible_preference(target)
            console.print(f"[success]Default Bible version set to [bold cyan]{target}[/] ({BIBLE_VERSIONS[target]['name']})[/]")
            if len(args.query) == 0:
                sys.exit(0)
            # Continue with the query using the new default
        else:
            reason, suggestions = interpret_unknown_bible(args.bible_version)
            emit_friendly_error(f"Unknown Bible version: {args.bible_version}", reason, [s.replace("-B ", "-v ", 1) for s in suggestions])
            sys.exit(1)

    # -B never writes config: `lex -B kjv` with no command was handled above.

    selected_bible = args.bible or load_bible_preference()
    if not bible_version_available(selected_bible):
        print_missing_bible_version(selected_bible)
        sys.exit(1)

    agent = LexAgent(bible_id=selected_bible)

    if args.credits:
        agent.display_credits()
        sys.exit(0)

    if query == "history":
        if args.clear:
            if agent.clear_query_history():
                console.print("[success]Lex query history cleared.[/]")
                sys.exit(0)
            console.print("[error]Could not clear Lex query history.[/]")
            sys.exit(1)
        agent.display_query_history(limit=args.limit or 10)
        sys.exit(0)
    elif query.startswith("history "):
        subquery = query.split(" ", 1)[1].strip()
        if subquery == "clear":
            if agent.clear_query_history():
                console.print("[success]Lex query history cleared.[/]")
                sys.exit(0)
            console.print("[error]Could not clear Lex query history.[/]")
            sys.exit(1)
        agent.display_query_history(limit=args.limit or 10)
        sys.exit(0)

    # Bare subcommands that need an argument print their command-specific
    # explainer, exit 0, and are not recorded in history.
    bare_subcommand_help = {
        "read": agent.display_read_landing,
        "study": agent.display_study_landing,
        "words": agent.display_words_howto,
        "search": agent.display_search_howto,
        "serch": agent.display_search_howto,
        "web": agent.display_web_howto,
        "manuscript": agent.display_manuscript_howto,
        "export": agent.display_export_howto,
        "strongs": agent.display_strongs_howto,
        "topic": agent.display_topic_howto,
        "naves": agent.display_topic_howto,
        "commentary": agent.display_commentary_howto,
        "define": agent.display_dictionary_howto,
    }
    words = query.split()
    if words and words[0] in {"search", "serch"} and all(w.startswith("-") for w in words[1:]):
        # Scope flags with no search terms (`lex search -nt`) still need terms.
        query = words[0]
    if query in bare_subcommand_help and not (args.next or args.prev):
        bare_subcommand_help[query]()
        sys.exit(0)
    if not query and not (args.next or args.prev):
        if args.strongs:
            agent.display_strongs_howto()
            sys.exit(0)
        if args.define:
            agent.display_dictionary_howto()
            sys.exit(0)

    if raw_argv:
        agent.save_query_history("lex " + shlex.join(raw_argv))

    if args.next or args.prev:
        last = agent.last_ref
        if not last:
            sys.exit(1)
        query = agent.resolve_navigation_query("next" if args.next else "prev")
        if not query:
            sys.exit(1)

    if not query and not (args.next or args.prev):
        agent.display_intro()
        sys.exit(0)

    if query in {"help", "commands", "options"}:
        agent.display_command_map()
        sys.exit(0)
    elif query == "read":
        agent.display_read_landing()
        sys.exit(0)
    elif query == "read all" or query == "all":
        last_ref = agent.last_ref
        if not last_ref:
            console.print("[warning]No previous verse reference found in history.[/]")
            sys.exit(1)
        refs = agent.get_tsk_crossrefs(last_ref)[:10]
        if not refs:
            console.print("[warning]No cross references found in history for the last verse.[/]")
            sys.exit(1)
        any_success = False
        for to_ref, votes in refs:
            db_ref = agent.parse_tsk_ref(to_ref)
            if db_ref:
                display_ref = agent.format_display_ref(db_ref)
                if agent.display_verse(display_ref, interlinear=args.interlinear, animate=args.animate):
                    any_success = True
        if not any_success:
            console.print("[warning]Failed to display any cross references in read mode.[/]")
            sys.exit(1)
        sys.exit(0)
    elif query.startswith("read "):
        query = query[5:].strip()
    elif query == "study":
        agent.display_study_landing()
        sys.exit(0)
    elif query == "words":
        agent.display_words_howto()
        sys.exit(0)
    elif query.startswith("words "):
        query = query[6:].strip()
        if not agent.display_words(query):
            fail_lookup(agent, query, args)
            sys.exit(1)
        sys.exit(0)
    elif query.startswith("study "):
        query = query[6:].strip()
        if not query:
            agent.display_study_landing()
            sys.exit(0)
        # Split the query by separators to support sequential study if multiple are provided
        study_parts = [p.strip() for p in re.split(r'[,;]+', query) if p.strip()]
        if len(study_parts) > 1:
            any_success = False
            for part in study_parts:
                if agent.display_study_query(part, animate=args.animate):
                    any_success = True
            if not any_success:
                console.print("[warning]No local study data found for those references.[/]")
                sys.exit(1)
            sys.exit(0)
        else:
            if not agent.display_study_query(query, animate=args.animate):
                fail_lookup(agent, query, args)
                sys.exit(1)
            sys.exit(0)
    elif query in {"search", "serch"}:
        agent.display_search_howto()
        sys.exit(0)
    elif query.startswith("search ") or query.startswith("serch "):
        query = query.split(" ", 1)[1].strip()
        if not query:
            sys.exit(1)
        if not agent.display_search(query, page=args.page, limit=args.limit or 10):
            unknown_scope = getattr(agent, "last_search_scope_unknown", None)
            missing_scope = getattr(agent, "last_search_scope_missing", None)
            if unknown_scope:
                scope_name = unknown_scope.lstrip("-")
                near = [f"-{g}" for g in close_matches(scope_name, list(BOOK_SCOPE_GROUPS), n=2, cutoff=0.6)]
                near += [f"-{_compact(b)}" for b in fuzzy_books(agent, scope_name, n=2)]
                terms = " ".join(w for w in query.split() if w != unknown_scope)
                emit_friendly_error(
                    f"Unknown book scope {unknown_scope}",
                    "A scope narrows a search to a book or group, such as -psalms, -nt or -apocrypha (see `lex search`).",
                    [f"search {terms} {s}" for s in list(dict.fromkeys(near))[:3]],
                )
            elif missing_scope:
                edition_name = BIBLE_VERSIONS.get(agent.bible_prefix, {}).get("name", agent.bible_prefix)
                console.print(f"[warning]{rich_escape(missing_scope)} is not in {rich_escape(edition_name)}; try another edition with -B.[/]")
            else:
                console.print("[warning]No scripture search results found.[/]")
            sys.exit(1)
        sys.exit(0)
    elif query == "web":
        agent.display_web_howto()
        sys.exit(0)
    elif query.startswith("web "):
        q = query[4:].strip()
        if not agent.display_verse_web(q, limit=args.limit or 10):
            console.print("[warning]No verse web found.[/]")
            sys.exit(1)
        sys.exit(0)
    elif query == "manuscript":
        agent.display_manuscript_howto()
        sys.exit(0)
    elif query.startswith("manuscript "):
        q = query[len("manuscript "):].strip()
        if not q:
            agent.display_manuscript_howto()
            sys.exit(1)
        if not agent.display_manuscript(q, limit=args.limit or 10):
            sys.exit(1)
        sys.exit(0)
    elif query == "export":
        agent.display_export_howto()
        sys.exit(0)
    elif query.startswith("export "):
        refs_str = query[7:].strip()
        if not refs_str:
            agent.display_export_howto()
            sys.exit(0)

        fmt = args.format
        if not fmt:
            agent.prompt_bulk_export(refs_str, mode=args.mode)
        else:
            agent.handle_bulk_export(refs_str, mode=args.mode, format=fmt, ratio=args.ratio)
        sys.exit(0)
    elif query == "strongs":
        agent.display_strongs_howto()
        sys.exit(0)
    elif query.startswith("strongs "):
        q = query[8:].strip()
        if not q:
            agent.display_strongs_howto()
            sys.exit(1)
        if re.match(r'^[GH]\d+$', q, re.IGNORECASE):
            if not agent.display_strongs(q, page=args.page, limit=args.limit or 8, show_all=args.all):
                console.print("[warning]No Strong's entry found for that number.[/]")
                sys.exit(1)
        else:
            if not agent.display_english_strongs(q):
                if not agent.display_strongs(q, page=args.page, limit=args.limit or 8, show_all=args.all):
                    console.print("[warning]No Strong's entries found for that term.[/]")
                    sys.exit(1)
        sys.exit(0)
    elif query == "topic" or query == "naves":
        agent.display_topic_howto()
        sys.exit(0)
    elif query.startswith("topic ") or query.startswith("naves "):
        q = query.replace("topic ", "").replace("naves ", "").strip()
        if not agent.display_naves(q):
            console.print("[warning]No Nave's Topical Bible entry found.[/]")
            sys.exit(1)
        sys.exit(0)
    elif query == "commentary":
        agent.display_commentary_howto()
        sys.exit(0)
    elif query.startswith("commentary "):
        q = query.replace("commentary ", "").strip()
        if not agent.display_commentary(q):
            sys.exit(1)
        sys.exit(0)

    if args.define or query.startswith("define"):
        q = query.replace("define ", "").strip()
        if not q or q == "define":
            agent.display_dictionary_howto()
        else:
            dictionary_found = agent.display_dictionary(q)
            encyclopedia_found = agent.display_encyclopedia(q)
            if not dictionary_found and not encyclopedia_found:
                console.print("[warning]No dictionary or encyclopedia entry found.[/]")
    elif args.creed or query in {"creed", "creeds"} or query.startswith(("creed ", "creeds ")):
        q = re.sub(r"^creeds?\s*", "", query).strip()
        if not q:
            agent.display_creed_navigator()
        elif not agent.display_creed_navigator(q):
            console.print("[warning]No creed or confession entry found.[/]")
            sys.exit(1)
    elif args.strongs:
        if not query:
            agent.display_strongs_howto()
            sys.exit(1)
        if re.match(r'^[GH]\d+$', query, re.IGNORECASE):
            if not agent.display_strongs(query, page=args.page, limit=args.limit or 8, show_all=args.all):
                console.print("[warning]No Strong's entry found for that number.[/]")
                sys.exit(1)
        else:
            if not agent.display_english_strongs(query):
                if not agent.display_strongs(query, page=args.page, limit=args.limit or 8, show_all=args.all):
                    console.print("[warning]No Strong's entries found for that term.[/]")
                    sys.exit(1)
    elif re.match(r'^[GH]\d+', query, re.IGNORECASE):
        if not agent.display_strongs(query, page=args.page, limit=args.limit or 8, show_all=args.all):
            console.print("[warning]No Strong's entry found for that number.[/]")
            sys.exit(1)
    elif query:
        # Check if the query has multiple references separated by comma or semicolon
        ref_parts = [p.strip() for p in re.split(r'[,;]+', query) if p.strip()]
        if len(ref_parts) > 1:
            any_success = False
            failed_parts = []
            for part in ref_parts:
                if agent.display_verse(part, interlinear=args.interlinear, animate=args.animate):
                    any_success = True
                else:
                    if agent.display_strongs(part):
                        any_success = True
                    else:
                        failed_parts.append(part)
            for part in failed_parts:
                fail_lookup(agent, part, args, skipped=any_success)
            if not any_success:
                sys.exit(1)
        else:
            if not agent.display_verse(query, interlinear=args.interlinear, animate=args.animate):
                if not agent.display_strongs(query, page=args.page, limit=args.limit or 8, show_all=args.all):
                    fail_lookup(agent, query, args)
                    sys.exit(1)
    else:
        agent.display_intro()

if __name__ == "__main__":
    main()
