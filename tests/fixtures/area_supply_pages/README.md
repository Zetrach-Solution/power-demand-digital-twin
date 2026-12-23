# area_supply_pages

One hand-made page per utility of `LISTINGS` in `dt/ingest/ingest_area_jukyu.py` (#1755): each one holds only the anchors, in the href form
the publisher's page used when it was read on 2026-12-23, from 2025-04 to the newest month it then listed. No file content and no text
of the publishers'. `hokuriku.html` (#1772) holds the one anchor Hokuriku's page links, the newest month, which `TEMPLATE_SINCE` makes a
URL template. `tests/unit/test_ingest_area_jukyu.py` serves them through an injected client, so no test reads the network.
