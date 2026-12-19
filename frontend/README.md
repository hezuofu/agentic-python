# Agentic Workspace

The React UI uses strict TypeScript and Vite. The application has addressable
Sessions, Tasks, and Artifacts views under `/workspace/`. Sessions keep the
composer visible alongside the scrollable conversation. On narrow screens use
Library and Details to open the side panels. Tasks can be filtered by run status,
and Artifacts are scoped to the selected session and run version.

`src/components/` renders the conversation, task list, and inspector.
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
factory under `/workspace/`. `npm test` runs the built client in Chromium against
FastAPI and temporary SQLite databases on port `8194`, using a deterministic model.
