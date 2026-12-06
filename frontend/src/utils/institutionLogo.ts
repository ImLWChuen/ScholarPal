/**
 * Auto-resolves official institution logos using:
 *  1. English & Malay Wikipedia REST summary / search APIs (official university & college crests)
 *  2. Wikimedia Commons file search for school / college logos & crests
 *  3. LocalStorage caching (v3) + clean monogram crest fallback
 */

const CACHE_KEY = "sp_inst_logo_cache_v3";

function readCache(): Record<string, string[]> {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.localStorage.getItem(CACHE_KEY);
    return raw ? (JSON.parse(raw) as Record<string, string[]>) : {};
  } catch {
    return {};
  }
}

function writeCache(key: string, urls: string[]): void {
  if (typeof window === "undefined") return;
  try {
    const cache = readCache();
    cache[key] = urls;
    window.localStorage.setItem(CACHE_KEY, JSON.stringify(cache));
  } catch {
    // Ignore storage quota errors
  }
}

export function getInstitutionInitials(name: string): string {
  const words = name
    .trim()
    .split(/\s+/)
    .filter((w) => w.length > 0 && !/^(of|in|and|the|for)$/i.test(w));
  if (words.length === 0) return "ED";
  if (words.length === 1) return words[0].slice(0, 3).toUpperCase();
  return words
    .slice(0, 3)
    .map((w) => w[0])
    .join("")
    .toUpperCase();
}

const KEEP_UPPER = new Set(["SMK", "SMA", "SJK", "SMJK", "MRSM", "USM", "UM", "UTM", "UPM", "UKM", "UITM", "IIUM", "MMU", "UTAR", "UTP"]);

function cleanQueryName(name: string): string {
  const words = name.trim().split(/\s+/);
  // Drop duplicate trailing word (e.g. "Kolej Matrikulasi Kedah Kedah")
  if (words.length >= 2 && words[words.length - 1].toLowerCase() === words[words.length - 2].toLowerCase()) {
    words.pop();
  }
  return words
    .map((w) => {
      const upper = w.toUpperCase();
      if (KEEP_UPPER.has(upper)) return upper;
      if (w.length >= 3 && w === upper) return w[0] + w.slice(1).toLowerCase();
      return w;
    })
    .join(" ");
}

async function fetchWikipediaSummaryImage(lang: "en" | "ms", title: string): Promise<string | null> {
  try {
    const slug = encodeURIComponent(title.replace(/\s+/g, "_"));
    const res = await fetch(`https://${lang}.wikipedia.org/api/rest_v1/page/summary/${slug}`, {
      headers: { Accept: "application/json" },
    });
    if (!res.ok) return null;
    const data = (await res.json()) as {
      thumbnail?: { source?: string };
      originalimage?: { source?: string };
    };
    return data.thumbnail?.source || data.originalimage?.source || null;
  } catch {
    return null;
  }
}

async function searchWikipediaImage(lang: "en" | "ms", query: string): Promise<string | null> {
  try {
    const url =
      `https://${lang}.wikipedia.org/w/api.php?action=query&generator=search` +
      `&gsrsearch=${encodeURIComponent(query)}&gsrlimit=1&prop=pageimages` +
      `&pithumbsize=200&format=json&origin=*`;
    const res = await fetch(url);
    if (!res.ok) return null;
    const data = (await res.json()) as {
      query?: { pages?: Record<string, { thumbnail?: { source?: string } }> };
    };
    const pages = data.query?.pages ? Object.values(data.query.pages) : [];
    return pages[0]?.thumbnail?.source || null;
  } catch {
    return null;
  }
}

async function searchCommonsLogo(query: string): Promise<string | null> {
  try {
    const searchTerm = `${query} logo OR crest OR lencana`;
    const url =
      `https://commons.wikimedia.org/w/api.php?action=query&generator=search` +
      `&gsrnamespace=6&gsrsearch=${encodeURIComponent(searchTerm)}&gsrlimit=1` +
      `&prop=imageinfo&iiprop=url&iiurlwidth=180&format=json&origin=*`;
    const res = await fetch(url);
    if (!res.ok) return null;
    const data = (await res.json()) as {
      query?: { pages?: Record<string, { imageinfo?: { thumburl?: string; url?: string }[] }> };
    };
    const pages = data.query?.pages ? Object.values(data.query.pages) : [];
    const info = pages[0]?.imageinfo?.[0];
    return info?.thumburl || info?.url || null;
  } catch {
    return null;
  }
}

export async function resolveInstitutionLogoUrls(name: string): Promise<string[]> {
  const trimmed = name.trim();
  if (!trimmed || trimmed.length < 3) return [];

  const normalized = cleanQueryName(trimmed);
  const cacheKey = normalized.toLowerCase();
  const cached = readCache()[cacheKey];
  if (cached) return cached;

  const candidates: string[] = [];

  // 1. Check Wikimedia Commons for explicit logo/crest/lencana files first
  const commonsLogo = await searchCommonsLogo(normalized);
  if (commonsLogo) candidates.push(commonsLogo);

  // 2. Check English & Malay Wikipedia summaries & search
  const [enDirect, msDirect] = await Promise.all([
    fetchWikipediaSummaryImage("en", normalized),
    fetchWikipediaSummaryImage("ms", normalized),
  ]);
  if (enDirect) candidates.push(enDirect);
  if (msDirect) candidates.push(msDirect);

  if (candidates.length === 0) {
    const [enSearch, msSearch] = await Promise.all([
      searchWikipediaImage("en", normalized),
      searchWikipediaImage("ms", normalized),
    ]);
    if (enSearch) candidates.push(enSearch);
    if (msSearch) candidates.push(msSearch);
  }

  const unique = Array.from(new Set(candidates));
  writeCache(cacheKey, unique);
  return unique;
}
