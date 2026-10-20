/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        background: "var(--bg-background)",
        foreground: "var(--text-foreground)",
        card: "var(--bg-card)",
        surface: "var(--bg-surface)",
        muted: {
          DEFAULT: "var(--bg-muted)",
          foreground: "var(--text-muted)",
        },
        primary: {
          DEFAULT: "var(--text-primary)",
          accent: "var(--color-accent)",
        },
        border: "var(--border-border)",
        accent: "var(--color-accent)",
      },
    },
  },
  plugins: [],
};
