
# Project: Agentic AI Quality Engineering Lab

## 1. Project Objective
Build an end-to-end Agentic AI application and a reusable Quality Engineering framework to evaluate AI agent reliability.

## 2. Technology Stack
- Python 3.12
- FastAPI
- PostgreSQL 16
- SQLAlchemy
- LangChain
- LangGraph
- OpenAI API
- Pytest
- DeepEval

## 3. Architecture Standards
- Follow modular architecture and separation of concerns.
- Use service and repository layers.
- Agent tools must call services, never access the database directly.
- Keep business logic independent of LLM logic.
- Use type hints and meaningful names.

## 4. Agent Quality Evaluation
Evaluate these dimensions independently:
- Intent recognition
- Constraint extraction
- Constraint satisfaction
- Tool selection
- Tool argument correctness
- Tool execution
- Decision correctness
- Trajectory correctness
- Final response quality
- RAG quality
- Safety and security
- Fault tolerance

## 5. Testing Standards
- Use Pytest.
- Include positive, negative, boundary and adversarial scenarios.
- Prefer deterministic assertions where possible.
- Use LLM-as-a-judge for semantic evaluation where appropriate.
- Maintain golden datasets and regression tests.
- Report measurable evaluation metrics.

## 6. Coding Standards
- Handle exceptions explicitly.
- Add meaningful logging at execution boundaries.
- Never log API keys, passwords or sensitive data.
- Never hardcode secrets.
- Avoid unnecessary dependencies.
- Reuse existing project components before creating new ones.

## 7. Development Workflow
Before modifying code:
1. Inspect the existing implementation.
2. Understand the architecture.
3. Identify impacted components.
4. Propose changes when architectural decisions are involved.
5. Implement and add tests.
6. Run relevant tests and report results.

Do not invent existing files, functions, APIs or database tables.
