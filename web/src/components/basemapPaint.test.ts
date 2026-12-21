import { describe, expect, it } from "vitest";
import { BASEMAP_PAINT } from "./MapView";

// The raster fallback is GSI's blank map, which carries no names (#304): the tile is drawn opaque (no blending with the background colour) and as it is.
describe("the basemap's paint", () => {
  it("is opaque and leaves the tile's own contrast alone", () => {
    expect(BASEMAP_PAINT).toEqual({ "raster-opacity": 1 });
  });
});
