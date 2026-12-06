/**
 * Whether a URL points outside the local network, for the transcription privacy notice (D14,
 * spec §5). A client-side guess on the typed value; the server's answer (Test `details`, system
 * status) wins when it says so. Local: loopback, RFC 1918, CGNAT, link-local, ULA, `localhost`,
 * single-label names and the usual LAN suffixes.
 */
export function isPublicHost(url: string): boolean {
  let host: string;
  try {
    host = new URL(url.includes('://') ? url : `http://${url}`).hostname.toLowerCase();
  } catch {
    return false;
  }
  if (!host) return false;
  if (host.startsWith('[')) {
    const ip = host.slice(1, -1);
    // IPv4-mapped (::ffff:a.b.c.d): the URL parser writes the IPv4 part as two hex groups.
    const mapped = /^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(ip);
    if (mapped) {
      const [hi, lo] = [parseInt(mapped[1], 16), parseInt(mapped[2], 16)];
      return !isLocalV4([hi >> 8, hi & 255, lo >> 8, lo & 255]);
    }
    return !(ip === '::1' || ip === '::' || /^f[cd]/.test(ip) || /^fe[89ab]/.test(ip));
  }
  const octets = host.split('.').map(Number);
  if (octets.length === 4 && octets.every((n) => Number.isInteger(n) && n >= 0 && n <= 255)) return !isLocalV4(octets);
  if (!host.includes('.')) return false;
  return !/\.(localhost|local|lan|home|internal|intranet|localdomain|home\.arpa)$/.test(host);
}

/** Loopback, RFC 1918, CGNAT, link-local and "this network" IPv4 addresses. */
function isLocalV4([a, b]: number[]): boolean {
  return a === 10 || a === 127 || a === 0 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 169 && b === 254) || (a === 100 && b >= 64 && b <= 127);
}

/** Host name of a URL for messages ("api.openai.com"), or the input when it does not parse. */
export function hostOf(url: string): string {
  try {
    return new URL(url.includes('://') ? url : `http://${url}`).host;
  } catch {
    return url;
  }
}
