/**
 * Cryptographic Cloudflare Access JWT verification using Web Crypto (RS256 + JWKS).
 * Verifies issuer, audience, expiration, and RSA-SHA256 signature against Cloudflare's
 * `/cdn-cgi/access/certs` JWKS endpoint with short in-memory caching and key-rotation retry.
 */

export interface VerifiedAccessIdentity {
  email: string;
  sub: string;
}

interface JwkKey extends JsonWebKey {
  kid?: string;
  alg?: string;
}

interface JwksResponse {
  keys?: JwkKey[];
}

interface JwtHeader {
  alg?: string;
  kid?: string;
}

interface JwtPayload {
  aud?: string | string[];
  iss?: string;
  exp?: number;
  nbf?: number;
  email?: string;
  sub?: string;
}

const JWKS_TTL_MS = 5 * 60 * 1000;
let cachedJwks: { domain: string; fetchedAt: number; keys: JwkKey[] } | null = null;

function base64UrlToUint8Array(input: string): Uint8Array {
  const padded = input.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (input.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function decodeJsonSegment<T>(segment: string): T | null {
  try {
    const bytes = base64UrlToUint8Array(segment);
    return JSON.parse(new TextDecoder().decode(bytes)) as T;
  } catch {
    return null;
  }
}

export function extractAccessJwt(request: Request): string | null {
  const headerToken = request.headers.get("Cf-Access-Jwt-Assertion")?.trim();
  if (headerToken) return headerToken;

  const cookieHeader = request.headers.get("Cookie");
  if (!cookieHeader) return null;
  for (const part of cookieHeader.split(";")) {
    const eq = part.indexOf("=");
    if (eq === -1) continue;
    const name = part.slice(0, eq).trim();
    if (name === "CF_Authorization") {
      const value = part.slice(eq + 1).trim();
      return value || null;
    }
  }
  return null;
}

async function loadJwks(teamDomain: string, forceRefresh = false): Promise<JwkKey[]> {
  const normalized = teamDomain.replace(/\/+$/, "");
  const now = Date.now();
  if (
    !forceRefresh &&
    cachedJwks &&
    cachedJwks.domain === normalized &&
    now - cachedJwks.fetchedAt < JWKS_TTL_MS
  ) {
    return cachedJwks.keys;
  }

  const res = await fetch(`${normalized}/cdn-cgi/access/certs`, {
    headers: { Accept: "application/json" },
  });
  if (!res.ok) {
    throw new Error(`Failed to fetch Cloudflare Access JWKS: HTTP ${res.status}`);
  }
  const data = (await res.json()) as JwksResponse;
  const keys = Array.isArray(data.keys) ? data.keys : [];
  cachedJwks = { domain: normalized, fetchedAt: now, keys };
  return keys;
}

function matchesAudience(aud: string | string[] | undefined, expectedAud: string): boolean {
  if (typeof aud === "string") return aud === expectedAud;
  if (Array.isArray(aud)) return aud.includes(expectedAud);
  return false;
}

export async function verifyCloudflareAccessRequest(
  request: Request,
  teamDomain: string,
  expectedAud: string,
): Promise<VerifiedAccessIdentity | null> {
  const token = extractAccessJwt(request);
  if (!token) return null;

  const parts = token.split(".");
  if (parts.length !== 3) return null;
  const [headerB64, payloadB64, sigB64] = parts;

  const header = decodeJsonSegment<JwtHeader>(headerB64);
  const payload = decodeJsonSegment<JwtPayload>(payloadB64);
  if (!header || !payload) return null;
  if (header.alg !== "RS256" || !header.kid) return null;

  const normalizedDomain = teamDomain.replace(/\/+$/, "");
  if (payload.iss !== normalizedDomain) return null;
  if (!matchesAudience(payload.aud, expectedAud)) return null;

  const nowSec = Math.floor(Date.now() / 1000);
  if (typeof payload.exp !== "number" || payload.exp <= nowSec) return null;
  if (typeof payload.nbf === "number" && payload.nbf > nowSec + 60) return null;

  let keys = await loadJwks(normalizedDomain, false);
  let jwk = keys.find((k) => k.kid === header.kid);
  if (!jwk) {
    keys = await loadJwks(normalizedDomain, true);
    jwk = keys.find((k) => k.kid === header.kid);
  }
  if (!jwk) return null;

  try {
    const cryptoKey = await crypto.subtle.importKey(
      "jwk",
      jwk,
      { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" },
      false,
      ["verify"],
    );
    const signingInput = new TextEncoder().encode(`${headerB64}.${payloadB64}`);
    const signature = base64UrlToUint8Array(sigB64);
    const valid = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", cryptoKey, signature, signingInput);
    if (!valid) return null;
  } catch {
    return null;
  }

  return {
    email: typeof payload.email === "string" ? payload.email : "authorized-user",
    sub: typeof payload.sub === "string" ? payload.sub : "",
  };
}
