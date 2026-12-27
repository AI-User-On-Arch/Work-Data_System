export const MAX_TAGS = 10;
export const MAX_TAG_LENGTH = 24;

export function normalizeTag(raw: string): string {
  return raw.trim().toLowerCase();
}

export function parseTagInput(input: string): string[] {
  const out: string[] = [];
  for (const part of input.split(",")) {
    const name = normalizeTag(part);
    if (name && !out.includes(name)) out.push(name);
  }
  return out;
}

export function validateTags(tags: string[]): string {
  if (tags.length > MAX_TAGS) return `Up to ${MAX_TAGS} tags per item.`;
  for (const tag of tags) {
    if (tag.length < 1 || tag.length > MAX_TAG_LENGTH) {
      return `Tag names must be 1–${MAX_TAG_LENGTH} characters.`;
    }
  }
  return "";
}

export function mergeTags(existing: string[], additions: string[]): string[] {
  const out = existing.slice();
  for (const tag of additions) {
    if (!out.includes(tag)) out.push(tag);
  }
  return out;
}

export function tagNames(tags: { name: string }[] | undefined): string[] {
  return (tags ?? []).map((tag) => tag.name);
}
