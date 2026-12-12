import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { auth } from "@/lib/auth";
import { createVerifiedUser, PASSWORD, post, resetDb } from "./helpers";

vi.mock("@/lib/email", () => ({
  sendMail: vi.fn(),
  sendMailInBackground: vi.fn(),
}));

beforeEach(resetDb);
afterEach(() => {
  vi.restoreAllMocks();
});

function parseEntry(line: string): Record<string, unknown> {
  const value: unknown = JSON.parse(line);
  return typeof value === "object" && value !== null ? { ...value } : {};
}

/** Captures console.info; returns the sign-in log lines written so far. */
function captureLog() {
  const info = vi.spyOn(console, "info").mockImplementation(() => {});
  const lines = () =>
    info.mock.calls
      .map(([line]) => (typeof line === "string" ? line : ""))
      .filter((line) => line.includes('"auth.sign_in"'));
  return { lines, entries: () => lines().map((line) => parseEntry(line)) };
}

async function signInFrom(ip: string, password: string) {
  return await auth.handler(
    new Request("http://localhost:3000/api/auth/sign-in/email", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        origin: "http://localhost:3000",
        "x-forwarded-for": `${ip}, 10.0.0.1`,
        "user-agent": "auth-log-test",
      },
      body: JSON.stringify({ email: "ann@example.com", password }),
    }),
  );
}

describe("sign-in security log", () => {
  it("logs a failed attempt with the reason, email and client IP", async () => {
    await createVerifiedUser();
    const log = captureLog();

    const res = await signInFrom("203.0.113.7", "wrong-wrong-wrong");
    expect(res.status).toBe(401);

    expect(log.entries()).toContainEqual(
      expect.objectContaining({
        event: "auth.sign_in",
        step: "password",
        result: "failed",
        reason: "INVALID_EMAIL_OR_PASSWORD",
        email: "ann@example.com",
        ip: "203.0.113.7",
        userAgent: "auth-log-test",
      }),
    );
  });

  it("logs an attempt for an unknown account", async () => {
    const log = captureLog();

    await post("/sign-in/email", {
      email: "Nobody@Example.com",
      password: PASSWORD,
    });

    expect(log.entries()).toContainEqual(
      expect.objectContaining({
        result: "failed",
        email: "nobody@example.com",
      }),
    );
  });

  it("logs a successful sign-in with the user id", async () => {
    await createVerifiedUser();
    const log = captureLog();

    const res = await signInFrom("203.0.113.8", PASSWORD);
    expect(res.status).toBe(200);

    expect(log.entries()).toContainEqual(
      expect.objectContaining({
        step: "password",
        result: "ok",
        userId: expect.any(String),
      }),
    );
  });

  it("never writes the password to the log", async () => {
    await createVerifiedUser();
    const log = captureLog();

    await signInFrom("203.0.113.9", "wrong-wrong-wrong");
    await signInFrom("203.0.113.9", PASSWORD);

    expect(log.lines()).toHaveLength(2);
    for (const line of log.lines()) {
      expect(line).not.toContain(PASSWORD);
      expect(line).not.toContain("wrong-wrong-wrong");
    }
  });
});
