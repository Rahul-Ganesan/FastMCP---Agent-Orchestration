import asyncio
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from openai import OpenAI
import os, json

from dotenv import load_dotenv

import nest_asyncio
nest_asyncio.apply()

load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
AZURE_ENDPOINT = os.getenv("AZURE_ENDPOINT")
deployment_name = os.getenv("AZURE_DEPLOYMENT_NAME")

client = OpenAI(
    base_url=f"{AZURE_ENDPOINT}",
    api_key=OPENAI_API_KEY
)

# Maximum characters of tool output to feed back to the LLM
MAX_TOOL_OUTPUT_CHARS = 4000


def truncate_output(text: str, max_chars: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    """Truncate tool output to avoid blowing up the context window."""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n\n... [truncated, {len(text) - max_chars} chars omitted]"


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


async def agent_loop(session, tools_result):
    tools_info = "\n".join([f"  - {tool.name}: {tool.description}" for tool in tools_result.tools])
    
    system_message = {
        "role": "system",
        "content": SYSTEM_PROMPT_TEMPLATE.format(tools_info=tools_info)
    }
    
    # Persistent conversation history across turns
    conversation = [system_message]

    while True:
        user_input = input("\nAsk me anything (or type 'quit' to exit): ")
        if user_input.lower() == "quit":
            break

        # Add user message to persistent conversation
        conversation.append({"role": "user", "content": user_input})

        # Inner loop: let the agent call tools until it gives a final answer
        tool_call_count = 0
        max_tool_calls = 10  # safety limit to prevent infinite loops

        while tool_call_count < max_tool_calls:
            # Ask LLM what to do next
            try:
                decision = client.chat.completions.create(
                    model=deployment_name,
                    messages=conversation,
                    temperature=0,
                )
            except Exception as e:
                print(f"\n❌ LLM API error: {e}")
                break

            action = decision.choices[0].message.content.strip()

            # Try to parse JSON (tool call)
            try:
                action_json = json.loads(action)
                tool_name = action_json.get("tool")
                tool_args = action_json.get("args", {})

                if not tool_name or tool_name not in [tool.name for tool in tools_result.tools]:
                    print(f"\n⚠️ Invalid tool: {tool_name}")
                    conversation.append({"role": "assistant", "content": action})
                    conversation.append({"role": "user", "content": f"Invalid tool '{tool_name}'. Please use one of the available tools or give a final answer."})
                    tool_call_count += 1
                    continue

                print(f"\n🔧 Calling: {tool_name}({json.dumps(tool_args, indent=2)[:200]}...)")

                # Ensure blocks_json is a string for append_blocks
                if tool_name == "append_blocks" and "blocks_json" in tool_args:
                    if not isinstance(tool_args["blocks_json"], str):
                        tool_args["blocks_json"] = json.dumps(tool_args["blocks_json"])

                # Call the tool
                result = await session.call_tool(tool_name, tool_args)

                # Extract tool result text
                if result.content and result.content[0].type == "text":
                    tool_output = result.content[0].text
                else:
                    tool_output = str(result)

                # Print result (check for errors)
                if "error" in tool_output.lower()[:100]:
                    print(f"\n❌ Tool {tool_name} failed:\n{tool_output[:500]}")
                else:
                    # Show truncated result to console
                    display_output = tool_output[:1000] + ("..." if len(tool_output) > 1000 else "")
                    print(f"\n✅ Tool {tool_name} result:\n{display_output}")

                # Feed truncated output back to LLM
                truncated = truncate_output(tool_output)
                conversation.append({"role": "assistant", "content": action})
                conversation.append({"role": "user", "content": f"Tool '{tool_name}' returned:\n{truncated}"})

                tool_call_count += 1

            except (json.JSONDecodeError, KeyError):
                # Not JSON — could be a final answer OR the LLM narrating a plan
                # Detect if it looks like a plan (mentions tool names or "let me" / "I will")
                plan_indicators = ["let me", "i will", "let's start", "first,", "step 1", "i'll"]
                is_likely_plan = (
                    tool_call_count == 0
                    and any(p in action.lower() for p in plan_indicators)
                )

                if is_likely_plan:
                    # Nudge the LLM to actually call the tool instead of narrating
                    print(f"\n🔄 Nudging agent to act instead of plan...")
                    conversation.append({"role": "assistant", "content": action})
                    conversation.append({
                        "role": "user",
                        "content": "Don't describe what you're going to do. Call the first tool now by responding with only the JSON tool call."
                    })
                    tool_call_count += 1
                    continue
                else:
                    # Actual final answer
                    print(f"\n💡 Answer:\n{action}")
                    conversation.append({"role": "assistant", "content": action})
                    break
        else:
            print(f"\n⚠️ Reached max tool calls ({max_tool_calls}). Stopping.")

        # Trim conversation history if it gets too long (keep system + last 40 messages)
        if len(conversation) > 42:
            conversation = [conversation[0]] + conversation[-40:]


async def main():
    async with streamablehttp_client("http://127.0.0.1:8050/mcp") as (read_stream, write_stream, get_session_id):
        async with ClientSession(read_stream, write_stream) as session:
            session_id = get_session_id()
            print(f"🔗 Session ID: {session_id}")
            await session.initialize()
            print("✅ Connected to MCP server!")

            tools_result = await session.list_tools()
            print("Available tools:")
            for tool in tools_result.tools:
                print(f"  - {tool.name}: {tool.description}")

            await agent_loop(session, tools_result)


if __name__ == "__main__":
    asyncio.run(main())
