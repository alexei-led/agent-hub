const $ = (id) => document.getElementById(id);

// The log of the hub learns only codes from the page: never the text of a task.
const tell = (what, more) =>
  fetch("/api/log", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ what, ...more }),
  }).catch(() => {});
let faults = 0;
function fault(error, where) {
  if (faults++ < 5) tell("page.error", { name: error?.name, where });
}
addEventListener("error", (e) => fault(e.error, `page.js:${e.lineno}:${e.colno}`));
addEventListener("unhandledrejection", (e) => fault(e.reason, /page\.js:\d+:\d+/.exec(e.reason?.stack)?.[0]));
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
const button = (cls, run, ...inside) => el("button", { type: "button", class: cls, onclick: run }, ...inside);
const kbd = (name) => el("kbd", null, name);
const saved = (name, value) =>
  value === undefined ? localStorage.getItem(name) || "" : localStorage.setItem(name, value);
const narrow = matchMedia("(max-width: 820px)");
const touch = matchMedia("(pointer: coarse)");
const NOTHING = { tasks: [], total: 0, days: [], projects: [] };
const FOLDED = { pilot: true, waits: true, bare: true }; // the parts of the list that are closed at first
const DAY = 8, // finished tasks of a day before "Show more"
  DAYS = 14,
  UNDO = 10, // seconds to take a drop back
  STALE = 4 * 3600; // a session without a task that is this long idle
let state = {
    now: [],
    drafts: [],
    inputs: [],
    outbox: [],
    router: {},
    sessions: [],
    trouble: "",
    spaces: [],
    setups: [], // the agents that can continue a task
    private: [], // the accounts whose work no other account gets
    port: 0,
  },
  tag = "",
  loaded = 0, // when the server answered
  lost = false,
  renewed = false;
let tab = "now",
  space = saved("space"),
  find = "",
  limit = 50,
  project = "",
  failed = false,
  rows = NOTHING, // the results of a search, or the finished tasks
  other = [], // the selected task with all its messages
  got = "";
let chosen = location.hash.slice(1),
  shown = null,
  sent = null,
  dropping = "", // the task that the second click drops
  swapping = "", // the task for which the user selects a different agent
  seeks = { words: "", at: 0 }, // what the user typed there, and the selected line
  figures = null, // the numbers of the last days
  counted = { at: 0, space: "" },
  wrong = "", // the task for which the user writes what they expected
  picks = {},
  current = 0, // the decision that the keys select in
  asking = "", // the question of "picks" and "current"
  drawn = ["", ""],
  noteTimer;
const folds = JSON.parse(saved("folds") || "{}"),
  dayFolds = new Map(), // the days that the user opened or closed
  whole = new Set(); // the days that show all their tasks
let shownDays = DAYS,
  restorable = [], // the dropped tasks that "Undo" still takes back, the newest first
  closing = null; // the sessions that the second click closes
const drafts = JSON.parse(saved("drafts") || "{}");

const clock = (at) =>
  new Date(at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
const span = (s) => {
  const m = Math.max(0, Math.round(s / 60));
  return m < 1
    ? "<1 min"
    : m < 60
      ? `${m} min`
      : m < 1440
        ? `${Math.floor(m / 60)} h`
        : `${Math.floor(m / 1440)} d`;
};
const now = () => Date.now() / 1000;
const when = (at) => (at - now() > 72000 ? `${day(at)}, ${clock(at)}` : clock(at));
const day = (at) => new Date(at * 1000).toLocaleDateString([], { day: "numeric", month: "short" });
const ago = (at) => (at ? span(now() - at) : "");
const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const title = (word) => word[0].toUpperCase() + word.slice(1);
const PULL = /https:\/\/github\.com\/[^/\s]+\/([^/\s]+)\/pull\/(\d+)/g;
const oneLine = (text) =>
  (text || "")
    .replace(/\*\*|`/g, "")
    .replace(PULL, "$1 #$2")
    .split("\n")[0];

// What a task is.
const key = (x) => (x.id ? `t${x.id}` : `s${x.session}`);
const mine = (x) => !space || !x.space || x.space === space; // an unknown owner shows everywhere: no question stays hidden
const ended = (x) => x.state === "done" || x.state === "failed";
const stops = (x) => x.needs && !x.pick; // autopilot answers the others
const looksFinished = (x) => x.finished?.length > 0;
const who = (x) =>
  x.kind
    ? `${title(x.kind)} ${x.router.replace(/^router\//, "") || x.account}${x.helpers ? ` +${x.helpers}` : ""}`
    : x.agent
      ? title(x.agent)
      : "";
// The line of config.json that starts an agent, as a name.
const agentName = (launch) => {
  const [kind, account, router] = launch.split(" ");
  return launch && `${title(kind)} ${account}${router ? ` · ${router.replace("router/", "")}` : ""}`;
};
const FAULT = { limit: "Out of limit", signin: "Signed out", provider: "Provider error" };
// The user said that the same agent goes on after the end of the limit.
const later = (x) => (x.id && !x.needs && x.fault?.again) || 0;
const where = (x) => [x.repos.join(", "), who(x)].filter(Boolean).join(" · ");
const dropped = (x) => x.note === "You dropped this task.";
// Autopilot gave the last answer, and the agent works with it.
function decided(x) {
  if (!x.id || x.needs || ended(x)) return null;
  const last = x.messages?.findLast((m) => m.author === "user");
  return last?.kind === "autopilot" ? last : null;
}
const ONLY_USER = {
  deletion: "data is lost for good",
  cost: "it costs money",
  release: "users get a new version",
  message: "a person gets a message",
};
const leavesNow = (x) =>
  state.outbox.some((one) => !one.ended && one.parts.some((p) => p.do === "answer" && p.task === x.id));
const held = (x) =>
  x.autopilot && !leavesNow(x) && x.question && !x.pick
    ? x.question.guarded
      ? `The reason: ${ONLY_USER[x.question.guarded] || "the agent marked it for you"}.`
      : "Not every decision has a recommendation."
    : "";
const screenLines = (x) => (x.text || "").split("\n").filter((l) => l.trim() && !l.startsWith("①"));
const screenQuestion = (x) =>
  x.dialog ? screenLines(x).findLast((l) => l.endsWith("?")) : screenLines(x).at(-1);
// A dialog takes no text, and a new session has no agent that reads it.
const inTerminal = (x) => x.dialog || (x.id && !x.conversation);
function kind(x) {
  if (x.needs === "question") {
    const n = x.question.decisions.length;
    return x.pick ? "Autopilot" : n > 1 ? `${n} decisions` : "Decision";
  }
  if (x.needs === "terminal")
    return !inTerminal(x)
      ? "Question"
      : /\b(proceed|allow|permission|approve)\b/i.test(x.text)
        ? "Permission"
        : "Terminal";
  if (x.needs === "review") return "Review";
  if (x.needs === "fault") return FAULT[x.fault.why];
  if (ended(x)) return dropped(x) ? "Dropped" : x.state === "failed" ? "Failed" : x.needs ? "Result" : "Done";
  if (looksFinished(x)) return "Looks finished";
  if (x.needs) return x.needs === "closed" ? "Session closed" : "Stopped";
  if (decided(x)) return "Autopilot answered";
  if (later(x)) return "Waits for the limit";
  if (x.state === "waiting") return "Waiting";
  if (x.quiet) return `Quiet for ${ago(x.quiet)}`;
  return x.id || x.busy ? "Working" : "Idle";
}

// The list.
const fresh = (x) => decided(x) && now() - decided(x).at < 3600;
const urgent = (x) => stops(x) && x.needs !== "closed"; // a closed session waits for no answer
// The tasks of one workspace stay together.
function byPlace(tasks) {
  const places = tasks.map((x) => x.effort).filter((name, i, names) => name && names.indexOf(name) !== i);
  for (const x of tasks) x.place = places.includes(x.effort) ? x.effort : "";
  return tasks.sort(
    (a, b) => !a.place - !b.place || a.place.localeCompare(b.place) || b.helpers - a.helpers || a.id - b.id,
  );
}
// What waits for the user is first. "soon" is in the bar below the list, thus it moves nothing.
function groups() {
  const all = [...state.now, ...state.sessions].filter(mine),
    oldest = (a, b) => a.since - b.since,
    newest = (a, b) => b.since - a.since,
    stands = (x) => x.needs === "fault",
    rests = (x) => x.state === "waiting" || later(x) > 0,
    quiet = all.filter((x) => x.id && !x.needs && !fresh(x));
  return [
    ["soon", "Autopilot", all.filter((x) => x.pick)],
    [
      "call",
      "Needs you",
      all
        .filter((x) => urgent(x) && x.needs !== "result")
        .sort((a, b) => stands(b) - stands(a) || oldest(a, b)),
    ],
    ["results", "Results to read", all.filter((x) => x.needs === "result").sort(oldest)],
    ["closed", "Session closed", all.filter((x) => x.needs === "closed").sort(newest)],
    ["pilot", "Autopilot decided", all.filter(fresh).sort((a, b) => decided(b).at - decided(a).at)],
    ["work", "At work", byPlace(quiet.filter((x) => !rests(x)))],
    ["waits", "Waiting", byPlace(quiet.filter(rests))],
    ["bare", "No task", all.filter((x) => !x.id && !x.needs).sort(oldest)],
  ].filter((group) => group[2].length);
}
const folded = (id) => folds[id] ?? !!FOLDED[id];
// A closed part still shows the selected task.
const visible = ([id, , tasks]) =>
  id === "soon" || folded(id) ? tasks.filter((x) => key(x) === chosen) : tasks;
const waiting = () => groups().flatMap(([id, , all]) => (id === "call" || id === "results" ? all : []));
// A search finds the text. The state knows if an open task waits for the user.
const results = () =>
  rows.tasks.filter(mine).map((x) => ({ ...x, ...state.now.find((y) => y.id === x.id), found: x.found }));
// The days of Done. "want" is how many finished tasks the page must have to show this day.
function days() {
  let through = 0;
  return rows.days.slice(0, shownDays).map((d, i) => {
    const all = rows.tasks.filter((x) => x.day === d.day),
      open = dayFolds.get(d.day) ?? i === 0,
      max = whole.has(d.day) ? d.count : Math.min(DAY, d.count);
    through += d.count;
    return {
      ...d,
      open,
      shown: open ? all.slice(0, max) : all.filter((x) => key(x) === chosen),
      want: open ? through - d.count + max : 0,
    };
  });
}
// The rows on the screen, for the keys.
const order = () =>
  find ? results() : tab === "done" ? days().flatMap((d) => d.shown) : groups().flatMap(visible);
const redraw = () => {
  const focused = document.activeElement?.dataset.focus;
  drawn[0] = "";
  draw();
  if (focused) document.querySelector(`[data-focus="${focused}"]`)?.focus();
};

// Text from agents becomes nodes, never markup.
function inline(text) {
  const out = [];
  let at = 0;
  for (const m of text.matchAll(
    /`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:[^)\s]+)\)|https?:\/\/[^\s<>"')\]]*[^\s<>"')\].,;:!?]/g,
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

const found = (text) =>
  text
    .replace(/(^|\s)#+ |\*\*|`|\(Recommended\)/g, " ")
    .replace(/ :: /g, ": ")
    .replaceAll("\x03", "\x02")
    .split("\x02")
    .map((part, i) => (i % 2 ? el("mark", null, part) : part));
// tick() keeps this text up to date: "in 7 s".
const countdown = (x) => el("b", { class: "tick", "data-at": x.pick[1] });
function line(x) {
  if (x.found) return found(x.found);
  if (x.pick) return [`Answers “${oneLine(x.pick[0])}” `, countdown(x)];
  const answer = decided(x);
  if (answer) return `Chose “${oneLine(answer.text)}” at ${clock(answer.at)}. The agent continues.`;
  if (x.needs === "question") return x.question.decisions[0].question;
  if (x.needs === "terminal") return screenQuestion(x) || "The agent stopped and waits for you";
  if (x.needs === "review") return x.review;
  if (looksFinished(x)) return oneLine(x.finished[0]);
  if (x.needs === "fault") return "The agent stopped. Select who continues";
  if (later(x)) return `Continues at ${when(later(x))}`;
  if (x.needs === "silent") return "The agent stopped and gave no reason";
  if (x.needs === "closed") return "The session closed before the task was finished";
  return (
    oneLine(x.note || x.plan?.[x.step - 1] || x.stage) || (x.id ? "Starts" : x.busy ? "Works now" : "No task")
  );
}
function age(x) {
  if (x.pick) return "";
  if (x.id && ended(x) && !x.needs) return now() - x.since < 86400 ? clock(x.since) : day(x.since);
  return ago(decided(x)?.at || x.since);
}
function row(x, compact) {
  const auto = x.pick || decided(x);
  const main = el(
    "button",
    { type: "button", class: "row", "aria-current": `${key(x) === chosen}`, onclick: () => open(key(x)) },
    el("strong", null, x.title),
    el("small", { class: urgent(x) ? "call" : "dim" }, age(x)),
    el("span", { class: "why" }, line(x)),
    el(
      "span",
      { class: "meta" },
      el(
        "b",
        {
          class:
            x.needs === "fault"
              ? "halt"
              : auto
                ? "pilot"
                : urgent(x) || x.quiet
                  ? "call"
                  : looksFinished(x)
                    ? "good"
                    : "",
        },
        kind(x),
      ),
      x.needs === "question" && !x.open && !state.trouble && el("span", null, "Session closed"),
      x.autopilot > 0 && !ended(x) && !auto && el("span", { class: "on" }, "Autopilot on"),
      el("span", null, where(x)),
    ),
  );
  if (compact) main.classList.add("compact");
  if (aimed(x)) main.classList.add("aim");
  const can = actions(x);
  return can.length ? el("div", null, main, el("div", { class: "acts" }, can)) : main;
}
// What the user can do with a row, without opening the task.
function actions(x) {
  // The row below moves up under the pointer, thus the second click of a double click must do nothing.
  const act = (text, run, cls = "") =>
    el(
      "button",
      {
        type: "button",
        class: `plain ${cls}`,
        "aria-label": `${text}: ${x.title}`,
        onclick: (e) => e.detail > 1 || run(),
      },
      text,
    );
  if (!x.id)
    return x.agent && !x.busy && !x.needs ? [act("Track", () => track(x)), act("Close", () => shut(x))] : [];
  if (ended(x) || x.open || state.trouble) return [];
  return [
    x.needs === "closed" && x.launch && !looksFinished(x) && act("Continue", () => goOn(x)),
    looksFinished(x)
      ? act("Mark as done", () => post("dismiss", { task: x.id, done: true }))
      : act("Drop", () => dropNow(x), "bad"),
  ].filter(Boolean);
}
// The text at the bottom has something for this task.
const aimed = (x) => !!x.id && pieces.some((p) => p.to === "task" && p.task === x.id);
const heading = (cls, text, n, more) =>
  el("h2", { class: cls }, el("span", null, text, n != null && el("b", null, ` ${n}`)), more);
const fold = (id, open, toggle, name, n) =>
  el(
    "button",
    { type: "button", class: "fold", "data-focus": id, "aria-expanded": `${open}`, onclick: toggle },
    el("span", { "aria-hidden": "true" }, open ? "▾ " : "▸ "),
    `${name} `,
    el("b", null, String(n)),
  );
const clean = (x) =>
  x.needs === "result" &&
  x.state === "done" &&
  !x.stays &&
  x.left?.length > 0 &&
  x.left.every(([, good]) => good);
async function closeAll(all) {
  for (const x of all) if (!(await post("close", { task: x.id }))) return;
  note(`${count(all.length, "result")} moved to Done.`);
}
// Closes the sessions that are long idle and have no task. The first click only names how many.
function staleLink(tasks) {
  const stale = tasks.filter((x) => x.agent && !x.busy && x.since && now() - x.since > STALE),
    named = stale.filter((x) => closing?.includes(key(x)));
  if (!named.length) closing = null;
  if (!stale.length) return null;
  const set = (value) => () => {
    closing = value;
    if (value) folds.bare = false; // the user sees which sessions these are
    redraw();
  };
  const link = (cls, focus, run, text) =>
    el(
      "button",
      { type: "button", class: cls, "data-focus": focus, onclick: (e) => e.detail > 1 || run() },
      text,
    );
  if (!closing)
    return link("link", "stale", set(stale.map(key)), `Close ${stale.length} idle > ${STALE / 3600} h`);
  // "Keep" is last, where the first link was. It also gets the focus: a held Enter must not confirm.
  return el(
    "span",
    { class: "confirm" },
    link("link bad", null, () => closeStale(named), `Close ${count(named.length, "session")}`),
    link("link", "stale", set(null), "Keep"),
  );
}
async function closeStale(all) {
  closing = null;
  // A session that the hub refuses must not hold back the others. post() says why.
  let n = 0;
  for (const x of all) if (await post("shut", { session: x.session })) n++;
  if (n === all.length) note(`Closed ${count(n, "session")}. You can undo this in agterm for a short time.`);
  redraw();
}
const shownDrafts = () =>
  (state.drafts || []).filter((x) => mine(x) && !(speech && x.files?.includes(speech.file)));
function draftRow(d) {
  const text = oneLine(d.text) || (d.files.every(sound) ? "Voice note without text" : "Image"),
    repository = d.project.split("/").pop();
  return el(
    "div",
    null,
    el(
      "button",
      {
        type: "button",
        class: "row",
        onclick: () =>
          compose({ hub: d.id, text: d.text, project: d.project, space: d.space, files: d.files }),
      },
      el("strong", null, text),
      el("small", { class: "dim" }, ago(d.at)),
      el(
        "span",
        { class: "meta" },
        el("b", null, d.author ? `Written by ${title(d.author)}` : "Draft"),
        repository && el("span", null, repository),
        d.files.length > 0 && el("span", null, count(d.files.length, "file")),
      ),
    ),
    el(
      "div",
      { class: "acts" },
      el(
        "button",
        {
          type: "button",
          class: "plain bad",
          "aria-label": `Delete draft: ${text}`,
          onclick: (e) => e.detail > 1 || post("draft", { draft: d.id, delete: true }),
        },
        "Delete",
      ),
    ),
  );
}
function openRows() {
  const all = groups(),
    texts = shownDrafts();
  if (!state.now.length && !state.sessions.length && !texts.length)
    return [
      el(
        "div",
        { class: "calm" },
        el("strong", null, "No tasks yet"),
        el(
          "p",
          { class: "dim" },
          "Write at the bottom what must be done, or tell an agent: track this work in agent-hub.",
        ),
      ),
    ];
  const work = all.find((group) => group[0] === "work")?.[2].length;
  return [
    !waiting().length &&
      el(
        "div",
        { class: "calm" },
        el("strong", null, "Nothing needs you"),
        work && el("p", { class: "dim" }, `${count(work, "task")} at work.`),
      ),
    texts.length > 0 && heading("", "Drafts", texts.length),
    ...texts.map(draftRow),
    ...all
      .filter(([id]) => id !== "soon")
      .flatMap((group) => {
        const [id, name, tasks] = group,
          done = id === "results" ? tasks.filter(clean) : [],
          more =
            done.length > 0
              ? el(
                  "button",
                  {
                    type: "button",
                    class: "link",
                    title: "Their sessions close too. The results stay in Done.",
                    onclick: () => closeAll(done),
                  },
                  `Move ${done.length} clean to Done`,
                )
              : id === "bare" && staleLink(tasks),
          toggle = () => {
            folds[id] = !folded(id);
            saved("folds", JSON.stringify(folds));
            redraw();
          };
        let place = "";
        return [
          // What needs the user cannot be closed.
          id === "call"
            ? heading(id, name, tasks.length)
            : heading(id, fold(id, !folded(id), toggle, name, tasks.length), null, more),
          ...visible(group).flatMap((x) => {
            const next = (id === "work" || id === "waits") && x.place !== place && (x.place || "Other");
            place = x.place;
            return [next && el("h3", null, next), row(x, !["call", "results", "pilot"].includes(id))];
          }),
        ];
      }),
  ];
}
function dayName(iso) {
  const at = new Date(`${iso}T00:00`),
    back = Math.round((new Date().setHours(0, 0, 0, 0) - at) / 86400000);
  if (back === 0 || back === 1) return back ? "Yesterday" : "Today";
  const year = at.getFullYear() === new Date().getFullYear() ? undefined : "numeric";
  return at.toLocaleDateString("en", { weekday: "short", day: "numeric", month: "short", year });
}
const again = (set) => {
  set();
  closing = null;
  limit = 50;
  shownDays = DAYS;
  load();
};
function doneRows() {
  const all = days(),
    want = Math.max(0, ...all.map((d) => d.want));
  // The server gives the newest tasks up to a limit: an open day further back needs a larger one.
  if (want > limit) {
    limit = want;
    load();
  }
  const name = (path) => path.split("/").pop();
  return [
    el(
      "div",
      { class: "tools" },
      el(
        "select",
        { "aria-label": "Project", onchange: (e) => again(() => (project = e.target.value)) },
        el("option", { value: "" }, "All projects"),
        rows.projects
          .toSorted((a, b) => name(a).localeCompare(name(b)))
          .map((path) => el("option", { value: path, selected: path === project }, name(path))),
      ),
      el(
        "div",
        { class: "seg" },
        ["All", "Failed or dropped"].map((text, i) =>
          el(
            "button",
            {
              type: "button",
              "aria-pressed": `${failed === !!i}`,
              onclick: () => again(() => (failed = !!i)),
            },
            text,
          ),
        ),
      ),
    ),
    ...all.flatMap((d) => {
      const toggle = () => {
        dayFolds.set(d.day, !d.open);
        redraw();
      };
      const rest = d.count - DAY;
      return [
        heading(
          "",
          fold(d.day, d.open, toggle, dayName(d.day), d.count),
          null,
          d.failed > 0 && el("small", { class: "bad" }, `${d.failed} failed`),
        ),
        ...d.shown.map((x) => row(x, true)),
        d.open &&
          rest > 0 &&
          !whole.has(d.day) &&
          button(
            "link more",
            () => {
              whole.add(d.day);
              redraw();
            },
            `Show ${rest} more`,
          ),
      ];
    }),
    !rows.days.length && el("p", { class: "calm dim" }, "No finished tasks here."),
    rows.days.length > shownDays &&
      button(
        "plain more",
        () => {
          shownDays += DAYS;
          redraw();
        },
        "Show older days",
      ),
  ];
}
function foundRows() {
  const all = order();
  return [
    heading(
      "",
      `${all.length < 30 ? "" : "First "}${count(all.length, "result")} for “${find}”`,
      null,
      button("link", clearFind, "Clear ", kbd("Esc")),
    ),
    ...all.map((x) => row(x)),
    !all.length && el("p", { class: "calm dim" }, "No task has all these words."),
  ];
}
function drawList() {
  const pressed = (id, all, value, set) =>
    $(id).replaceChildren(
      ...all.map(([v, text]) =>
        el("button", { type: "button", "aria-pressed": `${v === value}`, onclick: () => set(v) }, text),
      ),
    );
  pressed(
    "spaces",
    ["", ...state.spaces].map((name) => [name, name ? title(name) : "All"]),
    space,
    (name) => {
      saved("space", name);
      again(() => (space = name));
    },
  );
  $("spaces").hidden = state.spaces.length < 2;
  pressed(
    "tabs",
    [
      ["now", "Open"],
      ["done", "Done"],
      ["numbers", "Numbers"],
    ],
    find ? "" : chosen === "numbers" ? "numbers" : tab,
    (to) => (to === "numbers" ? open("numbers") : turn(to)),
  );
  $("list").replaceChildren(
    ...(find ? foundRows() : tab === "done" ? doneRows() : openRows()).flat().filter(Boolean),
  );
  drawBar();
  const today = figures?.days.at(-1);
  $("pulse").hidden = !today;
  if (today)
    $("pulse").replaceChildren(
      el(
        "span",
        null,
        "Today ",
        el("b", null, `${today.done}`),
        " done · ",
        el("b", null, `${today.merged}`),
        " merged",
      ),
      (figures.limits > 0 && el("span", null, `${span(figures.lost)} lost to limits this week`)) || "",
    );
  const on = state.now.filter((x) => x.autopilot && !ended(x)).length;
  $("version").textContent =
    `${on ? `Autopilot on in ${count(on, "task")} · ` : ""}agent-hub ${state.version || ""}`;
}

// Below the list: what has little time, the countdown of autopilot and "Undo".
function drawBar() {
  const line = (inside, id, name, run, label) =>
    el(
      "div",
      { class: "pending", role: "status" },
      inside,
      el("button", { type: "button", id, class: "stop", "aria-label": label, onclick: run }, name),
    );
  $("bar").replaceChildren(
    ...state.now
      .filter((x) => x.pick && mine(x))
      .map((x) =>
        line(
          button(
            "say",
            () => open(key(x)),
            el("span", null, `Answers “${oneLine(x.pick[0])}” `, countdown(x)),
            el("small", { class: "dim" }, x.title),
          ),
          null,
          "Stop",
          () => pilot(x),
          `Stop autopilot: ${x.title}`,
        ),
      ),
    ...restorable.map((drop, i) =>
      line(
        el("span", { class: "say" }, `Dropped “${drop.title}”`),
        i ? null : "restore",
        "Undo",
        () => restore(drop),
        `Undo the drop: ${drop.title}`,
      ),
    ),
  );
}
function forget(drop) {
  clearTimeout(drop.timer);
  restorable = restorable.filter((other) => other !== drop);
  redraw();
}
const dropNow = (x) =>
  once(x, async () => {
    if (!(await post("dismiss", { task: x.id }))) return;
    const drop = { id: x.id, title: x.title };
    drop.timer = setTimeout(() => forget(drop), UNDO * 1000);
    restorable.unshift(drop);
    redraw();
  });
async function restore(drop) {
  if (!restorable.includes(drop)) return;
  forget(drop);
  await post("restore", { task: drop.id });
  redraw();
}
const shut = (x) =>
  once(x, async () => {
    if (await post("shut", { session: x.session }))
      note(`Closed “${x.title}”. You can undo this in agterm for a short time.`);
  });

// One task.
const NAMES = {
  working: "agent works",
  asking: "waits for you",
  past: "waited for you",
  waiting: "waits for someone else",
  quiet: "silent",
  fault: "stopped by the provider",
};
const stopped = (x, from, to) => (x.stops || []).some((stop) => stop.at < to && (stop.ended || now()) > from);
function strip(x) {
  const end = now(),
    from = Math.max(end - 12 * 3600, Math.min(x.created, end - 1800)),
    sum = {};
  const bars = (x.changes || []).map((c, i, all) => {
    const last = i === all.length - 1,
      to = last ? end : all[i + 1].at,
      begin = Math.max(c.at, from);
    const state =
        last && x.needs === "closed" ? "quiet" : last && x.needs === "terminal" ? "asking" : c.state,
      kind =
        state === "asking" && !last ? "past" : state === "quiet" && stopped(x, c.at, to) ? "fault" : state;
    if (to <= from || !NAMES[kind]) return null;
    sum[kind] = (sum[kind] || 0) + to - begin;
    const bar = el("i", {
      class: kind,
      title: `${NAMES[kind]}, ${clock(c.at)} to ${last ? "now" : clock(to)}`,
    });
    bar.style.left = `${((begin - from) / (end - from)) * 100}%`;
    bar.style.width = `max(2px, calc(${((to - begin) / (end - from)) * 100}% - 1px))`;
    return bar;
  });
  return [
    el("div", { class: "strip" }, bars),
    el(
      "div",
      { class: "legend" },
      Object.keys(sum).map((k) => el("span", null, el("i", { class: k }), `${NAMES[k]} ${span(sum[k])}`)),
    ),
  ];
}
const card = (cls, head, ...inside) =>
  el("section", { class: `card ${cls}` }, head && el("p", { class: "head" }, head), ...inside);
const h2 = (text) => el("h2", null, text);
const options = (...all) => el("div", { class: "options" }, all);
// n is the key that selects this answer.
const option = (n, text, why, run, { primary, pressed, recommended } = {}) =>
  el(
    "button",
    {
      type: "button",
      class: `opt${primary ? " primary" : ""}`,
      "aria-pressed": pressed == null ? null : `${pressed}`,
      onclick: run,
    },
    el("span", { class: "num" }, String(n)),
    el("strong", null, text, recommended && el("em", null, "Recommended")),
    why && el("small", null, inline(why)),
  );
// A page on an iPhone or a second Mac comes through a different port.
const onMac = () => `${state.port}` === location.port;
// The microphone. The hub records on its Mac, so there is one recording at a time: speech.
// phase: wait, record, text (from the sound), correct (by Claude), done.
let speech = null;
const speaks = (into) => speech?.into === into && ["wait", "record", "text"].includes(speech.phase);
const fieldOf = (into) =>
  into === "new" ? $("text") : document.querySelector(`[data-draft="${CSS.escape(into)}"]`);
const written = (into) => (into === "new" ? $("text").value : drafts[into] || "");
function writeIn(into, text) {
  const field = fieldOf(into);
  if (field) field.value = text;
  if (into === "new") {
    if (!report) saved("new", text);
    hold();
    drawLine();
    if (!picker) fill(); // the user writes in the search field of a list
  } else {
    drafts[into] = text;
    saved("drafts", JSON.stringify(drafts));
  }
}
const SIGN = {
  mic: "M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0zM5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21",
  stop: "M8 8h8v8H8z",
};
function sign(name) {
  const make = (tag) => document.createElementNS("http://www.w3.org/2000/svg", tag),
    svg = make("svg"),
    path = make("path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", SIGN[name]);
  svg.append(path);
  return svg;
}
// What stands next to the button in each phase.
function voiceParts(mine, into) {
  const say = (words, works) => el("span", { class: `say${works ? " works" : ""}`, role: "status" }, words);
  switch (mine?.phase) {
    case "wait":
      return [say("Opens the microphone", true)];
    case "record":
      return [
        el("span", { class: "wave", "aria-hidden": "true" }, ...mine.levels.map(() => el("i"))),
        el("span", { class: "clock" }),
        button("link", () => finishSpeech(true), "Cancel"),
      ];
    case "text":
      return [say("Makes text on this Mac", true)];
    case "correct":
      return [say("Claude corrects names and removes “um”", true)];
    case "done":
      return [
        say(mine.spoken ? "This is what you said." : "Corrected words have a mark."),
        button("link", spokenOrNot, mine.spoken ? "Corrected" : "As spoken"),
      ];
    default:
      return into === "new"
        ? [say(solo() ? "Push, speak, push again." : "Say a correction, or more work.")]
        : [];
  }
}
// x is the task of an answer, and nothing for a new task.
function voiceBar(node, into, x) {
  const mine = speech?.into === into ? speech : null,
    on = mine?.phase === "record";
  // A report of a fault has no draft in the hub that could keep the recording.
  node.hidden = !onMac() || (into === "new" && !!report && !report.hub);
  node.classList.toggle("active", !!mine);
  node.replaceChildren(
    el(
      "button",
      {
        type: "button",
        class: `mic${on ? " on" : ""}`,
        "aria-label": on ? "Stop, and make the text" : "Speak",
        title: on ? "Stop" : "Speak",
        disabled: !on && !!speech && speaks(speech.into),
        onclick: () => (on ? finishSpeech() : speak(into, x)),
      },
      sign(on ? "stop" : "mic"),
    ),
    ...voiceParts(mine, into),
  );
  if (on) wave(node);
}
function drawVoice() {
  for (const node of document.querySelectorAll("[data-voice]")) voiceBar(node, node.dataset.voice, node.task);
  for (const node of document.querySelectorAll(".ink")) ink(node);
}
function wave(node = document.querySelector(".mic.on")?.parentNode) {
  if (!node) return;
  const seconds = Math.floor((Date.now() - speech.since) / 1000);
  node.querySelector(".clock").textContent =
    `${Math.floor(seconds / 60)}:${`${seconds % 60}`.padStart(2, "0")}`;
  node.querySelectorAll(".wave i").forEach((bar, i) => {
    bar.style.height = `${Math.min(100, Math.max(8, (speech.levels[i] + 55) * 2))}%`; // from -55 dB
  });
}
function speakNew() {
  if (speech && speaks(speech.into)) return;
  compose();
  speak("new");
}
async function speak(into, x) {
  if ((speech && speaks(speech.into)) || (into === "new" && (locked() || (report && !report.hub) || apart())))
    return;
  const mine = { into, x, report, phase: "wait", levels: Array(40).fill(-60) };
  speech = mine;
  if (x) decide(x); // autopilot must not answer while the user speaks
  drawVoice();
  if (into === "new" && !setup) {
    await choosing; // the draft of the recording needs the repository in the window
    if (!shows(mine)) {
      speech = null;
      return drawVoice();
    }
  }
  if (into === "new") rejoin(); // more words, or a correction: the router reads all of it again
  const started = await post("listen", whose(x));
  if (started) Object.assign(mine, { phase: "record", since: Date.now(), file: started.file });
  else speech = null;
  if (into === "new" && !picker) fill();
  drawVoice();
  while (speech === mine && mine.phase === "record") {
    if (!shows(mine)) return finishSpeech();
    if (document.hidden && x) load(); // for draw(): a question can come
    try {
      const { on, level } = await (await fetch(`/api/level?file=${mine.file}`)).json();
      if (!on) return finishSpeech(); // the longest time is over
      mine.levels = [...mine.levels.slice(1), level];
      if (speech === mine && mine.phase === "record") wave();
    } catch {
      // Without a page that asks, the hub makes a draft from the recording.
    }
    await new Promise((done) => setTimeout(done, 100));
  }
}
async function finishSpeech(cancel = false) {
  const mine = speech;
  if (mine?.phase !== "record") return;
  mine.phase = "text";
  drawVoice();
  const { into, x, file } = mine,
    got = await post("heard", { file, cancel }),
    here = shows(mine),
    taken = got && !cancel && here && (got.text || into === "new");
  speech = null;
  if (taken) {
    if (into === "new") setFiles([...attached, file]);
    if (got.fault) note(got.fault);
  } else if (got && !cancel) {
    note(got.fault ? `${got.fault}. The voice note is in Drafts.` : "What you said is in Drafts.");
  }
  const corrected = taken && got.text && correct(mine, got.text); // the text as spoken is in the field now
  if (taken) took(mine, got);
  if (here && !x && !picker) $("text").focus();
  await corrected;
  if (into === "new" && !picker) fill();
  drawVoice();
  const same = [mine.said, mine.clean].includes($("text").value); // the user did not write in the meantime
  if (taken && got.text && into === "new" && shows(mine) && same && solo() && !routing && asksAlone())
    askRouter();
}
// The hub has its own draft of the recording until the text is safe: here, or in the draft in the window.
async function took({ into, file }, { draft, text }) {
  const found = into === "new" && report;
  if (found) {
    const now = { text: $("text").value, files: attached };
    const { hub, project } = found,
      order = { draft: hub, ...now, seen: found.files, base: found.text, project, space: placedOwner() },
      kept = await post("draft", order);
    if (!kept) return;
    Object.assign(found, now, kept.moved ? { hub: kept.moved, files: kept.files } : {});
    if (kept.moved) {
      release(hub);
      if (report === found) attached = kept.files;
    }
    hold();
  }
  // Another page can have written in the draft of the recording. Then it stays.
  post("draft", { draft, delete: true, keep: into === "new", base: text || "", files: [file] });
}
// The user can close the window, open it above an answer, or go to a different task at any time.
const shows = (mine) =>
  mine.into === "new" ? $("new").open && report === mine.report : !$("new").open && !!fieldOf(mine.into);
// First the text as spoken, and some seconds later the corrected one, if the user did not change it.
async function correct(mine, said) {
  const { into, x } = mine,
    before = written(into).trimEnd(),
    put = (words) => (before ? `${before}\n${words}` : words);
  speech = Object.assign(mine, { phase: "correct", said: put(said), at: before ? before.length + 1 : 0 });
  writeIn(into, mine.said);
  drawVoice();
  const got = await post("correct", { text: said, ...whose(x) });
  if (speech !== mine) return;
  speech = null;
  if (got?.fault) note(`${got.fault}. You see it as spoken.`);
  if (!got?.text || got.text === said || written(into) !== mine.said) return;
  if (into === "new" && report !== mine.report) return;
  speech = Object.assign(mine, { phase: "done", clean: put(got.text) });
  writeIn(into, mine.clean);
}
// The words go to the account that also gets the text: of the task, or of the agent in the window.
function whose(x) {
  if (x) return x.id ? { task: x.id } : { session: x.session };
  if (!setup) return { account: "", draft: report?.hub };
  const g = guess();
  // In the view of a private account, a text without a repository is its work.
  if (!report?.space && !g.told && setup.private.includes(space))
    return { account: space, space, draft: report?.hub };
  return { account: g.launch.split(" ")[1] || "", ...places(g), draft: report?.hub };
}
function spokenOrNot() {
  if (speech.into === "new") {
    if (apart()) return;
    rejoin();
  }
  speech.spoken = !speech.spoken;
  writeIn(speech.into, speech.spoken ? speech.said : speech.clean);
  drawVoice();
}
// After a change by the user, the marks are not correct any more, and a correction comes too late.
function changed(into) {
  if (speech?.into !== into || speaks(into)) return;
  speech = null;
  drawVoice();
}
// A field cannot show marks, so they are behind it, below the same words.
function ink(node) {
  const field = node.querySelector("textarea"),
    into = field.dataset.draft || "new",
    marks = node.querySelector(".marks"),
    shows = speech?.into === into && speech.phase === "done" && !speech.spoken,
    follow = () => {
      marks.scrollTop = field.scrollTop;
    };
  marks.replaceChildren(...(shows ? marked(speech.said, speech.clean, speech.at) : []));
  field.onscroll = follow;
  follow();
}
function marked(said, clean, at) {
  const bare = (word) => word.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, ""),
    old = said.slice(at).split(/\s+/).map(bare),
    parts = clean.slice(at).split(/(\s+)/),
    words = parts.filter((_, i) => i % 2 === 0).map(bare),
    same = Array.from({ length: old.length + 1 }, () => Array(words.length + 1).fill(0));
  for (let i = old.length - 1; i >= 0; i--)
    for (let j = words.length - 1; j >= 0; j--)
      same[i][j] = old[i] === words[j] ? same[i + 1][j + 1] + 1 : Math.max(same[i + 1][j], same[i][j + 1]);
  const out = [clean.slice(0, at)];
  let i = 0;
  words.forEach((word, j) => {
    while (i < old.length && old[i] !== word && same[i + 1][j] >= same[i][j + 1]) i++;
    const kept = i < old.length && old[i] === word;
    if (kept) i++;
    out.push(kept ? parts[j * 2] : el("mark", null, parts[j * 2]), parts[j * 2 + 1] || "");
  });
  return out;
}
const canWrite = (x) =>
  x.id ? (x.reachable && !x.dialog) || (!x.open && x.launch) : x.agent && !x.busy && !x.dialog;
// says: what goes out for the text in the field.
function write(x, placeholder, i = 0, take = null, says = null) {
  if (!canWrite(x)) return null;
  const draft = `${key(x)}/${i}`,
    hint = says && el("p", { class: "after", role: "status" }, says(drafts[draft] || ""));
  const field = el(
    "textarea",
    {
      rows: 1,
      "data-say": i,
      "data-draft": draft,
      "aria-label": placeholder,
      placeholder,
      oninput: () => {
        drafts[draft] = field.value;
        saved("drafts", JSON.stringify(drafts));
        changed(draft);
        decide(x);
        hint?.replaceChildren(...says(field.value));
      },
      onkeydown: (e) => {
        if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
        e.preventDefault();
        e.target.form.requestSubmit();
      },
    },
    drafts[draft] || "",
  );
  const send = (e) => {
    e.preventDefault();
    if (speaks(draft)) return;
    changed(draft);
    if (field.value.trim()) (take || ((text) => reply(x, { text, typed: true })))(field.value);
  };
  const inked = el("div", { class: "ink" }, el("div", { class: "marks", "aria-hidden": "true" }), field),
    voice = el("div", { class: "voice", "data-voice": draft });
  voice.task = x;
  voiceBar(voice, draft, x);
  ink(inked);
  const form = el(
    "form",
    { class: "own", onsubmit: send },
    inked,
    voice,
    el("button", { class: "plain send" }, take && x.question?.decisions.length > 1 ? "Use" : "Send"),
  );
  return hint ? el("div", { class: "says" }, form, hint) : form;
}
// The hub can select a session only on its Mac. agterm on an iPhone does not follow, and takes no links.
async function reveal({ session }) {
  const opened = await post("select", { session });
  if (opened && !onMac())
    note(`It is open on the Mac. Here, go back to the list of agterm and open “${opened.name}”.`, 12000);
}
const goOn = (x) => finish(x, "continue", "A new session starts.");
const track = (x) =>
  once(
    x,
    async () => (await post("track", { session: x.session })) && stay(x, "The agent opens a task now."),
  );
const askHere = (x, n) =>
  x.id
    ? option(n, "Ask me here", "The agent asks the same question again, with answers to select.", () =>
        reply(x, { text: ASK_HERE }),
      )
    : x.agent &&
      !x.busy &&
      option(
        n,
        "Track this session",
        "The agent opens a task for its work. Then you answer its questions here.",
        () => track(x),
      );

function sentCard(x) {
  const next = waiting().find((y) => key(y) !== key(x));
  return card(
    "",
    "",
    el(
      "p",
      { class: "sentline" },
      el("span", null, sent.text),
      sent.undo &&
        Date.now() < sent.until &&
        el("button", { type: "button", id: "undo", class: "inline", onclick: sent.undo }, "Undo ", kbd("u")),
    ),
    next
      ? el(
          "button",
          { type: "button", id: "next", class: "next", onclick: () => open(key(next)) },
          el("span", null, `Next: ${next.title}`),
          el("small", null, `${kind(next)} `, kbd("Enter")),
        )
      : el("strong", null, "Nothing else needs you"),
  );
}
function pilotCard(x) {
  if (x.pick)
    return el(
      "div",
      { class: "pilotbox", role: "status" },
      el(
        "div",
        null,
        el("strong", null, "Autopilot answers ", countdown(x)),
        el("span", null, `It takes “${x.pick[0]}”. Then the agent continues.`),
        el("i", { class: "drain", "data-end": x.pick[1] }),
      ),
      button("go", () => pilot(x), "Stop, I decide ", kbd("a")),
    );
  return (
    held(x) &&
    el(
      "div",
      { class: "pilotbox held" },
      el(
        "div",
        null,
        el("strong", null, "Autopilot is on, but this one is yours."),
        el("span", null, held(x)),
      ),
    )
  );
}
function questionCard(x, head) {
  // An answer to the question before must not become an answer to this one.
  if (asking !== `${key(x)}/${x.question.id}`) {
    asking = `${key(x)}/${x.question.id}`;
    current = 0;
  }
  picks[asking] ||= [];
  const all = x.question.decisions,
    many = all.length > 1,
    chosenHere = picks[asking],
    n = all.filter((_, i) => chosenHere[i]).length,
    easy = all.every((d) => d.options.some((o) => o.pick));
  const take = (i, text) => {
    if (!many) return reply(x, { text, undo: true, typed: true });
    decide(x);
    chosenHere[i] = text;
    const left = all.findIndex((_, j) => !chosenHere[j]);
    current = left < 0 ? all.length : left;
    drawTask();
  };
  return card(
    x.pick ? "" : "you",
    !x.pick && (many ? `${head} · ${n} of ${all.length} selected` : head),
    pilotCard(x),
    all.map((d, i) => {
      if (many && chosenHere[i] && i !== current)
        return el(
          "div",
          { class: "answered" },
          el("span", null, `✓ ${d.question}`),
          el("b", null, chosenHere[i]),
          button(
            "link",
            () => {
              current = i;
              drawTask();
            },
            "Change",
          ),
        );
      return el(
        "div",
        { class: `decision${i === current ? " current" : ""}` },
        many && el("small", { class: "dim" }, `Decision ${i + 1} of ${all.length}`),
        h2(d.question),
        d.context && markdown(d.context),
        options(
          d.options.map((o, j) =>
            option(j + 1, o.text, o.why, () => take(i, o.text), {
              recommended: o.pick,
              pressed: many ? chosenHere[i] === o.text : null,
            }),
          ),
        ),
        write(
          x,
          d.options.length ? "Your own answer, or “1, but …”" : "Your own answer",
          i,
          (text) => take(i, own(d, text).join(", ")),
          (text) => {
            const [chose, words] = own(d, text);
            return words === undefined
              ? []
              : ["Sends: ", el("b", null, chose), words && ` and your words “${words}”`].filter(Boolean);
          },
        ),
      );
    }),
    many && canWrite(x) && more(x),
    el(
      "div",
      { class: "actions" },
      many &&
        el(
          "button",
          {
            type: "button",
            id: "sendall",
            class: "go",
            disabled: n < all.length,
            onclick: () =>
              reply(x, { answers: chosenHere, more: drafts[`${key(x)}/more`] || "", undo: true }),
          },
          `Send ${all.length} answers `,
          kbd("Enter"),
        ),
      many &&
        easy &&
        n < all.length &&
        button(
          "plain",
          () => {
            decide(x);
            for (const [i, d] of all.entries()) chosenHere[i] ||= d.options.find((o) => o.pick).text;
            current = all.length;
            drawTask();
          },
          "Select all recommended",
        ),
      x.reachable && button("link", () => explain(x), "Explain it simply ", kbd("e")),
    ),
    el(
      "p",
      { class: "after" },
      x.open
        ? "The agent gets your answer and continues. You can undo for 3 s."
        : "The session is closed. A new session starts with your answer.",
    ),
    !x.autopilot &&
      easy &&
      !x.question.guarded &&
      el(
        "p",
        { class: "after" },
        "Autopilot is off. ",
        button("inline", () => pilot(x), "Turn it on for this task"),
        " to take the recommended answers after 10 s. This includes this question.",
      ),
  );
}
// "1, but keep it small" is the first answer with words of the user. "3 files only" is an own answer.
const WITH =
  /^(\d)(?:$|[.,:;)]+(?!\d)\s*|\s+(?=(?:but|and|with|also|only|plus|если|но|и|а|только)(?!\p{L}|\s+\d)))/iu;
function own(d, text) {
  const said = text.trim(),
    found = WITH.exec(said),
    chose = found && d.options[found[1] - 1];
  return chose ? [chose.text, said.slice(found[0].length)].filter((part, i) => !i || part) : [said];
}
// Words for all the answers of a question with some decisions. They go out with the answers.
function more(x) {
  const draft = `${key(x)}/more`;
  return area(
    draft,
    "Add your words to these answers (optional)",
    () => $("sendall")?.click(),
    () => decide(x),
  );
}
function area(draft, placeholder, enter, input) {
  const field = el(
    "textarea",
    {
      rows: 1,
      "data-keep": true,
      "aria-label": placeholder,
      placeholder,
      oninput: () => {
        drafts[draft] = field.value;
        saved("drafts", JSON.stringify(drafts));
        input?.();
      },
      onkeydown: (e) => {
        if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
        e.preventDefault();
        if (!e.repeat) enter();
      },
    },
    drafts[draft] || "",
  );
  return field;
}
const checks = (all) =>
  el(
    "ul",
    { class: "checks" },
    all.map(([text, good]) =>
      el(
        "li",
        null,
        el(
          "b",
          { class: good == null ? "dim" : good ? "good" : "bad" },
          good == null ? "→" : good ? "✓" : "!",
        ),
        el("span", null, inline(text)),
      ),
    ),
  );
const NOT_FINISHED = "Not finished";
function finishedCard(x) {
  const hide = async () => {
    if (await post("unfinished", { task: x.id }))
      note("The hint comes back after the next report of the agent.");
  };
  return card(
    "",
    "A hint from the hub",
    h2("This looks finished"),
    checks([...x.finished.map((text) => [text, true]), ...(x.left || [])]),
    x.state === "waiting" && x.note && el("p", { class: "dim" }, `The agent waits: ${oneLine(x.note)}`),
    options(
      x.open
        ? x.reachable &&
            option(
              1,
              "Ask for the result",
              "The agent cleans git, then hands in the result.",
              () => reply(x, { text: RESULT }),
              {
                primary: true,
              },
            )
        : x.launch &&
            option(1, "Continue in a new session", `${x.launch}. The agent reads what was said.`, () =>
              goOn(x),
            ),
      option(2, "Mark as done", "Without a result from the agent.", () =>
        post("dismiss", { task: x.id, done: true }),
      ),
      option(3, NOT_FINISHED, "The task stays open.", hide),
    ),
    write(x, "Or write to the agent"),
  );
}
function resultCard(x, head) {
  const result = x.messages.findLast((m) => m.kind === "result")?.text || x.note,
    dirty = x.left?.some(([, good]) => !good),
    shared = state.now.some((y) => y.id !== x.id && y.session === x.session && !ended(y)),
    ask = dirty && x.reachable && !shared,
    close = () => finish(x, "close", "Moved to Done."),
    keep = () => finish(x, "close", "Moved to Done. The sessions stay open.", { keep: true });
  return card(
    "you",
    head,
    h2(
      dropped(x) ? "You dropped the task" : x.state === "failed" ? "The task failed" : "The task is finished",
    ),
    markdown(result),
    el(
      "div",
      { class: "end" },
      el(
        "div",
        null,
        el("h3", null, "Move to Done does this"),
        checks([
          x.stays
            ? [`The hub cannot close the sessions now: ${x.stays}`, false]
            : x.open && !shared
              ? [`Closes ${count(1 + x.helpers, "session")}. You can undo this in agterm for a short time`]
              : [
                  shared
                    ? "The session stays open, the agent has a new task"
                    : "The session is closed already",
                ],
          ["All that was said stays in Done"],
        ]),
      ),
      (!x.left || x.left.length > 0) &&
        el(
          "div",
          null,
          el("h3", null, "Git"),
          checks(x.left || [["The hub reads git now"]]),
          dirty &&
            el("p", { class: "small dim" }, "The hub only reads git. It never deletes a file or a branch."),
        ),
    ),
    // The key 1 must not change its meaning when the facts from git arrive.
    options(
      option(1, dirty ? "Move to Done, keep the files" : "Move to Done", "", close, {
        primary: !ask && !x.stays,
      }),
      ask &&
        option(
          2,
          "Ask the agent to clean up",
          "It asks you before it discards work.",
          () => reply(x, { text: CLEAN }),
          { primary: true },
        ),
      // Last, thus the keys 1 and 2 keep their meaning when a session becomes idle.
      x.stays && option(ask ? 3 : 2, "Move to Done, keep the sessions", "", keep, { primary: !ask }),
    ),
    write(x, "Or write what to do next"),
  );
}
function mainCard(x) {
  const head = `${kind(x)} · waits ${ago(x.since)}`;
  if (sent) return sentCard(x);
  if (x.needs === "fault") return faultCard(x);
  if (looksFinished(x)) return finishedCard(x);
  if (x.needs === "question") return questionCard(x, head);
  if (x.needs === "result") return resultCard(x, `Result · waits ${ago(x.since)}`);
  if (x.needs === "terminal") {
    const asked = screenQuestion(x),
      rest = screenLines(x)
        .filter((l) => l !== asked)
        .join("\n");
    return card(
      "you",
      head,
      h2(
        asked ||
          (inTerminal(x) && !x.dialog
            ? "The new session waits for you"
            : "The agent stopped and waits for you"),
      ),
      rest
        ? el("pre", null, rest)
        : !asked &&
            inTerminal(x) &&
            el("p", null, "It can be a permission, a login or the question if you trust the folder."),
      options(
        inTerminal(x) || !(x.id || x.agent)
          ? option(
              1,
              "Show terminal",
              "Answer there. The hub does not approve permissions.",
              () => reveal(x),
              {
                primary: true,
              },
            )
          : askHere(x, 1),
      ),
      write(x, "Or write your own answer"),
    );
  }
  if (x.needs === "review")
    return card(
      "you",
      head,
      h2(x.review),
      el("p", null, "The agent opened a review."),
      options(option(1, "Show review", "It opens in the terminal.", () => reveal(x), { primary: true })),
    );
  if (x.needs === "silent") {
    const last = x.messages.findLast((m) => m.kind === "quiet");
    return card(
      "you",
      head,
      h2("The agent stopped and gave no reason"),
      last && [el("p", { class: "dim" }, "Its last words:"), markdown(last.text)],
      canWrite(x) &&
        options(
          option(1, "Continue", "The agent does the next step.", () =>
            reply(x, { text: "Continue", undo: true }),
          ),
        ),
      write(x, "Or write your own answer"),
    );
  }
  if (x.needs === "closed")
    return card(
      "",
      `Session closed · ${ago(x.since)}`,
      h2("The session closed before the task was finished"),
      el("p", { class: "dim" }, "Nothing starts until you select it."),
      options(
        option(1, "Drop task", `No new session starts. You can undo this for ${UNDO} s.`, () => dropNow(x)),
        x.launch &&
          option(2, "Continue in a new session", `${x.launch}. The agent reads what was said.`, () =>
            goOn(x),
          ),
        option(x.launch ? 3 : 2, "Mark as done", "Without a result from the agent.", () =>
          post("dismiss", { task: x.id, done: true }),
        ),
      ),
      !x.launch &&
        el("p", null, inline(`No launch command fits. In a new session, run \`agent-hub resume ${x.id}\`.`)),
    );
  const drop = restorable.find((other) => other.id === x.id);
  if (ended(x))
    return card(
      "",
      `${kind(x)} · ${day(x.since)} ${clock(x.since)}`,
      markdown(x.messages.findLast((m) => m.kind === "result")?.text || x.note || "There is no result."),
      // On a phone, the bar below the list is not on the screen of a task.
      drop &&
        el(
          "div",
          { class: "actions" },
          button("plain", () => restore(drop), "Undo the drop ", kbd("u")),
        ),
      write(x, x.open ? "Write what to do next" : "Write what to do next. A new session continues"),
    );
  if (!x.id)
    return card(
      "",
      kind(x),
      h2("This session has no task"),
      x.busy && el("p", { class: "dim" }, "You can track it when its turn ends."),
      options(askHere(x, 1)),
      write(x, "Or write to the agent"),
    );
  const answer = decided(x);
  if (answer)
    return card(
      "byauto",
      `Autopilot answered at ${clock(answer.at)}`,
      el("p", { class: "dim" }, asked(x, answer)),
      h2(oneLine(answer.text)),
      el("p", null, "The agent continues. Nothing for you now."),
      write(x, "Not right? Write to the agent"),
    );
  if (later(x))
    return card(
      "",
      `${FAULT[x.fault.why]} · stopped ${ago(x.fault.at)} ago`,
      h2(`The same agent continues at ${when(later(x))}`),
      el("p", null, el("code", null, x.fault.text)),
      el(
        "div",
        { class: "actions" },
        button("plain", () => post("await", { task: x.id, at: 0 }), "Do not wait"),
      ),
      write(x, "Or write to the agent now"),
    );
  const report = x.messages.findLast((m) => m.author === "agent")?.at || x.created,
    old = now() - report > 86400 && ` · no report for ${ago(report)}`;
  return card(
    "",
    [kind(x), x.state === "waiting" && ` · ${ago(x.since)}`, old],
    h2(oneLine(x.note || x.plan[x.step - 1] || x.stage) || "Starts"),
    x.quiet
      ? el(
          "div",
          { class: "notice" },
          el("span", null, "The agent writes nothing. It can wait for a long command, or it hangs."),
          swapping !== key(x) &&
            el(
              "div",
              { class: "actions" },
              button("plain", () => seek(x), "Replace the agent ", kbd("s")),
              button("link", () => reveal(x), "Show terminal"),
            ),
        )
      : awaited(x) || el("p", { class: "dim" }, "Nothing for you now. The agent asks when it needs you."),
    write(x, "Write to the agent"),
  );
}
// The task that this one waits for. Without its session, only the user can go on.
function awaited(x) {
  const other = x.awaits && state.now.find((y) => y.id === x.awaits);
  if (!other) return null;
  const show = button("link", () => open(key(other), true), `Show task ${other.id}`);
  return el(
    "p",
    { class: "dim" },
    other.needs === "closed"
      ? `The session of task ${other.id} is closed, so this one can wait for ever. `
      : urgent(other)
        ? `Task ${other.id} needs you first. `
        : `Task ${other.id} wakes this agent. `,
    show,
  );
}
// Who continues a task: after a limit, or because the user wants a different agent.
// What the hub knows about an agent: if it works now, and the words for that.
function health({ worked, fault }) {
  if (!fault || worked > fault.at)
    return worked ? ["ok", `Worked ${ago(worked)} ago`] : ["new", "Not used this week"];
  if (fault.why !== "limit") return ["near", `${FAULT[fault.why]} ${ago(fault.at)} ago`];
  if (fault.reset > now()) return ["out", `Out until ${when(fault.reset)}`];
  return fault.reset || now() - fault.at > 5 * 3600
    ? ["near", "The limit can be over"]
    : ["out", `Out of limit ${ago(fault.at)} ago`];
}
// With words, each agent and model that has them. Without a hit, the last word is a model that the hub never saw.
function candidates(x) {
  const words = seeks.words.toLowerCase().split(/\s+/).filter(Boolean),
    secret = [x.space, x.account].filter((name) => state.private.includes(name)),
    allowed = state.setups.filter((s) => secret.every((name) => s.launch.split(" ")[1] === name)),
    has = (s, model, all) => {
      const text = `${agentName(s.launch)} ${s.launch} ${model}`.toLowerCase();
      return all.every((word) => text.includes(word));
    },
    rank = (s) =>
      ({ ok: 0, new: 1, near: 2, out: 4 })[health(s)[0]] +
      (s.launch.split(" ")[1] === x.account ? 0 : 1) +
      (s.launch.split(" ")[0] === x.kind ? 0 : 0.5),
    order = (a, b) => rank(a.s) - rank(b.s) || b.s.worked - a.s.worked;
  if (!words.length)
    return allowed
      .filter((s) => s.launch !== x.setup)
      .map((s) => ({ s, model: "" }))
      .sort(order)
      .slice(0, 4);
  const hits = allowed
    .flatMap((s) => [
      ...(has(s, "", words) ? [{ s, model: "" }] : []),
      ...s.models.filter((m) => !has(s, "", words) && has(s, m, words)).map((model) => ({ s, model })),
    ])
    .sort(order);
  const model = seeks.words.trim().split(/\s+/).at(-1);
  return (
    hits.length
      ? hits
      : allowed
          .filter((s) => has(s, "", words.slice(0, -1)) && !/^pi \S+ /.test(s.launch))
          .map((s) => ({ s, model, unknown: true }))
          .sort(order)
  ).slice(0, 5);
}
const candidateName = ({ s, model }) => agentName(s.launch) + (model ? ` · ${model}` : "");
const runsAs = ({ s, model }) =>
  !model
    ? s.command
    : s.any && !/^claude \S+ /.test(s.launch)
      ? s.any.replace("*", model)
      : `${s.command} --model ${model}`;
const dot = (is) => el("i", { class: `dot ${is}`, "aria-hidden": "true" });
function seek(x) {
  if (x.needs !== "fault") {
    swapping = swapping === key(x) ? "" : key(x);
    seeks = { words: "", at: 0 };
    sent = null;
    drawTask();
  }
  if (!touch.matches) $("seek")?.focus();
}
function agentChip(x) {
  const setup = state.setups.find((s) => s.launch === x.setup);
  return el(
    "button",
    {
      type: "button",
      class: "plain agent",
      title: "Replace the agent, the provider or the model",
      "aria-expanded": `${swapping === key(x) || x.needs === "fault"}`,
      onclick: () => seek(x),
    },
    dot(x.needs === "fault" ? "out" : setup ? health(setup)[0] : "ok"),
    [who(x), x.model].filter(Boolean).join(" · "),
    " ",
    kbd("s"),
  );
}
function swapCard(x) {
  return card(
    "",
    "Replace the agent",
    h2("Who continues this task?"),
    el(
      "p",
      { class: "dim" },
      x.open ? `${who(x)} stops and its session closes.` : "The session is closed. A new one starts.",
    ),
    ...swapPanel(
      x,
      button("link", () => seek(x), "Cancel"),
    ),
  );
}
function faultCard(x) {
  const { why, at, text, reset } = x.fault;
  return card(
    "halted",
    `${FAULT[why]} · stopped ${ago(at)} ago`,
    h2(`${[who(x), x.model].filter(Boolean).join(" · ")} cannot continue`),
    text && el("p", null, el("code", null, text)),
    ...swapPanel(
      x,
      reset > now() &&
        x.open &&
        button(
          "plain",
          () =>
            once(
              x,
              async () =>
                (await post("await", { task: x.id, at: reset + 60 })) &&
                stay(x, `The same agent continues at ${when(reset + 60)}.`),
            ),
          `Wait, continue at ${when(reset + 60)}`,
        ),
      canWrite(x) &&
        button("plain", () => reply(x, { text: "Continue", undo: true }), "Try the same agent again"),
    ),
  );
}
function swapPanel(x, ...others) {
  const draft = `${key(x)}/swap`,
    list = el("div", { class: "options", id: "swaps" }),
    runs = el("p", { class: "after" }),
    go = el("button", { type: "button", id: "swap", class: "go" });
  let all = [];
  const run = async () => {
    const one = all[seeks.at];
    if (!one || go.disabled) return;
    go.disabled = true;
    go.textContent = "Starts the agent…";
    await once(x, async () => {
      const order = { task: x.id, launch: one.s.launch, model: one.model, text: drafts[draft] || "" };
      if (!(await post("replace", order))) return;
      delete drafts[draft];
      saved("drafts", JSON.stringify(drafts));
      swapping = "";
      stay(x, `${candidateName(one)} continues “${x.title}”.`);
    });
    show();
  };
  const show = () => {
    all = candidates(x);
    seeks.at = Math.max(0, Math.min(seeks.at, all.length - 1));
    const one = all[seeks.at];
    list.replaceChildren(
      ...all.map((c, i) => {
        const [is, words] = health(c.s);
        return el(
          "button",
          {
            type: "button",
            class: "opt one",
            "aria-pressed": `${c === one}`,
            onclick: () => {
              seeks.at = i;
              show();
            },
          },
          el("span", { class: "num" }, String(i + 1)),
          el(
            "strong",
            null,
            candidateName(c),
            !i && !seeks.words && ["ok", "new"].includes(is) && el("em", null, "Recommended"),
            c.unknown && el("em", null, "The hub does not know this model"),
          ),
          el("small", null, dot(is), words),
        );
      }),
      all.length ? "" : el("p", { class: "dim" }, "No agent in config.json has these words."),
    );
    const step = x.plan.length && `the plan at step ${Math.min(x.step, x.plan.length)}`;
    runs.replaceChildren(
      ...(one
        ? [
            "Runs ",
            el("code", null, runsAs(one)),
            ` in the same folder. It gets ${["the goal", step, "your decisions"].filter(Boolean).join(", ")}, and looks at git. It does not get the full conversation.`,
          ]
        : []),
    );
    go.disabled = !one || lost;
    go.replaceChildren(one ? `Continue with ${candidateName(one)} ` : "Continue ", kbd("⌘↵"));
  };
  go.onclick = run;
  const seekField = el("input", {
    id: "seek",
    "data-keep": true,
    "aria-label": "Type an agent, a provider or a model",
    placeholder: "Or type: pi, deepseek, a model",
    autocomplete: "off",
    spellcheck: "false",
    value: seeks.words,
    oninput: () => {
      seeks = { words: seekField.value, at: 0 };
      show();
    },
    onkeydown: (e) => {
      const by = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (by) {
        e.preventDefault();
        seeks.at += by;
        show();
      } else if (e.key === "Enter" && !e.metaKey && !e.repeat && !e.isComposing) run();
    },
  });
  show();
  return [
    list,
    el("div", { class: "pair" }, seekField, area(draft, "Words for the new agent (optional)", run)),
    runs,
    el("div", { class: "actions" }, go, ...others),
  ];
}

// The numbers of the last days.
const tokens = (n) =>
  n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e3 ? `${Math.round(n / 1e3)} k` : `${n}`;
const money = (n) => `$${n < 10 ? n.toFixed(2) : Math.round(n)}`;
const long = (s) => {
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 && m < 600 ? ` ${m % 60} min` : ""}`;
};
function numbersPage() {
  if (!figures) return el("p", { class: "dim" }, "The hub counts.");
  const { days, times } = figures,
    top = Math.max(1, ...days.map((d) => d.done + d.failed)),
    all = Object.values(times).reduce((a, b) => a + b, 0) || 1,
    figure = (value, name, cls) => el("div", null, el("b", { class: cls }, value), el("small", null, name)),
    section = (name, ...inside) => el("section", null, el("h3", null, name), ...inside),
    setups = figures.setups,
    paid = setups.some((s) => s.cost > 0);
  const bar = (d) => {
    const n = d.done + d.failed,
      fill = el("i");
    fill.style.height = `${(n / top) * 84}%`; // the rest is for the number
    return el(
      "li",
      {
        title: `${count(d.done, "task")} done, ${d.failed} failed, ${count(d.merged, "pull request")} merged`,
      },
      el("span", { class: "col" }, el("b", null, String(n)), fill),
      el("small", null, new Date(`${d.day}T12:00`).toLocaleDateString([], { weekday: "short" })),
    );
  };
  const part = ([name, text]) => {
    const fill = el("i", { class: name === "user" ? "asking" : name });
    fill.style.width = `${(times[name] / all) * 100}%`;
    return el(
      "li",
      null,
      el("span", null, text),
      el("span", null, times[name] < 60 ? "0 min" : long(times[name])),
      el("div", { class: "strip" }, fill),
    );
  };
  const line = (s) =>
    el(
      "tr",
      null,
      el("td", null, agentName(s.launch)),
      el("td", null, String(s.tasks)),
      el("td", null, tokens(s.output)),
      paid && el("td", null, s.cost ? money(s.cost) : "–"),
      el("td", { class: s.limits ? "halt" : "" }, String(s.limits)),
      el("td", null, String(s.failed)),
    );
  return el(
    "div",
    { class: "numbers" },
    el("h1", null, `Last 7 days${space ? ` · ${title(space)}` : ""}`),
    el(
      "div",
      { class: "figures" },
      figure(String(figures.done), figures.failed ? `tasks done, ${figures.failed} failed` : "tasks done"),
      figure(String(figures.merged), "pull requests merged"),
      figure(figures.answer == null ? "–" : span(figures.answer), "your usual answer time"),
      figure(
        figures.lost ? long(figures.lost) : "0",
        `lost to limits, ${count(figures.limits, "stop")}`,
        figures.lost ? "halt" : "",
      ),
    ),
    el(
      "div",
      { class: "halves" },
      section("Tasks that ended each day", el("ul", { class: "days" }, days.map(bar))),
      section(
        "Where the time of the tasks went",
        el(
          "ul",
          { class: "parts" },
          [
            ["working", "The agent worked"],
            ["user", "It waited for you"],
            ["fault", "Stopped by the provider"],
            ["waiting", "It waited for something else"],
          ].map(part),
        ),
      ),
    ),
    section(
      "Agents",
      setups.length
        ? el(
            "div",
            { class: "wide" },
            el(
              "table",
              null,
              el(
                "tr",
                null,
                ["Agent", "Tasks", "Output tokens", paid && "Cost", "Limit stops", "Errors"]
                  .filter(Boolean)
                  .map((name) => el("th", null, name)),
              ),
              setups.map(line),
            ),
          )
        : el(
            "p",
            { class: "dim" },
            "No agent reported its use yet. It starts with the next turn of each agent.",
          ),
      paid && el("p", { class: "after" }, "Only Pi reports a cost. It is an estimate from list prices."),
    ),
  );
}

const asked = (x, answer) => x.messages.find((m) => m.id === answer.question)?.text || "";
function header(x) {
  const open = x.id && !ended(x);
  return el(
    "header",
    { class: "title" },
    el(
      "p",
      { class: "small dim" },
      [
        x.effort !== x.repos[0] && x.effort,
        open ? x.repos.join(", ") : where(x),
        !open && x.model,
        x.id && `#${x.id}`,
      ]
        .filter(Boolean)
        .join(" · "),
    ),
    el("h1", null, x.title),
    x.goal && x.goal !== x.title && markdown(x.goal),
    el(
      "div",
      { class: "bar" },
      open && x.kind && agentChip(x),
      x.open && button("plain", () => reveal(x), "Show terminal ", kbd("o")),
      open &&
        el(
          "button",
          {
            type: "button",
            role: "switch",
            class: "plain switch",
            "aria-checked": `${!!x.autopilot}`,
            onclick: () => pilot(x),
          },
          el("i"),
          `Autopilot ${x.autopilot ? "on" : "off"} `,
          kbd("a"),
        ),
      open &&
        !sent &&
        (dropping === key(x)
          ? [
              button(
                "plain bad",
                () => finish(x, "dismiss", "Dropped. It is in Done."),
                "Drop it, with no result",
              ),
              button("link", () => drop(""), "Keep"),
            ]
          : button("link", () => drop(key(x)), "Drop task")),
      x.id && button("link", () => complain(wrong === key(x) ? "" : key(x)), "Something is wrong"),
    ),
    wrong === key(x) && complaint(x),
    open &&
      x.autopilot > 0 &&
      !x.question &&
      el(
        "p",
        { class: "small dim" },
        "Autopilot answers 10 s after a question that has a recommendation. Permissions always wait for you.",
      ),
  );
}
function drop(name) {
  dropping = name;
  drawTask();
}
function complain(name) {
  wrong = name;
  drawTask();
  $("task").querySelector("[data-keep]")?.focus();
}
// The hub adds its own data to one sentence of the user, for an agent that corrects the hub.
function complaint(x) {
  const draft = `${key(x)}/wrong`;
  const field = el(
    "textarea",
    {
      rows: 1,
      "data-keep": true,
      "aria-label": "What did you expect?",
      placeholder: "What did you expect? One sentence.",
      oninput: () => {
        drafts[draft] = field.value;
        saved("drafts", JSON.stringify(drafts));
      },
      onkeydown: (e) => {
        if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
        e.preventDefault();
        e.target.form.requestSubmit();
      },
    },
    drafts[draft] || "",
  );
  const send = (e) => {
    e.preventDefault();
    const expected = field.value.trim();
    if (!expected) return field.focus();
    once(x, async () => {
      const found = await post("report", { task: x.id, expected });
      if (!found) return;
      wrong = "";
      drawTask();
      compose({ ...found, draft });
    });
  };
  return el("form", { class: "own", onsubmit: send }, field, el("button", { class: "plain send" }, "Report"));
}
const speaker = (m) =>
  m.sender
    ? `Task ${m.sender} to task ${m.task}`
    : m.author === "user"
      ? m.kind === "autopilot"
        ? "Autopilot"
        : "You"
      : m.author === "hub"
        ? "Hub"
        : "Agent";
function about(x) {
  const messages = x.messages || [],
    said = [...messages, ...(x.letters || [])].sort((a, b) => a.at - b.at),
    last = messages.findLastIndex((m) => m.author === "user" && m.kind !== "autopilot"),
    news = messages
      .slice(last + 1)
      .filter(
        (m) =>
          (m.kind === "autopilot" && m !== decided(x)) ||
          (m.kind === "stage" && (x.needs || !m.text.endsWith(x.note))),
      )
      .slice(-5),
    unread = messages.findLast((m) => m.author === "user" && m.kind !== "autopilot" && !m.delivered),
    answers = ended(x) ? messages.filter((m) => m.author === "user" && m.question && m.text !== SIMPLER) : [],
    decision = (m) => el("li", null, el("span", { class: "dim" }, asked(x, m)), " ", el("b", null, m.text)),
    section = (name, ...inside) => el("section", null, el("h3", null, name), ...inside);
  if (!x.id) return null;
  return el(
    "aside",
    null,
    unread &&
      !sent &&
      !ended(x) &&
      x.needs !== "question" &&
      el("p", { class: "small dim" }, `Not picked up yet: ${unread.text}`),
    answers.length > 0 && section("Decided", el("ul", { class: "news" }, answers.map(decision))),
    !ended(x) &&
      news.length > 0 &&
      section(
        last >= 0 ? "Since your last answer" : "So far",
        el(
          "ul",
          { class: "news" },
          news.map((m) =>
            m.kind === "stage"
              ? el("li", null, inline(m.text.replace(/^\w+: /, "")))
              : el("li", null, el("b", { class: "pilot" }, `Autopilot, ${clock(m.at)}: `), [
                  ...decision(m).childNodes,
                ]),
          ),
        ),
      ),
    x.plan.length > 0 &&
      section(
        `Plan · step ${Math.min(x.step, x.plan.length)} of ${x.plan.length}`,
        el(
          "ol",
          { class: "steps" },
          x.plan.map((text, i) => {
            const at = i + 1 < x.step ? 0 : i + 1 === x.step ? 1 : 2;
            return el(
              "li",
              { class: ["was", "is", "todo"][at] },
              el("span", null, "✓→○"[at]),
              el("span", null, text),
            );
          }),
        ),
      ),
    (x.refs.length > 0 || x.helpers > 0) &&
      section(
        "Links",
        el(
          "ul",
          { class: "news" },
          x.refs.map((ref) => el("li", null, inline(ref))),
          x.helpers > 0 && el("li", null, count(x.helpers, "companion session")),
        ),
      ),
    ["closed", "silent"].includes(x.needs) &&
      !looksFinished(x) &&
      x.left?.length > 0 &&
      section("Git", checks(x.left)),
    x.created > 0 && section("Time and use", !ended(x) && strip(x), use(x)),
    said.length > 0 &&
      el(
        "details",
        { open: saved("log") === "1", ontoggle: (e) => saved("log", e.target.open ? "1" : "") },
        el("summary", null, `History · ${said.length}`),
        said.map((m) =>
          el(
            "div",
            { class: "message" },
            el("small", { class: "dim" }, `${day(m.at)} ${clock(m.at)} · ${speaker(m)}`),
            markdown(m.text),
          ),
        ),
      ),
  );
}
function use(x) {
  const worked = (x.changes || []).reduce((sum, c, i, all) => {
      const last = i === all.length - 1;
      return c.state === "working" ? sum + (last ? now() : all[i + 1].at) - c.at : sum;
    }, 0),
    fact = (name, value) => value && [el("dt", null, name), el("dd", null, value)];
  return el(
    "dl",
    { class: "facts" },
    fact("Agent worked", ended(x) && worked > 60 && long(worked)),
    fact("Output", x.spent?.output > 0 && `${tokens(x.spent.output)} tokens`),
    fact("Cost", x.spent?.cost > 0 && money(x.spent.cost)),
    fact("Limits and errors", x.stops?.length > 0 && count(x.stops.length, "stop")),
  );
}
function drawTask() {
  if (chosen === "numbers") {
    document.body.dataset.at = "task";
    return $("task").replaceChildren(
      el("div", { class: "back" }, button("link", leave, "‹ All tasks")),
      numbersPage(),
    );
  }
  const x = shown,
    all = waiting(),
    at = all.findIndex((y) => key(y) === chosen);
  document.body.dataset.at = x ? "task" : "list";
  if (!x)
    return $("task").replaceChildren(
      el(
        "div",
        { class: "empty" },
        el(
          "strong",
          null,
          all.length
            ? `${count(all.length, "task")} ${all.length === 1 ? "waits" : "wait"} for you`
            : "Nothing needs you",
        ),
        el(
          "span",
          { class: "dim" },
          all.length ? "Select one in the list." : "Write at the bottom what must be done.",
        ),
      ),
    );
  const step = (by, text, name) =>
    el(
      "button",
      {
        type: "button",
        class: "plain",
        "aria-label": name,
        disabled: !all[at + by] || all[at + by] === x,
        onclick: () => open(key(all[at + by]), true),
      },
      text,
    );
  $("task").replaceChildren(
    el(
      "div",
      { class: "back" },
      button("link", leave, "‹ All tasks"),
      el(
        "span",
        { class: "dim small" },
        at < 0 ? `${all.length} wait for you` : `${at + 1} of ${all.length}`,
      ),
      step(-1, "‹", "Previous task"),
      step(1, "›", "Next task"),
    ),
    ...state.now
      .filter((y) => y.pick && mine(y) && key(y) !== chosen)
      .map((y) =>
        button(
          "elsewhere",
          () => open(key(y), true),
          `Autopilot answers “${y.title}” `,
          countdown(y),
          " · Show",
        ),
      ),
    el(
      "article",
      null,
      header(x),
      el(
        "div",
        { class: "cards" },
        swapping === key(x) && x.needs !== "fault" && !sent && swapCard(x),
        mainCard(x),
      ),
      about(x),
    ),
  );
  if (lost) {
    for (const node of $("task").querySelectorAll(
      ".card button, .card textarea, header button, header textarea",
    ))
      node.disabled = true;
    drawn[1] = ""; // the next draw enables them again, also when the state is the same as before
  }
  tick();
}

function draw(force) {
  settle();
  if ($("new").open && !picker) fill();
  drawLine();
  // A question can come while the user speaks. Autopilot must not answer it.
  const heard = speech?.x?.id && speech.phase !== "done" && state.now.find((x) => x.id === speech.x.id);
  if (heard) decide(heard);
  if (!state.spaces.includes(space)) space = "";
  const minute = Math.floor(Date.now() / 60000),
    known = [...other, ...state.now, ...state.sessions],
    found = known.find((x) => key(x) === chosen),
    opened = !found && state.now.find((x) => `s${x.session}` === chosen);
  // The agent opened a task for the session on the page. open() takes the focus, so it waits for the window.
  if (opened && !$("new").open) return open(key(opened), true);
  if (opened) shown = opened;
  else if (found) {
    shown = found;
    if (sent && found.needs && Date.now() > sent.until + 1500) sent = null;
  } else if (!chosen || !sent) shown = null;
  $("trouble").hidden = !lost && !state.trouble;
  $("trouble").replaceChildren(
    ...(lost
      ? inline(
          `**No connection to the hub.** ${loaded ? `This page shows the data of ${clock(loaded)}. ` : ""}Type \`agent-hub open\` in a terminal.`,
        )
      : [state.trouble]),
  );
  const list = JSON.stringify([
      state,
      rows,
      find,
      tab,
      space,
      chosen,
      minute,
      lost,
      speech?.file,
      state.now.filter(aimed).map(key),
      figures,
    ]),
    task = JSON.stringify([
      shown,
      sent?.text,
      sent && Date.now() < sent.until,
      waiting().map(key),
      state.now.filter((x) => x.pick).map(key),
      restorable.map((drop) => drop.id),
      chosen === "numbers" && figures,
      (shown?.needs === "fault" || swapping) && state.setups,
      minute,
      lost,
    ]);
  if (list !== drawn[0]) {
    drawList();
    tick();
    drawn[0] = list;
  }
  // A redraw would break typing and dictation in the task.
  if (force || (task !== drawn[1] && !document.activeElement?.matches("[data-say], [data-keep]"))) {
    drawTask();
    drawn[1] = task;
  }
  shownNow();
}
// The trace of a question tells if the user could see it.
const told = new Set();
function shownNow() {
  if (document.hidden) return;
  const listed = tab === "now" && !find ? groups().flatMap((group) => group[2]) : [];
  for (const x of [...listed, shown]) {
    if (x?.needs !== "question" || told.has(x.question.id)) continue;
    told.add(x.question.id);
    tell("question.shown", { task: x.id, q: x.question.id });
  }
}
function open(to, replace) {
  if ($("new").open) return; // the user writes a text: the focus and the history belong to the window
  chosen = to;
  sent = null;
  dropping = "";
  wrong = swapping = "";
  seeks = { words: "", at: 0 };
  current = 0;
  if (location.hash.slice(1) !== to)
    history[replace ? "replaceState" : "pushState"](
      { inside: !replace || history.state?.inside },
      "",
      to ? `#${to}` : location.pathname,
    );
  document.activeElement?.blur();
  draw(true);
  if (to) load(); // the messages of a task come only when it is open
  $("task").scrollTop = 0;
  document.querySelector(".row[aria-current=true]")?.scrollIntoView({ block: "nearest" });
}
const leave = () => (history.state?.inside ? history.back() : open(""));
addEventListener("popstate", () => {
  if ($("new").open) return $("new").close();
  if (location.hash.slice(1) === chosen) return;
  open(location.hash.slice(1), true);
});
async function turn(to) {
  tab = to;
  find = $("find").value = "";
  closing = null;
  limit = 50;
  shownDays = DAYS;
  await load();
  $("list").scrollTop = 0;
  if (!narrow.matches && order()[0]) open(key(order()[0]), true);
}
function clearFind() {
  find = $("find").value = "";
  load();
}

function tick() {
  for (const node of document.querySelectorAll(".tick")) {
    const left = Math.ceil(node.dataset.at - now());
    node.textContent = left > 0 ? `in ${left} s` : "now";
  }
  for (const bar of document.querySelectorAll(".drain"))
    bar.style.width = `${Math.min(100, Math.max(0, (bar.dataset.end - now()) * 10))}%`;
}
// A popover is also above an open dialog.
function note(text, time = 5000, undo = null) {
  const box = $("note");
  // The key u must not find the button of a note that is gone.
  const hide = () => {
    if (box.matches(":popover-open")) box.hidePopover();
    box.replaceChildren();
  };
  hide();
  const back = () => {
    hide();
    undo();
  };
  box.replaceChildren(
    text,
    undo
      ? el("button", { type: "button", id: "undo", class: "inline", onclick: back }, "Undo ", kbd("u"))
      : "",
  );
  box.showPopover();
  clearTimeout(noteTimer);
  noteTimer = setTimeout(hide, time);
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
    note(e instanceof TypeError ? "No connection to the hub." : e.message);
    await load();
    return false;
  }
}
// A second push of the same button must not do the same thing twice.
const busy = new Set();
async function once(x, run) {
  if (busy.has(key(x))) return;
  busy.add(key(x));
  try {
    await run();
  } finally {
    busy.delete(key(x));
  }
}
// After an answer the next task that waits opens. In all other cases only the user moves on.
function stay(x, text, undo, answered) {
  if (chosen !== key(x)) return note(text); // the user is at a different task already
  const next = answered && x.needs && !$("new").open && waiting().find((y) => key(y) !== key(x));
  if (next) {
    open(key(next), true);
    return note(text, undo ? 3600 : 5000, undo);
  }
  sent = { text, undo, until: Date.now() + (undo ? 3600 : 0) };
  if (!$("new").open) document.activeElement?.blur();
  draw(true);
  if (undo) setTimeout(() => draw(), 3700);
}
const finish = (x, action, text, more) =>
  once(x, async () => (await post(action, { task: x.id, ...more })) && stay(x, text));
// typed: the text comes from the user, not from a button that asks the agent for something.
const reply = (x, { text = "", answers, more = "", undo, typed }) =>
  once(x, async () => {
    const to = key(x),
      asked = x.question && `${to}/${x.question.id}`,
      seen = x.needs === "terminal" ? x.text : "";
    undo &&= x.open; // a new session starts with the answer
    const data = x.id
      ? { task: x.id, question: x.question?.id ?? null, seen, text, answers, more, undo }
      : { session: x.session, seen, text };
    if (!(await post(x.id ? "answer" : "say", data))) return;
    if (x.id && !x.open) await post("continue", { task: x.id });
    if (typed || answers) {
      for (const name of Object.keys(drafts)) if (name.startsWith(`${to}/`)) delete drafts[name];
      saved("drafts", JSON.stringify(drafts));
      if (speech?.into.startsWith(`${to}/`)) changed(speech.into);
    }
    delete picks[asked];
    const back = async () => {
      if (!(await post("undo", { task: x.id }))) return;
      sent = null;
      if (chosen !== to) open(to, true);
      if (answers) picks[asked] = answers;
      if (more) drafts[`${to}/more`] = more;
      current = answers?.length || 0;
      draw(true);
    };
    stay(
      x,
      answers ? `Sent ${answers.length} answers.` : DID.get(text) || `Sent: ${text}`,
      undo && x.question && back,
      true,
    );
  });
const SIMPLER =
  "I do not understand the question. Explain it in simple words with one example, then ask it again.";
const ASK_HERE =
  "Ask me this question again with agent-hub need, so that I can select an answer on the page. This is not an answer.";
const RESULT =
  "This task looks finished. If it is, clean up git by the rules of the repository, then run agent-hub finish with the result. If it is not, say what is left with agent-hub wait or agent-hub need. This is not an approval of a new step.";
const CLEAN =
  "Clean up git for this task by the rules of the repository: the worktree, the local branch and the remote branch. Ask me before you discard work or use force. Then run agent-hub finish again with the same result.";
const DID = new Map([
  [SIMPLER, "Asked for a simpler question."],
  [ASK_HERE, "The agent asks again on this page."],
  [RESULT, "Asked for the result."],
  [CLEAN, "Asked the agent to clean up."],
]);
// Who writes or selects an answer decides: autopilot must not be faster.
function decide(x) {
  if (!x.pick && !(x.autopilot && x.question)) return; // a note to an agent that works decides nothing
  Object.assign(x, { pick: null, autopilot: 0 });
  if (key(x) !== chosen) return post("autopilot", { task: x.id, on: false });
  document
    .querySelector(".pilotbox")
    ?.replaceWith(el("p", { class: "after" }, "Autopilot is off for this task. You decide."));
  post("autopilot", { task: x.id, on: false });
}
const explain = (x) => reply(x, { text: SIMPLER, undo: true });
const pilot = (x) => post("autopilot", { task: x.id, on: !x.autopilot });

// What the page needs besides the state: the rows of a search or of Done, and all messages of the open task.
const wanted = () => {
  const done = { limit, space, project, failed: failed ? 1 : "" };
  return [
    find
      ? `tasks?${new URLSearchParams({ text: find })}`
      : tab === "done"
        ? `done?${new URLSearchParams(done)}`
        : "",
    /^t\d+$/.test(chosen) ? `tasks?task=${chosen.slice(1)}` : "",
  ];
};
async function read() {
  try {
    const r = await fetch("/api/state", {
      headers: tag ? { "If-None-Match": tag } : {},
      cache: "no-store",
      signal: AbortSignal.timeout(4000),
    });
    if (r.status === 200) {
      const { version } = state;
      state = await r.json();
      tag = r.headers.get("ETag");
      renewed ||= !!version && version !== state.version;
    } else if (r.status !== 304) throw new Error();
    loaded = now();
    lost = false;
    if (now() - counted.at > (chosen === "numbers" ? 10 : 60) || counted.space !== space) {
      counted = { at: now(), space };
      const got = await fetch(`/api/numbers?${new URLSearchParams({ space })}`);
      if (got.ok && counted.space === space) figures = await got.json();
    }
    const more = wanted();
    if (r.status === 200 || got !== more.join()) {
      got = "";
      const answers = await Promise.all(
        more.map((path) => path && fetch(`/api/${path}`).then((r) => r.ok && r.json())),
      );
      if (wanted().join() !== more.join()) return; // the next letter or click has its own request
      rows = !answers[0] ? NOTHING : find ? { ...NOTHING, tasks: answers[0] } : answers[0];
      other = answers[1] || [];
      got = more.join();
    }
  } catch {
    tag = got = "";
    lost = now() - loaded > 3; // an update takes less
  }
  // After an update, but not under the hands of the user: letters outside a field are commands.
  if (
    renewed &&
    !$("new").open &&
    (!speech || speech.phase === "done") &&
    !document.activeElement?.matches("input, textarea, select")
  )
    return location.reload();
  draw();
}
// One request at a time. A call during a request gets the next one, thus it sees its own change.
let running = null,
  queued = null;
function load() {
  if (running) {
    queued ||= running.then(() => {
      queued = null;
      return load();
    });
    return queued;
  }
  running = read().finally(() => {
    running = null;
  });
  return running;
}

// The server says when the state changed. Without its stream, the page asks each 1.5 seconds.
let stream = null,
  heard = 0,
  tried = 0;
const hear = () => {
  heard = Date.now();
  if (!lost) loaded = now();
};
function listen() {
  stream?.close();
  stream = null;
  heard = 0;
  if (document.hidden) return;
  tried = Date.now();
  stream = new EventSource("/api/events");
  stream.onmessage = (e) => {
    hear();
    if (e.data !== tag) load();
  };
  stream.addEventListener("ping", hear);
  stream.onerror = () => {
    heard = 0;
    load();
  };
}
document.addEventListener("visibilitychange", () => {
  listen();
  if (!document.hidden) load();
});
setInterval(() => {
  if (document.hidden) return;
  if (Date.now() - heard > 7000) {
    load();
    if (Date.now() - tried > 10000) listen();
  } else if (renewed) load();
  else draw(); // "3 min" changes with the time only
}, 1500);

$("find").oninput = () => {
  find = $("find").value.trim();
  load();
};
$("find").onkeydown = (e) => {
  if (e.key === "Enter" && order()[0]) open(key(order()[0]));
};

// One text for all: work, an answer or a question. The router divides it into pieces, and each goes to its place.
// "to" is new, task, all, skip, or empty: the user must select. "over" has the settings that the user changed.
// The question that a task asks now, or 0. A piece keeps the one that the user saw.
const asksNow = (id) => state.now.find((x) => x.id === id)?.question?.id || 0;
const blank = () => ({ to: "new", over: {}, pilot: false });
let setup = null,
  pieces = [blank()], // one piece has its text in the field, and more pieces have their own
  nth = 0, // the piece whose settings or places are open
  settings = false,
  byHand = false, // the user selects the place without the router
  routing = null, // the last text that the router got, and what it said
  report = null, // the report of a fault or a draft of the hub, which fills the line in place of the text here
  picker = "",
  words = "", // in the search field of a picker
  attached = JSON.parse(saved("files") || "[]"), // the files of the text
  coming = [], // for each file on its way to the hub, the draft that gets it
  leaving = null, // the draft that goes to an agent now
  sending = [], // and its files
  starting = false;
const outgoing = {}, // what the page sent, so that "Undo" brings it back as it was
  readOut = new Set(); // the results of sent texts that the user closed
// One piece is the field itself, unless the router left out words that the user must see.
const solo = () => pieces.length === 1 && !pieces[0].split;
const textOf = (p) => (solo() ? $("text").value : p.text || ""); // a proposed place has no text
const lives = (p) => p.to !== "skip" && p.to !== "all";
const named = (name) => setup.projects.find((p) => p.name === name);
function mentioned(text) {
  const plain = (name) => name.toLowerCase().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  let rest = text.toLowerCase();
  const places = [];
  // The longest name first: "shop" is not a second repository in "shop-api".
  for (const { name } of setup.projects.toSorted((a, b) => b.name.length - a.name.length)) {
    const at = rest.search(new RegExp(`(?<![\\w-])${plain(name)}(?![\\w-])`));
    if (at < 0) continue;
    places.push([at, name]);
    rest = rest.replaceAll(name.toLowerCase(), " ".repeat(name.length));
  }
  return places.sort((a, b) => a[0] - b[0]).map((place) => place[1]);
}
// The private account whose work a task, a draft or a repository is. An agent of that account can also have other work.
// A piece keeps it as owner: the page does not know each finished task.
const secretOf = (x) => (setup.private.includes(x?.space) ? x.space : "");
function guess(p = pieces[nth]) {
  const over = p.over,
    text = textOf(p),
    names = mentioned(text),
    // After Undo, a place that the user did not select stays the one that the page showed.
    project =
      over.project ??
      names[0] ??
      [p.last?.project, saved("project")].find((name) => name && named(name)) ??
      "",
    also = (over.also ?? names).filter((name) => name !== project),
    team = over.team ?? /(?<!\p{L})(team|собери команду|команд[ау] агентов)(?!\p{L})/iu.test(text),
    used = [project, ...also].filter(Boolean),
    unknown = used.find((name) => !named(name)),
    task = p.to === "task" && [...state.now, ...other].find((x) => x.id === p.task),
    theirs = p.owner || secretOf(task),
    // A private repository or task takes only agents of its account.
    only = [theirs, ...[...used, ...names].map((name) => named(name)?.space), report?.space].find((s) =>
      setup.private.includes(s),
    ),
    home = only || named(project)?.space,
    account = (l) => l.split(" ")[1],
    allowed = setup.launch.filter((l) => !only || account(l) === only),
    launch =
      [over.launch, p.last?.project === project && p.last.launch, saved(`launch ${home || ""}`)].find((l) =>
        allowed.includes(l),
      ) ||
      allowed.find((l) => account(l) === home) ||
      allowed[0] ||
      "",
    workers = team && allowed.includes(over.workers) ? over.workers : "", // empty: the lead decides
    workspace = over.workspace || named(project)?.workspace || project;
  const fault = unknown
    ? `“${unknown}” is not in your project folders.`
    : !text.trim()
      ? "Write what must be done."
      : !project
        ? "Select a repository."
        : !launch
          ? "config.json has no agent for this repository."
          : "";
  return {
    text,
    project,
    also,
    team,
    only,
    home,
    launch,
    workers,
    workspace,
    unknown,
    fault,
    told: !!theirs || over.project !== undefined || over.also?.length > 0 || names.length > 0, // not only the repository of the last task
    fresh: !setup.workspaces.includes(workspace),
  };
}
const FIELDS = [
  ["team", "Who", "Who does it", (g) => (g.team ? "A team" : "One agent")],
  ["project", "In", "Repository", (g) => g.project || "?"],
  ["also", "Also", "More repositories", (g) => g.also.join(", ")],
  ["launch", "Agent", "Agent", (g) => agentName(g.launch) || "?"],
  ["workers", "Workers", "Agent for the workers", (g) => agentName(g.workers) || "The lead decides"],
  [
    "workspace",
    "Workspace",
    "agterm workspace",
    (g) => (g.workspace ? g.workspace + (g.fresh ? " (new)" : "") : "?"),
  ],
];
function choices(g) {
  const typed = words.trim(),
    has = (name) => name.toLowerCase().includes(typed.toLowerCase()),
    names = setup.projects.map((p) => p.name).filter(has),
    closed = (name) => setup.private.includes(named(name).space) && `Only agents of ${named(name).space}`,
    unknown = { text: `Use “${typed}”`, why: "No project folder has this name.", value: typed },
    agents = (selected) =>
      setup.launch.map((l) => {
        const off = g.only && l.split(" ")[1] !== g.only;
        return {
          text: agentName(l),
          value: l,
          on: l === selected,
          off,
          why: off && `A repository of this task is ${g.only}.`,
        };
      });
  // text, value or run, why, on, off
  return {
    place: () => {
      const p = pieces[nth],
        go = (more) => () => Object.assign(p, { to: "", task: 0, ways: null, owner: "" }, more),
        near = [...new Set([g.project, ...mentioned(textOf(p)), ...state.now.flatMap((x) => x.repos)])];
      return [
        ...state.now
          .filter((x) => x.id && !ended(x) && (has(x.title) || x.repos.some(has)))
          .filter((x) => !setup.private.includes(report?.space) || x.space === report.space)
          .sort((a, b) => !!b.question - !!a.question)
          .slice(0, typed ? 12 : 6)
          .map((x) => ({
            text: x.question ? `Answer: ${asked1(x)}` : x.title,
            why: x.question ? x.title : where(x),
            on: p.to === "task" && p.task === x.id,
            run: go({ to: "task", task: x.id, asked: x.question?.id || 0, owner: secretOf(x) }),
          })),
        ...(typed ? names : near.filter(named).slice(0, 3)).slice(0, 8).map((name) => ({
          text: `New task in ${name}`,
          why: closed(name),
          on: p.to === "new" && name === g.project,
          run: go({ to: "new", over: { ...p.over, project: name } }),
        })),
        ...(solo() || typed
          ? []
          : [
              { text: "For all the others", on: p.to === "all", run: go({ to: "all" }) },
              { text: "Do not send this", on: p.to === "skip", run: go({ to: "skip" }) },
            ]),
      ];
    },
    team: () => [
      { text: "One agent", value: false, on: !g.team, why: "One session does the full task." },
      {
        text: "A team",
        value: true,
        on: g.team,
        why: "A lead starts workers as companion sessions. Only the lead asks you.",
      },
    ],
    project: () => [
      ...names.map((name) => ({ text: name, value: name, on: name === g.project, why: closed(name) })),
      ...(names.length ? [] : [unknown]),
    ],
    also: () =>
      names
        .filter((name) => name !== g.project)
        .map((name) => ({
          text: name,
          on: g.also.includes(name),
          why: closed(name),
          value: g.also.includes(name) ? g.also.filter((n) => n !== name) : [...g.also, name],
        })),
    launch: () => agents(g.launch),
    workers: () => [
      { text: "The lead decides", on: !g.workers, why: "It selects an agent for each worker." },
      ...agents(g.workers),
    ],
    workspace: () => [
      ...setup.workspaces.filter(has).map((name) => ({ text: name, value: name, on: name === g.workspace })),
      ...(typed && !setup.workspaces.includes(typed)
        ? [{ text: `New workspace “${typed}”`, value: typed, why: "agterm creates it." }]
        : []),
    ],
  }[picker]();
}
const asked1 = (x) => {
  const all = x.question.decisions;
  return all.length > 1 ? `${all.length} questions` : oneLine(all[0]?.question || x.title);
};
function closePicker() {
  const was = picker;
  picker = words = "";
  keep();
  fill();
  // The user continues to write. On a touch screen, the focus in a field opens the keyboard.
  const back = was === "place" ? $("places").querySelectorAll(".tag")[nth] : null;
  (
    back || (touch.matches || !solo() ? $("chips").querySelector(`[data-field="${was}"]`) : $("text"))
  )?.focus();
}
function drawPicker() {
  const g = guess(),
    many = picker === "also";
  const list = () =>
    choices(g).map((c) =>
      el(
        "button",
        {
          type: "button",
          "aria-pressed": `${!!c.on}`,
          disabled: c.off,
          onclick: () => {
            pieces[nth].routed = false;
            if (c.run) c.run();
            else pieces[nth].over[picker] = c.value;
            if (!many) return closePicker();
            const at = box.scrollTop;
            keep();
            fill();
            $("picks").querySelector(".choices").scrollTop = at;
            if (!touch.matches) $("picks").querySelector("input").focus({ preventScroll: true });
          },
        },
        el("span", null, c.on ? "✓" : ""),
        el("span", null, c.text),
        c.why && el("small", null, c.why),
      ),
    );
  const box = el("div", { class: "choices" }, list());
  $("picks").replaceChildren(
    el(
      "div",
      { class: "titlebar" },
      el(
        "span",
        { class: "small dim" },
        picker === "place" ? "Where does it go?" : FIELDS.find((f) => f[0] === picker)[2],
      ),
      pieces[nth].over[picker] !== undefined &&
        button(
          "link",
          () => {
            delete pieces[nth].over[picker];
            closePicker();
          },
          "Use the guess",
        ),
      button("link", closePicker, "Done"),
    ),
    ["place", "project", "also", "workspace"].includes(picker)
      ? el("input", {
          "aria-label": "Find or write a name",
          placeholder:
            picker === "workspace"
              ? "Find, or name a new one"
              : picker === "place"
                ? "Find a task or a repository"
                : "Find a repository",
          autocomplete: "off",
          value: words,
          oninput: (e) => {
            words = e.target.value;
            box.replaceChildren(...list());
          },
          onkeydown: (e) => {
            if (e.key !== "Enter" || e.metaKey) return;
            e.preventDefault();
            box.querySelector("button:not(:disabled)")?.click();
          },
        })
      : "",
    box,
  );
}
// Where a piece goes: the class of its color, a sign, the name, and what then happens.
function aim(p) {
  if (p.to === "all") return ["", "∗", "For all the others"];
  if (p.to === "skip") return ["", "", "Not sent"];
  if (!p.to) return ["ask", "?", "Where does it go?"];
  if (p.to === "new") {
    const g = guess(p),
      name = [g.project || "?", ...g.also].join(", ");
    return [
      "add",
      "+",
      `New task in ${name}`,
      g.fault || !g.launch
        ? ""
        : `Starts ${agentName(g.launch)}${g.team ? " with a team" : ""}, autopilot ${p.pilot ? "on" : "off"}`,
    ];
  }
  const x = state.now.find((y) => y.id === p.task);
  if (x?.question)
    return ["ask", "↩", `Answer: ${asked1(x)}`, x.question.guarded ? "" : `Your answer in “${x.title}”`];
  const again = !x || ended(x) || x.needs === "closed";
  return [
    "add-to",
    "→",
    x?.title || p.title || `Task ${p.task}`,
    again && "Its agent starts again and gets this",
  ];
}
// An answer that cannot be undone does not go out with other texts, behind one button.
// More than one question needs an answer to each.
const many = (x) => x.question?.decisions.length > 1;
const guarded = (p) =>
  p.to === "task" && state.now.find((x) => x.id === p.task && (x.question?.guarded || many(x)));
const moved = (p) => p.to === "task" && asksNow(p.task) !== (p.asked || 0);
// Two phrases for one task go to it together.
const targets = () =>
  new Set(pieces.filter(lives).map((p, i) => (p.to === "task" ? p.task : `new ${i}`))).size;
function stuck() {
  if (!pieces.some(lives)) return "Nothing goes out.";
  if (pieces.some((p) => !p.to)) return solo() ? "Select a place." : "Select a place for each phrase.";
  if (pieces.some(moved)) return "The question of a task changed. Look at it again.";
  if (pieces.some(guarded)) return "Give one answer in its task.";
  if (pieces.some((p) => lives(p) && !textOf(p).trim())) return "One phrase is empty.";
  return pieces.filter((p) => p.to === "new").map((p) => guess(p).fault)[0] || "";
}
// Whose router reads the text: of its repository, of the view, of the last repository, or the only one.
function routerOf() {
  const g = guess(pieces[0]),
    has = (name) => !!name && !!state.router?.[name],
    secret = setup.private.includes(report?.space) ? report.space : g.told && g.only;
  if (report && !report.hub) return "";
  if (secret) return has(secret) ? secret : "";
  if (!g.told && setup.private.includes(space)) return has(space) ? space : "";
  return [g.told && g.home, space, g.home, Object.keys(state.router || {})[0]].find(has) || "";
}
const ready = () => {
  const account = setup && routerOf();
  return !!account && !state.router[account].why;
};
// After dictation the text goes to the router without a push, but not to an account that is only a guess.
const asksAlone = () => {
  if (byHand || !ready()) return false;
  const g = guess(pieces[0]);
  return state.spaces.length < 2 || [space, g.told && g.home].includes(routerOf());
};
const reads = () => !!routing && routing.into === report && !routing.done && !routing.late;
const placed = () => byHand || !solo() || !!routing?.parts || !ready();
const replied = () => !!routing?.reply && !placed(); // an answer, and nothing to send
function fill() {
  if (!setup || !$("new").open) return;
  nth = Math.min(nth, pieces.length - 1);
  const focused = $("chips").querySelector(":focus")?.dataset.field,
    text = $("text").value.trim(),
    p = pieces[nth],
    g = guess(p),
    shown = !reads() && placed() && (!!text || !solo() || attached.length > 0),
    // A selected agent that the repository does not take has no effect.
    set = (name) => p.over[name] !== undefined && (name === "also" || p.over[name] === g[name]);
  $("chips").replaceChildren(
    ...FIELDS.filter(([name]) => name !== "workers" || g.team).map(([name, label, long, value]) =>
      el(
        "button",
        {
          type: "button",
          "data-field": name,
          "aria-expanded": `${picker === name}`,
          "aria-label": `${long}: ${value(g) || "none"}. Change`,
          class: `chip${set(name) ? " set" : ""}${
            g.unknown &&
            (name === "also" ? g.also : name === "project" ? [g.project] : []).includes(g.unknown)
              ? " bad"
              : ""
          }`,
          onclick: () => pick(name),
        },
        value(g) ? [el("span", null, `${label} `), value(g)] : "+ Repository",
      ),
    ),
  );
  if (focused) $("chips").querySelector(`[data-field="${focused}"]`)?.focus();
  if (!shown) picker = "";
  $("pilot").checked = p.pilot;
  drawPlaces(shown);
  $("settings").hidden = !shown || !settings || p.to !== "new";
  $("picks").hidden = !picker;
  if (picker) drawPicker();
  $("text").parentNode.hidden = !solo();
  const why = shown ? stuck() : "",
    live = pieces.filter(lives),
    count = targets(),
    held = starting || receiving() > 0 || speaks("new"),
    voice = attached.some(sound) && live.some((p) => p.to === "new");
  $("plan").className = why ? "bad" : "dim";
  $("plan").textContent =
    why ||
    (reads() || !text
      ? ""
      : !shown
        ? `The router of ${routerOf()} finds the places.`
        : voice
          ? "The agent gets your text, not the voice note."
          : "");
  $("text").readOnly = (starting && report === leaving) || reads();
  $("start").disabled = held || reads() || (solo() && !text) || !!why;
  $("start").replaceChildren(
    reads()
      ? "Finds the places…"
      : replied() && text === routing.text
        ? "Done "
        : !shown && ready()
          ? "Next "
          : count > 1
            ? `Send to ${count} places `
            : live[0]?.to === "new"
              ? "Start "
              : "Send ",
    reads() ? "" : kbd("⌘↵"),
  );
  drawFiles();
  drawAdvice();
  const about = { text: text.slice(0, 1000), project: named(g.project)?.path || "" };
  findSimilar(
    !shown || !solo() || routing?.done || p.to !== "new" || (report && !report.hub) || !text
      ? ""
      : `/api/similar?${new URLSearchParams(about)}`,
  );
}
function pick(name, i = nth) {
  if (picker === name && nth === i) return closePicker();
  nth = i;
  picker = name;
  words = "";
  fill();
  (
    $("picks").querySelector(touch.matches ? "[aria-pressed=true]" : "input, [aria-pressed=true]") ||
    $("picks").querySelector(".choices button")
  )?.focus();
}
// The text of each piece is a field of its own. A redraw keeps the focus and the cursor in it.
function drawPlaces(shown) {
  const look = JSON.stringify([
    shown,
    nth,
    pieces.map((p) => [
      shown && aim(p),
      p.ways?.map((way) => aim({ ...placeOf(way, p.text), text: p.text })),
      !!guarded(p),
      p.to,
      moved(p),
    ]),
    starting,
    solo(),
    routing?.left,
  ]);
  if ($("places").dataset.drawn === look) return;
  drawVoice();
  $("places").dataset.drawn = look;
  const field = document.activeElement?.dataset?.piece,
    cursor = field && [document.activeElement.selectionStart, document.activeElement.selectionEnd],
    active = document.activeElement,
    tagged = [...$("places").querySelectorAll(".tag")].indexOf(active);
  $("new").querySelector("form").append($("settings"), $("picks")); // out of the rows that go
  const rows = !shown
    ? []
    : pieces.map((p, i) => {
        const [cls, mark, name, under] = aim(p),
          stop = guarded(p);
        return el(
          "div",
          { class: `piece ${cls && `to-${cls}`}${p.to === "skip" ? " off" : ""}` },
          el(
            "button",
            {
              type: "button",
              class: "tag",
              disabled: starting,
              "aria-label": `${name}. Change the place`,
              onclick: () => pick("place", i),
            },
            el("span", null, [mark, name].filter(Boolean).join(" ")),
          ),
          !solo() &&
            el(
              "textarea",
              {
                rows: 1,
                "data-piece": i,
                readonly: starting,
                "aria-label": `Text for: ${name}`,
                oninput: (e) => {
                  p.text = e.target.value;
                  changed("new"); // "As spoken" would remove this correction
                  keep();
                  fill();
                },
              },
              p.text,
            ),
          (under || stop || moved(p) || (!p.to && p.ways)) &&
            el(
              "p",
              { class: "under" },
              !moved(p) && under,
              p.to === "new" &&
                under &&
                button(
                  "link",
                  () => {
                    settings = !(settings && nth === i);
                    nth = i;
                    picker = "";
                    fill();
                  },
                  "Change",
                ),
              moved(p) && "The question of this task changed. ",
              moved(p) &&
                button(
                  "plain",
                  () => {
                    p.asked = asksNow(p.task);
                    keep();
                    fill();
                  },
                  "Send it there anyway",
                ),
              stop && (many(stop) ? "Each question needs its answer. " : "This cannot be undone. "),
              stop && button("plain", () => answerThere(p, stop), "Open the task and answer"),
              !p.to &&
                p.ways?.map((way) => {
                  const to = placeOf(way, p.text); // with the question that this button names
                  return button(
                    "plain",
                    () => {
                      const kept = mentioned(p.text).length ? "" : p.chosen; // the router can have refused since
                      Object.assign(p, to, { ways: null, routed: false, owner: to.owner || kept || "" });
                      keep();
                      fill();
                    },
                    way.to === "task" ? aim(to)[2] : `New task${way.name ? ` in ${way.name}` : ""}`,
                  );
                }),
            ),
        );
      });
  if (shown && !solo())
    rows.push(
      el(
        "p",
        { class: "small dim left" },
        routing?.left?.length > 0 && `Left out: ${routing.left.map((one) => `“${one}”`).join(", ")}. `,
        button("link", rejoin, "Back to one text"),
      ),
    );
  $("places").replaceChildren(...rows);
  (rows[nth] || $("places")).after($("settings"), $("picks"));
  const again = field && $("places").querySelector(`[data-piece="${field}"]`);
  if (again) {
    again.focus();
    again.setSelectionRange(...cursor);
  } else if (tagged >= 0 && !picker) rows[tagged]?.querySelector(".tag")?.focus();
  else if (active?.isConnected && $("new").contains(active)) active.focus(); // it moved with the settings
}
const sound = (name) => /\.(m4a|wav|mp3|caf|aiff)$/.test(name);
function setFiles(names) {
  attached = names;
  if (!report) saved("files", JSON.stringify(names));
  hold();
  drawLine();
  if (picker)
    drawFiles(); // the user writes in the search field of a list
  else fill();
}
// The text of a draft is on its way to an agent, and the draft goes with it.
const locked = () => starting && !!report && report === leaving;
const receiving = () => coming.filter((into) => into === report).length;
function leaves(files) {
  starting = true;
  leaving = report;
  sending = files;
  changed("new");
  fill();
}
function drawFiles() {
  $("files").hidden = (!!report && !report.hub) || (!solo() && !attached.length && !receiving());
  const drawn = `${attached} ${receiving()}`;
  if ($("files").dataset.drawn === drawn) return; // a sound can play here
  $("files").dataset.drawn = drawn;
  const remove = (name) =>
    el(
      "button",
      {
        type: "button",
        class: "link",
        "aria-label": sound(name) ? "Remove the voice note" : "Remove the image",
        onclick: () => {
          if (locked() || (starting && sending.includes(name))) return; // an agent opens it soon
          setFiles(attached.filter((other) => other !== name));
          // The hub still has the draft with this file until the window closes.
          if (!report?.files?.includes(name)) post("forget", { file: name });
        },
      },
      "✕",
    );
  $("files").replaceChildren(
    ...attached.map((name) =>
      el(
        "span",
        { class: "file" },
        sound(name)
          ? button("link", (e) => play(e.target, name), "Listen to the voice note")
          : el("img", { src: `/api/file?name=${name}`, alt: "Attached image" }),
        remove(name),
      ),
    ),
    receiving() ? el("span", { class: "dim small" }, "The hub reads the file…") : "",
    button("chip", pasteImage, "Paste from the Mac"),
  );
}
async function play(place, name) {
  const reply = await fetch(`/api/file?name=${name}`);
  if (!reply.ok) return note("The voice note is gone.");
  const player = el("audio", { controls: true, src: URL.createObjectURL(await reply.blob()) });
  place.replaceWith(player);
  player.play().catch(() => {});
}
// Each way to add a file. A sound also gives its words.
async function attach(send) {
  if (locked()) return;
  const into = report;
  coming.push(into);
  fill();
  if (!setup) await choosing;
  const from = report === into ? whose() : { draft: into?.hub };
  const got = await send();
  coming.splice(coming.indexOf(into), 1);
  if (!got) return fill();
  const closed = !$("new").open || report !== into;
  if (closed || (got.text && apart())) {
    fill();
    if (await post("later", { ...from, text: got.text, files: [got.file] }))
      note(
        closed
          ? "You closed the text before the file came. The file is in Drafts."
          : "These phrases are for two private accounts. The file is in Drafts.",
      );
    return;
  }
  setFiles([...attached, got.file]);
  if (got.fault) note(got.fault);
  if (!got.text) return;
  if (!solo() || routing) rejoin(); // the router did not see these words
  $("text").value = [$("text").value.trimEnd(), got.text].filter(Boolean).join("\n");
  $("text").oninput();
}
const upload = (file) => async () => {
  try {
    const reply = await fetch("/api/file", {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    });
    const got = await reply.json();
    if (!reply.ok) throw new Error(got.error);
    return got;
  } catch (e) {
    note(e instanceof TypeError ? "The hub did not take the file." : e.message);
    return null;
  }
};
// agterm gives a page no pasted files, so the server reads the clipboard of the Mac.
const pasteImage = () => attach(() => post("paste", {}));
document.addEventListener("paste", (e) => {
  if (!$("new").open || (report && !report.hub)) return;
  const all = [...(e.clipboardData?.files || [])];
  if (!all.length && (e.clipboardData?.types.length || 0) > 0) return; // text
  e.preventDefault();
  if (!all.length) pasteImage();
  for (const file of all) attach(upload(file));
});
document.addEventListener("dragover", (e) => {
  if (e.dataTransfer?.types.includes("Files")) e.preventDefault();
});
document.addEventListener("drop", (e) => {
  const all = [...(e.dataTransfer?.files || [])];
  if (!all.length) return;
  e.preventDefault();
  if (report && !report.hub) return;
  compose();
  for (const file of all) attach(upload(file));
});

function drawAdvice() {
  const account = (!report || report.hub) && routerOf(),
    { session, why } = state.router[account] || {},
    text = $("text").value.trim(),
    say = (words) => el("span", { class: "say" }, words),
    show = button("link", () => reveal({ session }), "Show the router"),
    myself = button("link", chooseByHand, "Select the place myself");
  const parts = !account
    ? []
    : reads()
      ? [say("The router reads the text. You can close this and look later."), myself, show]
      : why === "off"
        ? [
            say("The router does not run, so select the place yourself."),
            button("plain", () => startRouter(account), "Start the router"),
          ]
        : why
          ? [
              say(
                why === "two"
                  ? "Two sessions say that they are the router."
                  : "The agent of the router ended.",
              ),
            ]
          : routing?.late
            ? [say("The router did not answer. Select the place yourself."), myself, show]
            : !solo()
              ? []
              : !text
                ? []
                : placed()
                  ? [button("link", askRouter, routing?.done ? "Ask the router again" : "Ask the router")]
                  : [myself];
  const drawn = JSON.stringify([
    account,
    session,
    why,
    !!text,
    reads(),
    placed(),
    routing?.late,
    routing?.done,
    solo(),
  ]);
  $("advice").hidden = !parts.length;
  $("reply").hidden = !routing?.reply;
  if ($("advice").dataset.drawn === drawn) return; // the focus stays on its button
  $("advice").dataset.drawn = drawn;
  $("advice").replaceChildren(...parts);
  $("reply").replaceChildren(...(routing?.reply ? replyParts() : []));
}
// The tasks that the answer names, so that the user can go there.
function replyParts() {
  const ids = [...routing.reply.matchAll(/(?:task|задач\p{L}*|משימה|#)\s*#?(\d+)/giu)].map((m) => +m[1]),
    tasks = [...new Set(ids)].map((id) => state.now.find((x) => x.id === id)).filter(Boolean);
  return [
    markdown(routing.reply),
    tasks.length > 0 &&
      el(
        "div",
        { class: "actions" },
        tasks.map((x) => button("plain", () => goTo(key(x)), x.title)),
      ),
  ].filter(Boolean);
}
// The hub examines whose work the text is.
const places = (g) => ({
  space: g.only || "",
  named: foldersIn(g.text),
  project: named(g.project)?.path || "",
  also: g.also.map((name) => named(name)?.path).filter(Boolean),
});
// The text and the files of a draft that the hub did not take yet. They outlive the page.
// Another page can have changed it, thus each access reads it again.
const unsaved = () => JSON.parse(saved("unsaved") || "{}");
const release = (hub) => saved("unsaved", JSON.stringify({ ...unsaved(), [hub]: undefined }));
// The user selected a private place for a draft that has none.
const claimed = () =>
  setup ? !secretOf({ space: report.was }) && !!placedOwner() : report.space !== report.was;
function hold() {
  if (!report?.hub || report.begun) return;
  const text = allWords(),
    same = text === report.text && `${attached}` === `${report.files}` && !claimed();
  // The hub keeps the last text. The entry of another page is not from here.
  if (same || (!text.trim() && !attached.length)) return report.held && release(report.hub);
  report.held = true;
  // With the text that this page opened: the hub can have a newer one from another page.
  const edit = { text, files: attached, base: report.text, seen: report.files, space: placedOwner() };
  saved("unsaved", JSON.stringify({ ...unsaved(), [report.hub]: edit }));
}
// The user answers in the line, so autopilot must not answer before the text goes out.
function decideAll() {
  for (const p of pieces) {
    const x = p.to === "task" && p.asked && !moved(p) && state.now.find((y) => y.id === p.task);
    if (x) decide(x);
  }
}
// The text outlives the page, also with its places.
function keep() {
  hold();
  decideAll();
  if (!report) saved("pieces", JSON.stringify({ pieces, routing, byHand }));
  queueMicrotask(draw); // the list shows where the text goes
}
function chooseByHand() {
  byHand = true;
  dropRouting();
}
function dropRouting() {
  routing = null;
  keep();
  fill();
}
// The text of the router with the corrections of the user, and where each piece stands in it.
function joined() {
  const at = [];
  let out = "",
    last = 0;
  for (const p of pieces) {
    out += routing.text.slice(last, p.at);
    at.push(out.length);
    out += p.text;
    last = p.at + p.first.length;
  }
  return [out + routing.text.slice(last), at];
}
const allWords = () => (solo() ? $("text").value : joined()[0]);
// The private accounts that the user selected for the text. The words speak for themselves, also in a part of it.
function selectedOwners() {
  const mine = pieces.filter((p) => !p.routed),
    owners = pieces.map((p) => (p.routed ? p.chosen : p.owner));
  if (setup) {
    const places = mine.flatMap((p) => [p.over.project, ...(p.over.also || [])]);
    owners.push(secretOf(report), ...places.map((name) => secretOf(name && named(name))));
  }
  return [...new Set(owners.filter(Boolean))];
}
const selectedOwner = () => selectedOwners()[0] || "";
// The same, or the account of a place from the router. The words can change, so they do not count here.
const placedOwner = () =>
  selectedOwner() ||
  pieces.map((p) => p.owner || (setup && secretOf(p.over.project && named(p.over.project)))).find(Boolean) ||
  "";
// The private account whose work the text is, as far as the user, the router or the words said it.
function theirWork() {
  if (!setup) return report?.space || selectedOwner(); // the hub knows if it is private
  return selectedOwner() || pieces.map((p) => guess(p)).find((g) => g.told && g.only)?.only || "";
}
// One text has one account, so the phrases for two private accounts stay apart.
function apart() {
  if (solo() || selectedOwners().length < 2) return false;
  note("These phrases are for two private accounts. Send them first.");
  return true;
}
// All pieces are one text again.
function rejoin() {
  if (apart()) return;
  const owners = selectedOwners(),
    [one] = pieces;
  if (!solo()) {
    $("text").value = allWords();
    if (!report) saved("new", $("text").value);
  }
  byHand &&= solo(); // one place that the user selected stays
  pieces = [solo() ? one : { ...blank(), owner: owners[0] || "" }];
  claim();
  nth = 0;
  settings = false;
  dropRouting();
}
// The router reads the text again, and the account that the user selected counts more than its last proposal.
function claim() {
  const [one] = pieces;
  if (solo() && one.routed && one.chosen) Object.assign(one, { owner: one.chosen, routed: false });
}
const nothing = () => ({ pieces: [blank()], routing: null, byHand: false });
function emptyLine() {
  $("text").value = "";
  if (!report) saved("new", "");
  ({ pieces, routing, byHand } = nothing());
  keep();
}
function doneReading() {
  if (report) routing = null;
  else {
    for (const file of attached) post("forget", { file });
    emptyLine();
    setFiles([]);
  }
  $("new").close();
}
async function askRouter() {
  claim();
  const text = $("text").value.trim(),
    g = guess(pieces[0]),
    // The answer to a question of the router is in the changed text, so the same text can go again.
    input = { text, at: now(), into: report, owner: selectedOwner(), whose: theirWork() };
  if (!text || starting || receiving() || speaks("new")) return;
  if (speech?.phase === "correct") changed("new"); // it would change the text under the router
  routing = input;
  byHand = settings = false;
  picker = "";
  keep();
  fill();
  const got = await post("route", {
    text,
    account: routerOf(),
    ...(g.told ? places(g) : {}),
    selected: pieces[0].over.project,
    files: attached,
    draft: report?.hub,
  });
  if (got) input.id = got.input;
  else input.late = true; // it can wait behind a draft that is open now
  if (routing !== input) return;
  if (!got) {
    routing = null;
    byHand = true; // the note says why the router cannot do it
  }
  settle();
  keep();
  fill();
}
async function startRouter(account) {
  if (await post("router", { account })) note("The router starts. It is ready in some seconds.");
}
// Whose private work a part is. A task and a repository in its words say it. A part that names nothing belongs to the
// account of the full text if it is new work without a place, and else to the account that the user selected.
const ownerOf = (way, text) => {
  if (way.owner || mentioned(text).length) return way.owner || "";
  return (way.to === "new" && !way.name ? routing?.whose : routing?.owner) || "";
};
// Until the user selects a place for the piece. The account that the user selected for the full text stays known.
const proposed = () => ({ routed: true, chosen: routing?.owner || "" });
const placeOf = (way, text) => ({
  ...blank(),
  ...(way.to === "new"
    ? { over: way.name ? { project: way.name } : {} }
    : { to: way.to, task: way.task, title: way.title, asked: asksNow(way.task) }),
  owner: ownerOf(way, text),
  ...proposed(),
});
// The answer of the router can come while the line is closed.
function settle() {
  if (!routing || routing.into !== report) return;
  const got = routing.id && state.inputs.find((one) => one.id === routing.id);
  // The router can answer again, after the user corrects it in its terminal.
  if (routing.done && (!got || got.answered === routing.answered)) return;
  if (!got) {
    routing.late ||= now() - routing.at > 60;
    return;
  }
  if (!setup) return; // the places need the repositories
  if ($("text").value.trim() !== routing.text) {
    if (routing.done) return; // the user took a phrase out: the line stays as it is
    routing = null; // the answer is about words that changed
    return keep();
  }
  const { text } = routing,
    found = got.parts
      .map((part, n) => ({ ...part, n }))
      .filter((part) => part.ways[0].to !== "question")
      .map(({ ways, n, text, at }) => ({
        ...(ways.length > 1 ? { ...blank(), to: "", ways, ...proposed() } : placeOf(ways[0], text)),
        n,
        text,
        first: text,
        at,
      })),
    // A longer rest can be an order that the router did not understand, so the user sees it.
    long = got.reply ? [] : got.rest.filter((one) => one.length > 15 && one.includes(" "));
  Object.assign(routing, {
    done: true,
    answered: got.answered,
    late: !found.length && !got.reply,
    parts: found.length,
    reply: got.reply,
    left: got.rest.filter((one) => !long.includes(one)),
  });
  byHand = settings = false;
  nth = 0;
  picker = "";
  if (found.length) {
    // A rest can have the same words as a part, so it is the first place outside the parts.
    const free = (one, from = 0) => {
      const at = text.indexOf(one, from);
      const inside = got.parts.find((p) => at < p.at + p.text.length && p.at < at + one.length);
      return inside ? free(one, inside.at + inside.text.length) : at;
    };
    let from = 0; // the same words can be left out two times
    const left = long.map((one) => {
      const at = free(one, from);
      from = at + one.length;
      return { ...blank(), to: "skip", text: one, first: one, at, ...proposed() };
    });
    pieces = [...found, ...left].sort((a, b) => a.at - b.at);
    if (pieces.length === 1) {
      if (pieces[0].to === "all") pieces[0].to = "";
      pieces[0].split = !!got.reply; // the question to the router does not go to an agent
    }
  }
  keep();
  drawLine();
}
function answerThere(p, x) {
  const named = mentioned(textOf(p)).map((name) => setup.projects.find((one) => one.name === name).space),
    theirs = [p.owner, report?.space, ...named].find((s) => setup.private.includes(s));
  if (theirs && (x.account !== theirs || x.space !== theirs))
    return note(`This text is ${theirs}, and the task is not.`);
  const field = `${key(x)}/0`;
  drafts[field] = [drafts[field], textOf(p).trim()].filter(Boolean).join("\n");
  saved("drafts", JSON.stringify(drafts));
  if (pieces.length === 1) emptyLine();
  else {
    p.text = "";
    const [text, at] = joined();
    routing.text = text;
    pieces.forEach((q, i) => {
      Object.assign(q, { at: at[i], first: q.text });
    });
    pieces = pieces.filter((q) => q !== p);
    pieces[0].split = true;
    nth = 0;
    keep();
  }
  goTo(key(x));
  draw(true);
}
// The hub sends the text now. What the user wrote after that stays.
function handedOver(found, text, files) {
  if (found) {
    found.begun = true;
    delete drafts[found.draft];
    saved("drafts", JSON.stringify(drafts));
    release(found.hub);
    return;
  }
  const same = saved("new") === text,
    rest = (report ? report.kept.attached : attached).filter((name) => !files.includes(name));
  saved("files", JSON.stringify(rest));
  if (same) saved("new", "");
  if (report) {
    report.kept.attached = rest;
    if (!same) return;
    Object.assign(report.kept, nothing());
    saved("pieces", JSON.stringify(nothing()));
    return;
  }
  attached = rest;
  if (same) emptyLine();
}
const foldersIn = (words) => mentioned(words).map((name) => named(name).path);
// The same text to the same places has one ticket until the hub replies, so a second push sends nothing twice.
const tickets = () => JSON.parse(saved("tickets") || "{}");
function ticketFor(order) {
  const id = tickets()[order] || crypto.randomUUID();
  const last = Object.entries({ ...tickets(), [order]: id }).slice(-9);
  saved("tickets", JSON.stringify(Object.fromEntries(last)));
  return id;
}
async function sendAll() {
  const found = report, // the user can close the line before the reply, and open it again
    text = $("text").value,
    files = attached,
    common = pieces.filter((p) => p.to === "all").map((p) => p.text.trim()),
    live = pieces.filter(lives),
    used = [],
    first = live.filter((p, i) => p.to !== "task" || live.findIndex((q) => q.task === p.task) === i),
    parts = first.map((p) => {
      const group = p.to === "task" ? live.filter((q) => q.task === p.task) : [p],
        words = [...group.map((q) => textOf(q).trim()), ...common].join("\n\n"),
        owner = [...group, ...pieces.filter((q) => q.to === "all")].map((q) => q.owner).find(Boolean),
        part = group.map((q) => q.n).filter((n) => n !== undefined);
      if (p.to === "task") {
        const to = p.asked ? { do: "answer", question: p.asked } : { do: "add" };
        return { ...to, task: p.task, text: words, space: owner, named: foldersIn(words), part };
      }
      const g = guess(p);
      used.push(g);
      p.last = { project: g.project, launch: g.launch };
      return {
        do: "begin",
        text: words,
        ...places(g),
        space: g.only || owner,
        named: foldersIn(words),
        launch: g.launch,
        workspace: g.workspace,
        team: g.team,
        workers: g.workers,
        autopilot: p.pilot,
        goal: found?.goal,
        part,
      };
    }),
    was = { text: allWords(), pieces, routing, byHand, files };
  leaves(files);
  const order = JSON.stringify([was.text, parts, files]);
  const got = await post("send", {
    ticket: ticketFor(order),
    input: routing?.id,
    text: was.text,
    parts,
    files,
    draft: found?.hub,
    seen: found?.files,
    base: found?.hub && found.text,
  });
  starting = false;
  if (!got) {
    keep();
    return fill();
  }
  saved("tickets", JSON.stringify({ ...tickets(), [order]: undefined }));
  for (const g of used) {
    saved(`launch ${g.home || ""}`, g.launch);
    if (!found) saved("project", g.project);
  }
  outgoing[got.id] = was;
  handedOver(found, text, files);
  if ($("new").open && report === found) $("new").close();
  else fill();
  drawLine();
}
async function takeBack(id) {
  const body = await post("unsend", { id }); // the text is in Drafts now, also if this page does not get the reply
  if (!body) return;
  if (body.draft) return note("The text is in Drafts again.");
  const was = outgoing[id] || (!body.whose && body); // another page can have sent it
  // The line does not know that a text is private if it names no repository. The draft does.
  if (!was || $("new").open || $("text").value.trim() || attached.length)
    return note("The text is in Drafts.");
  $("text").value = was.text;
  saved("new", was.text);
  setFiles(was.files);
  pieces = was.pieces || [blank()];
  routing = was.routing || null;
  byHand = !!was.byHand;
  keep();
  compose();
  post("draft", { draft: body.saved, delete: true, keep: true, base: body.text, files: body.files });
}

// The line at the bottom: what goes out, and the way to say the next thing.
const partName = (p) => {
  const x = p.task && [...state.now, ...other].find((y) => y.id === p.task);
  return p.do === "begin"
    ? `new task in ${p.project.split("/").pop()}`
    : p.do === "answer"
      ? `answer in “${x?.title || p.task}”`
      : `“${x?.title || `Task ${p.task}`}”`;
};
function drawLine() {
  const time = now(),
    news = state.outbox.filter((one) => {
      const bad = one.parts.some((p) => p.fault);
      return !readOut.has(one.id) && (!one.ended || bad || time - one.due < 25);
    });
  const look = JSON.stringify([
    news.map((one) => [one.id, one.ended, one.due > time, one.parts.map((p) => [p.state, partName(p)])]),
    $("text").value.slice(0, 200),
    pieces.length,
    !!routing?.reply,
    reads(),
    onMac(),
    speech?.phase,
  ]);
  if ($("line").dataset.drawn === look) return;
  $("line").dataset.drawn = look;
  $("outgoing").replaceChildren(
    ...news.map((one) => {
      const bad = one.parts.filter((p) => p.fault),
        good = one.parts.filter((p) => !p.fault),
        names = (all) => all.map(partName).join(", ");
      if (!one.ended && one.due > time)
        return el(
          "div",
          { class: "pending" },
          el("span", { class: "say" }, [`Goes to: ${names(one.parts)} `, tickTo(one.due)]),
          el(
            "button",
            { type: "button", class: "stop", onclick: () => post("hurry", { id: one.id }) },
            "Send now",
          ),
          el(
            "button",
            {
              type: "button",
              id: one === news.at(-1) ? "unsend" : null,
              class: "stop",
              onclick: () => takeBack(one.id),
            },
            "Undo ",
            kbd("u"),
          ),
        );
      if (!one.ended)
        return el("div", { class: "pending" }, el("span", { class: "say" }, "The hub sends it…"));
      return el(
        "div",
        { class: "pending" },
        el(
          "span",
          { class: "say" },
          good.length > 0 && el("span", { class: "good" }, `✓ Sent: ${names(good)}`),
          bad.map((p) =>
            el("span", { class: "bad" }, `Not sent to ${partName(p)}: ${p.fault}. The text is in Drafts.`),
          ),
        ),
        good.length === 1 &&
          el("button", { type: "button", class: "stop", onclick: () => open(`t${good[0].task}`) }, "Show"),
        el(
          "button",
          {
            type: "button",
            class: "stop",
            "aria-label": "Close this message",
            onclick: () => {
              readOut.add(one.id);
              drawLine();
            },
          },
          "✕",
        ),
      );
    }),
  );
  $("talk").replaceChildren(
    onMac()
      ? el(
          "button",
          { type: "button", class: "mic", "aria-label": "Speak", title: "Speak", onclick: speakNew },
          sign("mic"),
        )
      : "",
  );
  const text = oneLine($("text").value);
  $("add").classList.toggle("draft", !!text || !!routing?.reply || attached.length > 0);
  $("add").replaceChildren(
    routing?.reply && !text
      ? `Answer: ${oneLine(routing.text)}`
      : reads()
        ? `The router reads: ${text}`
        : !solo()
          ? `Look at ${pieces.length} phrases: ${text}`
          : text || (attached.length ? "Your files" : "Say or write anything: work, an answer, a question"),
  );
}
const tickTo = (at) => {
  const node = el("b", { class: "tick" });
  node.dataset.at = at;
  node.textContent = `in ${Math.max(0, Math.ceil(at - now()))} s`;
  return node;
};
// The tasks that are similar to the draft. It asks when the user stops to write, and only the last request counts.
let similar = "",
  similarTimer;
function findSimilar(path) {
  if (path === similar) return;
  similar = path;
  clearTimeout(similarTimer);
  if (!path) return drawSimilar([]);
  similarTimer = setTimeout(async () => {
    const found = await fetch(path)
      .then((r) => (r.ok ? r.json() : []))
      .catch(() => []);
    if (path === similar) drawSimilar(found);
  }, 700);
}
function drawSimilar(tasks) {
  const only = setup && guess(pieces[0]).only;
  $("similar").replaceChildren(
    ...(tasks.length ? [el("h3", null, "Similar tasks")] : []),
    ...tasks
      .map((x) => ({ ...x, ...state.now.find((y) => y.id === x.id) }))
      .map((x) =>
        el(
          "div",
          { class: "place" },
          button(
            "",
            () => goTo(key(x)),
            el("span", null, x.title),
            el("small", { class: urgent(x) ? "call" : "dim" }, [kind(x), age(x)].filter(Boolean).join(" · ")),
          ),
          (!only || (x.account === only && x.space === only)) &&
            el(
              "button",
              {
                type: "button",
                class: "link",
                "aria-label": `Send the text to: ${x.title}`,
                onclick: () => {
                  const { id: task, title } = x;
                  Object.assign(pieces[0], {
                    to: "task",
                    task,
                    title,
                    asked: asksNow(task),
                    owner: secretOf(x),
                  });
                  keep();
                  fill();
                  redraw();
                },
              },
              "Send it there",
            ),
        ),
      ),
  );
}
// The entry of the window in the history becomes the entry of the task.
function goTo(task) {
  if (!$("new").open) return open(task);
  if (task === chosen) return $("new").close();
  history.replaceState({ inside: true }, "");
  $("new").close();
  open(task, true);
}
// The keyboard of a phone covers the page, and the page keeps its height.
visualViewport.onresize = visualViewport.onscroll = () => {
  const { height, offsetTop, scale } = visualViewport;
  if (scale > 1) return; // the user made the page larger
  $("new").style.setProperty("--height", `${height}px`);
  $("new").style.setProperty("--top", `${offsetTop}px`);
};
function compose(found) {
  if ($("new").open) return;
  if (found) {
    report = { ...found, was: found.space, kept: { pieces, routing, byHand, attached } };
    attached = found.files || [];
    pieces = [{ ...blank(), over: found.hub ? {} : { also: [], team: false } }];
    routing = null;
    byHand = false;
    $("text").value = found.text;
    const lost = unsaved()[found.hub];
    if (lost) {
      Object.assign(report, {
        text: lost.base,
        files: lost.seen,
        space: lost.space || report.space,
        held: true,
      });
      [$("text").value, attached] = [lost.text, lost.files];
    }
  }
  settings = false;
  nth = 0;
  delete $("places").dataset.drawn; // the rows of the last text edit its pieces
  history.pushState({ dialog: true, inside: history.state?.inside }, "");
  $("new").showModal();
  drawVoice();
  fill(); // not the fields of the last draft
  // A report opens at its first line, which has the sentence of the user.
  const at = found ? 0 : $("text").value.length;
  $("text").focus();
  $("text").setSelectionRange(at, at);
  $("text").scrollTop = found ? 0 : $("text").scrollHeight;
  choosing = readSetup();
}
let choosing = null;
async function readSetup() {
  try {
    setup = await (await fetch("/api/start")).json();
    const { over } = pieces[0];
    if (report?.hub) over.project ??= setup.projects.find((p) => p.path === report.project)?.name;
    else if (report) over.project ??= setup.projects.find((p) => p.path.endsWith("/agent-hub"))?.name || "";
    if (!picker) fill(); // the user writes in the search field of a list
  } catch {
    $("plan").textContent = "No connection to the hub.";
  }
}
$("text").value = saved("new");
if (saved("pieces")) ({ pieces, routing, byHand } = JSON.parse(saved("pieces")));
$("text").oninput = () => {
  if (!report) saved("new", $("text").value);
  if (solo() && !$("text").value.trim()) pieces[0].owner = pieces[0].to === "task" ? pieces[0].owner : "";
  hold();
  decideAll();
  changed("new");
  drawLine();
  picker = words = "";
  fill();
};
$("pilot").onchange = () => {
  pieces[nth].pilot = $("pilot").checked;
  keep();
  fill();
};
$("add").onclick = () => compose();
for (const id of ["new", "help"]) {
  // Only a click on a field moves the focus. Without it, Backspace goes back in WebKit and closes the window.
  $(id).onmousedown = (e) => {
    if (e.target === $(id)) $(id).close();
    else if (!e.target.closest("textarea, input:not([type=checkbox])")) e.preventDefault();
  };
  $(id).querySelector(".leave").onclick = () => $(id).close();
}
$("new").oncancel = (e) => {
  if (!picker) return;
  e.preventDefault();
  closePicker();
};
$("new").onclose = () => {
  picker = words = "";
  hold(); // each change is saved when it occurs, and another page can have a newer line
  findSimilar("");
  changed("new");
  if (report) {
    const { hub, text, files, begun, project } = report,
      owner = placedOwner(),
      now = allWords(),
      changes = now !== text || `${attached}` !== `${files}` || claimed();
    // An empty field does not delete the draft: "Delete" in the list does.
    if (hub && !begun && (now.trim() || attached.length) && changes) {
      const words = { text: now, files: attached, seen: files, base: text };
      post("draft", { draft: hub, ...words, project, space: owner }).then((taken) => {
        if (taken) release(hub);
        if (taken?.moved) note("Another page sent or deleted this draft. Your text is a new one.");
      });
    }
    ({ pieces, routing, byHand, attached } = report.kept);
    report = null;
    $("text").value = saved("new");
  }
  drawLine();
  redraw();
  if (history.state?.dialog) history.back();
};
$("new").querySelector("form").onsubmit = async (e) => {
  e.preventDefault();
  if (!setup) await choosing; // the user was faster than the list of repositories
  if ($("start").disabled) return;
  if (replied() && $("text").value.trim() === routing.text) return doneReading();
  if (placed() && stuck()) return fill(); // the state changed after the last drawing
  if (placed()) sendAll();
  else askRouter();
};

const KEYS = [
  ["1 to 9", "Select an answer"],
  ["Enter", "Send the answers, or open the next task"],
  ["u", "Undo the text, the answer, or a drop"],
  ["r", "Write to the agent"],
  ["e", "Ask for a simpler question"],
  ["a", "Autopilot on or off for this task"],
  ["s", "Replace the agent, the provider or the model"],
  ["o", "Show the terminal"],
  ["j k", "Next or previous task"],
  ["n", "Write work, an answer or a question"],
  ["m", "Speak it"],
  ["/", "Find a task"],
  ["d", "Open or finished tasks"],
  ["w", "The numbers of the week"],
  ["Esc", "Close, or go back"],
];
$("help")
  .querySelector("dl")
  .append(...KEYS.flatMap(([k, text]) => [el("dt", null, kbd(k)), el("dd", null, text)]));
$("pulse").onclick = () => open("numbers");
$("keys").onclick = () => $("help").showModal();
addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.metaKey && $("new").open) {
    e.preventDefault();
    if (e.repeat) return;
    return $("new").querySelector("form").requestSubmit();
  }
  if ($("new").open) {
    // WebKit does not let "cancel" stop the third Esc.
    if (e.key === "Escape" && picker && !e.isComposing) {
      e.preventDefault();
      return closePicker();
    }
    // What the user types while a button has the focus goes to the text.
    const field = e.target.matches("textarea, input:not([type=checkbox])"),
      push = e.key === " " && e.target.matches("button, input"),
      types = e.key.length === 1 || e.key === "Backspace";
    if (types && !e.metaKey && !e.ctrlKey && !field && !push) $("text").focus();
    return;
  }
  if ($("help").open) return;
  if (e.key === "Enter" && e.metaKey && $("swap")) {
    e.preventDefault();
    return e.repeat || $("swap").click();
  }
  if (e.target.matches?.("input, textarea, select")) {
    if (e.key === "Escape") {
      if (e.target.id === "find") clearFind();
      if (e.target.matches("[data-keep]")) wrong = swapping = "";
      e.target.blur();
      draw(true);
    }
    return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.repeat && !/^([jk]|Arrow.*)$/.test(e.key)) return;
  const x = shown,
    all = order(),
    at = all.findIndex((y) => key(y) === chosen),
    go = (y) => y && open(key(y), true);
  if (/^[1-9]$/.test(e.key))
    document
      .querySelectorAll($("swaps") ? "#swaps .opt" : x?.question && !sent ? ".current .opt" : ".card .opt")
      [e.key - 1]?.click();
  else if (e.key === "Enter" && e.target === document.body) ($("next") || $("sendall"))?.click();
  else if (e.key === "u") ($("unsend") || $("undo") || $("restore"))?.click();
  else if (e.key === "j" || e.key === "ArrowDown") go(all[at + 1]);
  else if (e.key === "k" || e.key === "ArrowUp") go(all[at - 1]);
  else if (e.key === "r") document.querySelector(".current [data-say], [data-say]")?.focus();
  else if (e.key === "e" && x?.needs === "question" && x.reachable && !sent) explain(x);
  else if (e.key === "a" && x?.id && !ended(x)) pilot(x);
  else if (e.key === "s" && x?.id && !ended(x)) seek(x);
  else if (e.key === "w") open(chosen === "numbers" ? "" : "numbers");
  else if (e.key === "o" && x?.open) reveal(x);
  else if (e.key === "/") $("find").focus();
  else if (e.key === "n") compose();
  else if (e.key === "m" && onMac()) speakNew();
  else if (e.key === "?") $("help").showModal();
  else if (e.key === "d") turn(tab === "now" ? "done" : "now");
  else if (e.key === "Escape" && find) clearFind();
  else if (e.key === "Escape" && swapping) seek(x);
  else if (e.key === "Escape" && narrow.matches && document.body.dataset.at === "task") leave();
  else return;
  e.preventDefault();
});

choosing = readSetup();
load().then(() => {
  const first = waiting()[0];
  if (!chosen && first && !narrow.matches) open(key(first), true);
});
listen();
setInterval(tick, 1000);
