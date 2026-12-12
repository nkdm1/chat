/**
 * Security log of sign-in attempts: one JSON line per attempt on stdout, where
 * the platform's log collector picks it up. It records who tried, from where
 * and with what result, so password guessing and account takeover leave a
 * trace. It never contains the password or the second-factor code.
 */

export type SignInAttempt = {
  step: "password" | "second_factor";
  result: "ok" | "failed";
  reason?: string;
  email?: string;
  userId?: string;
  ip?: string;
  userAgent?: string;
};

export function logSignInAttempt(attempt: SignInAttempt) {
  console.info(
    JSON.stringify({
      event: "auth.sign_in",
      time: new Date().toISOString(),
      ...attempt,
    }),
  );
}

/** Client address as the reverse proxy reports it (Cloudflare first). */
export function clientIp(headers: Headers | undefined) {
  const forwarded = headers?.get("x-forwarded-for")?.split(",")[0]?.trim();
  return headers?.get("cf-connecting-ip") ?? (forwarded || undefined);
}
