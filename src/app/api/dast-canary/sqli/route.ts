// INTENTIONALLY VULNERABLE: tests the DAST gate (SQL injection). Do not merge.
// The query parameter is pasted into the SQL text instead of being a bound
// parameter, and the database error is sent back to the client.
import { sql } from "drizzle-orm";
import { db } from "@/db";

export async function GET(request: Request) {
  const username = new URL(request.url).searchParams.get("username") ?? "";
  try {
    const rows = await db.execute(
      sql.raw(`select username from "user" where username = '${username}'`),
    );
    return Response.json({ users: rows });
  } catch (error) {
    return new Response(String(error), { status: 500 });
  }
}
