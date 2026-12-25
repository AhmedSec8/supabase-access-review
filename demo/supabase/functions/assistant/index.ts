// The door for assistants: an MCP server with the few things an assistant may do in the invoice desk.
//
// It decides nothing about permissions. Every query carries the token of the person who connected the assistant, so the
// rules of the database apply, and there is no secret key in here that could go around them. An assistant names things
// the way people do, "invoice 1042 of Cedar Interiors", and if something is not found, the answer says what is there
// for this person and nothing else.

import { createMcpHandler, McpServer } from "@modelcontextprotocol/server";
import { pipeline } from "@supabase/middleware";
import { withOAuthProtectedResource, withSupabase } from "@supabase/server";
import { z } from "zod";

// deno-lint-ignore no-explicit-any
type Client = any;
type Invoice = { id: string; number: number; customer: string; note: string; amount_cents: number; refunded_cents: number };

class Told extends Error {}

const money = (cents: number) => (cents / 100).toFixed(2);

function ok<T>({ data, error }: { data: T; error: { code?: string; message: string } | null }): T {
  if (!error) return data;
  if (error.code === "42501") throw new Told("This person is not permitted to do that.");
  console.error("database:", error.code, error.message);
  throw new Told("That did not work. Nothing was changed.");
}

async function companyOf(db: Client, name: string): Promise<{ id: string; name: string }> {
  const mine = ok<{ id: string; name: string }[]>(await db.from("companies").select("id, name").order("name"));
  const found = mine.find((one) => one.name.toLowerCase() === name.trim().toLowerCase());
  if (found) return found;
  throw new Told(mine.length ? `This person has no company of that name. There is: ${mine.map((one) => one.name).join(", ")}.` : "This person belongs to no company.");
}

async function invoiceOf(db: Client, company: string, number: number): Promise<Invoice> {
  const { id, name } = await companyOf(db, company);
  const all = db.from("invoices").select("id, number, customer, note, amount_cents, refunded_cents").eq("company_id", id);
  const [found] = ok<Invoice[]>(await all.eq("number", number));
  if (found) return found;
  const some = ok<Invoice[]>(await db.from("invoices").select("number, customer").eq("company_id", id).order("number", { ascending: false }).limit(20));
  throw new Told(`${name} has no invoice ${number}. The latest are: ${some.map((one) => `${one.number} for ${one.customer}`).join("; ")}.`);
}

/** What went wrong is told to the assistant in words it can use, and never with details of the database. */
const answer = async (work: () => Promise<unknown>) => {
  try {
    return { content: [{ type: "text" as const, text: JSON.stringify(await work()) }] };
  } catch (problem) {
    if (!(problem instanceof Told)) console.error(problem);
    return { isError: true, content: [{ type: "text" as const, text: problem instanceof Told ? problem.message : "That did not work. Nothing was changed." }] };
  }
};

const company = z.string().min(1).max(80).describe("The name of the company, as list_companies gives it");
const number = z.number().int().positive().describe("The number of the invoice, as list_invoices gives it");

function desk(db: Client): McpServer {
  const server = new McpServer({ name: "invoice-desk", version: "0.1.0" });
  const look = { readOnlyHint: true };

  server.registerTool("list_companies", { description: "The companies this person works for", inputSchema: z.object({}), annotations: look }, () =>
    answer(async () => ({ companies: ok<{ name: string }[]>(await db.from("companies").select("name").order("name")).map((one) => one.name) })));

  server.registerTool(
    "list_invoices",
    { description: "The latest 50 invoices of a company, with number, customer, note and amounts", inputSchema: z.object({ company }), annotations: look },
    ({ company }) =>
      answer(async () => {
        const { id } = await companyOf(db, company);
        const rows = ok<Invoice[]>(await db.from("invoices").select("number, customer, note, amount_cents, refunded_cents").eq("company_id", id).order("number", { ascending: false }).limit(50));
        return { invoices: rows.map(({ amount_cents, refunded_cents, ...one }) => ({ ...one, amount: money(amount_cents), refunded: money(refunded_cents) })) };
      }),
  );

  server.registerTool(
    "change_note",
    { description: "Replace the note of an invoice", inputSchema: z.object({ company, number, note: z.string().max(1000) }) },
    ({ company, number, note }) =>
      answer(async () => {
        const invoice = await invoiceOf(db, company, number);
        const changed = ok<unknown[]>(await db.from("invoices").update({ note }).eq("id", invoice.id).select("id"));
        if (changed.length !== 1) throw new Told("This person is not permitted to do that.");
        return { done: true, invoice: number, note };
      }),
  );

  server.registerTool(
    "ask_refund",
    {
      description: "Ask for a refund on an invoice. Nothing is paid by this: a manager decides about it on the page.",
      inputSchema: z.object({ company, number, amount: z.number().positive().describe("The amount, such as 25.50"), reason: z.string().min(1).max(300) }),
    },
    ({ company, number, amount, reason }) =>
      answer(async () => {
        const invoice = await invoiceOf(db, company, number);
        const cents = Math.round(amount * 100);
        const left = invoice.amount_cents - invoice.refunded_cents;
        if (Math.abs(cents - amount * 100) > 1e-6) throw new Told("An amount has two decimal places at most.");
        if (cents > left) throw new Told(`At most ${money(left)} can still be refunded on invoice ${number}.`);
        ok(await db.from("refunds").insert({ invoice_id: invoice.id, amount_cents: cents, reason }));
        return { status: "waiting", meaning: "Nothing has been paid. A manager has to decide on the page.", invoice: number, amount: money(cents) };
      }),
  );

  server.registerTool(
    "list_documents",
    { description: "The names of the documents of a company", inputSchema: z.object({ company }), annotations: look },
    ({ company }) =>
      answer(async () => {
        const { id } = await companyOf(db, company);
        const files = ok<{ name: string }[]>(await db.storage.from("documents").list(id, { limit: 100 }));
        return { documents: files.map((one) => one.name) };
      }),
  );
  return server;
}

Deno.serve(
  pipeline([withOAuthProtectedResource(), withSupabase({ auth: "user" })], (request, { supabase, jwtClaims }) => {
    // The session of a person at the page is not for assistants. Whoever connects one gets a token that names it.
    if (!jwtClaims?.client_id) return Response.json({ message: "Connect the assistant first" }, { status: 403 });
    return createMcpHandler(() => desk(supabase), { onerror: (problem) => console.error("assistant:", problem) }).fetch(request);
  }),
);
