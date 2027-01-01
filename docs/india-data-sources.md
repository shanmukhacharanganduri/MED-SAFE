# Candidate India drug data sources

| Source | URL | License | Commercial use allowed | Status |
| --- | --- | --- | --- | --- |
| CDSCO approved drugs | [Approved New Drugs](https://cdsco.gov.in/opencms/opencms/en/Approval_new/Approved-New-Drugs/) | TO VERIFY | TO VERIFY | Candidate approval lists. The supplied banned-drug PDF is a separate regulatory reference. |
| NPPA price lists | [NPPA pricing and notifications](https://nppa.gov.in/en/proactivedisclosure) | TO VERIFY | TO VERIFY | `revised-mrp-information-18-11-2026.pdf` produced `nppa-reviewed-layout.csv` for local brand and composition review. |
| NLEM 2022 | [CDSCO Essential Medicines](https://cdsco.mohfw.gov.in/opencms/opencms/en/consumer/Essential-Medicines/) | TO VERIFY | TO VERIFY | `nlem-2022pdf-0cd1d2b28855bf30128875ab19fc5304.pdf` produced `nlem-2022-layout.csv` for local review of the English schedule. |
| Jan Aushadhi list | [PMBI Product & MRP List in the site map](https://www.janaushadhi.gov.in/sitemap) | TO VERIFY | TO VERIFY | Both supplied PDFs have identical page text. Review the combined product descriptions before importing. |
| WHO ATC | [WHO Collaborating Centre ATC/DDD Index](https://atcddd.fhi.no/atc_ddd_index_and_guidelines/atc_ddd_index/) | TO VERIFY | TO VERIFY | Candidate ingredient classification reference |
| A–Z Medicines dataset | Supplied archive; publisher and upstream terms TO VERIFY | TO VERIFY | TO VERIFY | `archive (4).zip` contains the member `A_Z_medicines_dataset_of_India.csv`. A names-and-compositions extract with the same filename produced 251,613 unverified local preview rows. The archive supplies no licence file. Keep it out of hosted builds pending permission. |

The supplied A–Z Medicines archive is available for a separate local import with `--include-unverified`. The supplied PharmGKB archives were assessed separately. Their pharmacogenomics and label metadata are outside this catalog's scope. No additional drug datasets were downloaded.

The CSV extracts retain source file and page or row references. Source confidence and redistribution permission need separate review. Interaction excerpts still come from [openFDA drug labels](https://open.fda.gov/apis/drug/label/).

Git-based Vercel builds use openFDA unless a cleared catalog is explicitly packaged. The generated SQLite files and raw inputs, including local QA samples, are excluded from Git. The routine local build excludes unverified rows. Its official confidence records still require a separate clearance decision before packaging.
