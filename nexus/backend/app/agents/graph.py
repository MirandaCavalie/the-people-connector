"""Build the Nexus LangGraph StateGraph with AsyncPostgresSaver checkpointer.

Architecture note on async + db_session injection:
---------------------------------------------------
LangGraph nodes receive only `state` as an argument by default. For nodes that need
a DB session (Collector, Persister), we use LangGraph's RunnableConfig to pass the
session via config["configurable"]["db_session"].

The graph is compiled once at startup (in FastAPI lifespan) and reused across requests.
Each batch run gets a fresh AsyncSession injected via the config at call time.
"""

import functools
import logging
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph

from app.agents.nodes.classifier import classifier_node
from app.agents.nodes.collector import collector_node
from app.agents.nodes.extractor import extractor_node
from app.agents.nodes.persister import persister_node
from app.agents.state import NexusState

logger = logging.getLogger(__name__)


def _wrap_with_db(node_fn):  # type: ignore[no-untyped-def]
    """Wrap a node function to inject db_session from RunnableConfig.

    Nodes that need a DB session declare `db_session` as their second parameter.
    The session is passed via config["configurable"]["db_session"] at invocation time.
    """

    @functools.wraps(node_fn)
    async def wrapper(state: NexusState, config: RunnableConfig) -> dict[str, Any]:
        db_session = config.get("configurable", {}).get("db_session")
        if db_session is None:
            raise RuntimeError(
                f"Node {node_fn.__name__} requires db_session in config['configurable']"
            )
        return await node_fn(state, db_session)

    return wrapper


def build_nexus_graph(checkpointer: AsyncPostgresSaver) -> Any:
    """Build and compile the Phase 1 Nexus graph.

    Graph topology (linear for Phase 1):
        START → collector → extractor → classifier → persister → END

    Phase 2 will add: classifier → router → enricher/skip → scorer → graph_analyzer → recommender → persister
    """
    builder: StateGraph = StateGraph(NexusState)

    # Nodes that need DB access are wrapped to receive session from config
    builder.add_node("collector", _wrap_with_db(collector_node))
    builder.add_node("extractor", extractor_node)
    builder.add_node("classifier", classifier_node)
    builder.add_node("persister", _wrap_with_db(persister_node))

    # Linear edges for Phase 1
    builder.add_edge(START, "collector")
    builder.add_edge("collector", "extractor")
    builder.add_edge("extractor", "classifier")
    builder.add_edge("classifier", "persister")
    builder.add_edge("persister", END)

    graph = builder.compile(checkpointer=checkpointer)
    logger.info("Nexus graph compiled successfully (Phase 1 — linear pipeline)")
    return graph
