"""Find the agent, its run and its sub-nodes."""

from dataclasses import dataclass

from n8n_retrace.extract.skip import Skip

LANGCHAIN = "@n8n/n8n-nodes-langchain."


@dataclass
class Agent:
    node: dict
    run: dict
    run_data: dict[str, list[dict]]
    sub_nodes: dict[str, list[dict]]  # connection type -> nodes in connection order
    streamed: bool

    @property
    def name(self) -> str:
        return self.node["name"]

    @property
    def options(self) -> dict:
        return self.node["parameters"].get("options") or {}


def find_agent(execution: dict) -> Agent:
    if execution.get("dataTooLargeToDisplay"):
        raise Skip("too_large")
    if (execution["data"].get("redactionInfo") or {}).get("isRedacted"):
        raise Skip("redacted")
    run_data = execution["data"]["resultData"]["runData"]
    workflow = execution["workflowData"]

    agents = [n for n in workflow["nodes"] if n["type"] == LANGCHAIN + "agent"]
    ran = [n for n in agents if n["name"] in run_data]
    if not ran:
        raise Skip("no_agent")
    if len(ran) > 1:
        raise Skip("unsupported_feature", "several agents ran in one execution")
    node = ran[0]
    version = node["typeVersion"]
    if version not in (3, 3.1):
        raise Skip("unsupported_agent_version", f"AI Agent {version}")

    runs = run_data[node["name"]]
    if len(runs) != 1:
        raise Skip("multi_item", f"the agent ran {len(runs)} times")
    options = node["parameters"].get("options") or {}
    agent = Agent(
        node,
        runs[0],
        run_data,
        _sub_nodes(workflow, node["name"]),
        streamed=options.get("enableStreaming", True) is not False
        and any(_may_stream(n) for n in workflow["nodes"]),
    )
    _check_input(agent)
    if agent.sub_nodes.get("ai_memory"):
        raise Skip("unsupported_feature", "chat memory")
    if node["parameters"].get("hasOutputParser"):
        raise Skip("unsupported_feature", "output parser")
    return agent


def _may_stream(node: dict) -> bool:
    parameters = node["parameters"]
    modes = (parameters.get("responseMode"), (parameters.get("options") or {}).get("responseMode"))
    return "streaming" in modes or bool(parameters.get("availableInChat"))


def _sub_nodes(workflow: dict, agent_name: str) -> dict[str, list[dict]]:
    nodes = {n["name"]: n for n in workflow["nodes"]}
    found: dict[str, list[dict]] = {}
    for source, outputs in workflow["connections"].items():
        for kind, slots in outputs.items():
            targets = {link["node"] for slot in slots for link in slot or []}
            if kind.startswith("ai_") and agent_name in targets:
                if not nodes[source].get("disabled"):
                    found.setdefault(kind, []).append(nodes[source])
    return found


def _check_input(agent: Agent) -> None:
    source = agent.run["source"][0]
    previous = agent.run_data[source["previousNode"]][source.get("previousNodeRun") or 0]
    items = previous["data"]["main"][source.get("previousNodeOutput") or 0]
    if len(items) != 1:
        raise Skip("multi_item", f"{len(items)} input items")
    images = agent.options.get("passthroughBinaryImages", True)
    if items[0].get("binary") and (images or agent.options.get("passthroughBinaryPdfs")):
        raise Skip("binary_input")
