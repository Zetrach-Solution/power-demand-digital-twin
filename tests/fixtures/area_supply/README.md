# area_supply

`listing.txt`: a flat listing of `data/_area_jukyu/`, one file name per line and no file content, for the `held` rule of
`dt/ingest/ingest_area_jukyu.py` (`held_years`, #1666). It holds all 120 FY2025 monthly files, `eria_jukyu_<YYYYMM>_<NN>.csv`, the odd
areas' names after a `<utility>_` prefix and the even areas' verbatim; March 2025, the last FY2024 month, of each area but Chubu (whose FY2024
copies sit in `chubu_extract_2024/`, so FY2024 is not held in a flat listing); and files the rule must not count: TEPCO's yearly file, a subfolder and a note.
