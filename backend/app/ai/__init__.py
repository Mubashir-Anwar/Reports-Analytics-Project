"""Ask AI: an assistant that runs on a model the organisation hosts itself (a local model server) and answers only
with what the person asking may see.

    settings.py     Admin → AI: the model server, the model, and the outside MCP servers (with who may use each)
    model.py        the call to the model server (Ollama, or any server with the OpenAI-style chat API)
    tools.py        what the assistant may look at, each tool tied to a right and checked again when it runs
    mcp_client.py   tools of outside MCP servers (Admin adds them; only the rights Admin chose may use them)
    assistant.py    the conversation: question -> model -> tools -> answer, every tool call in the audit trail

The model never sees a tool the person may not use, and every tool checks the right again when it runs, so a model
that invents a tool name or a report ID still gets nothing it should not.
"""
