import { z } from "zod";
import { plainTextSchema } from "@/lib/validation";
import { listUsers } from "@/server/admin";
import { readQuery, withUser } from "@/server/http";

const query = z.object({ q: plainTextSchema(100).optional() });

export const GET = withUser({ admin: true }, async ({ req }) => ({
  users: await listUsers(readQuery(req, query).q),
}));
