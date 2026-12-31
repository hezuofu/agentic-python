# Agentic Chat

The React UI uses strict TypeScript and Vite. The app opens on the message
composer. Its sidebar includes new chat, search, project switcher, chat history and the
capability screens (schedules, knowledge, artifacts, memory, skills, connectors,
agents); a conversation column with plan and execute composer modes, model selection
(`GET /v1/models` and the `model` chat field), per-call or automatic approval
mode, a working-directory hint, text attachments, browser voice input, live
tool trace, approval cards and steering; and a collapsible run-details panel
with usage, artifact previews and checkpoints. The composer grows with the draft,
saved replies can be copied as Markdown, and a return-to-latest button appears
when the reader scrolls away from the bottom. The sidebar collapses to an
icon-only rail; on narrow screens, opening it shows a drawer. The run-details
panel is closed by default and opens from the Details button. It shows one view
at a time: artifacts, run usage, or versions and checkpoints. Code blocks and wide tables scroll inside
the reply, independently of the conversation. Persisted tool
call arguments and results are rendered from session history; the live activity
stream only carries tool names and call identifiers. The server owns the
optional skill catalog.

`src/components/Sidebar.tsx` renders navigation, history and projects;
`Conversation.tsx` and `Inspector.tsx` render the conversation view and run
details; `pages/SchedulePage.tsx` hosts scheduled runs and opens their details
in a modal without changing the selected conversation; `pages/ModelsPage.tsx`
exposes the model manager embedded in settings; `Capabilities.tsx` renders the memory,
skills, connectors and multi-agent command-center screens.
`src/workspaceStore.ts` coordinates server snapshots
and active runs. `src/contracts.ts`, `src/api.ts`, and `src/sse.ts` define the
HTTP payloads, authenticated requests, and event framing. Keep contract changes
in sync with the Pydantic models under `src/api/schemas/`.

Run the following from `frontend/` with Node.js 22.12 or later.

```sh
npm ci
npm run dev
npm run lint
npm run format:check
npm run build
npx playwright install chromium
npm test
```

Start the [local workspace API](../docs/http.md#local-workspace-api) on port
`8000` for Vite development. The production build is served by the same FastAPI
factory at the site root (for example `http://127.0.0.1:8000/`). `npm test` runs the built client in Chromium against
FastAPI and fresh temporary SQLite databases on a per-run loopback port, using
a deterministic model. It does not reuse an existing server.
