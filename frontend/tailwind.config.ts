import type { Config } from 'tailwindcss'

export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        paper: 'var(--paper)',
        raised: 'var(--raised)',
        highlight: 'var(--highlight)',
        track: 'var(--track)',
        ink: 'var(--ink)',
        'ink-soft': 'var(--ink-soft)',
        muted: {
          DEFAULT: 'var(--muted)',
          foreground: 'var(--muted)',
        },
        faint: 'var(--faint)',
        rule: 'var(--rule)',
        positive: 'var(--positive)',
        negative: 'var(--negative)',
        warning: 'var(--warning)',
        focus: 'var(--focus)',
        'series-1': 'var(--series-1)',
        'series-2': 'var(--series-2)',
        'series-3': 'var(--series-3)',
        'series-4': 'var(--series-4)',
        'series-5': 'var(--series-5)',
        comparison: 'var(--series-comparison)',
        primary: { DEFAULT: 'var(--ink)', foreground: 'var(--paper)' },
        secondary: { DEFAULT: 'var(--highlight)', foreground: 'var(--ink)' },
        background: 'var(--paper)',
        foreground: 'var(--ink)',
        card: { DEFAULT: 'var(--raised)', foreground: 'var(--ink)' },
        popover: { DEFAULT: 'var(--raised)', foreground: 'var(--ink)' },
        accent: { DEFAULT: 'var(--highlight)', foreground: 'var(--ink)' },
        destructive: { DEFAULT: 'var(--negative)', foreground: 'var(--paper)' },
        input: 'var(--rule)',
        ring: 'var(--focus)',
      },
      borderColor: {
        DEFAULT: 'var(--rule)',
      },
      fontFamily: {
        sans: ['var(--font-sans)'],
        figures: ['var(--font-figures)'],
        mono: ['var(--font-code)'],
      },
      borderRadius: {
        DEFAULT: 'var(--radius)',
        round: 'var(--radius-round)',
      },
      boxShadow: {
        float: 'var(--shadow-float)',
      },
    },
  },
  plugins: [],
} satisfies Config
