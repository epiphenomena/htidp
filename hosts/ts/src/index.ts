// The Worker's entry points: requests, and the cron that runs retries and refreshes.

import { App } from "./app.ts";
import type { Env } from "./store.ts";

export default {
  async fetch(req: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    return new App(env, ctx).handle(req);
  },
  async scheduled(_c: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(new App(env, ctx).cron());
  },
};
