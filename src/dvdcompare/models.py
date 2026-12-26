from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Feature:
    """A single bonus feature on a disc."""

    title: str
    runtime_seconds: int | None = None
    feature_type: str | None = None
    year: int | None = None
    technical_notes: str | None = None
    is_play_all: bool = False
    children: list[Feature] = field(default_factory=list)
    # When the feature title was wrapped in a ``<a href="film.php?fid=…">``
    # anchor on the source page, these carry the target fid and href.
    # dvdcompare uses this to indicate a bonus/extra whose "real" home is
    # a different film page (e.g. disc-31 of a Complete Series set linking
    # each standalone movie to its own dvdcompare entry). Callers can use
    # the fid to fetch canonical title/year and split organize targets.
    pointer_fid: int | None = None
    pointer_url: str | None = None


@dataclass
class Cut:
    """One cut of the film a release carries, as the page's CUTS section states it: the cut's
    name and the runtime the section gives it. A release whose whole film is uncut, with no cut
    named, states no cuts."""

    name: str
    runtime_seconds: int


@dataclass
class Disc:
    """A single disc in a release."""

    number: int
    format: str
    is_film: bool = False
    title: str = ""
    features: list[Feature] = field(default_factory=list)
    # The commentaries the page states under this disc's Extras listing — the disc's own,
    # since a combo's discs can state different commentaries and one often rides a single
    # disc — plus a single-disc release's "Commentaries:" section entries, the sole disc
    # being the whole release. A release with no disc structure, or with several discs,
    # states no disc to attribute the section's entries to, and they stand on the
    # Release instead.
    commentaries: list[Feature] = field(default_factory=list)
    # For box-set placeholders that link to another film page
    # (e.g. "DISCS ONE - FOUR: Season 1" -> fid=66231). Callers can
    # opt into following these via ``get_film(..., resolve_pointers=True)``.
    pointer_fid: int | None = None
    pointer_url: str | None = None


@dataclass
class Release:
    """A regional release of a film."""

    name: str
    year: int | None = None
    discs: list[Disc] = field(default_factory=list)
    # The release's standalone commentaries as features — a release with no disc structure, or
    # with several discs, "Commentaries:" section entries, which state no disc to attribute them
    # to. A single-disc release's section entries and any Extras-stated ones ride the disc
    # (Disc.commentaries). A commentary is an audio track of the main feature, not a title of
    # its own.
    commentaries: list[Feature] = field(default_factory=list)
    # Every other labeled section (Subtitles:, Aspect Ratio:, Notes:, Easter eggs:, …)
    # as raw text, keyed by the label without its colon; first section wins on a
    # repeated label.
    sections: dict[str, str] = field(default_factory=dict)
    # The cuts the page's CUTS section states for this release — each cut's name and the
    # runtime the section gives it. The section sits outside the release table and its lines
    # carry no marker tying them to a release, so the join reads each line's release words
    # (format, region, edition, studio) against the release's own name.
    cuts: list[Cut] = field(default_factory=list)


@dataclass
class FilmComparison:
    """A complete film comparison page from dvdcompare.net."""

    title: str
    year: int | None = None
    format: str | None = None
    director: str | None = None
    imdb_url: str | None = None
    imdb_id: str | None = None
    film_id: int | None = None
    releases: list[Release] = field(default_factory=list)


@dataclass
class SearchResult:
    """A single result from a dvdcompare.net search."""

    title: str
    url: str
    film_id: int | None = None
    year: int | None = None
    disc_format: str | None = None
