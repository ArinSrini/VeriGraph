---
title: VeriGraph API
emoji: 🚦
colorFrom: green
colorTo: gray
sdk: docker
app_port: 8000
pinned: false
license: mit
short_description: NLI-verified agentic Graph-RAG API
---

# VeriGraph API

The API behind the VeriGraph console. FastAPI + LangGraph; every sentence of an answer is checked
by a DeBERTa NLI cross-encoder before it is returned.

- `POST /v1/query/stream` — Server-Sent Events, one typed event per pipeline step
- `GET /docs` — OpenAPI

Source: https://github.com/ArinSrini/VeriGraph

Set these as Space secrets/variables: `VG_CORS_ORIGINS` (your Vercel URL), and optionally
`VG_MODE=cloud` with any of `VG_GROQ_API_KEY`, `VG_OPENROUTER_API_KEY`, `VG_GEMINI_API_KEY`.
Each pipeline stage routes to its own free model chain (see `llm/routing.py`); verification
always runs on the local DeBERTa model inside this container.
