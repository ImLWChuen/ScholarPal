/**
 * Auto-resolves official institution logos using:
 *  1. Curated Malaysian & international university domain map
 *  2. Live Wikipedia REST API summary lookup (with localStorage caching)
 *  3. Clearbit Logo API -> Google S2 High-Res Favicon fallback chain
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
  [/kolej matrikulasi/i, "moe.gov.my"],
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

const CACHE_KEY = "sp_inst_logo_cache_v1";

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

export async function resolveInstitutionLogoUrls(name: string): Promise<string[]> {
  const trimmed = name.trim();
  if (!trimmed || trimmed.length < 3) return [];

  const cacheKey = trimmed.toLowerCase();
  const cached = readCache()[cacheKey];
  if (cached) return cached;

  const candidates: string[] = [];
  const domain = getKnownInstitutionDomain(trimmed);
  if (domain) {
    candidates.push(
      `https://logo.clearbit.com/${domain}?size=128`,
      `https://www.google.com/s2/favicons?domain=${encodeURIComponent(domain)}&sz=128`
    );
  }

  // Live Wikipedia REST API lookup for official institution crest/logo
  try {
    const slug = encodeURIComponent(trimmed.replace(/\s+/g, "_"));
    const res = await fetch(`https://en.wikipedia.org/api/rest_v1/page/summary/${slug}`, {
      headers: { Accept: "application/json" },
    });
    if (res.ok) {
      const data = (await res.json()) as {
        thumbnail?: { source?: string };
        originalimage?: { source?: string };
      };
      const wikiImg = data.thumbnail?.source || data.originalimage?.source;
      if (wikiImg) {
        candidates.push(wikiImg);
      }
    }
  } catch {
    // Offline or blocked — silently rely on domain/initials fallback
  }

  const unique = Array.from(new Set(candidates));
  writeCache(cacheKey, unique);
  return unique;
}
