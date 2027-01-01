# Candidate India drug data sources

| Source | URL | License | Commercial use allowed | Status |
| --- | --- | --- | --- | --- |
| CDSCO approved drugs | [Approved New Drugs](https://cdsco.gov.in/opencms/opencms/en/Approval_new/Approved-New-Drugs/) | TO VERIFY | TO VERIFY | Candidate approval lists. The supplied banned-drug PDF is a separate regulatory reference. |
| NPPA price lists | [NPPA pricing and notifications](https://nppa.gov.in/en/proactivedisclosure) | TO VERIFY | TO VERIFY | `revised-mrp-information-18-11-2026.pdf` produced `nppa-reviewed-layout.csv` for local brand and composition review. |
| NLEM 2022 | [CDSCO Essential Medicines](https://cdsco.mohfw.gov.in/opencms/opencms/en/consumer/Essential-Medicines/) | TO VERIFY | TO VERIFY | `nlem-2022pdf-0cd1d2b28855bf30128875ab19fc5304.pdf` produced `nlem-2022-layout.csv` for local review of the English schedule. |
| Jan Aushadhi list | [PMBI Product & MRP List in the site map](https://www.janaushadhi.gov.in/sitemap) | TO VERIFY | TO VERIFY | Both supplied PDFs have identical page text. Review the combined product descriptions before importing. |
| WHO ATC | [WHO Collaborating Centre ATC/DDD Index](https://atcddd.fhi.no/atc_ddd_index_and_guidelines/atc_ddd_index/) | TO VERIFY | TO VERIFY | Candidate ingredient classification reference |
| A–Z Medicines dataset | [Shudhanshu Singh's Kaggle listing](https://www.kaggle.com/datasets/shudhanshusingh/az-medicine-dataset-of-india) | Kaggle declares CC BY-SA 4.0. Upstream rights TO VERIFY. | TO VERIFY for the supplied data | `archive (4).zip` contains `A_Z_medicines_dataset_of_India.csv`. The member's name and uncompressed size (32,061,801 bytes) match Kaggle's version 1 file metadata. The archive has no licence file. Its derivative extract produced 251,613 unverified local preview rows. Keep them out of hosted builds pending clearance. |

The supplied A–Z Medicines archive is available for a separate local import with `--include-unverified`. The supplied PharmGKB archives were assessed separately. Their pharmacogenomics and label metadata are outside this catalog's scope. No additional drug datasets were downloaded.

The [Kaggle licence metadata](https://www.kaggle.com/api/v1/datasets/view/shudhanshusingh/az-medicine-dataset-of-india) identifies the uploader's declared licence. [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) permits commercial use of covered rights subject to its terms. The metadata does not establish that the uploader can grant rights in the underlying source catalogue.

The CSV extracts retain source file and page or row references. Source confidence and redistribution permission need separate review. Interaction excerpts still come from [openFDA drug labels](https://open.fda.gov/apis/drug/label/).

Git-based Vercel builds use openFDA unless a cleared catalog is explicitly packaged. The generated SQLite files and raw inputs, including local QA samples, are excluded from Git. The routine local build excludes unverified rows. Its official confidence records still require a separate clearance decision before packaging.
