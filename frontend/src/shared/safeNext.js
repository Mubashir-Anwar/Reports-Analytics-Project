// The address to come back to after signing in. Kept apart from session.js (which needs React) so it can be tested
// with plain node: tests/test_security_round11.py.

/** A local path to come back to after signing in ("/designer?open=X"); anything else is ignored. Browsers drop tabs
 * and line breaks from an address and read "\" as "/", so "/\t/evil.example" would leave the site: the value is
 * refused if it has any of them, and must still be on this site once the browser has read it. */
export function safeNext(value, origin = typeof window !== 'undefined' ? window.location.origin : 'http://localhost') {
  if (typeof value !== 'string' || !value.startsWith('/') || /[\s\\\u0000-\u001f\u007f]/.test(value) || value.startsWith('//')) return '';
  try {
    const url = new URL(value, origin);
    return url.origin === origin ? url.pathname + url.search + url.hash : '';
  } catch {
    return '';
  }
}
