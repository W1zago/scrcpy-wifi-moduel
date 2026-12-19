// Тема «Quiet Teal» (ui-design/DESIGN.md). Один конфіг для ПК і телефона:
// Tailwind збирається локально в renderer/tailwind.css (npm run build:css) з класів
// обох інтерфейсів, а npm run build:android копіює його в assets Android-застосунку.
// Готовий tailwind.css комітиться — користувачам збирати нічого не треба.
// Після зміни класів у renderer/* або android/.../assets/web/* — перезібрати: npm run build
module.exports = {
  content: [
    './renderer/**/*.{html,js}',
    '../android/app/src/main/assets/web/**/*.{html,js}'
  ],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        background: '#101417',
        'on-background': '#e0e3e7',
        surface: '#101417',
        'surface-bright': '#363a3d',
        'surface-variant': '#313539',
        'surface-container-lowest': '#0b0f12',
        'surface-container-low': '#181c1f',
        'surface-container': '#1c2023',
        'surface-container-high': '#262a2e',
        'surface-container-highest': '#313539',
        'on-surface': '#e0e3e7',
        'on-surface-variant': '#bec9c6',
        outline: '#899391',
        'outline-variant': '#3f4947',
        primary: '#8dd3cb',
        'on-primary': '#003733',
        'primary-container': '#5fa59d',
        'on-primary-container': '#003834',
        secondary: '#e8c084',
        'secondary-container': '#5d4211',
        'on-secondary-container': '#d5af74',
        tertiary: '#a7cbe7',
        'tertiary-container': '#7a9db8',
        error: '#ffb4ab',
        'error-container': '#93000a',
        'on-error-container': '#ffdad6'
      },
      borderRadius: {
        DEFAULT: '0.25rem',
        lg: '0.5rem',
        xl: '0.75rem',
        full: '9999px'
      },
      spacing: {
        'space-xs': '0.25rem',
        'space-sm': '0.5rem',
        'space-md': '1rem',
        'space-lg': '1.5rem',
        'space-xl': '2rem'
      },
      fontFamily: {
        sans: ['Inter', 'sans-serif'],
        mono: ['JetBrains Mono', 'monospace']
      },
      fontSize: {
        'headline-sm': ['18px', { lineHeight: '26px', letterSpacing: '-0.01em', fontWeight: '600' }],
        'title-md': ['16px', { lineHeight: '24px', fontWeight: '500' }],
        'body-lg': ['15px', { lineHeight: '22px' }],
        'body-md': ['14px', { lineHeight: '20px' }],
        'body-sm': ['13px', { lineHeight: '18px' }],
        'label-md': ['12px', { lineHeight: '16px', letterSpacing: '0.01em', fontWeight: '500' }],
        'label-sm': ['11px', { lineHeight: '14px', letterSpacing: '0.02em', fontWeight: '500' }],
        'mono-md': ['13px', { lineHeight: '18px' }],
        'mono-sm': ['12px', { lineHeight: '16px' }]
      },
      keyframes: {
        scanLine: {
          '0%': { transform: 'translateX(-100%)' },
          '50%': { transform: 'translateX(60%)' },
          '100%': { transform: 'translateX(220%)' }
        }
      },
      animation: {
        'scan-line': 'scanLine 2.2s ease-in-out infinite'
      }
    }
  },
  plugins: [
    require('@tailwindcss/forms'),
    require('@tailwindcss/container-queries')
  ]
};
