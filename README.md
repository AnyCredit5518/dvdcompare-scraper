# dvdcompare-scraper

Python client for looking up disc content metadata from [dvdcompare.net](https://www.dvdcompare.net) — an invaluable resource for the physical media community that catalogs per-disc content breakdowns across regional releases.

> **Disclaimer**: This project is not affiliated with dvdcompare.net. All disc content data is owned by and sourced from [dvdcompare.net](https://www.dvdcompare.net). Please use responsibly and respect their servers.

## Install

```
pip install -e ".[dev]"
```

## Usage

Search by title:

```
dvdcompare "Oppenheimer"
```

Look up by dvdcompare film ID:

```
dvdcompare --id 66397
```

Look up by URL:

```
dvdcompare --url "https://www.dvdcompare.net/comparisons/film.php?fid=66397"
```

### Transport fallback

The client prefers HTTPS. If the official DVDCompare host has a transport
failure or returns a server error, the request is retried once over HTTP and
the recovered endpoint is reused for the rest of the process. Client errors
such as `403` and `429`, and URLs on other hosts, are never downgraded.

Set `DVDCOMPARE_ALLOW_HTTP_FALLBACK=0` to require HTTPS. As an emergency
override, `DVDCOMPARE_BASE_URL=http://www.dvdcompare.net` starts directly on
HTTP and avoids waiting for a failing HTTPS connection. HTTP traffic is not
encrypted, including search terms.

### Regional releases

Each dvdcompare page lists multiple regional releases (e.g. America, United Kingdom, Japan), each with its own disc contents and runtimes. By default, the CLI shows only the first release listed.

- `--release` selects a release by position (1-based) or by name keyword (case-insensitive substring match):
  ```
  dvdcompare --id 67210 --release 2
  dvdcompare --id 67210 --release america
  dvdcompare --id 67210 --release "united kingdom"
  ```
  If no release matches the keyword, the available release names are printed so you can retry.
- `--all-releases` shows every release:
  ```
  dvdcompare --id 67210 --all-releases
  ```
- `--json` outputs the data structure (respects `--release` filtering):
  ```
  dvdcompare --id 67210 --json
  dvdcompare --id 67210 --release america --json
  ```

### Filtering with external tools

For more complex filtering, pipe the JSON output through jq or PowerShell:

**jq:**
```bash
dvdcompare --id 67210 --json | jq '.releases |= map(select(.name | test("america"; "i")))'
```

**PowerShell:**
```powershell
dvdcompare --id 67210 --json | ConvertFrom-Json | ForEach-Object {
    $_.releases = $_.releases | Where-Object { $_.name -match "america" }
    $_ | ConvertTo-Json -Depth 10
}
```

## Data model

- `FilmComparison`: top-level object with title, year, format, director, IMDB info, and a list of `Release` objects.
- `Release`: a regional release with name (e.g. "Blu-ray ALL America - BBC"), year, and a list of `Disc` objects. The name joins the studio text and any edition lines with " - " (e.g. "Blu-ray ALL America - BBC - Special Edition"). The page's `Commentaries:` section arrives as `commentaries` on some pages; a page that states its commentaries as plain lines under `Extras:` instead attaches each line to the disc (below) that lists it. Every other labeled section (`Subtitles:`, `Aspect Ratio:`, `Notes:`, `Easter eggs:`, …) arrives as `sections`, raw text keyed by the label without its colon.
- `Disc`: a single disc with number, format (e.g. "Blu-ray 4K"), a list of `Feature` objects, and `commentaries` — the commentary features the page states under this disc's `Extras:` listing, plus a single-disc release's `Commentaries:` section entries.
- `Feature`: a bonus feature with title, runtime, type, year, technical notes, play-all flag, and optional children (for grouped features like "Making Of" collections or episode groups). A "+"-joined runtime — "(2:43 + 18:15)" — arrives as `runtime_parts_seconds`, the parts the disc carries as separate titles, with `runtime_seconds` left `None`. A note along with the runtime in the same parenthesis — "(2:17, SD)" — is extracted with the time and joins the technical notes; a note naming commentary or Play All leaves the parenthesis in the title or type text, and are handled elsewhere.

## Tests

```
py -m pytest tests/ -v
```
