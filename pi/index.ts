import { type ChildProcess, spawn } from "node:child_process";
import { appendFileSync, mkdirSync, readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

// This link leads to the current version, also after an update.
const HUB = join(homedir(), ".local/bin/agent-hub");

// The version of this code, which stays loaded after an update until /reload.
const VERSION = (() => {
  try {
    const here = realpathSync(dirname(fileURLToPath(import.meta.url)));
    return readFileSync(join(here, "../agent_hub/__init__.py"), "utf8").split('"')[1] ?? "";
  } catch {
    return "";
  }
})();

/** A line in the log of agent-hub (see log.py). Also when the hub itself does not start. */
function log(what: string, why = "", more: Record<string, number> = {}): void {
  try {
    const home = process.env.AGENT_HUB_HOME || join(homedir(), ".local/state/agent-hub");
    const at = new Date();
    const day = [at.getFullYear(), at.getMonth() + 1, at.getDate()]
      .map((n) => String(n).padStart(2, "0"))
      .join("-");
    mkdirSync(join(home, "log"), { recursive: true, mode: 0o700 });
    const line = { at: at.getTime() / 1000, v: VERSION, by: "pi", pid: process.pid, what, why, ...more };
    appendFileSync(join(home, "log", `${day}.jsonl`), `${JSON.stringify(line)}\n`, { mode: 0o600 });
  } catch {
    // The log must not stop the agent.
  }
}

/** Tells agent-hub about this session's turns and brings the user's answers from the hub page. */
export default function agentHub(pi: ExtensionAPI): void {
  let conversation = "";
  let listener: ChildProcess | undefined;
  // With pi-model-router this is router/<profile>.
  let model = "";
  // The message of the user that was sent and has no turn yet.
  let sent: Record<string, number> | undefined;

  const hub = (action: string, input = "", keep = false): Promise<string> =>
    new Promise((resolve) => {
      const args = ["pi-hook", action, conversation, model];
      const child = spawn(HUB, args, { stdio: ["pipe", "pipe", "ignore"] });
      if (keep) listener = child;
      let out = "";
      child.stdout.setEncoding("utf8").on("data", (data: string) => (out += data));
      child.on("error", () => {
        log("hub.failed", "spawn");
        resolve("");
      });
      child.on("close", (code) => {
        if (code) log("hub.failed", action, { code });
        resolve(out);
      });
      child.stdin.on("error", () => {});
      child.stdin.end(input);
    });

  const deliver = (out: string): boolean => {
    if (!out.trim()) return false;
    let message: { from: string; text: string; task?: number; q?: number; msg?: number };
    try {
      message = JSON.parse(out);
    } catch {
      log("hub.failed", "output");
      return false;
    }
    if (message.from === "user") {
      sent = { task: message.task ?? 0, q: message.q ?? 0, msg: message.msg ?? 0 };
      pi.sendUserMessage(message.text, { deliverAs: "followUp" });
      log("answer.sent", "", sent);
    } else {
      pi.sendMessage(
        { customType: "agent-hub", content: message.text, display: true },
        { triggerTurn: true, deliverAs: "followUp" },
      );
    }
    return true;
  };

  const listen = async (): Promise<void> => {
    listener?.kill();
    deliver(await hub("listen", "", true));
  };

  pi.on("session_start", async (_event, ctx) => {
    if (ctx.mode !== "tui" || process.env.AGTERM_ENABLED !== "1") return;
    conversation = ctx.sessionManager.getSessionId();
    model = ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : "";
    await hub("start", JSON.stringify({ file: ctx.sessionManager.getSessionFile() ?? "" }));
    void listen();
  });

  pi.on("input", async (event) => {
    if (conversation && event.source === "interactive") await hub("prompt");
    return { action: "continue" };
  });

  pi.on("agent_start", async () => {
    if (sent) log("turn.started", "hub", sent);
    sent = undefined;
  });

  pi.on("agent_settled", async (_event, ctx) => {
    if (!conversation) return;
    model = ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : "";
    const said = ctx.sessionManager
      .getBranch()
      .flatMap((entry) =>
        entry.type === "message" && entry.message.role === "assistant" ? [entry.message] : [],
      );
    const end = said.at(-1);
    const text = (end?.content ?? []).map((part) => (part.type === "text" ? part.text : "")).join("\n");
    // The router also writes messages of its own.
    const real = said.filter((message) => message.provider !== "router");
    const turns = real.map((message) => ({
      at: message.timestamp,
      model: message.model,
      output: message.usage.output,
      cost: message.usage.cost.total,
    }));
    const report = {
      text,
      turns,
      model: real.at(-1)?.model ?? "",
      file: ctx.sessionManager.getSessionFile() ?? "",
      error: end?.stopReason === "error" ? end.errorMessage || "The provider gave an error" : "",
    };
    if (!deliver(await hub("stop", JSON.stringify(report)))) void listen();
  });

  pi.on("session_shutdown", async () => {
    conversation = "";
    listener?.kill();
  });
}
