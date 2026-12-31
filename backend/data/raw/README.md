# Raw India drug data

Place the original CSV or XLSX exports here. See [candidate sources](../../../docs/india-data-sources.md) and document the license and redistribution permission before shipping imported rows. The raw directory and its generated `rejects.csv` are excluded from Git and Vercel. Keep the reviewed `backend/data/drugs.json` in Git.

1. In `backend/data/mapping.yaml`, match each file to exactly one source using `files`. Set `columns` to the actual headers, removing optional columns that the file does not have. Only `composition` is required. An ingredient-only export should omit `brand`.
2. For XLSX, set `sheet` if the data is outside the first worksheet. Set `header_row` if the headings are below row 1. A composition uses `+` by default. Set `separator` only if the source explicitly uses another delimiter for active ingredients. Provide a source's spelling variants as a pipe-separated `aliases` column for a brand or a single ingredient.
3. Set a source's `confidence` to `official` or `verified` only after validating its rows and permission to redistribute them. Use separate source entries when confidence differs between files. The provided mappings are templates and default to `unverified`.

From the repository root:

```sh
python -m pip install -r scripts/requirements.txt
python -m scripts.import_drugs
python -m scripts.coverage_report --names backend/data/raw/coverage-names.txt
```

Review `rejects.csv` and correct ambiguous data using the original source. Put any coverage names in a text file, one name per line, outside the mapped spreadsheet exports. The report can also read a CSV with a `name` header via `--names`.

The import writes a compact lookup under 20 MB. `--include-unverified` explicitly opts into including unverified rows. For a local review, pair it with `--output` to create a separate lookup file. The production API loads the committed lookup once per serverless instance. It uses exact normalized names and source-provided aliases for checks, and also offers one-edit fuzzy search suggestions. Conflicting ingredient lists for a brand require an exact ingredient name to check. The report measures local exact resolution of the supplied names and does not send them to openFDA.
