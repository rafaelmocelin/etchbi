import js from '@eslint/js'
import globals from 'globals'
import jsxA11y from 'eslint-plugin-jsx-a11y'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      jsxA11y.flatConfigs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      globals: globals.browser,
    },
    rules: {
      // React Compiler readiness rules, newly promoted to `error` in
      // eslint-plugin-react-hooks v7. They fire on valid, working patterns
      // across the codebase — hoisted functions referenced inside hooks
      // (`immutability`) and prop-sync effects (`set-state-in-effect`). Treat
      // them as warnings (signal kept, CI unblocked) until a dedicated React
      // Compiler adoption pass addresses them; refactoring working components to
      // satisfy a preview rule carries regression risk for no runtime benefit.
      'react-hooks/immutability': 'warn',
      'react-hooks/set-state-in-effect': 'warn',
    },
  },
  {
    // shadcn/ui components export both components and variant helpers — expected
    files: ['src/components/ui/**/*.{ts,tsx}'],
    rules: {
      'react-refresh/only-export-components': 'off',
    },
  },
  {
    // Playwright browser-gate specs run under Node, not the browser, and are not
    // React modules (the react-refresh/component-export rules don't apply).
    files: ['e2e/**/*.ts', 'playwright.config.ts'],
    languageOptions: {
      globals: globals.node,
    },
    rules: {
      'react-refresh/only-export-components': 'off',
    },
  },
])