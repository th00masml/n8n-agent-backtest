"use strict";
const $ = (id) => document.getElementById(id);
const token = location.hash.slice(1);
const names = ["Connect", "Choose", "Change", "Result"];
let step = 1;
let reached = 1;
let connected = false; // lost when the page is loaded again
let loaded = null;
let planned = 0; // number of the newest plan request
let timer = null;

// Texts of models and workflows are added as text, never as HTML.
function el(tag, options, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(options || {})) {
    if (name in node) node[name] = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.filter((child) => child !== null));
  return node;
}

async function api(action, body) {
  let response;
  try {
    response = await fetch(`/api/${action}`, {
      method: "POST",
      headers: { "X-Token": token, "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
  } catch {
    throw new Error("The tool does not answer. Is it still running in the terminal?");
  }
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}

function say(text) {
  $("message").replaceChildren(...(text ? [el("div", { className: "msg bad" }, text)] : []));
  if (text) $("message").scrollIntoView({ block: "center" });
}

function show(number) {
  step = number;
  reached = Math.max(reached, number);
  say("");
  names.forEach((_, i) => ($(["s1", "s2", "s3", "s4"][i]).hidden = i + 1 !== number));
  $("steps").replaceChildren(
    ...names.map((name, i) => {
      const button = el("button", { disabled: i + 1 > reached }, `${i + 1}. ${name}`);
      button.dataset.to = i + 1;
      if (i + 1 === number) button.setAttribute("aria-current", "step");
      const state = i + 1 === number ? "now" : i + 1 <= reached ? "done" : "";
      return el("li", { className: state }, button);
    }),
  );
  scrollTo(0, 0);
  document.querySelector(`#s${number} h1`).focus({ preventScroll: true });
}

async function busy(button, words, work) {
  const text = button.textContent;
  button.disabled = true;
  button.textContent = words;
  say("");
  try {
    await work();
  } catch (error) {
    say(error.message);
  } finally {
    button.disabled = false;
    button.textContent = text;
  }
}

// 1. Connect, 2. Choose

$("connect").onclick = () =>
  busy($("connect"), "Connecting", async () => {
    const { workflows } = await api("connect", { url: $("url").value, key: $("key").value });
    $("list").hidden = !workflows;
    $("manual").hidden = Boolean(workflows);
    const sorted = (workflows || []).sort((a, b) => b.agent - a.agent);
    $("workflows").replaceChildren(
      ...sorted.map((workflow, i) =>
        el(
          "label",
          { className: workflow.agent ? "pick" : "pick off" },
          el("input", {
            type: "radio",
            name: "workflow",
            value: workflow.id,
            disabled: !workflow.agent,
            checked: i === 0 && workflow.agent,
          }),
          el(
            "span",
            null,
            el("b", null, workflow.name),
            el("small", null, workflow.agent ? `Id ${workflow.id}` : "No AI Agent in this workflow."),
          ),
        ),
      ),
    );
    if (workflows && !workflows.some((workflow) => workflow.agent)) {
      $("workflows").prepend(el("p", null, "No workflow has an AI Agent."));
    }
    connected = true;
    loaded = null;
    reached = 2;
    show(2);
  });

$("load").onclick = () =>
  busy($("load"), "Loading, this can take a minute", async () => {
    const picked = document.querySelector("[name=workflow]:checked");
    const workflow = $("manual").hidden ? picked && picked.value : $("workflow").value;
    if (!workflow) throw new Error("Pick a workflow first.");
    loaded = await api("load", { workflow, limit: Number($("limit").value) });
    const skipped = Object.entries(loaded.skipped).map(
      ([reason, count]) => `${count} skipped: ${reason.replaceAll("_", " ")}.`,
    );
    const parts = [`${loaded.exact} executions can be rebuilt exactly.`, ...skipped];
    if (!loaded.exact && !loaded.approx) {
      throw new Error(
        skipped.length ? `No execution can be used. ${skipped.join(" ")}` : "No successful execution found.",
      );
    }
    $("found").textContent = parts.join(" ");
    $("approxrow").hidden = !loaded.approx;
    $("approx").checked = !loaded.exact;
    $("approxtext").textContent = `Also use ${loaded.approx} executions with an uncertain part`;
    const old = loaded.recorded_models[0] || "";
    $("oldname").textContent = old;
    const service = guess(old);
    if (service !== null) $("service").value = $("oldservice").value = service;
    reached = 3;
    show(3);
    refresh();
  });

function guess(model) {
  if (/^claude/i.test(model)) return "https://api.anthropic.com/v1";
  if (/^(gpt|chatgpt|o\d)/i.test(model)) return "https://api.openai.com/v1";
  return null;
}

// 3. Change

const mode = () => document.querySelector("[name=change]:checked").value;

function change() {
  const old = loaded.recorded_models[0] || "";
  const prompt = mode() === "prompt";
  const base_url = $("service").value || $("address").value;
  const other = prompt ? base_url : $("oldservice").value || $("oldaddress").value;
  const model = prompt ? old : $("model").value.trim();
  const prices = {};
  for (const name of new Set([model, old])) {
    const [input, output] = ["input", "output"].map((kind) => priceField(name, kind));
    if (input && output && input.value !== "" && output.value !== "") {
      prices[name] = { input: Number(input.value), output: Number(output.value) };
    }
  }
  return {
    model,
    base_url,
    key: $("modelkey").value,
    repeats: Number($("repeats").value),
    prompt: prompt ? $("prompt").value : null,
    baseline: $("again").checked
      ? { model: old, base_url: other, key: other === base_url ? "" : $("oldkey").value }
      : null,
    include_approx: $("approx").checked,
    prices: Object.keys(prices).length ? prices : null,
    confirmed: $("confirm").checked,
  };
}

const priceField = (name, kind) =>
  [...$("prices").querySelectorAll("input")].find(
    (input) => input.dataset.model === name && input.dataset.kind === kind,
  );

function drawPrices(models) {
  const wanted = models.filter(Boolean);
  const drawn = [...$("prices").children].map((row) => row.dataset.model);
  if (wanted.join("\n") === drawn.join("\n")) return;
  const rows = wanted.map((name) => {
    const row = el("div", { className: "two" });
    row.dataset.model = name;
    for (const kind of ["input", "output"]) {
      const old = priceField(name, kind);
      const input = el("input", { type: "number", min: "0", step: "any", value: old ? old.value : "" });
      input.dataset.model = name;
      input.dataset.kind = kind;
      row.append(el("label", { className: "f" }, `${name}, ${kind}`, input));
    }
    return row;
  });
  $("prices").replaceChildren(...rows);
}

const money = (cost) => (cost > 0 && cost < 0.01 ? "less than 0.01 USD" : `${cost.toFixed(2)} USD`);

async function refresh() {
  if (!loaded) return;
  const prompt = mode() === "prompt";
  const old = loaded.recorded_models[0] || "";
  if (prompt) $("model").value = old;
  else if ($("model").disabled) $("model").value = "";
  $("model").disabled = prompt;
  $("promptrow").hidden = !prompt;
  $("addressrow").hidden = $("service").value !== "";
  $("again").disabled = !old;
  if (!old) $("again").checked = false;
  $("againrow").hidden = prompt || !$("again").checked;
  $("oldaddressrow").hidden = $("oldservice").value !== "";
  const wanted = change();
  $("oldkeyrow").hidden = !wanted.baseline || wanted.baseline.base_url === wanted.base_url;
  drawPrices([...new Set([wanted.model, wanted.baseline ? old : ""])]);

  const mine = ++planned;
  $("start").disabled = true;
  let plan = null;
  let missing = "";
  try {
    plan = await api("plan", change());
  } catch (error) {
    missing = error.message;
  }
  if (mine !== planned) return;
  $("requests").textContent = plan
    ? `${plan.requests} (${plan.steps} recorded model calls from ${plan.executions} executions)`
    : missing;
  $("cost").textContent = plan && plan.cost !== null ? `about ${money(plan.cost)}` : "not known without prices";
  $("hosts").textContent = plan ? plan.hosts.join(" and ") : "";
  $("confirmrow").hidden = !plan || !plan.needs_confirmation;
  $("start").disabled = !plan || (plan.needs_confirmation && !$("confirm").checked);
}

$("s3").addEventListener("input", refresh);

$("start").onclick = () =>
  busy($("start"), "Starting", async () => {
    await api("start", change());
    follow();
  });

// 4. Result

$("stop").onclick = () => busy($("stop"), "Stopping", () => api("stop"));
$("resume").onclick = () =>
  busy($("resume"), "Continuing", async () => {
    await api("resume");
    follow();
  });

function follow() {
  clearInterval(timer);
  $("title").textContent = "Asking the models";
  $("run").hidden = false;
  $("result").hidden = true;
  show(4);
  const look = async () => {
    try {
      const status = await api("status");
      draw(status);
      if (status.state !== "running") clearInterval(timer);
    } catch (error) {
      clearInterval(timer);
      say(error.message);
    }
  };
  timer = setInterval(look, 500);
  look();
}

function draw(status) {
  const { state, done, total, failed } = status;
  $("progress").value = total ? done / total : 0;
  $("count").textContent = `${done} of ${total} answers${failed ? `, ${failed} failed` : ""}`;
  $("stop").hidden = state !== "running";
  $("resume").hidden = !(state === "stopped" || state === "failed" || (state === "done" && failed));
  $("back").hidden = state === "running";
  $("resume").textContent = state === "done" ? "Ask the failed ones again" : "Continue";
  if (state === "stopped") $("title").textContent = "Stopped, the answers so far are stored";
  if (state === "failed") {
    $("title").textContent = "The test did not finish";
    say(status.error);
  }
  if (state === "done") drawResult(status);
}

function side(data, className, words) {
  const [counts, rest] = data.agreement.split(" (");
  return el(
    "div",
    { className },
    el("strong", null, counts),
    `${data.model} ${words}${rest ? `: ${rest.split(",")[0]}` : ""}`,
    el(
      "div",
      { className: "small soft" },
      [
        rest ? `${rest.split(", ")[1].replace(")", "")}.` : "Too few executions for a percentage.",
        data.cost === null ? "" : `Cost ${money(data.cost)}.`,
      ].join(" "),
    ),
  );
}

function message(data, title) {
  const box = el("div", null, el("h3", null, title));
  if (data.text) box.append(data.text);
  for (const call of data.calls) {
    box.append(data.text ? "\n" : "", "Calls ", el("code", null, call.name), `\n${call.arguments}\n`);
  }
  return box;
}

function drawResult({ result, failed, run_id }) {
  $("run").hidden = !failed;
  $("title").textContent = `${result.changed} of ${result.answers} decisions changed`;
  const changed = result.new_prompt ? "with the new prompt decided as recorded" : "decided as recorded";
  const parts = [
    el("p", { className: "soft" }, `${result.executions} executions, each question asked ${result.repeats === 1 ? "once" : `${result.repeats} times`}.`),
  ];
  for (const grade of result.grades) {
    if (result.grades.length > 1 || grade.grade !== "exact") {
      parts.push(el("h2", null, grade.grade === "exact" ? "Rebuilt exactly" : "With an uncertain part"));
    }
    parts.push(
      el(
        "div",
        { className: "nums" },
        side(grade.candidate, "a", changed),
        grade.baseline
          ? side(grade.baseline, "b", "repeated itself")
          : el("div", { className: "soft" }, "The recorded model was not asked again, so it is not known how much change is normal."),
      ),
    );
  }
  parts.push(
    el("p", null, "The tool counts changes. Which decision is right is for you to say."),
    el("h2", null, result.changed ? "What changed" : "No decision changed"),
  );
  result.groups.forEach((group, i) => {
    const cases = group.cases.map((one) =>
      el(
        "div",
        { className: "case" },
        el("span", { className: "soft small" }, `Execution ${one.execution_id}, model call ${one.step + 1}, ${one.repeats} of ${result.repeats} repeats`),
        el("div", { className: "pair" }, message(one.recorded, "Recorded"), message(one.answer, "Now")),
      ),
    );
    parts.push(
      el(
        "details",
        { open: i === 0 },
        el("summary", null, el("b", null, group.title), " ", el("span", { className: "n" }, `${group.count} of ${result.answers} answers`)),
        ...cases,
      ),
    );
  });
  const again = el("button", { className: "alt" }, "Test another change");
  again.dataset.to = 3;
  parts.push(
    el(
      "div",
      { className: "row" },
      el("a", { className: "go", href: `/report/${run_id}?token=${token}`, target: "_blank", rel: "noopener" }, "Open the full report"),
      loaded ? again : null,
    ),
    el("p", { className: "small soft" }, `Stored in .backtest/runs/${run_id}.`),
  );
  $("result").replaceChildren(...parts);
  $("result").hidden = false;
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-to]");
  if (button && !button.disabled) {
    const wanted = Number(button.dataset.to);
    const known = [true, connected, loaded, true][wanted - 1];
    show(known ? wanted : connected ? 2 : 1);
  }
});

show(1);
if (!token) say("Open the address that the terminal printed. It has a part after the # sign.");
else
  api("status").then(
    (status) => status.state !== "idle" && follow(),
    (error) => say(error.message),
  );
