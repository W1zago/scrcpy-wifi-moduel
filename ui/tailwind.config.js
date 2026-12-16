// Tailwind збирається локально в renderer/tailwind.css (npm run build:css),
// щоб UI запускався офлайн і не виконував скрипт з CDN.
// Готовий tailwind.css комітиться — користувачам збирати нічого не треба.
// Після зміни класів у renderer/*.html|js — перезібрати: npm run build:css
module.exports = {
  content: ['./renderer/**/*.{html,js}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        app: '#0f0f1a',
        card: '#1a1a2e',
        'card-hover': '#21213b',
        accent: '#6366f1',
        'accent-hover': '#4f46e5',
        'accent-light': '#818cf8',
        dim: '#9ca3af',
        bordercol: '#27273f',
        'bordercol-subtle': '#1f1f38',
        success: '#22c55e',
        danger: '#ef4444'
      },
      fontFamily: {
        sans: ['Inter', 'sans-serif'],
        mono: ['JetBrains Mono', 'monospace']
      },
      keyframes: {
        scanLine: {
          '0%': { transform: 'translateX(-100%)' },
          '50%': { transform: 'translateX(80%)' },
          '100%': { transform: 'translateX(220%)' }
        }
      },
      animation: {
        'scan-line': 'scanLine 2.2s cubic-bezier(0.4, 0, 0.2, 1) infinite'
      }
    }
  },
  plugins: [
    require('@tailwindcss/forms'),
    require('@tailwindcss/container-queries')
  ]
};
