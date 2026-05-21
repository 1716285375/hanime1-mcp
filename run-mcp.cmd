@echo off
setlocal

cd /d "%~dp0"

if "%HANIME_AGENT_LLM_ENABLED%"=="" set "HANIME_AGENT_LLM_ENABLED=true"
if "%HANIME_AGENT_LLM_PROVIDER%"=="" set "HANIME_AGENT_LLM_PROVIDER=ollama"
if "%HANIME_AGENT_LLM_MODEL%"=="" set "HANIME_AGENT_LLM_MODEL=qwen3:1.7b"
if "%HANIME_AGENT_OLLAMA_BASE_URL%"=="" set "HANIME_AGENT_OLLAMA_BASE_URL=http://127.0.0.1:11434"
if "%HANIME_AGENT_EMBEDDING_MODEL%"=="" set "HANIME_AGENT_EMBEDDING_MODEL=ollama:nomic-embed-text"

uv run --extra mcp --extra langchain hanime-agent mcp
