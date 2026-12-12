/**
 * Обязательный экран входа (`Auth Gate`) поверх размытого фона приложения.
 * Блокирует доступ к данным поездок для неавторизованных пользователей и инициирует
 * вход через Google OAuth с установкой постоянной 30-дневной `httpOnly` сессии.
 * Строго соблюдает семантические токены, логические RTL-свойства и Zero Emoji Policy.
 */
import React, { useEffect, useState } from "react";
import { Compass, Loader2, LogIn, ShieldCheck } from "lucide-react";

export interface AuthGateOverlayProps {
  /** Флаг проверки текущей сессии (`GET /api/auth/me`) при старте вкладки. */
  isCheckingSession: boolean;
  /** Текст ошибки входа/доступа (например, отказ `ALLOWED_EMAILS`), если возникла. */
  authError?: string | null;
  /** Обработчик нажатия кнопки «Войти через Google». */
  onGoogleSignIn: () => Promise<void> | void;
  /** Опциональная повторная проверка `GET /api/auth/me` после возврата фокуса или OAuth `postMessage`. */
  onRefreshSession?: () => Promise<void> | void;
}

export const AuthGateOverlay: React.FC<AuthGateOverlayProps> = ({
  isCheckingSession,
  authError,
  onGoogleSignIn,
  onRefreshSession,
}) => {
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!onRefreshSession) return;
    const handleMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return;
      if (
        event.data &&
        typeof event.data === "object" &&
        (event.data.type === "trippilot-oauth-success" || event.data.oauth_login === "1")
      ) {
        void onRefreshSession();
      }
    };
    const handleFocus = () => {
      void onRefreshSession();
    };
    window.addEventListener("message", handleMessage);
    window.addEventListener("focus", handleFocus);
    return () => {
      window.removeEventListener("message", handleMessage);
      window.removeEventListener("focus", handleFocus);
    };
  }, [onRefreshSession]);

  const handleClick = async () => {
    if (submitting || isCheckingSession) return;
    setSubmitting(true);
    try {
      await onGoogleSignIn();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      data-testid="auth-gate-overlay"
      className="fixed inset-0 z-[2000] flex items-center justify-center bg-background/85 backdrop-blur-md p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-gate-title"
    >
      <div
        data-testid="auth-gate-card"
        className="w-full max-w-md rounded-2xl bg-card bg-white dark:bg-slate-900 border border-border border-slate-200 dark:border-slate-800 text-foreground shadow-2xl p-6 sm:p-8 flex flex-col items-center text-center gap-5"
      >
        <div className="w-14 h-14 rounded-2xl bg-primary/15 text-primary flex items-center justify-center border border-primary/25">
          <Compass className="w-7 h-7" />
        </div>

        <div className="space-y-2">
          <h1
            id="auth-gate-title"
            className="text-xl sm:text-2xl font-bold tracking-tight text-foreground text-slate-900 dark:text-slate-50"
          >
            TripPilot
          </h1>
          <p
            data-testid="auth-gate-subtitle"
            className="text-sm text-muted-foreground text-slate-600 dark:text-slate-300 font-normal leading-relaxed"
          >
            Персональный навигатор городских и автомобильных путешествий.
            Войдите через Google, чтобы открыть ваши поездки и синхронизацию.
          </p>
        </div>

        {authError && (
          <div
            data-testid="auth-gate-error"
            className="w-full rounded-xl border border-red-500/40 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-600 dark:text-red-400 text-start"
          >
            {authError}
          </div>
        )}

        {isCheckingSession ? (
          <div
            data-testid="auth-gate-checking"
            className="w-full py-3 rounded-xl border border-border bg-surface text-sm font-medium text-muted-foreground text-slate-600 dark:text-slate-300 flex items-center justify-center gap-2"
          >
            <Loader2 className="w-4 h-4 animate-spin text-primary" />
            <span>Проверяем сохраненную сессию...</span>
          </div>
        ) : (
          <button
            type="button"
            data-testid="auth-gate-google-btn"
            disabled={submitting}
            onClick={() => void handleClick()}
            className="w-full py-3 px-4 rounded-xl bg-primary text-primary-foreground font-semibold text-sm shadow-sm hover:opacity-95 disabled:opacity-50 transition-opacity flex items-center justify-center gap-2.5"
          >
            {submitting ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>Переходим к Google...</span>
              </>
            ) : (
              <>
                <LogIn className="w-4 h-4" />
                <span>Войти через Google</span>
              </>
            )}
          </button>
        )}

        <div
          data-testid="auth-gate-session-note"
          className="flex items-center gap-1.5 text-[11px] text-muted-foreground text-slate-500 dark:text-slate-400"
        >
          <ShieldCheck className="w-3.5 h-3.5 text-slate-500 dark:text-slate-400 shrink-0" />
          <span>Защищенная сессия сохраняется на 30 дней</span>
        </div>
      </div>
    </div>
  );
};
