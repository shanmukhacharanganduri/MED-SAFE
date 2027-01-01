# MedSafe

MedSafe provides saved medication lists for family profiles and an interaction
checker that displays excerpts from FDA drug labels. The static frontend uses
Firebase Authentication and Firestore. The backend is a small FastAPI service.

## Deployment

- Deploy this repository through the existing [med-safe-one](https://med-safe-one.vercel.app)
  Vercel project. Use the repository root as the project root and `frontend/`
  as the output directory. The root `vercel.json` routes the three API endpoints
  to the Python ASGI function in `api/index.py`.
- The frontend uses the same-origin `/api` prefix from `frontend/config.js`.
  Publish `firestore.rules` and make sure `med-safe-one.vercel.app` is a
  Firebase Authentication authorized domain.
- The production CORS allowlist contains only `https://med-safe-one.vercel.app`.
  An optional `OPENFDA_API_KEY` environment variable sets the openFDA API key on Vercel.
- `Dockerfile` and `render.yaml` are retained for reference and are unused by this deployment.

## API

| Method and path | Request and response |
|---|---|
| `GET /api/health` | Returns `{"status":"ok"}` without contacting openFDA. |
| `GET /api/drugs/search?q=ibu` | Returns `{"results":[...]}` with up to 10 brand and ingredient suggestions. |
| `POST /api/interactions/check` | Accepts two to six names, such as `{"drugs":["warfarin","ibuprofen"]}`, and returns pair verdicts and label excerpts. |

See [data sources](docs/data-sources.md) for coverage, limits, and attribution.

## Local development

Run `vercel dev` from the repository root to serve the frontend and function
together at `http://localhost:3000`. For API-only testing in PowerShell:

```powershell
python -m pip install -r requirements.txt
$env:ALLOW_LOCAL_ORIGINS = "1"
python -m uvicorn api.index:app --host 127.0.0.1 --port 8000
```

Check `http://127.0.0.1:8000/api/health`. Setting `ALLOW_LOCAL_ORIGINS=1`
also allows cross-origin calls from `http://localhost:3000` and
`http://127.0.0.1:5500`.

### Build the India catalog

Put the supplied source files in `backend/data/raw/`. From the repository root, run:

```sh
python -m pip install -r requirements.txt -r scripts/requirements.txt
python -m scripts.prepare_india_sources
python -m scripts.import_drugs
python -m scripts.coverage_report
python -m unittest discover -s tests -v
```

Skip the preparation step when the mapped CSV or XLSX extracts are already available.
The importer creates a fresh `backend/data/drugs.sqlite` on each run. Restart the server
after rebuilding. The default build uses the official NPPA and NLEM extracts. See
the [raw data README](backend/data/raw/README.md) for the separate A–Z preview and
Vercel packaging after redistribution permissions are verified.

### Known limitations

- The India catalog stores names, ingredient combinations, and provenance. The names-only import leaves strength and unit fields empty. Rejected records are logged with source, row, and reason in `backend/data/raw/rejects.csv` and `backend/data/raw/preview-rejects.csv`.
- Type separately named ingredients joined by `+` to check a combination. The checker verifies ingredient matches with exact names or reviewed aliases. Ambiguous names and ingredients without a usable openFDA label can leave a result grey, including when only a multi-ingredient label is available. [openFDA drug labeling overview](https://open.fda.gov/apis/drug/label/).
- The supplied data stays local by default. A deployment without a bundled catalog uses openFDA. The A–Z preview checks the ingredients listed for each product. Audit evidence or a verified exact product label can flag a missing ingredient. A flagged pair still shows any FDA label warnings found for its listed ingredients. If it has no warning, the result reads “Couldn't fully check.” Other A–Z results show a reminder to check the pack.
- The names-only preview flags the source text `Piperacillin (4mg)` for review. It leaves the reported amount untouched and does not store it as a structured strength.

### Exact FDA lookup aliases

- Lignocaine is looked up as lidocaine, and adrenaline as epinephrine. [FDA drug review](https://www.accessdata.fda.gov/drugsatfda_docs/nda/2004/021486s000_PharmR.pdf#page=8).
- The supplied spelling `Tenofovir Disproxil Fumarate` is looked up as tenofovir disoproxil fumarate. [CDSCO NLEM 2022 report](https://cdsco.mohfw.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadPublic_NoticesFiles/reportnlem2022.pdf).
- Glucose is looked up as dextrose for label matching. [FDA substance record](https://precision.fda.gov/uniisearch/srs/unii/5sl0g7r0ok).
- Paracetamol and the source spelling `Paracetamol/Acetaminophen` refer to one ingredient, looked up as acetaminophen. [FDA acetaminophen reference](https://www.fda.gov/drugs/safe-use-over-counter-pain-relievers-and-fever-reducers/acetaminophen).
- Co-trimoxazole resolves to sulphamethoxazole and trimethoprim. FDA lookup uses the spelling sulfamethoxazole. [NLEM 2022, sections 6.2.2.6 and 6.9.3.2](https://cdsco.mohfw.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadPublic_NoticesFiles/reportnlem2022.pdf), [WHO product information](https://extranet.who.int/prequal/sites/default/files/whopar_files/HA736Part3v1.pdf).

## After deploying

Run these against the existing production domain:

```sh
curl -fsS https://med-safe-one.vercel.app/api/health
curl -fsS 'https://med-safe-one.vercel.app/api/drugs/search?q=ibu'
curl -fsS https://med-safe-one.vercel.app/api/interactions/check \
  -H 'Content-Type: application/json' \
  -d '{"drugs":["warfarin","ibuprofen"]}'
```

Expect a health status of `ok`, a `results` array with ibuprofen label names,
and a `pairs` array with `verdict`, `verdictText`, and label excerpts. Open
`/medication.html`, run a check, and confirm the browser sends it to
`/api/interactions/check` on the same domain.
