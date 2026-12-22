// Reads the council's Citizens Park page from Sydney, once a day at most.
//
// The council's website turns away visits from outside Australia. The daily
// check runs on GitHub's computers, which are outside Australia, so it asks
// this small program instead (sydney_url in config.toml). It runs on Supabase's
// free plan, in Sydney. The first time it is asked on a day, it visits the
// council's page and keeps a copy. For the rest of that day it hands out the
// same copy, however often it is asked.
//
// This file is the record of what runs there. A change here does nothing until
// it is put on Supabase as well: see "Reading the council's page from Sydney"
// in the README.

import { withSupabase } from "npm:@supabase/server@1";

// The only page it ever visits, and the name it gives there. The tests check
// that both are the same as in config.toml.
const PAGE = "https://www.yarracity.vic.gov.au/things-to-do/parks-reserves-and-playgrounds/citizens-park";
const NAME = "Mozilla/5.0 (compatible; CitizensParkAlerts/1.0; community dog-walker notice)";
const SYDNEY = "ap-southeast-2";

/** One visit to the council's page, and what came of it. */
async function visit() {
  const visited_at = new Date().toISOString();
  try {
    const reply = await fetch(PAGE, {
      headers: { "User-Agent": NAME, "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-AU,en;q=0.8" },
      signal: AbortSignal.timeout(20_000),
    });
    if (reply.status !== 200) {
      return { visited_at, status: reply.status, problem: `the council's website answered ${reply.status}` };
    }
    return { visited_at, status: 200, html: await reply.text() };
  } catch (error) {
    return { visited_at, problem: `the council's website could not be reached (${(error as Error).name})` };
  }
}

export default {
  fetch: withSupabase({ auth: "publishable" }, async (_request, { supabaseAdmin }) => {
    if (Deno.env.get("SB_REGION") !== SYDNEY) {
      return Response.json({ problem: "this program has to run in Sydney" }, { status: 400 });
    }
    // The date in Melbourne, such as 2026-12-22.
    const day = new Intl.DateTimeFormat("en-CA", { timeZone: "Australia/Melbourne" }).format(new Date());
    const visits = () => supabaseAdmin.from("council_visits");

    // The table holds one row for each day. Only the request that adds today's
    // row makes the visit, even if several arrive at the same moment.
    const { data: added } = await visits().upsert({ day }, { ignoreDuplicates: true }).select("day").throwOnError();
    if (added.length) {
      await visits().update(await visit()).eq("day", day).throwOnError();
      // Older rows stay as a record of the visits, without the page itself.
      await visits().update({ html: null }).lt("day", day).not("html", "is", null).throwOnError();
    }

    const { data: today } = await visits().select().eq("day", day).single().throwOnError();
    if (!today.visited_at) {
      return Response.json({ problem: "the visit is under way, ask again in a moment" }, { status: 503 });
    }
    return Response.json(today);
  }),
};
