# Raw India drug data

Put original source exports and reviewed extracts in this directory. Git tracks only this README. The generated `backend/data/drugs.sqlite`, raw inputs, extracts, rejects, and local preview are excluded from Git. Vercel excludes the entire raw folder.

## Build the local catalog

From the repository root:

```sh
python -m pip install -r scripts/requirements.txt
python -m scripts.prepare_india_sources
python -m scripts.import_drugs
python -m scripts.coverage_report
```

The optional preparation step reads the supplied A-Z ZIP, NPPA revised MRP PDF, and NLEM 2022 gazette PDF already in this folder. It extracts names and compositions, with filename and page or row references for PDF entries. The supplied sources use `names_only` in the mapping. The catalog stores ingredient names and their combinations, plus source provenance. Skip preparation if you already have reviewed CSV or XLSX exports. See [source status](../../../docs/india-data-sources.md) before using the records outside local review.

Set `files` and `columns` in `backend/data/mapping.yaml` to match each source. Only `composition` is required for ingredient-only exports. For split composition columns, list them in order. If an XLSX uses a non-default sheet or header row, set `sheet` or `header_row`. Compositions use `+` by default. Change `separator` to match the source's explicit delimiter. Map `aliases` only when the source confirms the alternate spelling. For brand rows, map manufacturer, form, strength, and pack if the export supplies them. Official denotes source provenance. `verified` requires a pharmacist reviewer name and review date.

Check `rejects.csv` before relying on a build. The coverage percentage uses distinct imported brand names. Brands with multiple conflicting compositions count as unresolved. The unresolved list also includes rejected brand names without a usable match. Optionally pass `--names` with a text file or a CSV containing `name` to add a separate local query sample.

The supplied NPPA notice uses `&` as an additional ingredient separator. NLEM section 6.10.1.3 has a reviewed row-specific separator for its co-pack. The importer preserves hyphens in other names. In the checker, enter explicitly named generic ingredients with `+` to check them as one product. Each ingredient needs a matching FDA label.

To assess the unverified A-Z CSV locally, build a separate ignored preview:

```sh
python -m scripts.import_drugs --include-unverified --output backend/data/raw/india-preview.sqlite --rejects backend/data/raw/preview-rejects.csv
python -m scripts.coverage_report --data backend/data/raw/india-preview.sqlite --rejects backend/data/raw/preview-rejects.csv
```

Keep the existing `qa/az-composition-screen.csv` next to the A–Z extract to carry forward the audit flags. The importer requires an exact product name and source composition match against the CSV. It also applies source-cited reviews for exact Gold presentations listed in the mapping. These checks flag source omissions without adding ingredients to the catalog. Rebuild older previews to replace their blanket flags.

## Redeploy to med-safe-one

Check redistribution permission for each source before packaging the database. Put only cleared CSV/XLSX inputs in a separate local directory, then build `backend/data/drugs.sqlite` with `python -m scripts.import_drugs --raw-dir <cleared-source-directory>`. Use the default confidence filter. A Git checkout without the ignored database continues to use openFDA.

On a Linux build machine linked to the existing `med-safe-one` project, run `vercel pull --yes --environment=production` and `vercel build --prod`. Check that `.vercel/output/functions` contains `backend/data/drugs.sqlite` inside the API function and that no raw inputs are present. Deploy the verified build with `vercel deploy --prebuilt --prod`, then check `/api/health`, `/api/drugs/search`, and `/api/interactions/check` on `med-safe-one.vercel.app`. See [Vercel's build and deploy instructions](https://vercel.com/docs/cli/build).
