/**
 * Auto-resolves official institution logos using:
 *  1. Live Wikipedia REST summary + MediaWiki search/pageimages API (official university crests/logos)
 *  2. Curated Malaysian & international university domain map -> DuckDuckGo high-res icon fallback
 *  3. LocalStorage caching (v2) + graceful monogram crest fallback
 */

const KNOWN_INSTITUTION_DOMAINS: [RegExp, string][] = [
  [/universiti sains malaysia|\busm\b/i, "usm.my"],
  [/universiti malaya|\buniversity of malaya\b|\bum\b/i, "um.edu.my"],
  [/universiti teknologi malaysia|\butm\b/i, "utm.my"],
  [/universiti putra malaysia|\bupm\b/i, "upm.edu.my"],
  [/universiti kebangsaan malaysia|\bukm\b/i, "ukm.my"],
  [/universiti teknologi mara|\buitm\b/i, "uitm.edu.my"],
  [/international islamic university malaysia|\biium\b|\buiam\b/i, "iium.edu.my"],
  [/universiti utara malaysia|\buum\b/i, "uum.edu.my"],
  [/universiti malaysia sarawak|\bunimas\b/i, "unimas.my"],
  [/universiti malaysia sabah|\bums\b/i, "ums.edu.my"],
  [/universiti pendidikan sultan idris|\bupsi\b/i, "upsi.edu.my"],
  [/universiti malaysia pahang|\bump\b|\bumpsa\b/i, "umpsa.edu.my"],
  [/universiti malaysia perlis|\bunimap\b/i, "unimap.edu.my"],
  [/universiti tun hussein onn|\buthm\b/i, "uthm.edu.my"],
  [/universiti teknikal malaysia melaka|\butem\b/i, "utem.edu.my"],
  [/multimedia university|\bmmu\b/i, "mmu.edu.my"],
  [/universiti tunku abdul rahman|\butar\b/i, "utar.edu.my"],
  [/tunku abdul rahman university of management|\btar umt\b|\btarc\b/i, "tarc.edu.my"],
  [/universiti teknologi petronas|\butp\b/i, "utp.edu.my"],
  [/universiti tenaga nasional|\buniten\b/i, "uniten.edu.my"],
  [/taylor'?s university|\btaylor'?s college\b/i, "taylors.edu.my"],
  [/sunway university|\bsunway college\b/i, "sunway.edu.my"],
  [/monash university malaysia|\bmonash\b/i, "monash.edu.my"],
  [/university of nottingham malaysia|\bnottingham\b/i, "nottingham.edu.my"],
  [/asia pacific university|\bapu\b/i, "apu.edu.my"],
  [/inti international|\binti\b/i, "newinti.edu.my"],
  [/heriot-?watt/i, "hw.ac.uk"],
  [/kolej matrikulasi kedah|\bkmk\b/i, "kmk.matrik.edu.my"],
  [/kolej matrikulasi pulau pinang|\bkmpp\b/i, "kmpp.matrik.edu.my"],
  [/kolej matrikulasi perak|\bkmpk\b/i, "kmpk.matrik.edu.my"],
  [/kolej matrikulasi negeri sembilan|\bkmns\b/i, "kmns.matrik.edu.my"],
  [/national university of singapore|\bnus\b/i, "nus.edu.sg"],
  [/nanyang technological university|\bntu\b/i, "ntu.edu.sg"],
  [/oxford/i, "ox.ac.uk"],
  [/cambridge/i, "cam.ac.uk"],
  [/imperial college/i, "imperial.ac.uk"],
  [/stanford/i, "stanford.edu"],
  [/massachusetts institute of technology|\bmit\b/i, "mit.edu"],
  [/harvard/i, "harvard.edu"],
  [/university of melbourne/i, "unimelb.edu.au"],
  [/australian national university|\banu\b/i, "anu.edu.au"],
];

const CACHE_KEY = "sp_inst_logo_cache_v2";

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

export function getKnownInstitutionDomain(name: string): string | null {
  const trimmed = name.trim();
  if (!trimmed) return null;
  for (const [re, domain] of KNOWN_INSTITUTION_DOMAINS) {
    if (re.test(trimmed)) return domain;
  }
  return null;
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

function toTitleCaseQuery(name: string): string {
  return name
    .trim()
    .split(/\s+/)
    .map((w) =>
      w.length >= 3 && w === w.toUpperCase() ? w[0] + w.slice(1).toLowerCase() : w
    )
    .join(" ");
}

async function fetchWikipediaSummaryImage(title: string): Promise<string | null> {
  try {
    const slug = encodeURIComponent(title.replace(/\s+/g, "_"));
    const res = await fetch(`https://en.wikipedia.org/api/rest_v1/page/summary/${slug}`, {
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

async function searchWikipediaLogoImage(query: string): Promise<string | null> {
  try {
    const url =
      `https://en.wikipedia.org/w/api.php?action=query&generator=search` +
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

export async function resolveInstitutionLogoUrls(name: string): Promise<string[]> {
  const trimmed = name.trim();
  if (!trimmed || trimmed.length < 3) return [];

  const cacheKey = trimmed.toLowerCase();
  const cached = readCache()[cacheKey];
  if (cached) return cached;

  const candidates: string[] = [];
  const normalizedTitle = toTitleCaseQuery(trimmed);

  // 1. Live Wikipedia summary & search lookup (returns official crest/logo)
  const directWiki = await fetchWikipediaSummaryImage(normalizedTitle);
  if (directWiki) {
    candidates.push(directWiki);
  } else {
    const searchedWiki = await searchWikipediaLogoImage(normalizedTitle);
    if (searchedWiki) {
      candidates.push(searchedWiki);
    }
  }

  // 2. DuckDuckGo favicon fallback only for known domains (no generic blue globe)
  const domain = getKnownInstitutionDomain(trimmed);
  if (domain) {
    candidates.push(`https://icons.duckduckgo.com/ip3/${domain}.ico`);
  }

  const unique = Array.from(new Set(candidates));
  writeCache(cacheKey, unique);
  return unique;
}
