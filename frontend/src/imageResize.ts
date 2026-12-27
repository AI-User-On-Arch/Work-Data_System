/**
 * Client-side photo preparation: downscale oversized JPEG/PNG/WebP images
 * before upload or offline queueing. GIFs and undecodable images are returned
 * unchanged so server validation stays the source of truth.
 */

export const PHOTO_RESIZE_MAX_DIMENSION = 1920;
export const PHOTO_RESIZE_QUALITY = 0.85;
const DEFAULT_MAX_BYTES = 10 * 1024 * 1024;
const RESIZABLE_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);

export interface PreparedPhoto {
  /** Resized blob, or the original file when no resizing applied. */
  file: Blob;
  filename: string;
  mime: string;
  size: number;
  width?: number;
  height?: number;
  resized: boolean;
  originalSize: number;
}

export interface PreparePhotoOptions {
  maxDimension?: number;
  quality?: number;
  maxBytes?: number;
}

interface DecodedImage {
  source: CanvasImageSource;
  width: number;
  height: number;
  release: () => void;
}

function normalizedMime(type: string): string {
  return (type || "").split(";")[0].trim().toLowerCase();
}

function replaceExtension(name: string, mime: string): string {
  const base = name.replace(/\.[A-Za-z0-9]{1,8}$/, "") || "photo";
  const ext =
    mime === "image/png"
      ? ".png"
      : mime === "image/webp"
        ? ".webp"
        : mime === "image/gif"
          ? ".gif"
          : ".jpg";
  return base + ext;
}

async function decodeImage(file: Blob): Promise<DecodedImage | null> {
  if (typeof createImageBitmap === "function") {
    try {
      const bitmap = await createImageBitmap(file);
      if (bitmap.width > 0 && bitmap.height > 0) {
        return {
          source: bitmap,
          width: bitmap.width,
          height: bitmap.height,
          release: () => bitmap.close(),
        };
      }
      bitmap.close();
    } catch {
      // Fall through to <img> decoding.
    }
  }
  if (
    typeof document === "undefined" ||
    typeof Image === "undefined" ||
    typeof URL === "undefined"
  ) {
    return null;
  }
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.decoding = "async";
    const loaded = await new Promise<boolean>((resolve) => {
      img.onload = () => resolve(true);
      img.onerror = () => resolve(false);
      img.src = url;
    });
    if (!loaded || img.naturalWidth <= 0 || img.naturalHeight <= 0) {
      URL.revokeObjectURL(url);
      return null;
    }
    return {
      source: img,
      width: img.naturalWidth,
      height: img.naturalHeight,
      release: () => URL.revokeObjectURL(url),
    };
  } catch {
    URL.revokeObjectURL(url);
    return null;
  }
}

function encodeCanvas(
  canvas: HTMLCanvasElement,
  type: string,
  quality: number | undefined,
): Promise<Blob | null> {
  return new Promise((resolve) => {
    try {
      canvas.toBlob((blob) => resolve(blob), type, quality);
    } catch {
      resolve(null);
    }
  });
}

/**
 * Downscale an image when its longest side exceeds maxDimension (default 1920)
 * or its size exceeds maxBytes. Never throws: returns the original file when
 * decoding/encoding fails or the image type is not resizable (e.g. GIF).
 */
export async function preparePhotoForUpload(
  file: File,
  options: PreparePhotoOptions = {},
): Promise<PreparedPhoto> {
  const maxDimension = options.maxDimension ?? PHOTO_RESIZE_MAX_DIMENSION;
  const quality = options.quality ?? PHOTO_RESIZE_QUALITY;
  const maxBytes = options.maxBytes ?? DEFAULT_MAX_BYTES;
  const originalName = file.name || "photo";
  const originalMime = normalizedMime(file.type);
  const originalSize = file.size;
  const fallback: PreparedPhoto = {
    file,
    filename: originalName,
    mime: originalMime,
    size: originalSize,
    resized: false,
    originalSize,
  };
  if (!RESIZABLE_TYPES.has(originalMime) || originalSize <= 0 || maxDimension <= 0) {
    return fallback;
  }
  if (typeof document === "undefined") return fallback;

  let decoded: DecodedImage | null = null;
  try {
    decoded = await decodeImage(file);
    if (!decoded) return fallback;
    const { width, height } = decoded;
    const longest = Math.max(width, height);
    if (longest <= 0) return fallback;
    const scale = Math.min(1, maxDimension / longest);
    if (scale >= 1 && originalSize <= maxBytes) {
      // Small enough already — keep the original bytes untouched.
      return {
        ...fallback,
        width,
        height,
        originalSize,
      };
    }
    const targetWidth = Math.max(1, Math.round(width * scale));
    const targetHeight = Math.max(1, Math.round(height * scale));
    const canvas = document.createElement("canvas");
    canvas.width = targetWidth;
    canvas.height = targetHeight;
    const ctx = canvas.getContext("2d");
    if (!ctx) return fallback;
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(decoded.source, 0, 0, targetWidth, targetHeight);

    const candidates: { type: string; quality: number | undefined }[] = [];
    if (originalMime === "image/png") {
      candidates.push({ type: "image/png", quality: undefined });
      candidates.push({ type: "image/jpeg", quality });
    } else if (originalMime === "image/webp") {
      candidates.push({ type: "image/webp", quality });
      candidates.push({ type: "image/jpeg", quality });
    } else {
      candidates.push({ type: "image/jpeg", quality });
    }

    let best: Blob | null = null;
    let flattened = false;
    for (const candidate of candidates) {
      if (
        candidate.type === "image/jpeg" &&
        originalMime !== "image/jpeg" &&
        !flattened
      ) {
        // JPEG has no alpha channel: put transparent pixels on white.
        ctx.save();
        ctx.globalCompositeOperation = "destination-over";
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, targetWidth, targetHeight);
        ctx.restore();
        flattened = true;
      }
      const encoded = await encodeCanvas(canvas, candidate.type, candidate.quality);
      if (!encoded || encoded.size <= 0) continue;
      if (normalizedMime(encoded.type) !== candidate.type) continue;
      if (!best || encoded.size < best.size) best = encoded;
      if (encoded.size <= maxBytes) {
        best = encoded;
        break;
      }
    }
    if (!best) return fallback;

    const outputMime = normalizedMime(best.type) || originalMime;
    const filename =
      outputMime === originalMime
        ? originalName
        : replaceExtension(originalName, outputMime);
    if (best.size > maxBytes && best.size >= originalSize) {
      // Resizing did not help; keep the original so validation reports it.
      return fallback;
    }
    return {
      file: best,
      filename,
      mime: outputMime,
      size: best.size,
      width: targetWidth,
      height: targetHeight,
      resized: true,
      originalSize,
    };
  } catch {
    return fallback;
  } finally {
    decoded?.release();
  }
}
