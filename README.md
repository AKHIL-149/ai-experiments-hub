# AI Experiments Hub

A hands-on exploration of modern AI/ML development through practical projects. Starting with local LLMs (Ollama) and progressing to advanced applications - agents, RAG systems, multi-modal AI, and production deployments. Built for learning by doing, not following tutorials.

## Approach

Rather than following tutorials, I'm building actual tools I can use. Each project builds on previous concepts while introducing new techniques. The goal is to understand modern AI development through practice, not theory.

## Why Local-First

I'm starting with local models (Ollama) for two reasons:
1. No API costs while learning and experimenting
2. Complete control over data and privacy

Cloud APIs (Anthropic Claude, OpenAI) are available as an option for projects that need more power or specific capabilities like vision.

## Project Roadmap

### Phase 1: Foundations

**1. AI Text Generator** (Python)
- Basic LLM integration and prompt engineering
- CLI interface for generating various types of content
- Local: Ollama | Cloud: Anthropic/OpenAI

**2. Prompt Playground** (JavaScript)
- Web interface for testing and comparing prompts
- Side-by-side model comparison
- Local: Ollama API | Cloud: Multiple providers

**3. Smart Email Responder** (Python)
- Context-aware email draft generation
- Template system for different response types
- Practice with structured prompting

### Phase 2: Practical Applications

**4. Personal Knowledge Assistant** (Python)
- RAG implementation from scratch
- Document chunking and vector embeddings
- ChromaDB for similarity search
- Query my own documents and notes

**5. AI Workflow Automation** (JavaScript)
- Autonomous agents with function calling
- Web scraping and data extraction
- Scheduled automation tasks

**6. Code Documentation Generator** (Python)
- AST parsing for code analysis
- Automated documentation generation
- Support for multiple languages

### Phase 3: Multi-Modal

**7. Content Analyzer** (Python)
- Vision model integration
- OCR and image understanding
- Local: LLaVA | Cloud: Claude 3

**8. Voice Assistant** (JavaScript) ⚠️ In Progress
- Speech-to-text and text-to-speech
- Voice command processing
- Local: Whisper.cpp | Cloud: OpenAI Whisper
- _Note: Needs attention for better logical reasoning_

**9. Meeting Summarizer** (Python)
- Audio transcription pipeline
- Long-context summarization
- Action item extraction

### Phase 4: Production Systems

**10. Chat Application** (Full-stack) ⚠️ In Progress
- Complete chat interface with history
- User authentication and sessions
- WebSocket streaming
- Database integration
- Voice input (real-time speech-to-text)
- Image generation (Stable Diffusion + DALL-E)
- _Note: Core features working, image generation may take time on first run (~10min model download)_

**11. Research Assistant** (Python)
- Advanced RAG with web search
- Multi-source information synthesis
- Citation tracking
- ArXiv and web integration

**12. Content Moderation System** (Full-stack)
- Multi-modal classification
- Queue-based batch processing
- Admin dashboard
- Production-ready architecture

**13. AI Code Review Assistant** (Full-stack) ⚠️ Needs Monitoring
- Automated code analysis with AI-powered issue detection
- GitHub integration for PR review and issue creation
- AI-generated refactoring suggestions with diff preview
- Real-time analysis with Celery workers
- Production features: rate limiting, health checks, cleanup tasks
- _Note: Core features working (231 refactorings generated), requires GitHub token for issue creation, needs monitoring for AI service stability and performance optimization_

### Phase 5: Advanced AI Systems

**14. Multi-Agent Orchestrator** (Full-stack) ✅ Working
- 5 specialized agents (Research, Writer, Coder, Reviewer, Data Analyst), each backed by a local Ollama model - no API key required
- DAG-based workflows: define steps with dependencies, and completing one step automatically enqueues and starts the next
- Real Celery + Redis task queue with FastAPI backend and SQLite storage
- Live dashboard: create tasks/workflows, watch step-by-step progress, view results with rendered markdown, cancel/delete/filter tasks
- 📖 [Usage Guide](python-projects/14-multi-agent-orchestrator/USAGE_GUIDE.md) - setup, running a workflow end-to-end, and known limitations
- _Note: task execution, DAG step-advancement, and the dashboard are real and verified live with real local LLM calls. Known limitation: a workflow step's actual output isn't automatically passed into the next step's prompt yet - each step only sees its own static description - see the usage guide for the workaround._

**15. Video Understanding & Summarization Platform** (Python) ✅ Working
- Multi-modal video analysis with vision + audio fusion
- Frame extraction, real scene detection, and per-scene visual analysis (BLIP captioning, YOLO object detection, face detection, OCR, motion-based action recognition)
- Audio transcription (local Whisper) with speaker diarization (pyannote.audio)
- CLIP-based semantic search across videos, plus transcript, temporal, and natural-language Q&A search (local Ollama RAG)
- AI-generated summaries, chapters, and importance-scored highlights with real keyframe thumbnails and plain-language reasoning (not just a raw score)
- Clip creation UI - cut a clip from any time range or straight from a highlight, with live status polling
- WebSocket progress tracking with granular per-scene updates during processing
- _Note: Ingestion (YouTube/local upload/streaming), the full analysis pipeline, all search modes, highlights, and clip creation are real and verified end-to-end through the actual UI - not stubs. CPU-only local inference makes longer videos slow to process. Backend-only (no UI yet): chapters view, timeline, similar-videos search, and highlight reels._

**16. Knowledge Graph Builder & Query System** (Full-stack) ✅ Working
- Reads documents (txt, md, pdf, docx) with a local Ollama model and builds a knowledge graph: entities, relationships, dates, and the exact quote behind every fact (facts the quote does not back up are refused in code)
- Entity resolution ("Acme Corp" = "ACME"), with merge suggestions you can accept, reject or undo
- Graph-RAG questions with cited quotes, compared side by side with plain passage search; time-aware ("who was CTO in 2021?")
- Conflict detection (facts that cannot both be true) with settle-and-undo, and a claim checker that answers supported / contradicted / not in the documents, with the evidence
- Web app (React + D3 force graph), accounts, a background job queue, and export to JSON, CSV and a Cypher script for Neo4j
- 📖 [README](python-projects/16-knowledge-graph-builder/README.md) - how it works, measured accuracy on small hand-made sets, and known limits
- 🎬 [Video tour](python-projects/16-knowledge-graph-builder/docs/knowledge-graph-tour.mp4) - 3½-minute narrated walkthrough of every tab, recorded against the running app (player below):
- _Note: the accuracy numbers come from small sets I wrote and partly tuned on, so they measure the mechanism, not your documents. The Cypher export was loaded into Neo4j Community 5.26.0 and read back unchanged, but not tried on Memgraph or other versions, and the Anthropic and OpenAI model clients have never run against the live services. Only the local Ollama model was used._

https://github.com/user-attachments/assets/04a92551-2163-4014-888b-cad49878d112

**17. Personal Data Analytics & Insights Engine** (Full-stack) ✅ Working
- Privacy-first analytics on your own traces, all local: reads browser history, git commits, a calendar export, a notes folder and an email archive, keeping only what is needed (a site's domain, not the address; an email's domain and subject, never the body)
- Built: the five readers, a repeatable all-or-nothing import into SQLite, a generated test person whose patterns are planted and recorded in an answer key (so later detectors can be scored on finding them and on not inventing others), and the privacy tools: a guard that stops any connection to another computer (also checked by running the whole tool under macOS's own no-network sandbox), forgetting that really erases, an optional encrypted database, owner-only files; and the time-use model: who owned each minute (work, comms, leisure, other, meetings), sessions, focus blocks and a row per day, checked against scripted days with known answers and a separate second-by-second version of the rules; and insights: trends, weekday and time-of-week patterns, changes, unusual days and weeks, each with the rows it rests on, its size, and a permutation test corrected for looking at about 250 patterns at once (on five generated people it finds 5 of the 6 planted patterns every time, misses a weak commit trend every time and says so, and finds nothing once the days are shuffled); and questions in plain words: a parser turns the question into a small query plan (never a number or a date), code checks it, works out the dates and computes the answer, and says how it understood the question. On 40 held-out questions the keyword rules and the best local model (qwen3:14b) both got 35 right, and llama3.1:8b got 31, so the rules are the default and the model is opt-in; and reports: one period's numbers, charts (time by kind of activity per day, a weekday-by-hour rhythm, the sites that took the most time, weekly context) and findings as a single HTML file that loads nothing from the network (plotly.js inside it, and a Content-Security-Policy that refuses any connection), written readable by you only, with every number also available as JSON; and forecasts and suggestions, each kept only if it beats a plain baseline on held-out weeks (a rule fixed before the first run: a method is used only if its error on the last third of a rolling weekly backtest is at least 5% below the better of "the same weekday last week" and "the mean of the last 28 days"; on five generated people it was kept for 44 of 45 metrics and for 0 of 10 metrics generated with no structure; three suggestions written in advance are shown only if they hold again on later weeks, and none is shown on the generated people, where nothing like them was planted)
- Web app (React + plotly.js) served on this computer only and read-only: overview with any period, every finding with its evidence, questions, forecasts with their 80% ranges and how each method did, suggestions, light and dark; it answers only requests addressed to this computer (so another web page cannot read it), loads nothing from elsewhere, and the built app is committed so running it needs no Node. Export of everything as one zip of CSV and JSON, with text a spreadsheet would run as a formula made harmless
- Final evaluation on five generated people never used while building: 25 of 30 planted patterns found (as before), nothing found on shuffled days, forecasts kept for 41 of 45 metrics, but also for 3 of 10 streams with no structure (0 of 10 before), and an injected focus effect shown 0 of 5 times (the injected later start 5 of 5); reported as measured, the rules not retuned
- 📖 [README](python-projects/17-personal-analytics-engine/README.md) - what each source keeps and drops, how it was tested, and known limits
- _Note: only generated people have been read end to end; no real browsing, mail or calendar was imported, so every result says the methods work on data like the generator's, not on a real life. I wrote the questions the parsers are scored on, so the scores are for my phrasing. The web app was checked in one browser (Chromium), not on a phone._

## Tech Stack

**Languages:** Python 3.11+, JavaScript (Node.js 18+)

**Local AI:**
- Ollama for LLM inference
- Sentence Transformers for embeddings
- Whisper.cpp for speech-to-text
- OpenAI Whisper for audio transcription
- CLIP for multi-modal embeddings

**Cloud AI (Optional):**
- Anthropic Claude API
- OpenAI API (GPT-4V for vision tasks)

**Storage:**
- ChromaDB for vector storage
- PostgreSQL for application data

**Video/Media Processing:**
- ffmpeg for video/audio extraction
- yt-dlp for YouTube downloads
- PySceneDetect for scene detection
- OpenCV for frame processing

**Frameworks:**
- FastAPI for Python backends
- React for frontends
- LangChain where it makes sense (avoiding over-abstraction)

## Setup

Install Ollama:
```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull llama3.2
```

Configure environment:
```bash
cp .env.example .env
# Edit .env with your settings
```

Python environment:
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Project Structure

```
ai-experiments-hub/
├── python-projects/
│   ├── 01-text-generator/
│   ├── 02-email-responder/
│   ├── 04-rag-knowledge-assistant/
│   ├── 07-content-analyzer/
│   ├── 09-meeting-summarizer/
│   ├── 13-code-review-assistant/  # Full-stack production app
│   ├── 14-multi-agent-orchestrator/  # DAG multi-agent workflows ✅ Working
│   ├── 15-video-understanding/     # Multi-modal video analysis ✅ Working
│   └── ...
└── javascript-projects/
    ├── 03-prompt-playground/
    ├── 05-workflow-automation/
    └── ...
```

## Progress

- [x] Project 1: AI Text Generator
- [x] Project 2: Prompt Playground
- [x] Project 3: Smart Email Responder
- [x] Project 4: Personal Knowledge Assistant
- [x] Project 5: AI Workflow Automation
- [ ] Project 6: Code Documentation Generator
- [x] Project 7: Content Analyzer
- [ ] Project 8: Voice Assistant
- [x] Project 9: Meeting Summarizer
- [ ] Project 10: Chat Application
- [ ] Project 11: Research Assistant
- [ ] Project 12: Content Moderation System
- [x] Project 13: AI Code Review Assistant ⚠️ (Core complete, needs monitoring)
- [x] Project 14: Multi-Agent Orchestrator ✅ (Task execution, DAG workflow step-advancement, and dashboard verified end-to-end with real local Ollama calls; cross-step data passing between workflow steps is a known gap - see [usage guide](python-projects/14-multi-agent-orchestrator/USAGE_GUIDE.md))
- [x] Project 15: Video Understanding Platform ✅ (Ingestion, analysis pipeline, search, highlights, and clip creation working end-to-end; chapters/timeline/similar-videos/highlight-reels are backend-only, no UI yet)
- [x] Project 16: Knowledge Graph Builder ✅ (Extraction with checked quotes, entity resolution, graph-RAG, time, conflicts and claim checking, web app and export working with a local Ollama model; Cypher export tried on Neo4j 5.26 only, cloud model clients never run live - see [README](python-projects/16-knowledge-graph-builder/README.md))
- [x] Project 17: Personal Data Analytics & Insights Engine ✅ (five source readers, repeatable import, a generated test person, the privacy tools, the time-use model, insights with evidence and significance tests, questions in plain words answered by code from a checked query plan, offline HTML reports, forecasts and suggestions kept only if they beat a plain baseline on held-out weeks, a local read-only web app and an export; tested on generated people only - see [README](python-projects/17-personal-analytics-engine/README.md))

## Learning Resources

**Documentation:**
- [Ollama API](https://github.com/ollama/ollama/blob/main/docs/api.md)
- [Anthropic Claude](https://docs.anthropic.com/)
- [OpenAI Platform](https://platform.openai.com/docs)

**Courses:**
- DeepLearning.AI - ChatGPT Prompt Engineering
- Fast.ai - Practical Deep Learning
- Andrew Ng - Machine Learning Specialization

**Communities:**
- r/MachineLearning
- r/LocalLLaMA
- Ollama Discord

## Notes

This is a learning repository. Code quality will improve as I progress through projects. The focus is on understanding concepts through implementation, not building perfect production systems (at least initially).

Starting with local models keeps costs at zero while experimenting. Will transition to cloud APIs for projects that need specific capabilities or when deploying something for actual use.

## License

MIT License - see [LICENSE](LICENSE) file for details.

This is a learning repository. Feel free to use any code as reference for your own projects.
