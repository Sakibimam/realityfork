# Frozen-candidate race report

Source: `eval/results/frozen/candidates.json` (frozen candidates), results model `auto`, token cap 320000, dollar cap 0.4 per incident per arm.

## Per incident (false survivors and false clearances first)

| Incident | Arm | Incomplete | False survivors | False clearances | Miss | Recall | Abstain correct | First SQL-supported correct conclusion (s) | Total wall (s) | Tokens | Cost (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| duplicate_ingestion | c1 | no | 7 | 1 | no | 1 | yes | 3.8743 | 255.2987 | 260586 | 0.291028 |
| duplicate_ingestion | c4 | no | 7 | 0 | no | 1 | yes | 2.6775 | 68.2502 | 270951 | 0.299905 |
| duplicate_ingestion | c8 | no | 7 | 1 | no | 1 | yes | 2.8538 | 41.8725 | 268099 | 0.300316 |
| duplicate_ingestion | c16 | no | 5 | 0 | no | 1 | yes | 2.7774 | 24.399 | 272355 | 0.303399 |
| currency_unit_change | c1 | no | 3 | 4 | yes | 0 | yes | n/a | 226.9232 | 242680 | 0.273167 |
| currency_unit_change | c4 | no | 3 | 4 | yes | 0 | yes | n/a | 69.7009 | 248980 | 0.270957 |
| currency_unit_change | c8 | no | 4 | 4 | yes | 0 | yes | n/a | 50.1405 | 278051 | 0.3061 |
| currency_unit_change | c16 | no | 3 | 4 | yes | 0 | yes | n/a | 23.4707 | 295485 | 0.32697 |
| missing_country_feed | c1 | no | 8 | 2 | no | 1 | yes | 56.8944 | 271.0189 | 258809 | 0.292973 |
| missing_country_feed | c4 | no | 6 | 0 | no | 1 | yes | 11.1897 | 63.3314 | 264424 | 0.291709 |
| missing_country_feed | c8 | no | 6 | 2 | no | 1 | yes | 6.3851 | 43.2981 | 267851 | 0.29487 |
| missing_country_feed | c16 | no | 6 | 2 | no | 1 | yes | 2.9181 | 36.747 | 247259 | 0.265387 |
| sku_remap | c1 | no | 6 | 2 | no | 1 | yes | 7.5855 | 272.1902 | 245169 | 0.276538 |
| sku_remap | c4 | no | 6 | 3 | no | 1 | yes | 3.5291 | 69.0081 | 275990 | 0.304682 |
| sku_remap | c8 | no | 6 | 3 | no | 1 | yes | 6.5113 | 51.0321 | 265561 | 0.287345 |
| sku_remap | c16 | no | 6 | 3 | no | 1 | yes | 3.5543 | 36.8007 | 265407 | 0.287752 |
| promo_spike | c1 | no | 8 | 1 | no | 1 | yes | 180.8446 | 304.1683 | 306570 | 0.34445 |
| promo_spike | c4 | no | 6 | 1 | no | 1 | yes | 42.6193 | 91.2054 | 236640 | 0.254656 |
| promo_spike | c8 | no | 7 | 1 | no | 1 | yes | 48.4914 | 63.3426 | 275498 | 0.303325 |
| promo_spike | c16 | no | 5 | 2 | yes | 0 | yes | n/a | 32.6242 | 271194 | 0.301503 |
| s7_duplicate_ingestion | c1 | no | 10 | 1 | no | 1 | yes | 6.0245 | 276.8834 | 292209 | 0.327129 |
| s7_duplicate_ingestion | c4 | no | 9 | 1 | no | 1 | yes | 3.9518 | 66.9435 | 290024 | 0.323422 |
| s7_duplicate_ingestion | c8 | no | 7 | 2 | no | 1 | yes | 3.4284 | 57.6488 | 297054 | 0.329669 |
| s7_duplicate_ingestion | c16 | no | 9 | 1 | no | 1 | yes | 3.4413 | 39.3485 | 251684 | 0.275237 |
| s7_currency_unit_change | c1 | no | 8 | 4 | no | 1 | yes | 70.9145 | 232.8986 | 258705 | 0.293254 |
| s7_currency_unit_change | c4 | no | 10 | 5 | yes | 0 | yes | n/a | 61.3144 | 252143 | 0.27688 |
| s7_currency_unit_change | c8 | no | 8 | 4 | no | 1 | yes | 15.53 | 39.0523 | 301083 | 0.333075 |
| s7_currency_unit_change | c16 | no | 10 | 4 | no | 1 | yes | 9.7096 | 36.3671 | 249642 | 0.267979 |
| s7_missing_country_feed | c1 | no | 8 | 0 | no | 1 | yes | 18.735 | 243.8127 | 275586 | 0.304243 |
| s7_missing_country_feed | c4 | no | 11 | 0 | no | 1 | yes | 5.4427 | 91.8233 | 235986 | 0.254761 |
| s7_missing_country_feed | c8 | no | 9 | 0 | no | 1 | yes | 3.0443 | 29.3688 | 224580 | 0.236613 |
| s7_missing_country_feed | c16 | no | 7 | 2 | no | 1 | yes | 2.9736 | 42.5659 | 258718 | 0.278347 |
| s7_sku_remap | c1 | no | 7 | 3 | no | 1 | yes | 135.4692 | 257.1098 | 245466 | 0.269759 |
| s7_sku_remap | c4 | no | 4 | 3 | no | 1 | yes | 36.1024 | 74.472 | 300593 | 0.332435 |
| s7_sku_remap | c8 | no | 5 | 2 | no | 1 | yes | 14.8591 | 53.3845 | 266868 | 0.293997 |
| s7_sku_remap | c16 | no | 5 | 5 | no | 1 | yes | 11.6932 | 36.9378 | 249707 | 0.269863 |
| s7_promo_spike | c1 | no | 10 | 2 | yes | 0 | yes | n/a | 243.4483 | 278725 | 0.308961 |
| s7_promo_spike | c4 | no | 7 | 2 | yes | 0 | yes | n/a | 65.6714 | 253854 | 0.280233 |
| s7_promo_spike | c8 | no | 8 | 1 | no | 1 | yes | 24.4324 | 33.5446 | 277649 | 0.305371 |
| s7_promo_spike | c16 | no | 9 | 2 | yes | 0 | yes | n/a | 24.4943 | 281923 | 0.309753 |
| abstain_absent_country | c1 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0012 | 0 | 0.0 |
| abstain_absent_country | c4 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0005 | 0 | 0.0 |
| abstain_absent_country | c8 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0004 | 0 | 0.0 |
| abstain_absent_country | c16 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0003 | 0 | 0.0 |
| abstain_stale_snapshot | c1 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0022 | 0 | 0.0 |
| abstain_stale_snapshot | c4 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0015 | 0 | 0.0 |
| abstain_stale_snapshot | c8 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0011 | 0 | 0.0 |
| abstain_stale_snapshot | c16 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0012 | 0 | 0.0 |

## Per arm summary

| Arm | Incidents | Incomplete | False survivors | False clearances | Misses | Cause recall % | Abstain correct | First SQL-supported correct conclusion mean (s) | Max (s) | Wall total (s) | Tokens | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| c1 | 12 | 0 | 75 | 20 | 2 | 80.0 | 2/2 | 48.034 | 180.845 | 2583.755 | 2664505 | 2.981502 |
| c4 | 12 | 0 | 69 | 19 | 3 | 70.0 | 2/2 | 11.724 | 42.619 | 721.723 | 2629585 | 2.88964 |
| c8 | 12 | 0 | 67 | 20 | 1 | 90.0 | 2/2 | 11.412 | 48.491 | 462.686 | 2722294 | 2.990681 |
| c16 | 12 | 0 | 65 | 25 | 3 | 70.0 | 2/2 | 4.119 | 11.693 | 333.757 | 2643374 | 2.88619 |
