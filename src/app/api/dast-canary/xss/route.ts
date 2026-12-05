// INTENTIONALLY VULNERABLE: tests the DAST gate (reflected XSS). Do not merge.
// The query parameter goes into HTML without escaping.
export function GET(request: Request) {
  const q = new URL(request.url).searchParams.get("q") ?? "";
  return new Response(
    `<!doctype html><html><body><h1>Search</h1><p>Results for: ${q}</p></body></html>`,
    { headers: { "Content-Type": "text/html; charset=utf-8" } },
  );
}
