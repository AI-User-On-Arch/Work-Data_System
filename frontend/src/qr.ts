// Minimal client-side QR Code encoder (Model 2, byte mode, ECC level M,
// versions 1-10). No external network or dependencies.

export interface QrResult {
  version: number;
  size: number;
  mask: number;
  modules: boolean[][];
}

const TOTAL_CODEWORDS: Record<number, number> = {
  1: 26,
  2: 44,
  3: 70,
  4: 100,
  5: 134,
  6: 172,
  7: 196,
  8: 242,
  9: 292,
  10: 346,
};

// [count, dataCodewordsPerBlock] groups + ecc codewords per block (level M).
const BLOCKS_M: Record<number, { ecc: number; groups: [number, number][] }> = {
  1: { ecc: 10, groups: [[1, 16]] },
  2: { ecc: 16, groups: [[1, 28]] },
  3: { ecc: 26, groups: [[1, 44]] },
  4: { ecc: 18, groups: [[2, 32]] },
  5: { ecc: 24, groups: [[2, 43]] },
  6: { ecc: 16, groups: [[4, 27]] },
  7: { ecc: 18, groups: [[4, 31]] },
  8: { ecc: 22, groups: [[2, 38], [2, 39]] },
  9: { ecc: 22, groups: [[3, 36], [2, 37]] },
  10: { ecc: 26, groups: [[4, 43], [1, 44]] },
};

const ALIGN_CENTERS: Record<number, number[]> = {
  1: [],
  2: [6, 18],
  3: [6, 22],
  4: [6, 26],
  5: [6, 30],
  6: [6, 34],
  7: [6, 22, 38],
  8: [6, 24, 42],
  9: [6, 26, 46],
  10: [6, 28, 50],
};

const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
{
  let x = 1;
  for (let i = 0; i < 255; i++) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
}

function gfMul(a: number, b: number): number {
  if (a === 0 || b === 0) return 0;
  return GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function generatorPoly(degree: number): number[] {
  let poly = [1];
  for (let i = 0; i < degree; i++) {
    const next = new Array<number>(poly.length + 1).fill(0);
    const factor = GF_EXP[i];
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], factor);
    }
    poly = next;
  }
  return poly;
}

function eccFor(data: number[], eccLen: number): number[] {
  const gen = generatorPoly(eccLen);
  const rem = new Array<number>(eccLen).fill(0);
  for (const byte of data) {
    const factor = byte ^ rem[0];
    rem.shift();
    rem.push(0);
    for (let i = 0; i < eccLen; i++) {
      rem[i] ^= gfMul(gen[i + 1], factor);
    }
  }
  return rem;
}

function dataCapacity(version: number): number {
  const spec = BLOCKS_M[version];
  return spec.groups.reduce((sum, [count, len]) => sum + count * len, 0);
}

function utf8Bytes(text: string): number[] {
  if (typeof TextEncoder !== "undefined") {
    return Array.from(new TextEncoder().encode(text));
  }
  return Array.from(unescape(encodeURIComponent(text)), (ch) => ch.charCodeAt(0));
}

function pickVersion(byteLength: number): number {
  for (let version = 1; version <= 10; version++) {
    const countBits = version <= 9 ? 8 : 16;
    const required = 4 + countBits + byteLength * 8;
    if (required <= dataCapacity(version) * 8) return version;
  }
  throw new Error("Text is too long for a QR code label");
}

function encodeCodewords(bytes: number[], version: number): number[] {
  const capacity = dataCapacity(version);
  const bits: number[] = [];
  const pushBits = (value: number, length: number): void => {
    for (let i = length - 1; i >= 0; i--) bits.push((value >> i) & 1);
  };
  pushBits(0b0100, 4);
  pushBits(bytes.length, version <= 9 ? 8 : 16);
  for (const byte of bytes) pushBits(byte, 8);
  const maxBits = capacity * 8;
  for (let i = 0; i < 4 && bits.length < maxBits; i++) bits.push(0);
  while (bits.length % 8 !== 0) bits.push(0);
  let padToggle = 0;
  while (bits.length < maxBits) {
    pushBits(padToggle % 2 === 0 ? 0xec : 0x11, 8);
    padToggle++;
  }
  const codewords: number[] = [];
  for (let i = 0; i < bits.length; i += 8) {
    let byte = 0;
    for (let j = 0; j < 8; j++) byte = (byte << 1) | bits[i + j];
    codewords.push(byte);
  }

  const spec = BLOCKS_M[version];
  const blocks: { data: number[]; ecc: number[] }[] = [];
  let offset = 0;
  for (const [count, len] of spec.groups) {
    for (let i = 0; i < count; i++) {
      const data = codewords.slice(offset, offset + len);
      offset += len;
      blocks.push({ data, ecc: eccFor(data, spec.ecc) });
    }
  }
  const maxData = Math.max(...blocks.map((block) => block.data.length));
  const out: number[] = [];
  for (let i = 0; i < maxData; i++) {
    for (const block of blocks) {
      if (i < block.data.length) out.push(block.data[i]);
    }
  }
  for (let i = 0; i < spec.ecc; i++) {
    for (const block of blocks) out.push(block.ecc[i]);
  }
  if (out.length !== TOTAL_CODEWORDS[version]) {
    throw new Error("QR codeword length mismatch");
  }
  return out;
}

function bitLength(value: number): number {
  let n = 0;
  while (value >>> n !== 0) n++;
  return n;
}

function bchTypeInfo(data: number): number {
  let d = data << 10;
  while (bitLength(d) - 11 >= 0) d ^= 0x537 << (bitLength(d) - 11);
  return ((data << 10) | d) ^ 0x5412;
}

function bchTypeNumber(version: number): number {
  let d = version << 12;
  while (bitLength(d) - 13 >= 0) d ^= 0x1f25 << (bitLength(d) - 13);
  return (version << 12) | d;
}

function emptyGrid(size: number): boolean[][] {
  return Array.from({ length: size }, () => new Array<boolean>(size).fill(false));
}

function formatCoords(size: number): [number, number][] {
  const coords: [number, number][] = [];
  for (let i = 0; i < 15; i++) {
    if (i < 6) coords.push([i, 8]);
    else if (i < 8) coords.push([i + 1, 8]);
    else coords.push([size - 15 + i, 8]);
  }
  for (let i = 0; i < 15; i++) {
    if (i < 8) coords.push([8, size - i - 1]);
    else if (i < 9) coords.push([8, 7]);
    else coords.push([8, 15 - i - 1]);
  }
  return coords;
}

function drawFormat(modules: boolean[][], mask: number): void {
  const size = modules.length;
  const bits = bchTypeInfo(mask);
  const coords = formatCoords(size);
  for (let i = 0; i < 15; i++) {
    const dark = ((bits >> i) & 1) === 1;
    const a = coords[i];
    const b = coords[15 + i];
    modules[a[0]][a[1]] = dark;
    modules[b[0]][b[1]] = dark;
  }
}

function buildBase(version: number, codewords: number[]): {
  base: boolean[][];
  isFunction: boolean[][];
} {
  const size = version * 4 + 17;
  const base = emptyGrid(size);
  const isFunction = emptyGrid(size);
  const setFn = (r: number, c: number, dark: boolean): void => {
    base[r][c] = dark;
    isFunction[r][c] = true;
  };

  const placeFinder = (r0: number, c0: number): void => {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) {
        const r = r0 + dr;
        const c = c0 + dc;
        if (r < 0 || c < 0 || r >= size || c >= size) continue;
        const inside = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const dark =
          inside &&
          (dr === 0 || dr === 6 || dc === 0 || dc === 6 ||
            (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
        setFn(r, c, dark);
      }
    }
  };
  placeFinder(0, 0);
  placeFinder(0, size - 7);
  placeFinder(size - 7, 0);

  for (let i = 0; i < size; i++) {
    if (!isFunction[6][i]) setFn(6, i, i % 2 === 0);
    if (!isFunction[i][6]) setFn(i, 6, i % 2 === 0);
  }

  const centers = ALIGN_CENTERS[version];
  const first = centers[0];
  const last = centers[centers.length - 1];
  for (const cr of centers) {
    for (const cc of centers) {
      if (
        centers.length > 0 &&
        ((cr === first && cc === first) ||
          (cr === first && cc === last) ||
          (cr === last && cc === first))
      ) {
        continue;
      }
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          const dark = Math.max(Math.abs(dr), Math.abs(dc)) === 2 || (dr === 0 && dc === 0);
          setFn(cr + dr, cc + dc, dark);
        }
      }
    }
  }

  if (version >= 7) {
    const bits = bchTypeNumber(version);
    for (let i = 0; i < 18; i++) {
      const dark = ((bits >> i) & 1) === 1;
      const row = Math.floor(i / 3);
      const col = (i % 3) + size - 11;
      setFn(row, col, dark);
      setFn(col, row, dark);
    }
  }

  for (const [r, c] of formatCoords(size)) {
    isFunction[r][c] = true;
    base[r][c] = false;
  }
  setFn(size - 8, 8, true);

  const dataBits: number[] = [];
  for (const byte of codewords) {
    for (let i = 7; i >= 0; i--) dataBits.push((byte >> i) & 1);
  }
  let di = 0;
  let dir = -1;
  let row = size - 1;
  for (let col = size - 1; col > 0; col -= 2) {
    if (col === 6) col -= 1;
    for (;;) {
      for (let c = 0; c < 2; c++) {
        const x = col - c;
        if (!isFunction[row][x]) {
          base[row][x] = di < dataBits.length && dataBits[di] === 1;
          di++;
        }
      }
      row += dir;
      if (row < 0 || row >= size) {
        row -= dir;
        dir = -dir;
        break;
      }
    }
  }
  return { base, isFunction };
}

function maskHit(mask: number, r: number, c: number): boolean {
  switch (mask) {
    case 0: return (r + c) % 2 === 0;
    case 1: return r % 2 === 0;
    case 2: return c % 3 === 0;
    case 3: return (r + c) % 3 === 0;
    case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
    case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
    case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
    default: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
  }
}

function applyMask(
  base: boolean[][],
  isFunction: boolean[][],
  mask: number,
): boolean[][] {
  const size = base.length;
  const out = base.map((row) => row.slice());
  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      if (!isFunction[r][c] && maskHit(mask, r, c)) out[r][c] = !out[r][c];
    }
  }
  drawFormat(out, mask);
  return out;
}

function penaltyScore(modules: boolean[][]): number {
  const size = modules.length;
  let score = 0;
  const runScore = (get: (i: number) => boolean): number => {
    let total = 0;
    let color = get(0);
    let run = 1;
    for (let i = 1; i < size; i++) {
      const next = get(i);
      if (next === color) {
        run++;
        if (run === 5) total += 3;
        else if (run > 5) total += 1;
      } else {
        color = next;
        run = 1;
      }
    }
    return total;
  };
  for (let r = 0; r < size; r++) score += runScore((c) => modules[r][c]);
  for (let c = 0; c < size; c++) score += runScore((r) => modules[r][c]);

  for (let r = 0; r < size - 1; r++) {
    for (let c = 0; c < size - 1; c++) {
      const v = modules[r][c];
      if (
        v === modules[r][c + 1] &&
        v === modules[r + 1][c] &&
        v === modules[r + 1][c + 1]
      ) {
        score += 3;
      }
    }
  }

  const p1 = [true, false, true, true, true, false, true, false, false, false, false];
  const p2 = [false, false, false, false, true, false, true, true, true, false, true];
  const matchPattern = (get: (i: number) => boolean, start: number, pattern: boolean[]): boolean => {
    for (let i = 0; i < 11; i++) {
      if (get(start + i) !== pattern[i]) return false;
    }
    return true;
  };
  for (let r = 0; r < size; r++) {
    for (let c = 0; c <= size - 11; c++) {
      const get = (i: number): boolean => modules[r][c + i];
      if (matchPattern(get, 0, p1) || matchPattern(get, 0, p2)) score += 40;
    }
  }
  for (let c = 0; c < size; c++) {
    for (let r = 0; r <= size - 11; r++) {
      const get = (i: number): boolean => modules[r + i][c];
      if (matchPattern(get, 0, p1) || matchPattern(get, 0, p2)) score += 40;
    }
  }

  let dark = 0;
  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) if (modules[r][c]) dark++;
  }
  const ratio = (dark * 100) / (size * size);
  score += Math.floor(Math.abs(ratio - 50) / 5) * 10;
  return score;
}

export function encodeQr(text: string, forcedMask?: number): QrResult {
  const bytes = utf8Bytes(text);
  const version = pickVersion(bytes.length);
  const codewords = encodeCodewords(bytes, version);
  const size = version * 4 + 17;
  const { base, isFunction } = buildBase(version, codewords);

  if (forcedMask !== undefined) {
    return { version, size, mask: forcedMask, modules: applyMask(base, isFunction, forcedMask) };
  }

  let bestMask = 0;
  let bestScore = Infinity;
  let bestModules: boolean[][] = [];
  for (let mask = 0; mask < 8; mask++) {
    const candidate = applyMask(base, isFunction, mask);
    const score = penaltyScore(candidate);
    if (score < bestScore) {
      bestScore = score;
      bestMask = mask;
      bestModules = candidate;
    }
  }
  return { version, size, mask: bestMask, modules: bestModules };
}

export function qrSvg(text: string, margin = 4, scale = 8): string {
  const { size, modules } = encodeQr(text);
  const total = size + margin * 2;
  let path = "";
  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      if (modules[r][c]) path += `M${c + margin},${r + margin}h1v1h-1z`;
    }
  }
  const dim = total * scale;
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${total} ${total}" ` +
    `width="${dim}" height="${dim}" role="img" aria-label="QR code" ` +
    `shape-rendering="crispEdges"><rect width="${total}" height="${total}" fill="#ffffff"/>` +
    `<path d="${path}" fill="#000000"/></svg>`
  );
}
