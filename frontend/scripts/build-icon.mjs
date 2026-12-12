// Original geometric book icon, distributed under the project MIT license.
import sharp from 'sharp';
import { readFile, writeFile } from 'node:fs/promises';
const base = new URL('../icons/', import.meta.url);
const png = await sharp(await readFile(new URL('app-icon.svg', base))).png().toBuffer();
await writeFile(new URL('app-icon.png', base), png);
const header = Buffer.alloc(22);
header.writeUInt16LE(1, 2); // ICO image
header.writeUInt16LE(1, 4); // one 256x256 PNG
header.writeUInt16LE(1, 10);
header.writeUInt16LE(32, 12);
header.writeUInt32LE(png.length, 14);
header.writeUInt32LE(22, 18);
await writeFile(new URL('app-icon.ico', base), Buffer.concat([header, png]));
