// A minimal PMTiles v3 archive for the place-name tests: one directory entry that stands for every tile from zoom 4 to zoom 7, each the same vector tile with one `Anno` point
// (a prefecture name), or one entry per given tile. Built by hand so a test does not depend on the network: header, one root directory, the tiles, no compression.

const varint = (n: number): number[] => {
  const out: number[] = [];
  let v = n;
  while (v > 127) {
    out.push((v % 128) | 128);
    v = Math.floor(v / 128);
  }
  out.push(v);
  return out;
};
const zigzag = (n: number) => (n << 1) ^ (n >> 31);
const field = (num: number, wire: number) => varint((num << 3) | wire);
const bytesField = (num: number, b: number[]) => [...field(num, 2), ...varint(b.length), ...b];
const str = (s: string) => [...new TextEncoder().encode(s)];

/** One vector tile: layer "Anno", one point feature with vt_code 140 and the given text. */
export function vectorTile(text: string): number[] {
  const value = (v: number[]) => bytesField(4, v);
  const feature = [
    ...bytesField(2, [0, 0, 1, 1]), // tags: key 0 -> value 0 (vt_code), key 1 -> value 1 (vt_text)
    ...field(3, 0),
    ...varint(1), // point
    ...bytesField(4, [9, ...varint(zigzag(2048)), ...varint(zigzag(2048))]),
  ];
  const layer = [
    ...field(15, 0),
    ...varint(2),
    ...bytesField(1, str("Anno")),
    ...bytesField(2, feature),
    ...bytesField(3, str("vt_code")),
    ...bytesField(3, str("vt_text")),
    ...value([...field(4, 0), ...varint(140)]),
    ...value([...bytesField(1, str(text))]),
    ...field(5, 0),
    ...varint(4096),
  ];
  return bytesField(3, layer);
}

const u64 = (n: number) => {
  const b = Buffer.alloc(8);
  b.writeBigUInt64LE(BigInt(n));
  return b;
};

/** A point of a tile, at (x, y) of its 4096-unit extent, with its properties (strings, or non-negative integers). */
export type TilePoint = { x: number; y: number; props: Record<string, string | number> };
/** One tile of a per-tile archive: its address, its one layer's name and the layer's points. */
export type TileEntry = { z: number; x: number; y: number; layer: string; features: TilePoint[] };

/** One vector tile with one layer of points. */
export function pointTile(layer: string, features: TilePoint[]): number[] {
  const keys: string[] = [];
  const values: (string | number)[] = [];
  const at = <T>(list: T[], v: T) => (list.includes(v) ? list.indexOf(v) : list.push(v) - 1);
  const encoded = features.map((f) => {
    const tags = Object.entries(f.props).flatMap(([k, v]) => [at(keys, k), at(values, v)]);
    return bytesField(2, [
      ...bytesField(2, tags.flatMap(varint)),
      ...field(3, 0),
      ...varint(1), // point
      ...bytesField(4, [9, ...varint(zigzag(f.x)), ...varint(zigzag(f.y))]),
    ]);
  });
  const body = [
    ...field(15, 0),
    ...varint(2),
    ...bytesField(1, str(layer)),
    ...encoded.flat(),
    ...keys.flatMap((k) => bytesField(3, str(k))),
    ...values.flatMap((v) =>
      bytesField(4, typeof v === "string" ? bytesField(1, str(v)) : [...field(4, 0), ...varint(v)]),
    ),
    ...field(5, 0),
    ...varint(4096),
  ];
  return bytesField(3, body);
}

/** The tile at zoom `z` that holds a longitude and latitude, and the point's place in it (Web Mercator, 4096 units). */
export function tileAt(z: number, lng: number, lat: number): { x: number; y: number; px: number; py: number } {
  const n = 2 ** z;
  const fx = ((lng + 180) / 360) * n;
  const r = (lat * Math.PI) / 180;
  const fy = ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n;
  return {
    x: Math.floor(fx),
    y: Math.floor(fy),
    px: Math.floor((fx % 1) * 4096),
    py: Math.floor((fy % 1) * 4096),
  };
}

/** PMTiles v3's tile id: the tiles of every lower zoom, then the tile's place on the zoom's Hilbert curve. */
export function tileId(z: number, x: number, y: number): number {
  let acc = 0;
  for (let a = 0; a < z; a++) acc += 4 ** a;
  const xy = [x, y] as [number, number];
  let d = 0;
  for (let s = 2 ** (z - 1); s >= 1; s = s >> 1) {
    const rx = (xy[0] & s) > 0 ? 1 : 0;
    const ry = (xy[1] & s) > 0 ? 1 : 0;
    d += s * s * ((3 * rx) ^ ry);
    if (ry === 0) {
      if (rx === 1) {
        xy[0] = s - 1 - xy[0];
        xy[1] = s - 1 - xy[1];
      }
      [xy[0], xy[1]] = [xy[1], xy[0]];
    }
  }
  return acc + d;
}

/**
 * The archive's bytes. Given a text, one directory entry stands for every tile from zoom 4 to zoom 9, each the same `Anno` tile. Given tiles, each is an entry of its own and
 * every other address is empty, so a point is placed in its one tile, never in every tile on the screen.
 */
export function pmtilesArchive(content: string | TileEntry[]): Buffer {
  if (typeof content !== "string") return perTileArchive(content);
  const tile = Buffer.from(vectorTile(content));
  const FIRST = 85; // the first tile id of zoom 4
  const LAST = 349524; // the last tile id of zoom 9: the map frames the area between zoom 7 and 9, whatever the canvas size
  const dir = Buffer.from([
    ...varint(1), // one entry
    ...varint(FIRST), // tile id
    ...varint(LAST - FIRST + 1), // run length: the same tile for every id
    ...varint(tile.length), // length
    ...varint(1), // offset + 1 (the first tile's own offset is 0)
  ]);
  return assemble(dir, tile, LAST - FIRST + 1, 1, 4, 9);
}

/** One directory entry per tile, in tile id order, each tile's bytes after the one before. */
function perTileArchive(tiles: TileEntry[]): Buffer {
  const sorted = tiles
    .map((t) => ({ id: tileId(t.z, t.x, t.y), z: t.z, bytes: Buffer.from(pointTile(t.layer, t.features)) }))
    .sort((a, b) => a.id - b.id);
  let offset = 0;
  const offsets = sorted.map((t) => {
    const o = offset;
    offset += t.bytes.length;
    return o;
  });
  const dir = Buffer.from([
    ...varint(sorted.length),
    ...sorted.flatMap((t, i) => varint(t.id - (i > 0 ? sorted[i - 1]!.id : 0))), // tile ids, as deltas
    ...sorted.flatMap(() => varint(1)), // run lengths
    ...sorted.flatMap((t) => varint(t.bytes.length)), // lengths
    ...offsets.flatMap((o) => varint(o + 1)), // offset + 1
  ]);
  const zooms = sorted.map((t) => t.z);
  return assemble(
    dir,
    Buffer.concat(sorted.map((t) => t.bytes)),
    sorted.length,
    sorted.length,
    Math.min(...zooms),
    Math.max(...zooms),
  );
}

/** The header, the root directory and the tile data, with no metadata and no leaf directories. */
function assemble(dir: Buffer, data: Buffer, addressed: number, contents: number, minZoom: number, maxZoom: number) {
  const rootOffset = 127;
  const jsonOffset = rootOffset + dir.length;
  const tileOffset = jsonOffset;
  const header = Buffer.alloc(127);
  header.write("PMTiles", 0, "latin1");
  header[7] = 3;
  // One directory entry per distinct tile in both forms: the entry count equals the content count.
  const nums = [
    rootOffset,
    dir.length,
    jsonOffset,
    0,
    tileOffset,
    0,
    tileOffset,
    data.length,
    addressed,
    contents,
    contents,
  ];
  nums.forEach((n, i) => u64(n).copy(header, 8 + i * 8));
  header[96] = 1; // clustered
  header[97] = 1; // internal compression: none
  header[98] = 1; // tile compression: none
  header[99] = 1; // tile type: MVT
  header[100] = minZoom;
  header[101] = maxZoom;
  header.writeInt32LE(1200000000, 102); // min lon 120 e7
  header.writeInt32LE(240000000, 106); // min lat 24 e7
  header.writeInt32LE(1500000000, 110); // max lon 150 e7
  header.writeInt32LE(460000000, 114); // max lat 46 e7
  header[118] = 6;
  header.writeInt32LE(1360000000, 119);
  header.writeInt32LE(344000000, 123);
  return Buffer.concat([header, dir, data]);
}

/** Answers a range request on the archive the way a static file server does. */
export function rangeResponse(
  archive: Buffer,
  rangeHeader: string | undefined,
): {
  status: number;
  headers: Record<string, string>;
  body: Buffer;
} {
  const m = /bytes=(\d+)-(\d+)?/.exec(rangeHeader ?? "");
  if (!m)
    return {
      status: 200,
      headers: { "content-type": "application/octet-stream", "access-control-allow-origin": "*" },
      body: archive,
    };
  const start = Number(m[1]);
  const end = Math.min(m[2] ? Number(m[2]) : archive.length - 1, archive.length - 1);
  return {
    status: 206,
    headers: {
      "content-type": "application/octet-stream",
      "content-range": `bytes ${start}-${end}/${archive.length}`,
      "accept-ranges": "bytes",
      "access-control-allow-origin": "*",
      "access-control-expose-headers": "content-range, etag",
    },
    body: archive.subarray(start, end + 1),
  };
}
