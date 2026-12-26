from __future__ import annotations

import html as html_module
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .models import Cut, Disc, Feature, FilmComparison, Release, SearchResult

_DISC_WORDS = {
    "ONE": 1,
    "TWO": 2,
    "THREE": 3,
    "FOUR": 4,
    "FIVE": 5,
    "SIX": 6,
    "SEVEN": 7,
    "EIGHT": 8,
    "NINE": 9,
    "TEN": 10,
    "ELEVEN": 11,
    "TWELVE": 12,
    "THIRTEEN": 13,
    "FOURTEEN": 14,
    "FIFTEEN": 15,
    "SIXTEEN": 16,
    "SEVENTEEN": 17,
    "EIGHTEEN": 18,
    "NINETEEN": 19,
    "TWENTY": 20,
    "THIRTY": 30,
    "FORTY": 40,
    "FIFTY": 50,
    "SIXTY": 60,
    "SEVENTY": 70,
    "EIGHTY": 80,
    "NINETY": 90,
}

# Sentinel used to smuggle ``fid=N`` link targets through tag stripping.
_FID_SENTINEL_RE = re.compile(r"\x00FID:(\d+):([^\x00]*)\x00")


def parse_runtime(s: str) -> int:
    """Parse ``MM:SS``, ``H:MM:SS``, or ``NNN mins`` into total seconds."""
    s = s.strip()
    mins_match = re.match(r"^(\d+)\s*mins?$", s)
    if mins_match:
        return int(mins_match.group(1)) * 60
    parts = s.split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + int(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    return 0


def format_runtime(seconds: int) -> str:
    """Format total seconds as ``MM:SS`` or ``H:MM:SS``."""
    mins, secs = divmod(seconds, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def _disc_number(word: str) -> int:
    """Convert a disc-number token into an integer.

    Handles digits (``"31"``), single words (``"ONE"``, ``"THIRTY"``), and
    hyphenated compounds (``"TWENTY-ONE"``, ``"THIRTY-ONE"``). Returns 0
    when the token cannot be resolved.
    """
    word = word.strip().upper()
    if not word:
        return 0
    if word in _DISC_WORDS:
        return _DISC_WORDS[word]
    try:
        return int(word)
    except ValueError:
        pass
    if "-" in word:
        total = 0
        for part in word.split("-"):
            part = part.strip()
            if not part:
                continue
            if part in _DISC_WORDS:
                total += _DISC_WORDS[part]
            else:
                return 0
        return total
    return 0


def parse_feature_line(line: str) -> Feature:
    """Parse a single feature text line into a :class:`Feature`."""
    technical_notes = None
    is_play_all = False
    runtime_seconds = None
    year = None
    feature_type = None

    # 1. Extract technical notes [...]
    tech_match = re.search(r"\s*\[([^\]]+)\]", line)
    if tech_match:
        technical_notes = tech_match.group(1)
        line = line[: tech_match.start()] + line[tech_match.end() :]

    # 2. Strip trailing colon (group indicator) -- detected by caller
    line = line.strip()
    if line.endswith(":"):
        line = line[:-1].strip()

    # 3. Extract runtime  (MM:SS) / (H:MM:SS) / (Play All - MM:SS) / (NNN mins)
    #    Also handles "with Play All option - MM:SS"
    runtime_match = re.search(
        r"\((?:(?:with )?(Play All)(?: option)? - )?(\d{1,3}:\d{2}(?::\d{2})?|\d+\s*mins?)\)",
        line,
    )
    if runtime_match:
        if runtime_match.group(1):
            is_play_all = True
        runtime_seconds = parse_runtime(runtime_match.group(2))
        line = line[: runtime_match.start()] + line[runtime_match.end() :]
        line = line.strip()

    # 3b. Strip trailing colon again (may be exposed after runtime removal)
    if line.endswith(":"):
        line = line[:-1].strip()

    # 4. Extract quoted title vs unquoted
    quote_match = re.match(r'^["\u201c](.+?)["\u201d](.*)$', line)
    if quote_match:
        title = quote_match.group(1).strip()
        rest = quote_match.group(2).strip()
    else:
        title = line.strip()
        rest = ""

    # 5. From rest, extract year and type
    if rest:
        year_match = re.match(r"^(\d{4})\s*(.*)", rest)
        if year_match:
            year = int(year_match.group(1))
            feature_type = year_match.group(2).strip() or None
        else:
            feature_type = rest.strip() or None

    # Normalize whitespace in title
    title = re.sub(r"\s+", " ", title).strip()

    return Feature(
        title=title,
        runtime_seconds=runtime_seconds,
        feature_type=feature_type,
        year=year,
        technical_notes=technical_notes,
        is_play_all=is_play_all,
    )


def _inject_link_sentinels(extras_html: str) -> str:
    """Rewrite ``<a href="...film.php?fid=NNN...">inner</a>`` tags so the
    target fid survives blanket HTML tag stripping.

    Each anchor is replaced with ``inner\x00FID:NNN:URL\x00``. The sentinel
    is picked back out per-line after tags are stripped.
    """
    def _sub(match: re.Match[str]) -> str:
        href = match.group(1)
        inner = match.group(2)
        fid_match = re.search(r"fid=(\d+)", href)
        if not fid_match:
            return inner
        return f"{inner}\x00FID:{fid_match.group(1)}:{href}\x00"

    return re.sub(
        r'<a\s+[^>]*href="([^"]*film\.php\?fid=\d+[^"]*)"[^>]*>(.*?)</a>',
        _sub,
        extras_html,
        flags=re.IGNORECASE | re.DOTALL,
    )


def _extract_line_pointer(line: str) -> tuple[str, int | None, str | None]:
    """Extract the first ``\\x00FID:NNN:URL\\x00`` sentinel from ``line``.

    Returns ``(cleaned_line, fid, url)`` — ``fid`` and ``url`` are ``None``
    when no sentinel is present.
    """
    match = _FID_SENTINEL_RE.search(line)
    if not match:
        return line, None, None
    fid = int(match.group(1))
    url = match.group(2) or None
    cleaned = _FID_SENTINEL_RE.sub("", line).strip()
    return cleaned, fid, url


def _strip_all_sentinels(line: str) -> str:
    return _FID_SENTINEL_RE.sub("", line).strip()


# Range placeholder: "DISCS ONE - FOUR: Season 1" or "DISCS 1 - 4: Season 1".
# The word range may be hyphenated ("DISCS TWENTY-EIGHT - THIRTY: Season 8").
_DISC_RANGE_RE = re.compile(
    r"^DISCS?\s+([A-Z0-9-]+)\s*[-–—]\s*([A-Z0-9-]+)(?:\s*:\s*(.+))?$",
    re.IGNORECASE,
)


def parse_extras(extras_html: str) -> list[Disc]:
    """Parse the inner HTML of an extras description div into :class:`Disc` objects."""
    # Preserve fid targets from anchor tags before stripping HTML.
    prepared = _inject_link_sentinels(extras_html)
    # Replace <br> variants with newlines
    text = re.sub(r"<br\s*/?>", "\n", prepared)
    # Remove all remaining HTML tags
    text = re.sub(r"<[^>]+>", "", text)
    # Decode HTML entities
    text = html_module.unescape(text)

    lines = [ln.strip() for ln in text.split("\n")]

    discs: list[Disc] = []
    current_disc: Disc | None = None
    current_group: Feature | None = None

    for line in lines:
        if not line:
            continue

        # Detect a link target attached to this line (via sentinel) before
        # any other processing so we can hand it to placeholder disc handlers.
        line_no_sentinel, line_fid, line_url = _extract_line_pointer(line)

        # Range placeholder: "DISCS ONE - FOUR: Season 1"
        range_match = _DISC_RANGE_RE.match(line_no_sentinel)
        if range_match:
            start = _disc_number(range_match.group(1))
            end = _disc_number(range_match.group(2))
            label = (range_match.group(3) or "").strip()
            if start and end and end >= start:
                for n in range(start, end + 1):
                    placeholder = Disc(
                        number=n,
                        format="",
                        title=label,
                        pointer_fid=line_fid,
                        pointer_url=line_url,
                    )
                    discs.append(placeholder)
                current_disc = discs[-1]
                current_group = None
                continue

        # Rich DISC header: DISC ONE (Blu-ray 4K)  or  DISC ONE
        # Boxset variant: DISC ONE "Back to the Future" (Blu-ray 4K)
        disc_match = re.match(
            r'^DISC\s+([A-Z0-9-]+)(?:\s+"([^"]+)")?(?:\s+\((.+)\))?$',
            line_no_sentinel,
            re.IGNORECASE,
        )
        if disc_match and _disc_number(disc_match.group(1)):
            new_disc = Disc(
                number=_disc_number(disc_match.group(1)),
                format=disc_match.group(3) or "",
                title=(disc_match.group(2) or "").strip(),
            )
            # If we have a current disc with no features yet and the same
            # number (e.g. an outer "DISC ONE" followed immediately by the
            # quoted-title variant "DISC ONE \"Title\" (Format)"), or a
            # range-placeholder we've already emitted for this number,
            # replace it rather than emitting a duplicate.
            replaced = False
            for idx in range(len(discs) - 1, -1, -1):
                candidate = discs[idx]
                if candidate.number != new_disc.number:
                    continue
                if not candidate.features:
                    discs[idx] = new_disc
                    replaced = True
                    break
                # Existing disc at same number already has features —
                # keep both to avoid data loss.
                break
            if not replaced:
                discs.append(new_disc)
            current_disc = new_disc
            current_group = None
            continue

        # From here on we treat the sentinel-stripped text as content
        # for parsing but retain ``line_fid``/``line_url`` so the parsed
        # Feature can record the link target — dvdcompare wraps a bonus
        # feature title in ``<a href="film.php?fid=…">`` when that item
        # is the main feature of a different work (e.g. disc-31 of a
        # Complete Series set linking each bonus film to its own page).
        line = _strip_all_sentinels(line)

        # "* The Film" marker (possibly with a variant title suffix).
        # dvdcompare uses a leading asterisk to flag the main feature.
        if line.startswith("*"):
            stripped = line.lstrip("*").strip()
            is_film_marker = (
                not stripped  # bare "*"
                or stripped.lower().startswith("the film")
            )
            # Create a default disc if none exists yet (single-disc pages
            # omit the DISC header entirely).
            if is_film_marker and current_disc is None:
                current_disc = Disc(number=1, format="", is_film=True)
                discs.append(current_disc)
            elif is_film_marker and current_disc:
                current_disc.is_film = True
            # Exact "* The Film" (no extra info) -> skip entirely
            if not stripped or stripped.lower() == "the film":
                continue
            # Otherwise strip the asterisk and keep as a feature
            line = stripped
            # fall through to feature parsing below

        # Single-disc pages omit the DISC header — create a default disc
        # the first time we encounter a feature line.
        if current_disc is None:
            current_disc = Disc(number=1, format="")
            discs.append(current_disc)

        # Sub-feature (starts with one or more "- " dash prefixes for nesting)
        dash_match = re.match(r"^(-{1,3})\s+", line)
        if dash_match:
            feature = parse_feature_line(line[dash_match.end():])
            feature.pointer_fid = line_fid
            feature.pointer_url = line_url
            if current_group:
                current_group.children.append(feature)
            else:
                current_disc.features.append(feature)
            continue

        feature = parse_feature_line(line)
        feature.pointer_fid = line_fid
        feature.pointer_url = line_url
        current_disc.features.append(feature)

        # Detect group header (trailing colon or play-all)
        is_group = line.rstrip().endswith(":") or feature.is_play_all

        if is_group:
            current_group = feature
        else:
            current_group = None

    return discs


def parse_commentaries(commentaries_html: str) -> list[Feature]:
    """Parse the inner HTML of a release's ``Commentaries:`` section into features.

    The section's lines have the same shape as extras content lines (flat or
    dash-nested, fid links included), so they go through :func:`parse_extras`;
    the section carries no discs, and the features of every disc it produces
    are the commentary list.
    """
    return [feature for disc in parse_extras(commentaries_html) for feature in disc.features]


# A parenthetical mentioning a commentary is a bonus feature's note — "Alternate Ending
# (with optional commentary by Director)" names a bonus carrying a commentary, not the
# commentary itself — so a line states a commentary only when the word stands in its
# title with such notes excluded.
_COMMENTARY_NOTE_RE = re.compile(r"\s*\(([^()]*\bcommentary\b[^()]*)\)", re.IGNORECASE)


def _is_commentary_line(title: str) -> bool:
    """Whether a feature title states a standalone commentary — "Audio commentary by …",
    "Text Commentary by …"."""
    return "commentary" in _COMMENTARY_NOTE_RE.sub("", title).casefold()


def _attach_extras_commentaries(discs: list[Disc]) -> None:
    """Move each disc's commentary lines off its features and onto the disc's commentaries.

    A commentary is an audio track of the disc's main feature, not a title on the disc, so
    the lines leave the features listing. Which disc states which stays with the disc: a
    combo's discs can state different commentaries, and one often rides a single disc
    alone, so a release-level roll-up would lose the attribution. Page order within the
    disc is kept — the entries pair with the disc's tracks in the order they are listed.
    """
    for disc in discs:
        lines = [feature for feature in disc.features if _is_commentary_line(feature.title)]
        if lines:
            disc.features = [feature for feature in disc.features if not _is_commentary_line(feature.title)]
            disc.commentaries.extend(lines)


def _description_text(desc_div: Tag) -> str:
    """Raw text of a section description div: ``<br>`` as newlines, tags stripped,
    entities decoded, blank lines dropped. Each line is trimmed and its internal
    whitespace collapsed, the way HTML renders it; line breaks are kept."""
    prepared = re.sub(r"<br\s*/?>", "\n", desc_div.decode_contents())
    text = re.sub(r"<[^>]+>", "", prepared)
    text = html_module.unescape(text)
    lines = (re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n"))
    return "\n".join(ln for ln in lines if ln)


def _detect_charset(raw: bytes) -> str | None:
    """Sniff charset from an HTML meta tag in the first 2 KB."""
    m = re.search(rb'charset=(["\']?)([^"\'\s;>]+)\1', raw[:2048])
    return m.group(2).decode("ascii") if m else None


def _release_header(h3: Tag) -> tuple[int | None, str]:
    """Year and name from a release ``<h3>``, read node-by-node.

    ``get_text(strip=True)`` joins the edition ``<i>`` flush against the studio
    name ("...Universal PicturesExtreme Edition"); the boundary between them is
    in the DOM, so read the nodes apart and join studio and editions with
    " - ", the separator the name already carries between region and studio.
    The review anchor holds only an ``<img>`` and is skipped regardless.
    """
    year_span = h3.find("span", class_="disc-release-year")
    release_year = None
    if year_span:
        ry_match = re.search(r"\[(\d{4})", year_span.get_text())
        if ry_match:
            release_year = int(ry_match.group(1))

    editions = h3.find_all("i")
    skipped = set()
    for tag in [year_span, *editions, *h3.find_all("a", href=True)]:
        if tag is not None:
            skipped.add(id(tag))
            skipped.update(id(t) for t in tag.find_all(True))

    studio_pieces = []
    for text_node in h3.find_all(string=True):
        if any(id(parent) in skipped for parent in text_node.parents):
            continue
        piece = " ".join(text_node.split())
        if piece:
            studio_pieces.append(piece)

    segments = [" ".join(studio_pieces)]
    for edition in editions:
        text = " ".join(edition.get_text().split())
        if text:
            segments.append(text)
    return release_year, " - ".join(segment for segment in segments if segment)


# The CUTS section: a page-level ``ul.dvd`` after the release table whose ``CUTS:`` header's li
# holds one line per release — the release's words, then "no cuts" and what the release carries:
# "Blu-ray ALL America- Example Pictures - No cuts - includes the theatrical cut (109:56) and
# the director's cut (113:21)." The lines carry no link or marker tying them to the releases;
# the release's own words (format, region, edition, studio) are what tie them.
_CUTS_LINE_RE = re.compile(r"^(?P<prefix>.+?)\s+-\s+no cuts\b(?P<rest>.*)$", re.IGNORECASE)

# A cut's name runs from the last boundary — a comma, semicolon, colon, closing paren, or a
# joining word — back to its runtime's parenthesis, less leading fillers: "includes the
# theatrical cut (109:56)" names the theatrical cut.
_CUT_NAME_BOUNDARIES = (",", ";", ":", ")", " and ", " with ", " also ")
_CUT_NAME_FILLERS = frozenset({"the", "a", "an", "includes", "including", "with", "and", "also", "following"})


def _parse_cut_names(rest: str) -> list[Cut]:
    """The cuts a CUTS line's "no cuts" remainder names, each with its stated runtime: every
    ``(runtime)`` parenthesis contributes the name phrase before it. A remainder opening with
    the parenthesis — "No cuts (116:30)" — states the release's runtime, not a cut, and names
    none. Only "No cuts" descs reach here: a censored release's "Cuts:" desc lists deleted
    scenes, whose runtimes name the scenes, not cut versions."""
    rest = re.sub(r"^[\s-]+", "", rest.strip())
    if rest.startswith("("):
        return []
    cuts: list[Cut] = []
    for match in re.finditer(rf"\(({_RUNTIME_UNIT})\)", rest):
        name = _cut_name_before(rest, match.start())
        if name:
            cuts.append(Cut(name=name, runtime_seconds=parse_runtime(match.group(1))))
    return cuts


def _cut_name_before(text: str, end: int) -> str:
    """The name phrase preceding a runtime parenthesis: the text since the last boundary, with
    leading fillers and stray punctuation gone."""
    start = 0
    for boundary in _CUT_NAME_BOUNDARIES:
        index = text.rfind(boundary, 0, end)
        if index >= 0 and index + len(boundary) > start:
            start = index + len(boundary)
    words = text[start:end].split()
    while words and words[0].strip(",.;:").casefold() in _CUT_NAME_FILLERS:
        words = words[1:]
    return " ".join(words).strip(" ,.;:")


def _release_tokens(text: str) -> frozenset:
    """The comparable words of a release name or a CUTS line's prefix: case folded, punctuation
    split, the edition's position in the words not mattering."""
    return frozenset(re.findall(r"[a-z0-9']+", text.casefold()))


def _attach_stated_cuts(soup: BeautifulSoup, releases: list[Release]) -> None:
    """Attach the page-level CUTS section's per-release lines to the releases they name.

    A line ties to a release when the token set of the line's prefix equals the token set of the
    release's name — spacing, punctuation, and the edition's position differ between the two and
    the words alone carry the tie. Releases sharing one token set (differing only by release
    year) take their lines in page order; a line tying to no release is dropped.
    """
    header = soup.find("h3", string=re.compile(r"^\s*CUTS:\s*$", re.IGNORECASE))
    if header is None:
        return
    li = header.find_parent("li")
    if li is None:
        return
    description = li.find("div", class_="description")
    if description is None:
        return
    section = description.find("ul")
    if section is None:
        return
    lines = [
        re.sub(r"\s+", " ", item.get_text()).strip()
        for item in section.find_all("li", recursive=False)
    ]
    parsed = []
    for line in lines:
        match = _CUTS_LINE_RE.match(line)
        if match is None:
            continue
        parsed.append((_release_tokens(match.group("prefix")), _parse_cut_names(match.group("rest"))))
    by_tokens: dict[frozenset, list[Release]] = {}
    for release in releases:
        by_tokens.setdefault(_release_tokens(release.name), []).append(release)
    taken: dict[frozenset, int] = {}
    for tokens, cuts in parsed:
        candidates = by_tokens.get(tokens)
        if not candidates:
            continue
        index = taken.get(tokens, 0)
        taken[tokens] = index + 1
        if index < len(candidates):
            candidates[index].cuts = cuts


def parse_film_page(html: str | bytes) -> FilmComparison:
    """Parse a dvdcompare.net film comparison page into a :class:`FilmComparison`."""
    if isinstance(html, bytes):
        charset = _detect_charset(html) or "utf-8"
        html = html.decode(charset, errors="replace")
    soup = BeautifulSoup(html, "html.parser")

    # --- Title, format, year from <h2> ---
    title = ""
    year = None
    disc_format = None
    h2 = soup.find("h2")
    if h2:
        h2_text = h2.get_text(strip=True)
        # Last (YYYY) is the year
        year_match = re.search(r"\((\d{4})\)\s*$", h2_text)
        if year_match:
            year = int(year_match.group(1))
            rest = h2_text[: year_match.start()].strip()
        else:
            rest = h2_text
        # Format in parens at end of remainder
        fmt_match = re.search(r"\(([^)]+)\)\s*$", rest)
        if fmt_match:
            disc_format = fmt_match.group(1)
            title = rest[: fmt_match.start()].strip()
        else:
            title = rest

    # --- IMDB ---
    imdb_url = None
    imdb_id = None
    imdb_link = soup.find("a", href=re.compile(r"imdb\.com/title/"))
    if imdb_link:
        imdb_url = imdb_link["href"]
        id_match = re.search(r"/(tt\d+)", imdb_url)
        if id_match:
            imdb_id = id_match.group(1)

    # --- Director ---
    director = None
    content_div = soup.find("div", id="content")
    if content_div:
        dir_match = re.search(
            r"Director:\s*(.+?)(?:\n|$)", content_div.get_text()
        )
        if dir_match:
            director = dir_match.group(1).strip()

    # --- Film ID ---
    film_id = None
    form = soup.find("form", action=re.compile(r"film\.php\?fid="))
    if form:
        fid_match = re.search(r"fid=(\d+)", form["action"])
        if fid_match:
            film_id = int(fid_match.group(1))

    # --- Releases ---
    releases: list[Release] = []
    table = soup.find("table", attrs={"border": "0", "align": "center"})
    if table:
        for tr in table.find_all("tr"):
            ul = tr.find("ul", class_="dvd")
            if not ul:
                continue

            h3 = ul.find("h3")
            if not h3:
                continue

            # Release name and year
            release_year = None
            year_span = h3.find("span", class_="disc-release-year")
            if year_span:
                ry_match = re.search(r"\[(\d{4})", year_span.get_text())
                if ry_match:
                    release_year = int(ry_match.group(1))
                release_name = h3.get_text(strip=True).replace(
                    year_span.get_text(strip=True), ""
                ).strip()
            else:
                release_name = h3.get_text(strip=True)

            # Every labeled section: Extras becomes discs, Commentaries becomes a
            # feature list, and the rest are kept as raw text keyed by label. A page
            # without a Commentaries section states its commentaries under Extras
            # instead, and those lines move onto the disc that lists them.
            discs: list[Disc] = []
            commentaries: list[Feature] = []
            sections: dict[str, str] = {}
            for li in ul.find_all("li", recursive=False):
                label_div = li.find("div", class_="label")
                if not label_div:
                    continue
                # Header li's (film title, release header, overall) carry &nbsp; labels.
                label = " ".join(label_div.get_text().replace("\xa0", " ").split())
                if not label:
                    continue
                desc_div = li.find("div", class_="description")
                if desc_div is None:
                    continue
                lowered = label.lower()
                if "extras" in lowered:
                    if not discs:
                        discs = parse_extras(desc_div.decode_contents())
                elif "commentar" in lowered:
                    commentaries.extend(parse_commentaries(desc_div.decode_contents()))
                else:
                    sections.setdefault(label.rstrip(":"), _description_text(desc_div))

            if commentaries and len(discs) == 1:
                # The section states no discs: a single disc is the whole release, so its
                # entries ride the disc; with no discs, or more than one, none can be
                # attributed to, and they stand on the release.
                discs[0].commentaries.extend(commentaries)
                commentaries = []
            elif not commentaries:
                _attach_extras_commentaries(discs)

            releases.append(
                Release(
                    name=release_name,
                    year=release_year,
                    discs=discs,
                    commentaries=commentaries,
                    sections=sections,
                )
            )

    # --- CUTS section ---
    # The section sits outside the release table: attach its per-release lines to the
    # releases by their words.
    _attach_stated_cuts(soup, releases)

    return FilmComparison(
        title=title,
        year=year,
        format=disc_format,
        director=director,
        imdb_url=imdb_url,
        imdb_id=imdb_id,
        film_id=film_id,
        releases=releases,
    )


_YEAR_RE = re.compile(r"\((\d{4})\)\s*$")
_FORMAT_RE = re.compile(r"\(([^()]+)\)\s+\(\d{4}\)\s*$")

_KNOWN_FORMATS = {"blu-ray", "blu-ray 4k", "dvd", "hd dvd", "hd-dvd"}


def _extract_year(title: str) -> int | None:
    """Extract a trailing (YYYY) year from a search result title."""
    m = _YEAR_RE.search(title)
    return int(m.group(1)) if m else None


def _extract_format(title: str) -> str | None:
    """Extract a disc format from a search result title.

    Titles look like ``"King Kong (Blu-ray 4K)  (2005)"`` where the
    format is in parentheses before the year.  Only returns values that
    match known disc format strings.
    """
    m = _FORMAT_RE.search(title)
    if m and m.group(1).strip().lower() in _KNOWN_FORMATS:
        return m.group(1).strip()
    return None


def parse_search_results(
    html: str,
    *,
    base_url: str = "https://www.dvdcompare.net",
) -> list[SearchResult]:
    """Parse a dvdcompare.net search results page.

    When the search returns exactly one hit, dvdcompare emits a JavaScript
    redirect (``location.href="film.php?fid=..."``)) instead of a clickable
    ``<a>`` tag.  This function handles both cases.
    """
    soup = BeautifulSoup(html, "html.parser")
    results: list[SearchResult] = []
    seen: set[int] = set()

    for link in soup.find_all("a", href=re.compile(r"film\.php\?fid=\d+")):
        text = link.get_text(strip=True)
        if not text:
            continue
        href = link["href"]
        fid_match = re.search(r"fid=(\d+)", href)
        film_id = int(fid_match.group(1)) if fid_match else None

        if film_id and film_id in seen:
            continue
        if film_id:
            seen.add(film_id)

        if not href.startswith("http"):
            href = urljoin(f"{base_url.rstrip('/')}/comparisons/", href)

        results.append(SearchResult(
            title=text, url=href, film_id=film_id,
            year=_extract_year(text), disc_format=_extract_format(text),
        ))

    # Single-result pages use a JS redirect instead of <a> links.
    if not results:
        for script in soup.find_all("script"):
            content = script.string or ""
            m = re.search(
                r'location\.href\s*=\s*"(film\.php\?fid=(\d+))"', content
            )
            if m:
                fid = int(m.group(2))
                href = urljoin(
                    f"{base_url.rstrip('/')}/comparisons/",
                    m.group(1),
                )
                # Try to grab the title from the <h2> nearby.
                h2 = soup.find("h2")
                title = ""
                if h2:
                    italic = h2.find("i")
                    title = italic.get_text(strip=True) if italic else h2.get_text(strip=True)
                results.append(SearchResult(
                    title=title, url=href, film_id=fid,
                    year=_extract_year(title), disc_format=_extract_format(title),
                ))
                break

    return results
