RepoLM — Repository-to-Knowledge Engine

RepoLM is a pipeline-based system that transforms source code repositories into structured, human-readable learning material.
It analyzes a codebase, builds a semantic representation, and generates chapter-based explanations using a local LLM (qwen3:8B via Ollama).

Overview

Understanding large repositories is expensive in time and cognitive load. RepoLM addresses this by:

Extracting structural information from a repository
Building a project-level representation
Generating a coherent learning path
Producing readable documentation in HTML format
Core Capabilities
Repository ingestion (local or cloned)
Structural analysis (file relationships, modules)
Chapter planning (logical learning sequence)
LLM-based content generation (Qwen3:8B)
Static HTML rendering

## Architecture

```mermaid
flowchart LR

    U[User / CLI]

    subgraph Orchestration
        M[main.py]
    end

    subgraph Ingestion Layer
        I[ingestion.py]
    end

    subgraph Analysis Layer
        A[analyzer.py]
    end

    subgraph Planning Layer
        P[story_planner.py]
    end

    subgraph Generation Layer
        G[content_gen.py]
        LLM["qwen3 8B - Ollama"]
    end

    subgraph Rendering Layer
        R[renderer.py]
    end

    subgraph Output
        O[HTML Output]
    end

    U --> M
    M --> I
    I --> A
    A --> P
    P --> G
    G --> LLM
    LLM --> G
    G --> R
    R --> O
```

---

Architectural Principles
1. Separation of Concerns

Each module has a single responsibility:

ingestion → data acquisition
analyzer → structure extraction
planner → narrative design
generator → content synthesis
renderer → presentation
2. Deterministic + Generative Hybrid
Deterministic stages:
ingestion
analysis
planning
Generative stage:
content generation (LLM)

This reduces hallucination and keeps outputs grounded in real structure.

3. Pipeline Composition

Each stage transforms data into a higher abstraction:

Stage	Input	Output
Ingestion	Repository	File tree
Analysis	File tree	Graph representation
Planning	Graph	Chapter plan
Generation	Plan + Graph	Text content
Rendering	Content	HTML
Component Details
Orchestrator (main.py)
Controls execution flow
Connects all pipeline stages
Handles errors and logging
Ingestion Layer (ingestion.py)
Loads repository from disk or temp clone
Filters relevant files (extensions, size)
Produces normalized file structure

Output example:

{
  "files": [...],
  "directories": [...]
}
Analysis Layer (analyzer.py)
Builds a project graph
Detects:
modules
dependencies
entry points (if applicable)

This is the most critical step for grounding the LLM.

Planning Layer (story_planner.py)
Converts graph → pedagogical structure
Produces ordered chapters such as:
Introduction
Architecture overview
Core modules
Advanced logic
Content Generation (content_gen.py)
Interfaces with ollama_client.py
Uses qwen3:8B
Generates structured explanations per chapter

Key constraints:

grounded on analysis output
avoids free-form hallucination
LLM Client (ollama_client.py)
Sends prompts to local model
Handles:
request formatting
JSON parsing
retries / errors
Rendering Layer (renderer.py)
Converts generated content → HTML
Produces:
index page
chapter pages
Ensures navigation between chapters
Data Flow (Detailed)
Repository is loaded
Files are normalized and filtered
Structural graph is built
Graph is converted into a learning plan
Each chapter is expanded using the LLM
Final content is rendered into HTML
Project Structure
RepoLM/
│
├── main.py
├── ingestion.py
├── analyzer.py
├── story_planner.py
├── content_gen.py
├── renderer.py
├── ollama_client.py
│
├── output/
│   ├── index.html
│   └── chapter_*.html
│
└── tmp_repos/
Setup
Requirements
Python 3.10+
Ollama
Install
pip install -r requirements.txt
Run LLM
ollama run qwen3:8b
Execute
python main.py
Limitations
Limited semantic understanding (no AST parsing yet)
No vector memory (no retrieval augmentation)
Sequential execution (no parallelism)
Depends on prompt quality for generation
