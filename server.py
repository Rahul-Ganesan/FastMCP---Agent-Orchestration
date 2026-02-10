from mcp.server.fastmcp import FastMCP
from tavily import TavilyClient
from dotenv import load_dotenv
import os, json, requests, sys
from notion_client import Client
from typing import Optional, Dict, List, Optional, Any, Union
import httpx
#from fastmcp import MCPTool, MCPMessage
from pydantic import BaseModel
from docx import Document


SAVE_DIR = "word_docs"
os.makedirs(SAVE_DIR, exist_ok=True)

load_dotenv()  # this will read .env into environment variables

# Create an MCP server
mcp = FastMCP(
    name="Test For Search",
    host="0.0.0.0",  # only used for SSE transport (localhost)
    port=8050,  # only used for SSE transport (set this to any port)
)

Tavily_key = os.getenv("TAVILY_API_KEY")


# Environment variables for Notion configuration
NOTION_BASE_URL = os.environ.get("NOTION_BASE_URL")
NOTION_API_KEY = os.environ.get("NOTION_API_KEY")
NOTION_VERSION = os.environ.get("NOTION_VERSION", "2022-06-28")

# Check if environment variables are set
if not NOTION_API_KEY:
    print("Warning: Notion environment variables not fully configured. Set NOTION_API_KEY.", file=sys.stderr)

# WORD_MCP_URL = "http://localhost:8001/mcp"  # Word MCP server endpoint

@mcp.tool()
async def create_word_doc(filename: str, content: Optional[str] = None) -> str:
    """
    Create a new Word (.docx) document.

    Args:
        filename: Name of the Word document (without extension).
        content: Optional initial text content to insert into the document.
    """
    # Ensure filename is safe
    if not filename.endswith(".docx"):
        filename = f"{filename}.docx"
    filepath = os.path.join(SAVE_DIR, filename)

    try:
        # Create new Word doc
        doc = Document()
        if content:
            doc.add_paragraph(content)
        else:
            doc.add_paragraph("")

        doc.save(filepath)

        return f"✅ Word document created: {filepath}"
    except Exception as e:
        return f"❌ Error creating Word document: {str(e)}"


@mcp.tool()
async def append_to_word_doc(filename: str, text: str) -> str:
    """
    Append text to an existing Word (.docx) document.

    Args:
        filename: Name of the Word document (with or without extension).
        text: The text to append as a new paragraph.
    """
    if not filename.endswith(".docx"):
        filename = f"{filename}.docx"
    filepath = os.path.join(SAVE_DIR, filename)

    if not os.path.exists(filepath):
        return f"❌ Document not found: {filepath}"

    try:
        doc = Document(filepath)
        doc.add_paragraph(text)
        doc.save(filepath)

        return f"✅ Appended text to {filepath}"
    except Exception as e:
        return f"❌ Error appending to Word document: {str(e)}"
    
@mcp.tool()
async def read_word_doc(filename: str) -> str:
    """
    Read and extract all text from a Word (.docx) document.

    Args:
        filename: Name of the Word document (with or without extension).
    """
    if not filename.endswith(".docx"):
        filename = f"{filename}.docx"
    filepath = os.path.join(SAVE_DIR, filename)

    if not os.path.exists(filepath):
        return f"❌ Document not found: {filepath}"

    try:
        doc = Document(filepath)
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        content = "\n".join(paragraphs)

        if not content.strip():
            return f"⚠️ Document '{filename}' is empty."
        return content
    except Exception as e:
        return f"❌ Error reading Word document: {str(e)}"


@mcp.tool()
async def list_word_docs() -> str:
    """
    List all Word (.docx) documents stored in the word_docs folder.
    """
    try:
        files = [f for f in os.listdir(SAVE_DIR) if f.endswith(".docx")]
        if not files:
            return "⚠️ No Word documents found."
        return "\n".join(files)
    except Exception as e:
        return f"❌ Error listing Word documents: {str(e)}"

# Helper function for API requests
async def make_notion_request(method: str, endpoint: str, data: Dict = None) -> Dict:
    """
    Make a request to the Notion API.
    
    Args:
        method: HTTP method (GET, POST, PUT, DELETE)
        endpoint: API endpoint (without base URL)
        data: Data to send (for POST/PUT)
    
    Returns:
        Response from Notion API as dictionary
    """
    url = f"{NOTION_BASE_URL}{endpoint}"
    headers = {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Content-Type": "application/json",
        "Notion-Version": NOTION_VERSION,
        "Accept": "application/json"
    }
    
    async with httpx.AsyncClient() as client:
        if method.upper() == "GET":
            response = await client.get(url, headers=headers)
        elif method.upper() == "POST":
            response = await client.post(url, headers=headers, json=data)
        elif method.upper() == "PUT":
            response = await client.put(url, headers=headers, json=data)
        elif method.upper() == "PATCH":
            response = await client.patch(url, headers=headers, json=data)
        elif method.upper() == "DELETE":
            response = await client.delete(url, headers=headers)
        else:
            raise ValueError(f"Unsupported HTTP method: {method}")
        
        if response.status_code >= 400:
            return {
                "error": True,
                "status_code": response.status_code,
                "message": response.text
            }
            
        return response.json()

# === HELPER: Extract title from a Notion page/database object ===
def extract_title(item: Dict) -> str:
    """Extract the title from a Notion page or database object."""
    # Database title
    if item.get("object") == "database" and item.get("title"):
        parts = [t.get("plain_text", "") for t in item["title"]]
        return "".join(parts) or "Untitled"
    # Page title — look in properties for the 'title' type field
    props = item.get("properties", {})
    for prop_name, prop_data in props.items():
        if prop_data.get("type") == "title" and prop_data.get("title"):
            parts = [t.get("plain_text", "") for t in prop_data["title"]]
            title = "".join(parts)
            if title:
                return title
    return "Untitled"


def format_search_results(results: List[Dict]) -> str:
    """Format Notion search results into a clean, readable summary."""
    if not results:
        return "No results found."
    
    lines = [f"Found {len(results)} result(s):\n"]
    for i, item in enumerate(results, 1):
        obj_type = item.get("object", "unknown")
        title = extract_title(item)
        item_id = item.get("id", "unknown")
        url = item.get("url", "")
        last_edited = item.get("last_edited_time", "unknown")
        parent = item.get("parent", {})
        parent_type = parent.get("type", "")
        parent_id = parent.get(parent_type, "")
        
        lines.append(f"{i}. [{obj_type.upper()}] {title}")
        lines.append(f"   ID: {item_id}")
        lines.append(f"   Last edited: {last_edited}")
        if parent_type:
            lines.append(f"   Parent: {parent_type} = {parent_id}")
        if url:
            lines.append(f"   URL: {url}")
        lines.append("")
    
    return "\n".join(lines)


def extract_text_from_rich_text(rich_text_list: List[Dict]) -> str:
    """Extract plain text from a Notion rich_text array."""
    return "".join(item.get("plain_text", "") for item in rich_text_list)


def extract_text_from_block(block: Dict) -> str:
    """Extract readable text from a single Notion block."""
    block_type = block.get("type", "")
    block_data = block.get(block_type, {})
    
    # Most text-bearing blocks have a rich_text field
    rich_text = block_data.get("rich_text", [])
    text = extract_text_from_rich_text(rich_text)
    
    prefix = ""
    if block_type.startswith("heading_1"):
        prefix = "# "
    elif block_type.startswith("heading_2"):
        prefix = "## "
    elif block_type.startswith("heading_3"):
        prefix = "### "
    elif block_type == "bulleted_list_item":
        prefix = "- "
    elif block_type == "numbered_list_item":
        prefix = "1. "
    elif block_type == "to_do":
        checked = block_data.get("checked", False)
        prefix = "[x] " if checked else "[ ] "
    elif block_type == "toggle":
        prefix = "▸ "
    elif block_type == "quote":
        prefix = "> "
    elif block_type == "callout":
        icon = block_data.get("icon", {})
        emoji = icon.get("emoji", "💡") if icon else "💡"
        prefix = f"{emoji} "
    elif block_type == "code":
        lang = block_data.get("language", "")
        return f"```{lang}\n{text}\n```"
    elif block_type == "equation":
        return f"$$ {block_data.get('expression', '')} $$"
    elif block_type == "divider":
        return "---"
    elif block_type == "table_of_contents":
        return "[Table of Contents]"
    elif block_type == "breadcrumb":
        return ""
    elif block_type == "child_page":
        return f"📄 [Child Page: {block_data.get('title', 'Untitled')}]"
    elif block_type == "child_database":
        return f"🗃️ [Child Database: {block_data.get('title', 'Untitled')}]"
    elif block_type == "image":
        img = block_data.get("file", block_data.get("external", {}))
        url = img.get("url", "")
        caption = extract_text_from_rich_text(block_data.get("caption", []))
        return f"[Image: {caption or url}]"
    elif block_type == "bookmark":
        url = block_data.get("url", "")
        caption = extract_text_from_rich_text(block_data.get("caption", []))
        return f"[Bookmark: {caption or url}]"
    elif block_type == "embed":
        url = block_data.get("url", "")
        return f"[Embed: {url}]"
    elif block_type in ("video", "file", "pdf"):
        file_data = block_data.get("file", block_data.get("external", {}))
        url = file_data.get("url", "") if file_data else ""
        return f"[{block_type.title()}: {url}]"
    elif block_type == "table":
        return "[Table]"
    elif block_type == "table_row":
        cells = block_data.get("cells", [])
        cell_texts = [extract_text_from_rich_text(cell) for cell in cells]
        return " | ".join(cell_texts)
    elif block_type == "column_list":
        return ""  # children will be fetched separately
    elif block_type == "column":
        return ""  # children will be fetched separately
    
    if text:
        return f"{prefix}{text}"
    return ""


# === TOOLS ===

@mcp.tool()
async def search_notion(query: str = "", filter_type: Optional[str] = None, max_results: int = 50) -> str:
    """
    Search Notion pages and databases. Use an empty query to list all accessible content.
    Returns a clean summary with titles, IDs, and URLs.
    
    Args:
        query: Search query text. Use empty string "" to list all pages.
        filter_type: Optional filter — 'page' or 'database' (leave empty for all)
        max_results: Maximum number of results to return (default 50)
    """
    payload: Dict[str, Any] = {
        "page_size": min(max_results, 100),
        "sort": {"direction": "descending", "timestamp": "last_edited_time"}
    }
    
    if query:
        payload["query"] = query
    
    if filter_type and filter_type.lower() in ["page", "database"]:
        payload["filter"] = {"value": filter_type.lower(), "property": "object"}
    
    all_results = []
    
    while True:
        result = await make_notion_request("POST", "/search", payload)
        
        if "error" in result:
            return f"Error searching Notion: {result.get('message', 'Unknown error')}"
        
        all_results.extend(result.get("results", []))
        
        # Stop if we have enough or there are no more pages
        if not result.get("has_more") or len(all_results) >= max_results:
            break
        
        payload["start_cursor"] = result["next_cursor"]
    
    # Trim to max_results
    all_results = all_results[:max_results]
    
    return format_search_results(all_results)

@mcp.tool()
async def list_all_pages(filter_type: str = "page", max_results: int = 100) -> str:
    """
    List all Notion pages or databases the integration has access to.
    Returns titles, IDs, parent info, and last edited timestamps, sorted by most recently edited.
    
    Args:
        filter_type: 'page' to list pages, 'database' for databases, 'all' for both
        max_results: Maximum number of results to return (default 100)
    """
    payload: Dict[str, Any] = {
        "page_size": min(max_results, 100),
        "sort": {"direction": "descending", "timestamp": "last_edited_time"}
    }
    
    if filter_type and filter_type.lower() in ["page", "database"]:
        payload["filter"] = {"value": filter_type.lower(), "property": "object"}
    
    all_results = []
    
    while True:
        result = await make_notion_request("POST", "/search", payload)
        
        if "error" in result:
            return f"Error listing pages: {result.get('message', 'Unknown error')}"
        
        all_results.extend(result.get("results", []))
        
        if not result.get("has_more") or len(all_results) >= max_results:
            break
        
        payload["start_cursor"] = result["next_cursor"]
    
    all_results = all_results[:max_results]
    return format_search_results(all_results)


@mcp.tool()
async def list_child_pages(page_id: str) -> str:
    """
    List all child pages and child databases nested under a given Notion page.
    Useful for browsing the page hierarchy / tree structure.
    
    Args:
        page_id: The parent Notion page ID (UUID or URL)
    """
    # Clean the page ID
    if "/" in page_id:
        page_id = page_id.split("/")[-1]
    page_id = page_id.replace("-", "")
    
    all_children = []
    start_cursor = None
    
    while True:
        endpoint = f"/blocks/{page_id}/children?page_size=100"
        if start_cursor:
            endpoint += f"&start_cursor={start_cursor}"
        
        result = await make_notion_request("GET", endpoint)
        
        if "error" in result:
            return f"Error listing children: {result.get('message', 'Unknown error')}"
        
        for block in result.get("results", []):
            block_type = block.get("type", "")
            if block_type in ("child_page", "child_database"):
                title = block.get(block_type, {}).get("title", "Untitled")
                all_children.append({
                    "type": block_type,
                    "id": block.get("id", ""),
                    "title": title,
                    "last_edited": block.get("last_edited_time", ""),
                })
        
        if not result.get("has_more"):
            break
        start_cursor = result.get("next_cursor")
    
    if not all_children:
        return f"No child pages or databases found under page {page_id}."
    
    lines = [f"Found {len(all_children)} child page(s)/database(s):\n"]
    for i, child in enumerate(all_children, 1):
        label = "PAGE" if child["type"] == "child_page" else "DATABASE"
        lines.append(f"{i}. [{label}] {child['title']}")
        lines.append(f"   ID: {child['id']}")
        lines.append(f"   Last edited: {child['last_edited']}")
        lines.append("")
    
    return "\n".join(lines)


@mcp.tool()
async def read_page_content(page_id: str, max_depth: int = 2) -> str:
    """
    Read the full text content of a Notion page. Returns clean, readable text
    extracted from all blocks (paragraphs, headings, lists, code, etc.).
    Use this to actually read what's written on a page.
    
    Args:
        page_id: The Notion page ID (UUID or URL)
        max_depth: How deep to recurse into nested blocks (default 2, max 5)
    """
    # Clean the page ID
    if "/" in page_id:
        page_id = page_id.split("/")[-1]
    page_id = page_id.replace("-", "")
    max_depth = min(max_depth, 5)
    
    # First get the page title
    page_result = await make_notion_request("GET", f"/pages/{page_id}")
    if "error" in page_result:
        return f"Error retrieving page: {page_result.get('message', 'Unknown error')}"
    
    title = extract_title(page_result)
    
    async def fetch_blocks_recursive(block_id: str, depth: int, indent: int) -> List[str]:
        """Recursively fetch and extract text from blocks."""
        lines = []
        start_cursor = None
        
        while True:
            endpoint = f"/blocks/{block_id}/children?page_size=100"
            if start_cursor:
                endpoint += f"&start_cursor={start_cursor}"
            
            result = await make_notion_request("GET", endpoint)
            
            if "error" in result:
                lines.append(f"{'  ' * indent}[Error reading blocks: {result.get('message', '')}]")
                break
            
            for block in result.get("results", []):
                text = extract_text_from_block(block)
                if text:
                    # Add indentation for nested content
                    for line in text.split("\n"):
                        lines.append(f"{'  ' * indent}{line}")
                
                # Recurse into blocks that have children
                if block.get("has_children") and depth < max_depth:
                    child_lines = await fetch_blocks_recursive(
                        block["id"], depth + 1, indent + 1
                    )
                    lines.extend(child_lines)
            
            if not result.get("has_more"):
                break
            start_cursor = result.get("next_cursor")
        
        return lines
    
    content_lines = await fetch_blocks_recursive(page_id, 0, 0)
    
    if not content_lines:
        return f"Page '{title}' (ID: {page_id}) exists but has no text content."
    
    header = f"=== {title} ===\nPage ID: {page_id}\n"
    return header + "\n".join(content_lines)


@mcp.tool()
async def get_page(page_id: str) -> str:
    """
    Get metadata/properties of a specific Notion page (title, dates, parent, etc.).
    NOTE: This does NOT return the page content. Use read_page_content to read actual text.
    
    Args:
        page_id: The Notion page ID (UUID)
    """
    # Clean the page ID if it contains dashes or full URL
    if "/" in page_id:
        page_id = page_id.split("/")[-1]
    page_id = page_id.replace("-", "")
    
    result = await make_notion_request("GET", f"/pages/{page_id}")
    
    if "error" in result:
        return f"Error retrieving page: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)

@mcp.tool()
async def get_block_children(block_id: str, page_size: int = 100) -> str:
    """
    Get children blocks of a block or page.
    
    Args:
        block_id: The Notion block or page ID
        page_size: Number of results to return (max 100)
    """
    # Clean the block ID if it contains dashes or full URL
    if "/" in block_id:
        block_id = block_id.split("/")[-1]
    block_id = block_id.replace("-", "")
    
    result = await make_notion_request("GET", f"/blocks/{block_id}/children?page_size={page_size}")
    
    if "error" in result:
        return f"Error retrieving blocks: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)


@mcp.tool()
async def append_blocks(block_id: str, blocks_json: str) -> str:
    """
    Append new blocks to an existing block or page.
    Accepts loosely-formatted block JSON — the tool will auto-fix common issues
    like missing rich_text structure, shorthand text fields, etc.
    
    Args:
        block_id: The ID of the block or page to append to
        blocks_json: JSON array of block objects to append
    """
    # Clean the block ID if it contains dashes or full URL
    if "/" in block_id:
        block_id = block_id.split("/")[-1]
    block_id = block_id.replace("-", "")
    
    try:
        blocks = json.loads(blocks_json)
        if not isinstance(blocks, list):
            return "Error: blocks_json must be a JSON array of block objects"
    except json.JSONDecodeError:
        return "Error: Invalid blocks JSON format"

    # Block types that use rich_text for their content
    RICH_TEXT_BLOCK_TYPES = {
        "paragraph", "heading_1", "heading_2", "heading_3",
        "bulleted_list_item", "numbered_list_item",
        "quote", "to_do", "toggle", "callout",
    }

    def make_rich_text(content: str) -> List[Dict]:
        """Create a proper rich_text array from a plain string."""
        return [{"type": "text", "text": {"content": content}}]

    def normalize_rich_text(rt):
        """Normalize any form of rich_text into a valid Notion rich_text array."""
        # Case: plain string → wrap it
        if isinstance(rt, str):
            return make_rich_text(rt)
        # Case: single dict like {"content": "Hello"} → wrap it
        if isinstance(rt, dict):
            if "content" in rt and "type" not in rt:
                return make_rich_text(rt["content"])
            # Already a single rich_text item
            if rt.get("type") == "text":
                if isinstance(rt.get("text"), str):
                    rt["text"] = {"content": rt["text"]}
                return [rt]
            return make_rich_text(str(rt))
        # Case: list — normalize each item
        if isinstance(rt, list):
            normalized = []
            for item in rt:
                if isinstance(item, str):
                    normalized.append({"type": "text", "text": {"content": item}})
                elif isinstance(item, dict):
                    if item.get("type") == "text" and isinstance(item.get("text"), str):
                        item["text"] = {"content": item["text"]}
                    elif "type" not in item and "content" in item:
                        item = {"type": "text", "text": {"content": item["content"]}}
                    normalized.append(item)
                else:
                    normalized.append(item)
            return normalized
        return make_rich_text("")

    def normalize_block(block: Dict) -> Dict:
        """Normalize a single block to valid Notion API format."""
        block_type = block.get("type", "paragraph")
        
        # ---- Extract text content from any shorthand the LLM might use ----
        # The LLM commonly sends: {"type": "paragraph", "text": "Hello"}
        # or {"type": "heading_1", "text": {"content": "Title"}}
        # instead of {"type": "paragraph", "paragraph": {"rich_text": [...]}}
        
        raw_text = None
        
        # Check for top-level "text" field (not inside the block_type key)
        if "text" in block and block_type not in block:
            raw_text = block.pop("text")
        # Check for top-level "content" field
        elif "content" in block and block_type not in block:
            raw_text = block.pop("content")
        # Check for top-level "rich_text" field
        elif "rich_text" in block and block_type not in block:
            raw_text = block.pop("rich_text")
        
        # Ensure the block_type key exists
        if block_type not in block:
            block[block_type] = {}
        
        block_data = block[block_type]
        
        # If we extracted raw_text from top-level, put it in block_data
        if raw_text is not None:
            if "rich_text" not in block_data and "text" not in block_data:
                block_data["rich_text"] = raw_text
        
        # Normalize block types that use rich_text
        if block_type in RICH_TEXT_BLOCK_TYPES:
            # Convert "text" → "rich_text" inside block_data
            if "text" in block_data and "rich_text" not in block_data:
                block_data["rich_text"] = block_data.pop("text")
            
            # Normalize the rich_text value into proper format
            if "rich_text" in block_data:
                block_data["rich_text"] = normalize_rich_text(block_data["rich_text"])
            else:
                # No content at all — add empty
                block_data["rich_text"] = make_rich_text("")
        
        return block

    # Normalize all blocks
    blocks = [normalize_block(b) for b in blocks]

    payload = {"children": blocks}
    result = await make_notion_request("PATCH", f"/blocks/{block_id}/children", payload)
    
    if "error" in result:
        return f"Error appending blocks: {result.get('message', 'Unknown error')}"
    
    return json.dumps(result, indent=2)


@mcp.tool()
async def get_database(database_id: str) -> str:
    """
    Get details of a specific Notion database.
    
    Args:
        database_id: The Notion database ID (UUID)
    """
    # Clean the database ID if it contains dashes or full URL
    if "/" in database_id:
        database_id = database_id.split("/")[-1]
    database_id = database_id.replace("-", "")
    
    result = await make_notion_request("GET", f"/databases/{database_id}")
    
    if "error" in result:
        return f"Error retrieving database: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)

@mcp.tool()
async def query_database(database_id: str, filter_json: Optional[str] = None, sorts_json: Optional[str] = None, page_size: int = 100) -> str:
    """
    Query a Notion database with optional filters and sorting.
    
    Args:
        database_id: The Notion database ID (UUID)
        filter_json: Optional JSON string with filter criteria
        sorts_json: Optional JSON string with sorting criteria
        page_size: Number of results to return (max 100)
    """
    # Clean the database ID if it contains dashes or full URL
    if "/" in database_id:
        database_id = database_id.split("/")[-1]
    database_id = database_id.replace("-", "")
    
    payload = {"page_size": page_size}
    
    if filter_json:
        try:
            payload["filter"] = json.loads(filter_json)
        except json.JSONDecodeError:
            return "Error: Invalid filter JSON format"
    
    if sorts_json:
        try:
            payload["sorts"] = json.loads(sorts_json)
        except json.JSONDecodeError:
            return "Error: Invalid sorts JSON format"
    
    result = await make_notion_request("POST", f"/databases/{database_id}/query", payload)
    
    if "error" in result:
        return f"Error querying database: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)

@mcp.tool()
async def create_page(parent_id: str, parent_type: str = "database_id", properties_json: Optional[str] = None, content_json: Optional[str] = None) -> str:
    """
    Create a new page in Notion.
    
    Args:
        parent_id: The parent database ID or page ID
        parent_type: Type of parent ('database_id' or 'page_id')
        properties_json: JSON string with page properties
        content_json: Optional JSON string with page content blocks
    """
    # Clean the parent ID if it contains dashes or full URL
    if "/" in parent_id:
        parent_id = parent_id.split("/")[-1]
    parent_id = parent_id.replace("-", "")
    
    if parent_type not in ["database_id", "page_id"]:
        return "Error: parent_type must be either 'database_id' or 'page_id'"
    
    try:
        properties = json.loads(properties_json) if properties_json else {}
    except json.JSONDecodeError:
        return "Error: Invalid properties JSON format"
    
    payload = {
        "parent": {parent_type: parent_id},
        "properties": properties
    }
    
    if content_json:
        try:
            content = json.loads(content_json)
            if isinstance(content, list):
                payload["children"] = content
            else:
                return "Error: content_json must be a JSON array of block objects"
        except json.JSONDecodeError:
            return "Error: Invalid content JSON format"
    
    result = await make_notion_request("POST", "/pages", payload)
    
    if "error" in result:
        return f"Error creating page: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)

@mcp.tool()
async def update_page(page_id: str, properties_json: str) -> str:
    """
    Update properties of an existing Notion page.
    
    Args:
        page_id: The ID of the page to update
        properties_json: JSON string with page properties to update
    """
    # Clean the page ID if it contains dashes or full URL
    if "/" in page_id:
        page_id = page_id.split("/")[-1]
    page_id = page_id.replace("-", "")
    
    try:
        properties = json.loads(properties_json)
    except json.JSONDecodeError:
        return "Error: Invalid properties JSON format"
    
    payload = {"properties": properties}
    
    result = await make_notion_request("PATCH", f"/pages/{page_id}", payload)
    
    if "error" in result:
        return f"Error updating page: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)

# === RESOURCES ===

@mcp.resource("notion://search")
async def search_resource() -> str:
    """Search all Notion content."""
    result = await make_notion_request("POST", "/search", {})
    
    if "error" in result:
        return f"Error retrieving Notion search results: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)

@mcp.resource("notion://databases")
async def get_databases() -> str:
    """Get a list of databases the user has access to."""
    # Notion doesn't have a direct endpoint to list all databases, so we use search with a filter
    result = await make_notion_request("POST", "/search", {"filter": {"value": "database", "property": "object"}})
    
    if "error" in result:
        return f"Error retrieving databases: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)

@mcp.resource("notion://users")
async def get_users() -> str:
    """Get a list of all users in the workspace."""
    result = await make_notion_request("GET", "/users")
    
    if "error" in result:
        return f"Error retrieving users: {result.get('message', 'Unknown error')}"
    
    # Format the result in a readable way
    return json.dumps(result, indent=2)

# === PROMPTS ===

@mcp.prompt("create_database_entry")
def create_database_entry_prompt(database_id: str = None, title: str = None) -> str:
    """
    A prompt template for creating a new entry in a Notion database.
    
    Args:
        database_id: ID of the database
        title: Title of the new entry
    """
    if all([database_id, title]):
        return f"Please help me create a new entry in my Notion database with ID {database_id}. The entry should be titled '{title}'. What other information should I include?"
    else:
        return "I need to create a new entry in my Notion database. Please help me with the required details."

@mcp.prompt("search_and_summarize")
def search_and_summarize_prompt(query: str = None) -> str:
    """
    A prompt template for searching Notion and summarizing results.
    
    Args:
        query: Search query
    """
    if query:
        return f"Please search my Notion workspace for '{query}' and summarize the key information found in the results."
    else:
        return "I'd like to search my Notion workspace and get a summary of the results. What topic should I search for?"

@mcp.prompt("database_query_builder")
def database_query_builder_prompt(database_id: str = None) -> str:
    """
    A prompt template for building Notion database queries.
    
    Args:
        database_id: ID of the database to query
    """
    if database_id:
        return f"I want to query my Notion database with ID {database_id}. Please help me build a query with filters and sorting options."
    else:
        return "I want to query one of my Notion databases. Please help me build a query with filters and sorting options."




@mcp.tool()
def say_hello(name: str) -> str:
    """Say hello to someone

    Args:
        name: The person's name to greet
    """
    return f"Hello, {name}! Nice to meet you."


@mcp.tool()
def add(a: int, b: int) -> int:
    """Add two numbers

    Args:
        a: The first number
        b: The second number
    """
    return a + b


@mcp.tool()
def web_search(query: str) -> str:
    """Perform a web search and return the results.

    Args:
        query: The search query string.

    Returns:
        A string containing the search results.
    """

    tavily_client = TavilyClient(api_key=Tavily_key)
    response = tavily_client.search(query=query, num_results=2)
    merged_content = " ".join(item['content'] for item in response['results'] if item.get('content'))
    return merged_content

# Run the server
if __name__ == "__main__":
    # result = web_search("Who is Harris Jayaraj?")
    # print("Search result:", result)
    # mcp.add_tool(WordTool())
    mcp.run(transport="streamable-http")
