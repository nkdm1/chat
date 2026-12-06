import { describe, expect, it } from "vitest";
import { authErrorMessage } from "@/lib/auth-errors";
import {
  plainTextSchema,
  resetPasswordSchema,
  signInSchema,
  signUpApiSchema,
  signUpSchema,
} from "@/lib/validation";

const valid = {
  username: "ann_1",
  email: "ann@example.com",
  password: "correct-horse-battery",
};

describe("signUpApiSchema", () => {
  it("accepts valid input and normalizes it", () => {
    const parsed = signUpApiSchema.parse({
      ...valid,
      username: " Ann_1 ",
      email: "ANN@Example.com",
    });
    expect(parsed.username).toBe("ann_1");
    expect(parsed.email).toBe("ann@example.com");
  });

  it.each([
    ["short username", { username: "ab" }],
    ["long username", { username: "a".repeat(25) }],
    ["username with symbols", { username: "ann!" }],
    ["bad email", { email: "not-an-email" }],
    ["short password", { password: "short" }],
    ["long password", { password: "x".repeat(129) }],
  ])("rejects %s", (_, override) => {
    expect(signUpApiSchema.safeParse({ ...valid, ...override }).success).toBe(
      false,
    );
  });
});

describe("signUpSchema (form)", () => {
  it("requires the repeated password to match", () => {
    expect(
      signUpSchema.safeParse({ ...valid, confirm: "different" }).success,
    ).toBe(false);
    expect(
      signUpSchema.safeParse({ ...valid, confirm: valid.password }).success,
    ).toBe(true);
  });
});

describe("signInSchema", () => {
  it("requires a password", () => {
    expect(
      signInSchema.safeParse({ email: valid.email, password: "" }).success,
    ).toBe(false);
  });
});

describe("resetPasswordSchema", () => {
  it("requires matching passwords", () => {
    const bad = resetPasswordSchema.safeParse({
      password: valid.password,
      confirm: "other",
    });
    expect(bad.success).toBe(false);
    const ok = resetPasswordSchema.safeParse({
      password: valid.password,
      confirm: valid.password,
    });
    expect(ok.success).toBe(true);
  });
});

describe("plainTextSchema", () => {
  const schema = plainTextSchema(10);

  it("trims and accepts ordinary text", () => {
    expect(schema.parse("  spam bot  ")).toBe("spam bot");
  });

  it.each([
    ["a NUL byte", "spam\u0000"],
    ["a line break", "line\nbreak"],
    ["too long text", "x".repeat(11)],
  ])("rejects %s", (_, value) => {
    expect(schema.safeParse(value).success).toBe(false);
  });
});

describe("authErrorMessage", () => {
  it("maps known codes", () => {
    expect(authErrorMessage({ code: "INVALID_EMAIL_OR_PASSWORD" })).toBe(
      "Wrong email or password.",
    );
  });

  it("maps rate limiting", () => {
    expect(authErrorMessage({ status: 429 })).toMatch(/too many/i);
  });

  it("falls back to a generic message", () => {
    expect(authErrorMessage({ status: 500, message: "stack trace" })).toBe(
      "Something went wrong. Try again.",
    );
  });
});
