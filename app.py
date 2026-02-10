import streamlit as st
import asyncio
import json
import os

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from openai import OpenAI
from dotenv import load_dotenv

import nest_asyncio
nest_asyncio.apply()

load_dotenv()

# --- Config ---
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
AZURE_ENDPOINT = os.getenv("AZURE_ENDPOINT")
DEPLOYMENT_NAME = os.getenv("AZURE_DEPLOYMENT_NAME")
MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8050/mcp")
MAX_TOOL_OUTPUT_CHARS = 4000
MAX_TOOL_CALLS = 10

llm_client = OpenAI(base_url=AZURE_ENDPOINT, api_key=OPENAI_API_KEY)

SYSTEM_PROMPT_TEMPLATE = """You are an AI assistant with access to external tools, including Notion and Word document operations.
Your job is to decide which tool(s) to call to satisfy the user request.
You should autonomously plan and execute multi-step tool calls.

CRITICAL RESPONSE FORMAT:
- Every response must be EITHER a JSON tool call OR a final natural language answer. Nothing else.
- If you need to call a tool, respond with ONLY the JSON object — no preamble, no explanation, no plan:
  {{"tool": "<tool_name>", "args": {{...}}}}
- NEVER describe what you are "going to do" or outline a plan. Just call the first tool immediately.
- Only give a natural language answer when you have completed all necessary tool calls and have the final result.
- Always nest arguments under "args". Never put them at the top level.
- Remember results of previous tool calls in this conversation.
- For multi-step tasks, call tools one at a time. After each tool result, call the next tool — do not narrate.
- IMPORTANT: Only WRITE or MODIFY content when the user explicitly asks you to add, update, append, or create something. If the user asks to find, check, get, read, list, or show information, ONLY read — never write.

Reading information from Notion:
- Use 'search_notion' to find pages by keyword.
- Use 'list_all_pages' to see all accessible pages.
- Use 'list_child_pages' to browse pages nested under a parent page.
- Use 'read_page_content' to read the actual text content of a page. This is essential — 'get_page' only returns metadata, NOT content.
- After reading content, summarize the relevant parts for the user. Do NOT write it back anywhere unless asked.

Writing/adding content (only when user explicitly asks):
- When writing to a Word doc, use the SAME document the user referenced. Use 'list_word_docs' if unsure which file exists.
- When writing to Notion, first search for the target page, then use 'append_blocks'.
- ALWAYS write a CLEAN SUMMARY of the information, not raw search results or tool output. Summarize key points concisely.

Available tools:
{tools_info}"""


def truncate_output(text: str, max_chars: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n\n... [truncated, {len(text) - max_chars} chars omitted]"


async def get_mcp_tools(session: ClientSession):
    """List available tools from the MCP server."""
    tools_result = await session.list_tools()
    return tools_result


async def run_agent_turn(session, tools_result, conversation: list, status_container):
    """Run one full agent turn: call tools in a loop until a final answer is produced."""
    tool_names = [tool.name for tool in tools_result.tools]
    tool_call_count = 0
    steps = []  # collect tool call steps for display

    while tool_call_count < MAX_TOOL_CALLS:
        try:
            decision = llm_client.chat.completions.create(
                model=DEPLOYMENT_NAME,
                messages=conversation,
                temperature=0,
            )
        except Exception as e:
            return f"LLM API error: {e}", steps

        action = decision.choices[0].message.content
        if action is None:
            return "No response from LLM.", steps
        action = action.strip()

        # Try to parse as JSON tool call
        try:
            action_json = json.loads(action)
            tool_name = action_json.get("tool")
            tool_args = action_json.get("args", {})

            if not tool_name or tool_name not in tool_names:
                conversation.append({"role": "assistant", "content": action})
                conversation.append({
                    "role": "user",
                    "content": f"Invalid tool '{tool_name}'. Use one of the available tools or give a final answer."
                })
                tool_call_count += 1
                continue

            # Show progress
            status_container.markdown(f"**Calling** `{tool_name}`...")

            # Ensure blocks_json is a string
            if tool_name == "append_blocks" and "blocks_json" in tool_args:
                if not isinstance(tool_args["blocks_json"], str):
                    tool_args["blocks_json"] = json.dumps(tool_args["blocks_json"])

            # Call the MCP tool
            result = await session.call_tool(tool_name, tool_args)

            if result.content and result.content[0].type == "text":
                tool_output = result.content[0].text
            else:
                tool_output = str(result)

            is_error = "error" in tool_output.lower()[:100]
            steps.append({
                "tool": tool_name,
                "args": tool_args,
                "output": tool_output[:2000],
                "error": is_error,
            })

            truncated = truncate_output(tool_output)
            conversation.append({"role": "assistant", "content": action})
            conversation.append({"role": "user", "content": f"Tool '{tool_name}' returned:\n{truncated}"})
            tool_call_count += 1

        except (json.JSONDecodeError, KeyError):
            # Not JSON — check if it's a plan narration or a real answer
            plan_indicators = ["let me", "i will", "let's start", "first,", "step 1", "i'll"]
            is_likely_plan = (
                tool_call_count == 0
                and any(p in action.lower() for p in plan_indicators)
            )

            if is_likely_plan:
                conversation.append({"role": "assistant", "content": action})
                conversation.append({
                    "role": "user",
                    "content": "Don't describe what you're going to do. Call the first tool now by responding with only the JSON tool call."
                })
                tool_call_count += 1
                continue
            else:
                return action, steps

    return "Reached maximum tool calls without a final answer.", steps


async def connect_and_run(user_message: str, conversation: list, status_container):
    """Connect to MCP server, run agent turn, return answer + steps."""
    async with streamablehttp_client(MCP_SERVER_URL) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools_result = await get_mcp_tools(session)

            # Build system prompt with tool info if not already present
            if not conversation:
                tools_info = "\n".join(
                    [f"  - {t.name}: {t.description}" for t in tools_result.tools]
                )
                conversation.append({
                    "role": "system",
                    "content": SYSTEM_PROMPT_TEMPLATE.format(tools_info=tools_info),
                })

            conversation.append({"role": "user", "content": user_message})
            answer, steps = await run_agent_turn(session, tools_result, conversation, status_container)

            # Trim conversation if too long
            if len(conversation) > 42:
                conversation[:] = [conversation[0]] + conversation[-40:]

            return answer, steps


# ========================
# Streamlit UI
# ========================

st.set_page_config(
    page_title="MCP Agent",
    page_icon="🤖",
    layout="wide",
)

# Custom CSS
st.markdown("""
<style>
    .stApp {
        max-width: 1000px;
        margin: 0 auto;
    }
    .tool-step {
        background: #1e1e2e;
        border-left: 3px solid #6c63ff;
        padding: 0.6rem 1rem;
        margin: 0.3rem 0;
        border-radius: 0 6px 6px 0;
        font-size: 0.85rem;
    }
    .tool-step-error {
        border-left-color: #ff6b6b;
    }
    .tool-name {
        color: #6c63ff;
        font-weight: 600;
    }
    .step-header {
        font-size: 0.75rem;
        color: #888;
        margin-bottom: 0.5rem;
    }
</style>
""", unsafe_allow_html=True)

# Header
st.title("🤖 MCP Agent")
st.caption("Connected to Notion, Word Docs, and Web Search via MCP")

# Sidebar
with st.sidebar:
    st.header("Settings")
    server_url = st.text_input("MCP Server URL", value=MCP_SERVER_URL)
    if server_url != MCP_SERVER_URL:
        MCP_SERVER_URL = server_url

    st.divider()
    if st.button("🗑️ Clear Conversation", use_container_width=True):
        st.session_state.messages = []
        st.session_state.conversation = []
        st.rerun()

    st.divider()
    st.markdown("**Available Operations:**")
    st.markdown("""
    - 📖 Read Notion pages
    - 🔍 Search Notion
    - 📝 Write to Notion
    - 📄 Read/Write Word docs
    - 🌐 Web search
    """)

# Session state
if "messages" not in st.session_state:
    st.session_state.messages = []
if "conversation" not in st.session_state:
    st.session_state.conversation = []

# Display chat history
for msg in st.session_state.messages:
    with st.chat_message(msg["role"], avatar="🧑" if msg["role"] == "user" else "🤖"):
        st.markdown(msg["content"])
        # Show tool steps if present
        if msg.get("steps"):
            with st.expander(f"🔧 {len(msg['steps'])} tool call(s)", expanded=False):
                for step in msg["steps"]:
                    err_class = " tool-step-error" if step["error"] else ""
                    st.markdown(
                        f'<div class="tool-step{err_class}">'
                        f'<span class="tool-name">{step["tool"]}</span>'
                        f'<pre style="white-space:pre-wrap;font-size:0.8rem;max-height:200px;overflow-y:auto;margin-top:0.3rem;">{step["output"][:800]}</pre>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

# Chat input
if prompt := st.chat_input("Ask me anything..."):
    # Show user message
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user", avatar="🧑"):
        st.markdown(prompt)

    # Show assistant thinking
    with st.chat_message("assistant", avatar="🤖"):
        status = st.empty()
        status.markdown("*Thinking...*")

        try:
            loop = asyncio.get_event_loop()
            answer, steps = loop.run_until_complete(
                connect_and_run(prompt, st.session_state.conversation, status)
            )
        except Exception as e:
            answer = f"Connection error: {e}"
            steps = []

        status.empty()
        st.markdown(answer)

        if steps:
            with st.expander(f"🔧 {len(steps)} tool call(s)", expanded=False):
                for step in steps:
                    err_class = " tool-step-error" if step["error"] else ""
                    st.markdown(
                        f'<div class="tool-step{err_class}">'
                        f'<span class="tool-name">{step["tool"]}</span>'
                        f'<pre style="white-space:pre-wrap;font-size:0.8rem;max-height:200px;overflow-y:auto;margin-top:0.3rem;">{step["output"][:800]}</pre>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

    st.session_state.messages.append({
        "role": "assistant",
        "content": answer,
        "steps": steps,
    })
