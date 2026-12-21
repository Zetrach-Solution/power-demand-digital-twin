# Spec: a place-name layer above the service-area fills ([#304](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/304) follow-up)

Owner: product designer. Builder: product engineer. Status: spec, 2026-11-11, asked for by the lead assistant after the walk of main d244e69a. Whether it becomes a [Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item is the product manager's call. Nothing here changes a figure, a colour scale or a copy row that carries a claim.

## The problem

At substation zoom the service-area fills cover the basemap, so the place names in the pale raster tiles show only in the few gaps where no area is drawn. Measured at d244e69a: city names at city zoom read (2.9 and 4.0), but at substation zoom nearly every name is hidden, and the few that show measure 2.2 and 3.9. A site developer's first question is "which town is this". The tiles cannot answer it: the names are part of the raster, below our fills, in pale ink. Mainstream hosting-capacity maps keep place names and roads above the feeder layer.

## What the source offers (checked 2026-11-11)

1. **The raster tiles then in use** (GSI pale map): the names are baked into the image. GSI's tile list has no labels-only raster; its blank map (`xyz/blank`) has no names at all, and is now the raster fallback (design-system.md §9).
2. **GSI optimal vector tiles** (same host): the names are a separate data layer (source layer `Anno`), so a labels-only style is possible. Facts:
   - Delivery: one PMTiles file, `https://cyberjapandata.gsi.go.jp/xyz/optimal_bvmap-v1/optimal_bvmap-v1.pmtiles` (about 17 GB, served with HTTP range requests and `Access-Control-Allow-Origin: *`, so a browser reads only the tiles it needs). The older per-tile `.pbf` route still answers, but its data stops at October 2023 and GSI says it will be withdrawn. Use the PMTiles file, whose data is as of 2026-07-01.
   - Zoom range: vector zoom 4 to 16, overzoomed beyond. A vector zoom is one lower than the raster zoom at the same screen scale. The map's maximum zoom (13) is inside the range.
   - Terms: GSI content terms of use (the same terms as the raster tiles). The credit GSI asks for is "GSI optimal vector tiles", next to the existing GSI credit. GSI calls it a trial publication, not an official survey product, with no liability for loss, and says the URL, structure and attributes may change.
   - Style: GSI publishes a sample style (`style/std.json` in the `gsi-cyberjapan/optimal_bvmap` repository) whose label layers are all on `Anno`.
   - Fonts: that style draws text from glyph files hosted on GitHub Pages (`gsi-cyberjapan.github.io/optimal_bvmap/glyphs/`, Noto Sans JP, SIL OFL). We do not use that host at run time: the glyph files are served from our own host (decided by the lead assistant, 2026-11-11); see "Disclosure and copy".

So the cheap route exists: stack a labels-only style from the same host on top. It needs one new npm dependency (the PMTiles protocol for MapLibre), which is the product engineer's call.

## The layer

1. **What it shows**: the names of municipalities (city, ward, town), prefectures and water bodies, and nothing else. No road numbers, contour or depth numbers, rail, points of interest or symbols. Reuse the sample style's `Anno` filters and zoom steps, so density follows GSI's own cartography; take only colour, halo and weight from us.
2. **Where it sits**: above the service-area fills and the long-feeder notches, below the station marks and the selection ring. A name never covers a mark or the legend. A name is not clickable and does not intercept a tap or a hover; a tap on a fill still selects its station.
3. **Ink**: the design system's text ink (`--ink` in `docs/design/tokens.reference.css`) with a 1.5 px halo in the page ground colour (`--bg`). The halo is what lets a name read over any fill, from white to the deepest blue, and over the hatching. Aim 4.5:1 for the ink against the halo, and check it on the deepest fill and on the hatching, not only on white.
4. **Size and weight**: regular weight, 12 px where names first appear, 13 px from city zoom; prefecture names the same size in medium weight; water names in the same ink as in the source style. No name is larger than the station card's text.
5. **Language**: the names are Japanese in both interface languages (the source has Japanese only). In the English interface a short line under the legend says so: copy row `Map, place names note`, which the product manager writes (draft: "Place names are shown in Japanese."). This project adds no transliteration.
6. **The raster stays as it is** (pale tiles, current paint). Where a gap shows the raster's own pale name next to our ink name, the same name can appear twice, a pixel or two apart. Check it in the walk. If it reads as a double image, the fix is a plain-colour basemap with only the vector names on top, which is a separate decision for the project lead.
7. **Optional, with a silent fallback** (decided 2026-11-11): if the PMTiles file does not answer, a glyph file does not load, or the build flag is off, the map draws exactly as today. No message, no error state, no retry banner. The tile-source note says so in one sentence (see below).

## National scale (below zoom 6, which includes the opening view)

The map the project lead picked (option C) names the ten utility areas on the opening view. It says what the map is about and does not depend on city size or collision order.

1. **Ten area names.** Below zoom 6 the layer draws exactly one name per utility area, from a small GeoJSON committed in `web/` (`web/src/map/area_labels.geojson`: for each of the ten, the area code and one label point inside the area). The words are the copy rows "Map, area label, {AREA CODE}": Hokkaido, Tohoku, Tokyo, Chubu, Hokuriku, Kansai, Chugoku, Shikoku, Kyushu, Okinawa in English; the Japanese short names in the Japanese interface. GSI's label features are ignored at those zooms; there is no fallback and no API route. Ten names, no others. The file carries its `source` line: the points are ours, no database right claimed. No anchor-city set exists; nothing below zoom 6 names a city.
2. **From zoom 6 the layer returns to rule 1 of the layer above** (the source's own density).
3. **Drawn above the data, with a 1.5 px halo as in rule 3 above.** Never on the selection mark; where a selection mark is within a label's box the label moves to its second offset (the other side of its point). The label point is not drawn.
4. **Priority and collision**: Tokyo, Kansai, Chubu, Kyushu, Hokkaido, Tohoku, Chugoku, Hokuriku, Shikoku, Okinawa. A name that collides with a higher-priority one is tried on its second offset and dropped only if that collides too; it is never shrunk. A name whose box meets the search field, the closed legend chip or the credit is dropped, not moved. At 390 the set may fall; it never falls below three.
5. **Look**: 10.5 px, weight 600, letter-spacing .08em, opacity .9, muted ink, sentence case in both languages; never upper case (the glossary bans the upper-case code in front of a reader).
6. **Names outside Japan** (Korea, China, Russia, Taiwan): not drawn below zoom 7; from zoom 7 muted ink one size step lower.
7. **Language**: the ten names follow the page language. Rule 5 above (names Japanese in both languages) applies from zoom 6 up, where the names come from GSI.
8. **Acceptance at national scale**: in both languages, at 1440 and 390, on the opening view, Tokyo and Kansai are readable (ink against halo 4.5:1 measured as in Acceptance 1), no name touches the selection mark, the legend, the key, the credit or the search box, no name appears that is not in the set, and no name is upper case.

## How it is drawn (for the builder)

The map today draws our layers with deck.gl in its own canvas above the MapLibre canvas (`interleaved: false` in `MapView.tsx`), so a MapLibre layer cannot sit above the fills. Two ways, in this order of preference:
1. **Interleave the overlay** (`interleaved: true`) and add the label layers to the MapLibre style after the basemap, with the deck layers placed below them by layer id. One canvas, one camera, shared collision handling. The cost is a change to how the overlay is created; the walks of both maps must show nothing else moved (hatching, marks, hover, selection, the scale to the hour).
2. **A second MapLibre canvas** above the deck canvas, holding only the label layers, with pointer events off and its camera set from the first map on every move. Fewer changes to the existing drawing, one more canvas to keep in step.

I recommend 1 unless the product engineer finds that picking or the tooltip changes with it.

## Disclosure and copy (the product manager and the Validator own the words)

Decided by the lead assistant on 2026-11-11:
1. **Fonts are served from our own host.** The Noto Sans JP glyph files (SIL OFL; one font is at most 256 small range files) are built into or served beside the web app. No request goes to GitHub Pages at run time. The only third-party host a page names stays GSI.
2. **The credit line gains "GSI optimal vector tiles" and nothing else.** GSI is the source already credited.
3. **The tile-source note** (`Map, tile source note`) says that the browser loads the tiles and the place names directly from GSI, and that the place names are optional: if they do not load, the map is drawn without them. The About text's "with nothing added to the tiles themselves" stays true for the raster; the product manager adds that the names are drawn from GSI's vector tiles. Wording is the product manager's.
4. No member data goes to GSI beyond what any tile request carries.

## Acceptance

1. At 1440, in the Tokyo Bay view used in the d244e69a walk (zoomed in where service areas are filled), at least five municipality names are readable above the fills in ink with a halo. Two measured names reach 4.5:1 against the halo, and the ink reaches 4.5:1 against the deepest fill under it. Measure as in `spec-legend-and-finding-strip.md` (darkest 1 percent of the label box against the box median, WCAG formula).
2. Selecting a station by a tap on a fill works with a name over it; no name hides a station mark, the legend or the selection ring.
3. Data colours, hatching and marks are byte-identical to before: a screenshot with the layer off and on, compared outside the label pixels.
4. At 390, names do not cover the finding strip, the legend chip or the credit, and the map opens on the same view as today.
5. With the PMTiles host blocked, the page loads as today and shows no error.
6. The credit gains only "GSI optimal vector tiles"; the About and tile-source rows are as the product manager words them, and the tile-source note says the names are optional. A request log of one page load at the Tokyo Bay view lists only the GSI host and our own: no request to GitHub Pages or any other host.

## Not in this change

No roads or rail. No labels for substations (the station card names the substation). No transliteration or English names. No change to the basemap paint, the colour scale or any mark.
