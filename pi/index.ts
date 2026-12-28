import { type ChildProcess, spawn } from "node:child_process";
import { realpathSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

// Installed as a link to this repository.
const HUB = join(dirname(realpathSync(fileURLToPath(import.meta.url))), "../bin/agent-hub");

/** Tells agent-hub about this session's turns and brings the user's answers from the hub page. */
export default function agentHub(pi: ExtensionAPI): void {
  let conversation = "";
  let listener: ChildProcess | undefined;
  // With pi-model-router this is router/<profile>.
  let model = "";

  const hub = (action: string, input = "", keep = false): Promise<string> =>
    new Promise((resolve) => {
      const args = ["pi-hook", action, conversation, model];
      const child = spawn(HUB, args, { stdio: ["pipe", "pipe", "ignore"] });
      if (keep) listener = child;
      let out = "";
      child.stdout.setEncoding("utf8").on("data", (data: string) => (out += data));
      child.on("error", () => resolve(""));
      child.on("close", () => resolve(out));
      child.stdin.on("error", () => {});
      child.stdin.end(input);
    });

  const deliver = (out: string): boolean => {
    if (!out.trim()) return false;
    const message = JSON.parse(out) as { from: string; text: string };
    if (message.from === "user") {
      pi.sendUserMessage(message.text, { deliverAs: "followUp" });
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
    await hub("start");
    void listen();
  });

  pi.on("input", async (event) => {
    if (conversation && event.source === "interactive") await hub("prompt");
    return { action: "continue" };
  });

  pi.on("agent_settled", async (_event, ctx) => {
    if (!conversation) return;
    model = ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : "";
    const said = ctx.sessionManager
      .getBranch()
      .flatMap((entry) =>
        entry.type === "message" && entry.message.role === "assistant" ? [entry.message] : [],
      );
    const text = (said.at(-1)?.content ?? [])
      .map((part) => (part.type === "text" ? part.text : ""))
      .join("\n");
    // The router also writes messages of its own.
    const used = said.findLast((message) => message.provider !== "router")?.model ?? "";
    if (!deliver(await hub("stop", JSON.stringify({ text, model: used })))) void listen();
  });

  pi.on("session_shutdown", async () => {
    conversation = "";
    listener?.kill();
  });
}
