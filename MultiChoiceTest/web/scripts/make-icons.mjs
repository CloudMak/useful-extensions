// Generates the PWA / Apple touch icons as PNG without external dependencies.
// Run: npm run icons   (output goes to public/)
import { deflateSync } from 'node:zlib';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const out = join(dirname(fileURLToPath(import.meta.url)), '..', 'public');
mkdirSync(join(out, 'icons'), { recursive: true });

const BG = [59, 91, 219];
const FG = [255, 255, 255];

const crcTable = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const crc32 = (buf) => {
  let c = 0xffffffff;
  for (const b of buf) c = crcTable[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
};
const chunk = (type, data) => {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type, 'ascii'), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(td));
  return Buffer.concat([len, td, crc]);
};

function png(size, pixel) {
  const raw = Buffer.alloc((size * 3 + 1) * size);
  for (let y = 0; y < size; y++) {
    raw[y * (size * 3 + 1)] = 0;
    for (let x = 0; x < size; x++) {
      const [r, g, b] = pixel(x, y);
      const o = y * (size * 3 + 1) + 1 + x * 3;
      raw[o] = r;
      raw[o + 1] = g;
      raw[o + 2] = b;
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0);
  ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 2; // RGB
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

const segDist = (px, py, ax, ay, bx, by) => {
  const dx = bx - ax, dy = by - ay;
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
};

// Shape in unit coordinates (0..1): a ring with a check mark inside.
function inside(u, v, scale) {
  const cu = 0.5, cv = 0.5;
  const s = (x) => 0.5 + (x - 0.5) * scale;
  const r = Math.hypot(u - cu, v - cv);
  const ring = Math.abs(r - 0.33 * scale) < 0.035 * scale;
  const check =
    segDist(u, v, s(0.36), s(0.52), s(0.46), s(0.62)) < 0.045 * scale ||
    segDist(u, v, s(0.46), s(0.62), s(0.66), s(0.39)) < 0.045 * scale;
  return ring || check;
}

function render(size, scale) {
  const ss = 4;
  return png(size, (x, y) => {
    let hits = 0;
    for (let i = 0; i < ss; i++)
      for (let j = 0; j < ss; j++)
        if (inside((x + (i + 0.5) / ss) / size, (y + (j + 0.5) / ss) / size, scale)) hits++;
    const a = hits / (ss * ss);
    return BG.map((c, k) => Math.round(c * (1 - a) + FG[k] * a));
  });
}

writeFileSync(join(out, 'icons', 'icon-192.png'), render(192, 1));
writeFileSync(join(out, 'icons', 'icon-512.png'), render(512, 1));
writeFileSync(join(out, 'icons', 'icon-maskable-512.png'), render(512, 0.78));
writeFileSync(join(out, 'apple-touch-icon.png'), render(180, 0.9));
writeFileSync(
  join(out, 'favicon.svg'),
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="rgb(${BG})"/>` +
    `<circle cx="32" cy="32" r="21" fill="none" stroke="#fff" stroke-width="4.5"/>` +
    `<path d="M23 33.5l6.5 6.5 13-14.5" fill="none" stroke="#fff" stroke-width="5.8" stroke-linecap="round" stroke-linejoin="round"/></svg>\n`,
);
console.log('Icons written to', out);
