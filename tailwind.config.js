/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts}'],
  theme: {
    extend: {
      colors: {
        primary: {
          DEFAULT: '#0071e3',
          hover: '#005bb5',
          light: '#e8f2ff',
        },
        secondary: {
          DEFAULT: '#5856d6',
          hover: '#4240b8',
          light: '#f0efff',
        },
        surface: '#F5F5F7',
        text: {
          main: '#1D1D1F',
          secondary: '#86868B',
          light: '#98989D',
        },
      },
      borderRadius: {
        xl: '12px',
        '2xl': '20px',
        '3xl': '28px',
      },
      boxShadow: {
        soft: '0 4px 24px rgba(0, 0, 0, 0.06)',
        medium: '0 8px 32px rgba(0, 0, 0, 0.08)',
        large: '0 12px 48px rgba(0, 0, 0, 0.1)',
      },
    },
  },
  plugins: [],
};
