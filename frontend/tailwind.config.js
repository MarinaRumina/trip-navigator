/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        background: "var(--bg-background)",
        foreground: "var(--text-foreground)",
        text: "var(--text-foreground)",
        card: "var(--bg-card)",
        surface: {
          DEFAULT: "var(--bg-surface)",
          muted: "var(--bg-muted)",
        },
        muted: {
          DEFAULT: "var(--bg-muted)",
          foreground: "var(--text-muted)",
        },
        primary: {
          DEFAULT: "var(--text-primary)",
          accent: "var(--color-accent)",
          foreground: "var(--primary-foreground)",
        },
        border: "var(--border-border)",
        accent: {
          DEFAULT: "var(--color-accent)",
          foreground: "var(--accent-foreground)",
        },
      },
    },
  },
  plugins: [],
};
