$ErrorActionPreference = "Stop"

Set-Location -LiteralPath $PSScriptRoot

if (-not $env:HANIME_AGENT_LLM_ENABLED) {
    $env:HANIME_AGENT_LLM_ENABLED = "true"
}
if (-not $env:HANIME_AGENT_LLM_PROVIDER) {
    $env:HANIME_AGENT_LLM_PROVIDER = "ollama"
}
if (-not $env:HANIME_AGENT_LLM_MODEL) {
    $env:HANIME_AGENT_LLM_MODEL = "qwen3:1.7b"
}
if (-not $env:HANIME_AGENT_OLLAMA_BASE_URL) {
    $env:HANIME_AGENT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
}
if (-not $env:HANIME_AGENT_EMBEDDING_MODEL) {
    $env:HANIME_AGENT_EMBEDDING_MODEL = "ollama:nomic-embed-text"
}

uv run --extra mcp --extra langchain hanime-agent mcp
