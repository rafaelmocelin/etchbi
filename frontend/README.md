# EtchBI Frontend

The frontend is a React 18 + Vite + TypeScript app that renders the full EtchBI product surface: auth and invitation acceptance, workspace settings, datasets list and switcher, connection management with schema browser, configurator, chat, trace inspection, dataset settings and access control, pins, dashboards and sharing, admin jobs, and widget catalog diagnostics.

## Commands

- `pnpm dev` starts the Vite dev server.
- `pnpm build` runs `tsc -b` and builds the production bundle.
- `pnpm lint` runs ESLint.
- `pnpm test` runs Vitest.

## Browser checks

- `pnpm e2e:ux` runs the UI scenarios with intercepted API requests.
- `pnpm e2e:ux:visual` compares the desktop baseline.
- `pnpm e2e:ux:api` runs the conversation authorization case with a local API.
  Use a migrated, disposable database and clear bootstrap identities first.
- `pnpm test:mcp` runs the Report in an offline sandbox.

The separate `pnpm e2e` suite assumes an already configured acceptance
environment, a specific Dataset and an Admin login. Its data and setup are
outside the sample installation. Do not use a production account for it.

## Structure

- `src/features/` contains vertical slices such as `auth`, `workspace-settings`, `datasets`, `connections`, `configurator`, `chat`, `dataset-settings`, `pins`, `dashboards`, `jobs`, and `widget-catalog`.
- `src/widgets/` contains the typed widget renderers and shared widget formatting helpers.
- `src/components/` contains cross-slice UI such as the app shell/sidebar, dataset switcher, breadcrumbs, command palette, markdown rendering, and shared primitives.
- `src/lib/` contains API helpers, auth/session fetch wrappers, SSE parsing, workspace/dataset hooks, and Zod schemas.
- `src/styles/` contains the design-token port and app-level CSS.

## Product Notes

- Follow the existing editorial design tokens and conventions when changing UI.
- Widget specs are validated in the browser with Zod and must stay aligned with backend Pydantic schemas.
- Chat relies on the shared SSE vocabulary in [../shared/sse-events.json](../shared/sse-events.json), including `follow_ups`, `summary_started`, and `summary_finished`.
