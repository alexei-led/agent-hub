const $ = (id) => document.getElementById(id);
const el = (tag, set, ...inside) => {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(set || {})) {
    if (value == null || value === false) continue;
    if (name.startsWith("on")) node[name] = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...inside.flat(3).filter((part) => part != null && part !== false && part !== ""));
  return node;
};
const saved = (name, value) =>
  value === undefined ? localStorage.getItem(name) || "" : localStorage.setItem(name, value);
const narrow = matchMedia("(max-width: 820px)");
let state = { now: [], sessions: [], trouble: "", spaces: [] },
  tag = "",
  tab = "now",
  space = saved("space"),
  find = "",
  done = [],
  other = [];
let chosen = location.hash.slice(1),
  shown = null,
  sent = null,
  picks = {},
  drawn = ["", ""],
  noteTimer,
  setup = null,
  renewed = false,
  touched = new Set(); // fields of a new task that the user changed
const drafts = JSON.parse(saved("drafts") || "{}");

const clock = (at) =>
  new Date(at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
const span = (s) => {
  const m = Math.max(0, Math.round(s / 60));
  return m < 1
    ? "now"
    : m < 60
      ? `${m} min`
      : m < 1440
        ? `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`
        : `${Math.floor(m / 1440)} d`;
};
const day = (at) => new Date(at * 1000).toLocaleDateString([], { day: "numeric", month: "short" });
const ago = (at) => (at ? span(Date.now() / 1000 - at) : "");
const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const key = (x) => (x.id ? `t${x.id}` : `s${x.session}`);
const mine = (x, to = space) => !to || !x.space || x.space === to; // an unknown owner shows everywhere: no question stays hidden
const stops = (t) => t.needs && !t.pick; // autopilot answers the others
const waits = (to) =>
  [...state.now, ...state.sessions]
    .filter(stops)
    .filter((x) => mine(x, to))
    .sort((a, b) => a.since - b.since);
const soon = () => state.now.filter((t) => t.pick && mine(t)); // autopilot answers in some seconds
const works = () => state.now.filter((t) => !stops(t) && !t.pick && mine(t));
// Text that tick() keeps up to date: "Autopilot answers in 7 s".
const countdown = (x, text) => el("span", { "data-at": x.pick[1], "data-text": text }, text);
const ONLY_USER = {
  deletion: "data is lost for good",
  cost: "it costs money",
  release: "users get a new version",
  message: "a person gets a message",
};
const held = (x) =>
  x.autopilot && x.question && !x.pick
    ? `Autopilot leaves this one to you: ${
        x.question.guarded
          ? ONLY_USER[x.question.guarded] || "the agent marked it for you"
          : "not every decision has a recommendation"
      }.`
    : "";
const oneLine = (text) => text.replace(/\n\s*/g, " ");
const piloted = (x) => (x.messages || []).filter((m) => m.kind === "autopilot");
const loose = () => state.sessions.filter((x) => !x.needs && mine(x)); // agents without a task
const who = (x) =>
  x.kind
    ? x.kind[0].toUpperCase() +
      x.kind.slice(1) +
      " " +
      (x.router.replace(/^router\//, "") || x.account) +
      (x.helpers ? ` +${x.helpers}` : "")
    : "";
const everything = () => [...state.now, ...state.sessions, ...done, ...other];
const ended = (x) => x.state === "done" || x.state === "failed";
const listed = () => tab === "done" || find; // results of a search, or finished tasks
const order = () =>
  listed()
    ? done.filter((x) => mine(x))
    : [...soon(), ...waits(space), ...groups().flatMap((g) => g[1]), ...loose()];

// Text from agents becomes nodes, never markup.
function inline(text) {
  const out = [];
  let at = 0;
  for (const m of text.matchAll(
    /`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:[^)\s]+)\)|https?:\/\/[^\s<>"')\]]+/g,
  )) {
    out.push(text.slice(at, m.index));
    const link = (url, label) => el("a", { href: url, target: "_blank", rel: "noreferrer" }, label);
    out.push(
      m[1]
        ? el("code", null, m[1])
        : m[2]
          ? el("strong", null, m[2])
          : m[3]
            ? link(m[4], m[3])
            : link(
                m[0],
                m[0].replace(/^https:\/\/github\.com\/[^/]+\/([^/]+)\/(?:pull|issues)\/(\d+).*/, "$1 #$2"),
              ),
    );
    at = m.index + m[0].length;
  }
  return [...out, text.slice(at)];
}
function markdown(text) {
  const out = [],
    lines = text.replace(/\r/g, "").split("\n");
  for (let i = 0; i < lines.length; ) {
    const line = lines[i],
      take = (test) => {
        const from = i;
        while (i < lines.length && test(lines[i])) i++;
        return lines.slice(from, i);
      };
    if (!line.trim()) i++;
    else if (line.startsWith("```")) {
      i++;
      const code = take((l) => !l.startsWith("```"));
      i++;
      out.push(el("pre", null, el("code", null, code.join("\n"))));
    } else if (/^\s*\|/.test(line)) {
      const cells = take((l) => /^\s*\|/.test(l))
        .filter((l) => !/^[\s|:-]+$/.test(l))
        .map((l) =>
          l
            .trim()
            .replace(/^\||\|$/g, "")
            .split("|"),
        );
      out.push(
        el(
          "div",
          { class: "wide" },
          el(
            "table",
            null,
            cells.map((r, n) =>
              el(
                "tr",
                null,
                r.map((c) => el(n ? "td" : "th", null, inline(c.trim()))),
              ),
            ),
          ),
        ),
      );
    } else if (/^\s*[-*] /.test(line))
      out.push(
        el(
          "ul",
          null,
          take((l) => /^\s*[-*] /.test(l)).map((l) => el("li", null, inline(l.replace(/^\s*[-*] /, "")))),
        ),
      );
    else if (/^\s*\d+[.)] /.test(line))
      out.push(
        el(
          "ol",
          null,
          take((l) => /^\s*\d+[.)] /.test(l)).map((l) =>
            el("li", null, inline(l.replace(/^\s*\d+[.)] /, ""))),
          ),
        ),
      );
    else if (/^#+ /.test(line)) {
      out.push(el("strong", null, inline(line.replace(/^#+ /, ""))));
      i++;
    } else {
      const from = i;
      take((l) => l.trim() && (l === lines[from] || !/^\s*([-*] |\d+[.)] |\||```|#+ )/.test(l)));
      out.push(
        el(
          "p",
          null,
          lines.slice(from, i).flatMap((l, n) => [n ? el("br") : "", ...inline(l)]),
        ),
      );
    }
  }
  return el("div", { class: "text" }, out);
}

function groups() {
  const by = new Map();
  for (const t of works()) by.set(t.effort, [...(by.get(t.effort) || []), t]);
  const all = [...by].map(([name, tasks]) => [
    name,
    tasks.sort((a, b) => b.helpers - a.helpers || a.id - b.id),
  ]);
  return [
    ...all.filter((g) => g[0] && g[1].length > 1),
    ["", all.filter((g) => !g[0] || g[1].length < 2).flatMap((g) => g[1])],
  ].filter((g) => g[1].length);
}
const screenQuestion = (x) => {
  const lines = (x.text || "").split("\n").filter((l) => l.trim() && !l.startsWith("①"));
  return x.dialog ? lines.findLast((l) => l.endsWith("?")) : lines.pop();
};
// A dialog takes no text, and a new session has no agent that reads it.
const inTerminal = (x) => x.dialog || (x.id && !x.conversation);
// What the user has to decide, in one shape for every reason: question, context and answers.
function decisions(x) {
  const terminal = [{ text: "Open the terminal", run: () => post("select", { session: x.session }) }],
    track = x.agent &&
      !x.busy && {
        text: "Track this session",
        why: "The agent opens a task for its work. Then you answer its questions here.",
        run: async () => {
          if (await post("track", { session: x.session })) stay("The agent opens a task now.");
        },
      },
    askHere = {
      text: "Ask me here",
      why: "The agent asks the same question again, with answers to select.",
      run: () => reply(x, { text: ASK_HERE }),
    },
    last = (x.messages || []).filter((m) => m.kind === "quiet").pop();
  return (
    {
      question: () => x.question.decisions,
      silent: () => [
        {
          question: "The agent stopped and gave no reason",
          context: last ? `Its last words:\n\n${last.text}` : "",
          options: [{ text: "Continue", why: "The agent does the next step." }],
        },
      ],
      closed: () => [
        {
          question: "The session closed before the task was finished",
          context: x.launch
            ? ""
            : `No launch command fits. In a new session, run \`agent-hub resume ${x.id}\`.`,
          options: x.launch
            ? [
                {
                  text: `Continue in ${x.launch}`,
                  why: "A new session with the same account and router profile. The agent reads what was said.",
                  run: () => finish(x, "continue", "A new session starts."),
                },
              ]
            : [],
        },
      ],
      terminal: () => [
        {
          question:
            screenQuestion(x) ||
            (x.id && !x.conversation
              ? "The new session waits for you"
              : x.dialog
                ? "The terminal shows a dialog"
                : "The agent stopped and waits for you"),
          context:
            (x.text || "")
              .split("\n")
              .filter((l) => l !== screenQuestion(x) && !l.startsWith("①"))
              .join("\n")
              .trim() ||
            (inTerminal(x) ? "It can be a permission, a login or the question if you trust the folder." : ""),
          options: inTerminal(x)
            ? [{ ...terminal[0], why: "The hub does not approve permissions." }]
            : [x.id ? askHere : track].filter(Boolean),
        },
      ],
      untracked: () => [
        {
          question: "This session has no task",
          context: x.busy ? "The agent works now. You can track the session when its turn ends." : "",
          options: [track].filter(Boolean),
        },
      ],
      review: () => [
        {
          question: x.review,
          context: "The agent opened a review.",
          options: [{ ...terminal[0], text: "Open the review" }],
        },
      ],
      result: () => [
        {
          question: x.state === "failed" ? "The task failed" : "The task is finished",
          context: x.note,
          options: [
            {
              text: "Close",
              why: x.open ? "The session closes too. The result stays in Done." : "The result stays in Done.",
              run: () => finish(x, "close", "Closed. The result is in Done."),
            },
          ],
        },
      ],
    }[x.needs || (x.id ? "" : "untracked")]?.() || []
  );
}
function reason(x) {
  const all = x.needs ? decisions(x) : [];
  if (x.needs === "result") return x.note;
  const last = (x.messages || []).at(-1);
  if (last?.kind === "autopilot")
    return `Autopilot chose “${oneLine(last.text)}” at ${clock(last.at)}. The agent continues.`;
  return all.length
    ? all[0].question + (all.length > 1 ? ` (and ${all.length - 1} more)` : "")
    : x.note || x.plan?.[x.step - 1] || x.stage || (x.id ? "Starts" : x.busy ? "Works now" : "Idle");
}

const found = (text) =>
  text
    .replace(/(^|\s)#+ |\*\*|`|\(Recommended\)/g, " ")
    .replace(/ :: /g, ": ")
    .replaceAll("\x03", "\x02")
    .split("\x02")
    .map((part, i) => (i % 2 ? el("mark", null, part) : part));
function row(x) {
  const far = x.plan?.length ? `${Math.min(x.step, x.plan.length)} of ${x.plan.length}` : "";
  return el(
    "button",
    { class: "row", "aria-current": `${key(x) === chosen}`, onclick: () => open(key(x)) },
    el("strong", null, x.title),
    el(
      "small",
      { class: stops(x) ? "call" : "dim" },
      stops(x) || listed() || x.state === "waiting" ? ago(x.since) : far,
    ),
    el(
      "span",
      { class: `why${stops(x) ? "" : " dim"}` },
      x.found ? found(x.found) : [x.pick && [countdown(x, "Autopilot answers"), ": "], reason(x)],
    ),
    el(
      "span",
      { class: "meta" },
      [
        find && !ended(x) && "open",
        x.state === "failed" && "failed",
        x.autopilot &&
          !ended(x) &&
          (held(x)
            ? "autopilot waits for you"
            : `autopilot${piloted(x).length ? `: ${count(piloted(x).length, "answer")}` : " on"}`),
        x.needs && x.effort !== x.repos.join() && x.effort,
        x.repos.join(", "),
        who(x),
        stops(x) && far,
      ]
        .filter(Boolean)
        .join(" · "),
    ),
  );
}
function drawList() {
  const pressed = (id, all, value, set) =>
    $(id).replaceChildren(
      ...all.map(([v, text, n]) =>
        el(
          "button",
          { "aria-pressed": `${v === value}`, onclick: () => set(v) },
          text,
          n ? el("b", null, ` ${n}`) : "",
        ),
      ),
    );
  pressed(
    "spaces",
    ["", ...state.spaces].map((s) => [s, s ? s[0].toUpperCase() + s.slice(1) : "All", waits(s).length]),
    space,
    (s) => {
      space = s;
      saved("space", s);
      draw();
    },
  );
  $("spaces").hidden = state.spaces.length < 2;
  pressed(
    "tabs",
    [
      ["now", "Now"],
      ["done", "Done"],
    ],
    find ? "" : tab,
    turn,
  );
  const ask = waits(space),
    rest = groups(),
    free = loose();
  $("list").replaceChildren(
    ...(listed()
      ? [
          ...order().map(row),
          !order().length &&
            el("p", { class: "calm dim" }, find ? "No task has all these words." : "No finished tasks yet."),
        ]
      : [
          state.trouble && el("p", { class: "calm bad small" }, state.trouble),
          soon().length > 0 && el("h2", { class: "call" }, "Autopilot answers now"),
          ...soon().map(row),
          ask.length
            ? el("h2", { class: "call" }, "Needs you")
            : !soon().length && el("p", { class: "calm" }, el("strong", null, "Nothing needs you")),
          ...ask.map(row),
          ...rest.flatMap(([name, tasks], i) => [
            el(
              "h2",
              null,
              name || (i ? "Other work" : "Works without you"),
              name ? el("span", null, ` ${count(tasks.length, "task")}`) : "",
            ),
            ...tasks.map(row),
          ]),
          free.length > 0 && el("h2", null, "Sessions without a task"),
          ...free.map(row),
          !ask.length &&
            !rest.length &&
            !free.length &&
            el(
              "p",
              { class: "calm dim small" },
              "Push “New task”, or tell an agent: track this work in agent-hub.",
            ),
        ]
    ).filter(Boolean),
  );
}

const NAMES = {
  working: "agent works",
  asking: "stopped for you",
  waiting: "waits for someone else",
  quiet: "silent",
};
function strip(x) {
  const now = Date.now() / 1000,
    from = Math.max(now - 12 * 3600, Math.min(x.created, now - 1800)),
    seen = new Set(),
    sum = {};
  const bars = (x.changes || []).map((c, i, all) => {
    const last = i === all.length - 1,
      to = last ? now : all[i + 1].at,
      begin = Math.max(c.at, from);
    const kind = last && x.needs === "closed" ? "quiet" : last && x.needs === "terminal" ? "asking" : c.state;
    if (to <= from || !NAMES[kind]) return null;
    seen.add(kind);
    sum[kind] = (sum[kind] || 0) + to - begin;
    const bar = el("i", {
      class: kind,
      title: `${NAMES[kind]}, ${clock(c.at)} to ${last ? "now" : clock(to)}`,
    });
    bar.style.left = `${((begin - from) / (now - from)) * 100}%`;
    bar.style.width = `max(2px, calc(${((to - begin) / (now - from)) * 100}% - 1px))`;
    return bar;
  });
  return seen.size
    ? [
        el("div", { class: "strip" }, bars),
        el(
          "div",
          { class: "legend" },
          [...seen].map((k) => el("span", null, el("i", { class: k }), `${NAMES[k]} ${span(sum[k])}`)),
        ),
      ]
    : [];
}
function drawTask() {
  const x = shown,
    all = waits(space),
    place = all.findIndex((y) => key(y) === chosen);
  document.body.dataset.at = x || chosen === "new" ? "task" : "list";
  if (!x)
    return $("task").replaceChildren(
      el(
        "div",
        { class: "empty" },
        el(
          "strong",
          null,
          all.length
            ? `${count(all.length, "task")} ${all.length === 1 ? "needs" : "need"} you`
            : "Nothing needs you",
        ),
        el(
          "span",
          { class: "dim" },
          all.length
            ? "Select one in the list."
            : works().length
              ? `${count(works().length, "task")} without you.`
              : "Write a new task.",
        ),
      ),
    );
  picks[key(x)] ||= [];
  const asks = sent ? [] : decisions(x),
    many = asks.length > 1,
    chosenHere = picks[key(x)],
    next = all.find((y) => key(y) !== key(x));
  const write = (i, placeholder) =>
    el(
      "form",
      {
        onsubmit: (e) => {
          e.preventDefault();
          if (many) drawTask();
          else reply(x, { text: e.target.say.value });
        },
      },
      el("input", {
        name: "say",
        "data-say": i,
        autocomplete: "off",
        "aria-label": placeholder,
        placeholder,
        value: drafts[`${key(x)}/${i}`] || "",
        oninput: (e) => {
          drafts[`${key(x)}/${i}`] = e.target.value;
          saved("drafts", JSON.stringify(drafts));
          if (many) {
            chosenHere[i] = e.target.value.trim() || undefined;
            ready();
          }
        },
      }),
    );
  const ready = () => {
    const b = $("sendall");
    if (b) b.disabled = asks.some((_, i) => !chosenHere[i]);
  };
  const canWrite = x.id
    ? (x.reachable && !x.dialog) || (!x.open && x.launch)
    : x.agent && !x.busy && !x.dialog;
  const choose = (i, o) => {
    if (o.run) return o.run();
    if (!many) return reply(x, { text: o.text, undo: true });
    chosenHere[i] = o.text;
    delete drafts[`${key(x)}/${i}`];
    drawTask();
  };
  const messages = x.messages || [],
    lastWord = messages.findLastIndex((m) => m.author === "user" && m.kind !== "autopilot"),
    news = messages
      .slice(lastWord + 1)
      .filter((m) => m.kind === "stage")
      .slice(-5);
  const result = ended(x) && messages.findLast((m) => m.kind === "result"),
    decided = ended(x)
      ? messages.filter((m) => m.author === "user" && m.question && m.text !== SIMPLER)
      : piloted(x);
  const unread = messages.filter((m) => m.author === "user" && m.kind !== "autopilot" && !m.delivered).pop(),
    folder = (x.project || "").split("/").pop();
  $("task").replaceChildren(
    el(
      "div",
      { class: "back" },
      el("button", { onclick: leave }, "‹ All tasks"),
      el(
        "span",
        { class: "dim small" },
        place >= 0
          ? `${place + 1} of ${all.length} that need you`
          : all.length
            ? `${count(all.length, "task")} ${all.length === 1 ? "needs" : "need"} you`
            : "",
      ),
    ),
    el(
      "article",
      null,
      el(
        "div",
        { class: "top" },
        el(
          "p",
          { class: "small dim" },
          [x.effort, x.repos.filter((r) => r !== x.effort).join(", "), who(x), x.model]
            .filter(Boolean)
            .join(" · "),
        ),
        el("h1", null, x.title),
        x.goal && x.goal !== x.title && markdown(x.goal),
        x.id &&
          !ended(x) &&
          el(
            "label",
            { class: "auto" },
            el("input", {
              type: "checkbox",
              role: "switch",
              checked: !!x.autopilot,
              onchange: () => pilot(x),
            }),
            el("strong", null, "Autopilot"),
            el(
              "span",
              { class: "dim small" },
              x.autopilot
                ? `On. It takes a recommended answer after 10 seconds. ${
                    piloted(x).length
                      ? `It answered ${count(piloted(x).length, "time")} in this task.`
                      : "It did not answer yet."
                  }`
                : "Off. It can take the recommended answers in this task for you.",
            ),
          ),
      ),
      sent &&
        el(
          "section",
          { class: "decide sent" },
          el(
            "p",
            null,
            sent.text,
            " ",
            sent.undo &&
              Date.now() < sent.until &&
              el("button", { class: "undo", onclick: sent.undo }, "Undo"),
          ),
          el(
            "div",
            { class: "send" },
            next
              ? el(
                  "button",
                  { class: "go", id: "next", onclick: () => open(key(next)) },
                  `Next: ${next.title}`,
                )
              : el("strong", null, "Nothing else needs you"),
          ),
        ),
      ...asks.map((d, i) =>
        el(
          "section",
          { class: x.needs ? "decide" : "decide sent" },
          !i &&
            x.needs &&
            el(
              "p",
              { class: "small call" },
              x.needs === "result"
                ? `Ready for ${ago(x.since)}`
                : x.pick
                  ? countdown(x, `Autopilot takes ${many ? "the recommended answers" : `“${x.pick[0]}”`}`)
                  : [`Stopped for you ${ago(x.since)}`, held(x) && `. ${held(x)}`],
            ),
          !i &&
            x.pick &&
            el(
              "div",
              { class: "fuse" },
              el("div", null, el("i", { "data-end": x.pick[1] })),
              el("button", { class: "link", onclick: () => pilot(x) }, "Stop, I decide"),
            ),
          el("h2", null, many && `${i + 1}. `, d.question),
          d.context && markdown(d.context),
          d.options.length > 0 &&
            el(
              "div",
              { class: "options" },
              d.options.map((o, n) =>
                el(
                  "button",
                  {
                    class: o.pick ? "pick" : null,
                    "aria-pressed": many ? `${chosenHere[i] === o.text}` : null,
                    onclick: () => choose(i, o),
                  },
                  el("span", { class: "dim" }, String(n + 1)),
                  el("strong", null, o.text, o.pick && el("em", null, " recommended")),
                  o.why && el("small", null, inline(o.why)),
                ),
              ),
            ),
          canWrite &&
            x.needs !== "closed" &&
            write(
              i,
              x.needs === "result"
                ? "Or write what to do next"
                : x.needs
                  ? "Or write your own answer"
                  : "Or write to the agent",
            ),
          i === asks.length - 1 &&
            x.needs === "question" &&
            el(
              "div",
              { class: "send" },
              many &&
                el(
                  "button",
                  {
                    id: "sendall",
                    class: "go",
                    disabled: asks.some((_, n) => !chosenHere[n]),
                    onclick: () => reply(x, { answers: chosenHere, undo: true }),
                  },
                  `Send ${asks.length} answers`,
                ),
              el("button", { class: "link", onclick: () => explain(x) }, "Explain it simply"),
            ),
        ),
      ),
      result &&
        x.needs !== "result" &&
        !sent &&
        el(
          "section",
          null,
          el("h3", null, x.state === "failed" ? "Failed" : "Result"),
          markdown(result.text),
        ),
      !x.needs &&
        canWrite &&
        !sent &&
        write(
          0,
          !ended(x)
            ? "Write to the agent"
            : x.open
              ? "Write what to do next"
              : "Write what to do next. A new session continues this task.",
        ),
      decided.length > 0 &&
        el(
          "section",
          null,
          el("h3", null, ended(x) ? "Decided" : "Autopilot answered"),
          decided.map((m) => {
            const asked = messages.find((q) => q.id === m.question)?.text || "";
            return el(
              "p",
              { class: "said" },
              !asked.includes("\n") && el("strong", null, `${asked} `),
              m.text,
              el(
                "span",
                { class: "dim small" },
                `  ${m.kind === "autopilot" ? "Autopilot" : "You"}, ${day(m.at)} ${clock(m.at)}`,
              ),
            );
          }),
        ),
      unread &&
        !sent &&
        !ended(x) &&
        x.needs !== "question" &&
        el("p", { class: "small dim" }, `Not picked up yet: ${unread.text}`),
      !ended(x) &&
        news.length > 0 &&
        el(
          "section",
          null,
          el("h3", null, lastWord >= 0 ? "Since your last word" : "So far"),
          el(
            "ul",
            { class: "steps" },
            news.map((m) =>
              el(
                "li",
                null,
                el("span", { class: "dim" }, "·"),
                el("span", null, inline(m.text.replace(/^\w+: /, ""))),
              ),
            ),
          ),
        ),
      x.id &&
        (x.plan.length > 0 || !ended(x)) &&
        el(
          "section",
          null,
          el("h3", null, "Progress"),
          el(
            "ol",
            { class: "steps" },
            x.plan.map((s, i) =>
              el(
                "li",
                { class: i + 1 < x.step ? "done" : i + 1 === x.step ? "now" : "next" },
                el("span", null, i + 1 < x.step ? "✓" : i + 1 === x.step ? "→" : "○"),
                el("span", null, s),
              ),
            ),
          ),
          !ended(x) && strip(x),
        ),
      x.id &&
        el(
          "ul",
          { class: "facts" },
          x.refs.map((r) => el("li", null, inline(r))),
          x.unsaved != null &&
            el(
              "li",
              null,
              el("b", { class: x.unsaved ? "bad" : "good" }, x.unsaved ? "! " : "✓ "),
              x.unsaved
                ? `${count(x.unsaved, "file")} not committed in ${folder}`
                : `Nothing unsaved in ${folder}`,
            ),
          x.helpers > 0 && el("li", null, count(x.helpers, "companion session")),
        ),
      el(
        "div",
        { class: "foot" },
        x.open &&
          el(
            "button",
            { class: "link", onclick: () => post("select", { session: x.session }) },
            "Open terminal",
          ),
        x.id &&
          !ended(x) &&
          !sent &&
          el(
            "button",
            {
              class: "link",
              onclick: (e) => {
                if (e.target.dataset.sure) finish(x, "dismiss", "Dropped. It is in Done.");
                else {
                  e.target.dataset.sure = 1;
                  e.target.textContent = "Drop it, no result";
                }
              },
            },
            "Drop task",
          ),
      ),
      messages.length > 0 &&
        el(
          "details",
          { open: saved("log") === "1", ontoggle: (e) => saved("log", e.target.open ? "1" : "") },
          el("summary", null, `What was said (${messages.length})`),
          messages.map((m) =>
            el(
              "div",
              { class: m.author },
              `${clock(m.at)}  ${m.author === "user" ? (m.kind === "autopilot" ? "Autopilot" : "You") : m.author === "hub" ? "Hub" : "Agent"}`,
              markdown(m.text),
            ),
          ),
        ),
    ),
  );
  tick();
}
function draw(force) {
  if (!state.spaces.includes(space)) space = "";
  const minute = Math.floor(Date.now() / 60000),
    now = everything().find((x) => key(x) === chosen),
    opened = !now && state.now.find((x) => `s${x.session}` === chosen);
  const adding = chosen === "new";
  if (adding && $("new").hidden) prepare();
  $("new").hidden = !adding;
  $("task").hidden = adding;
  $("add").setAttribute("aria-current", adding);
  if (opened) return open(key(opened), true); // the agent opened a task for the session on the page
  if (now) {
    shown = now;
    if (sent && now.needs && Date.now() > sent.until + 1500) sent = null;
  } else if (!chosen || !sent) shown = null;
  const list = JSON.stringify([state, done, find, tab, space, chosen, minute]),
    task = JSON.stringify([
      shown,
      sent?.text,
      sent && Date.now() < sent.until,
      waits(space).map(key),
      minute,
    ]);
  if (list !== drawn[0]) {
    drawList();
    tick();
    drawn[0] = list;
  }
  // A redraw would break typing and dictation in the task.
  if (force || (task !== drawn[1] && !document.activeElement?.dataset.say)) {
    drawTask();
    drawn[1] = task;
  }
}
function open(to, replace) {
  chosen = to;
  sent = null;
  if (location.hash.slice(1) !== to)
    history[replace ? "replaceState" : "pushState"](
      { inside: !replace },
      "",
      to ? `#${to}` : location.pathname,
    );
  document.activeElement?.blur();
  draw(true);
  $("task").scrollTop = 0;
  document.querySelector(".row[aria-current=true]")?.scrollIntoView({ block: "nearest" });
}
const leave = () => (history.state?.inside ? history.back() : open(""));
addEventListener("popstate", () => {
  chosen = location.hash.slice(1);
  sent = null;
  load().then(() => draw(true));
});
async function turn(to) {
  tab = to;
  find = $("find").value = "";
  await load();
  if (!narrow.matches) open(order()[0] ? key(order()[0]) : "", true);
}

function tick() {
  for (const node of document.querySelectorAll("[data-at][data-text]")) {
    const left = Math.ceil(node.dataset.at - Date.now() / 1000);
    node.textContent = `${node.dataset.text} ${left > 0 ? `in ${left} s` : "now"}`;
  }
  for (const bar of document.querySelectorAll("[data-end]"))
    bar.style.width = `${Math.min(100, Math.max(0, (bar.dataset.end - Date.now() / 1000) * 10))}%`;
}
function note(text) {
  $("note").textContent = text;
  $("note").hidden = false;
  clearTimeout(noteTimer);
  noteTimer = setTimeout(() => {
    $("note").hidden = true;
  }, 5000);
}
async function post(name, data) {
  try {
    const r = await fetch(`/api/${name}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const reply = await r.json();
    if (!r.ok) throw new Error(reply.error);
    await load();
    return reply;
  } catch (e) {
    note(e.message);
    await load();
    return false;
  }
}
// The page stays on the task after every action. Only the user moves on.
function stay(text, undo) {
  sent = { text, undo, until: Date.now() + (undo ? 3600 : 0) };
  document.activeElement?.blur();
  draw(true);
  if (undo) setTimeout(() => draw(), 3700);
}
async function finish(x, action, text) {
  if (await post(action, { task: x.id })) stay(text);
}
async function reply(x, { text = "", answers, undo }) {
  if (!answers && !text.trim()) return;
  const to = key(x),
    seen = x.needs === "terminal" ? x.text : "";
  if (
    !(await (x.id
      ? post("answer", { task: x.id, question: x.question?.id ?? null, seen, text, answers, undo })
      : post("say", { session: x.session, seen, text })))
  )
    return;
  if (x.id && !x.open) await post("continue", { task: x.id });
  for (const name of Object.keys(drafts)) if (name.startsWith(`${to}/`)) delete drafts[name];
  saved("drafts", JSON.stringify(drafts));
  delete picks[to];
  stay(
    answers ? `Sent ${answers.length} answers.` : `Sent: ${text}`,
    undo && x.question
      ? async () => {
          if (await post("undo", { task: x.id })) {
            sent = null;
            draw(true);
          }
        }
      : null,
  );
}
const SIMPLER =
  "I do not understand the question. Explain it in simple words with one example, then ask it again.";
const ASK_HERE =
  "Ask me this question again with agent-hub need, so that I can select an answer on the page. This is not an answer.";
const explain = (x) => reply(x, { text: SIMPLER, undo: true });
const pilot = (x) => post("autopilot", { task: x.id, on: !x.autopilot });
async function load() {
  try {
    const r = await fetch("/api/state", { headers: tag ? { "If-None-Match": tag } : {}, cache: "no-store" });
    if (r.status === 200) {
      tag = r.headers.get("ETag");
      const version = state.version;
      state = await r.json();
      renewed ||= !!version && version !== state.version;
      $("version").textContent = `agent-hub ${state.version}`;
    } else if (r.status !== 304) throw new Error();
    const tasks = async (query) => {
        const r = await fetch(`/api/tasks?${new URLSearchParams(query)}`);
        return r.ok ? r.json() : [];
      },
      asked = find;
    const rows = listed() ? await tasks({ text: find }) : [];
    if (asked !== find) return; // the next letter has its own request
    done = rows;
    other =
      /^t\d+$/.test(chosen) && ![...state.now, ...done].some((x) => key(x) === chosen)
        ? await tasks({ task: chosen.slice(1) })
        : [];
  } catch {
    tag = "";
    state = { ...state, trouble: "The hub server does not answer. Run agent-hub open again." };
  }
  // After an update, but not under the hands of the user: letters outside a field are commands.
  if (renewed && !document.activeElement?.matches("input, textarea, select")) return location.reload();
  draw();
}

$("find").oninput = () => {
  find = $("find").value.trim();
  load();
};
$("find").onkeydown = (e) => {
  if (e.key === "Enter" && order()[0]) open(key(order()[0]));
};

// A new task: the text fills the fields that the user did not change.
async function prepare() {
  setup = await (await fetch("/api/start")).json();
  const names = (id, all) => $(id).replaceChildren(...all.map((name) => el("option", { value: name })));
  names(
    "projects",
    setup.projects.map((p) => p.name),
  );
  names("workspaces", setup.workspaces);
  if (!$("project").value) $("project").value = saved("project");
  fill();
  $("text").focus();
}
const named = (name) => setup.projects.find((p) => p.name === name.trim());
const team = () => $("new").elements.crew.value === "team";
const others = () =>
  $("also")
    .value.split(",")
    .map((name) => name.trim())
    .filter(Boolean);
function mentioned(text) {
  const plain = (name) => name.toLowerCase().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  let rest = text.toLowerCase();
  const places = [];
  // The longest name first: "shop" is not a second repository in "shop-api".
  for (const { name } of [...setup.projects].sort((a, b) => b.name.length - a.name.length)) {
    const at = rest.search(new RegExp(`(?<![\\w-])${plain(name)}(?![\\w-])`));
    if (at < 0) continue;
    places.push([at, name]);
    rest = rest.replaceAll(name.toLowerCase(), " ".repeat(name.length));
  }
  return places.sort((a, b) => a[0] - b[0]).map((place) => place[1]);
}
function short(text) {
  const line = text
    .trim()
    .split("\n")[0]
    .replace(/^[^:]{0,20}(team|команд[уа])[^:]{0,20}:\s*/i, "");
  return line.length <= 32 ? line : line.slice(0, 33).replace(/\s+\S*$/, "");
}
function fill() {
  if (!setup) return;
  const text = $("text").value,
    names = mentioned(text),
    set = (id, value) => {
      if (!touched.has(id)) $(id).value = value;
    };
  if (names.length) set("project", names[0]);
  set("also", names.filter((name) => name !== $("project").value).join(", "));
  if (!touched.has("crew"))
    $("new").elements.crew.value = /(?<!\p{L})(team|собери команду|команд[ау] агентов)(?!\p{L})/iu.test(text)
      ? "team"
      : "";
  const home = named($("project").value);
  set("workspace", (team() && short(text)) || home?.workspace || "");
  agents();
  explainPlan();
}
function agents() {
  const used = [$("project").value, ...others()].map(named).filter(Boolean),
    only = used.find((p) => setup.private.includes(p.space))?.space,
    to = only || used[0]?.space,
    was = touched.has("launch") ? $("launch").value : saved(`launch ${to || ""}`);
  const all = setup.launch
    .filter((l) => !only || l.split(" ")[1] === only)
    .sort((a, b) => (b.split(" ")[1] === to) - (a.split(" ")[1] === to));
  $("launch").replaceChildren(
    ...all.map((l) => {
      const [kind, account, router] = l.split(" ");
      return el(
        "option",
        { value: l, selected: l === was },
        `${kind[0].toUpperCase() + kind.slice(1)} ${account}${router ? ` · ${router.replace("router/", "")}` : ""}`,
      );
    }),
  );
}
// Says what Start does, or what is missing.
function explainPlan() {
  if (!setup) return;
  const place = $("workspace").value.trim(),
    unknown = [$("project").value, ...others()].find((name) => name.trim() && !named(name)),
    missing = !$("text").value.trim()
      ? "Write what must be done."
      : unknown
        ? `“${unknown.trim()}” is not in your project folders.`
        : !named($("project").value)
          ? "Select a repository."
          : "";
  $("new").querySelector(".go").disabled = !!missing;
  $("plan").textContent =
    missing ||
    `${$("launch").selectedOptions[0]?.text} starts in ${$("project").value}, in the ${
      !place || setup.workspaces.includes(place) ? "" : "new "
    }workspace “${place || named($("project").value).workspace}”.${team() ? " It leads the team." : ""}`;
}
$("text").value = saved("new");
$("new").oninput = (e) => {
  if (e.target.id === "text") saved("new", e.target.value);
  else touched.add(e.target.name || e.target.id);
  if (e.target.id === "launch" || e.target.id === "workspace") explainPlan();
  else fill();
};
$("add").onclick = () => open("new");
$("leave").onclick = leave;
$("new").onsubmit = async (e) => {
  e.preventDefault();
  const home = named($("project").value),
    begun = await post("begin", {
      text: $("text").value,
      project: home.path,
      also: others().map((name) => named(name).path),
      launch: $("launch").value,
      workspace: $("workspace").value,
      team: team(),
      autopilot: $("pilot").checked,
    });
  if (!begun) return;
  saved("project", home.name);
  saved(`launch ${home.space || ""}`, $("launch").value);
  saved("new", "");
  $("new").reset();
  $("text").value = "";
  touched.clear();
  open(`t${begun.task}`, true);
  note("Started. The agent takes the task when it is ready.");
};

addEventListener("keydown", (e) => {
  if (e.target.matches?.("input, textarea, select")) {
    if (e.key === "Escape") {
      if (e.target.id === "find") {
        find = e.target.value = "";
        load();
      }
      e.target.blur();
      draw(true);
    }
    if (e.key === "Enter" && e.metaKey && $("new").contains(e.target)) {
      e.preventDefault();
      $("new").requestSubmit();
    }
    return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const x = shown,
    all = order(),
    at = all.findIndex((y) => key(y) === chosen),
    go = (y) => y && open(key(y), true);
  if (/^[1-9]$/.test(e.key) && x && !sent) {
    const sections = [...document.querySelectorAll(".decide")],
      free = sections.findIndex((_, i) => !picks[chosen]?.[i]);
    sections[free]?.querySelectorAll(".options button")[e.key - 1]?.click();
  } else if (e.key === "Enter" && e.target === document.body) ($("next") || $("sendall"))?.click();
  else if (e.key === "j" || e.key === "ArrowDown") go(all[at + 1]);
  else if (e.key === "k" || e.key === "ArrowUp") go(all[at - 1]);
  else if (e.key === "r") document.querySelector("[data-say]")?.focus();
  else if (e.key === "e" && x?.needs === "question" && !sent) explain(x);
  else if (e.key === "a" && x?.id && !ended(x)) pilot(x);
  else if (e.key === "o" && x?.open) post("select", { session: x.session });
  else if (e.key === "/") $("find").focus();
  else if (e.key === "n") open("new");
  else if (e.key === "d") turn(tab === "now" ? "done" : "now");
  else if (e.key === "Escape" && (chosen === "new" || (narrow.matches && x))) leave();
  else return;
  e.preventDefault();
});
$("keys").append(
  ...[
    ["1 2", "answer"],
    ["r", "write"],
    ["a", "autopilot"],
    ["o", "terminal"],
    ["j k", "move"],
    ["/", "find"],
    ["n", "new"],
    ["d", "done"],
  ].map(([k, t]) => el("span", null, `${k} ${t}`)),
);
load().then(() => {
  const first = waits(space)[0];
  if (!chosen && first && !narrow.matches) open(key(first), true);
});
setInterval(load, 1500);
setInterval(tick, 1000);
